from __future__ import annotations

import io
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.engine.alliance_engine import format_alliance_credit_note, record_alliance_action
from bot.engine.breeding_engine import get_breeding_and_hatchery_state, start_breeding
from bot.engine.catalog import RARITY_META
from bot.engine.dragon_engine import (
    GOLD_SHOP_DRAGONS,
    buy_gold_shop_dragon,
    list_player_dragons,
    resolve_player_dragon,
)
from bot.engine.economy import InsufficientFundsError, ensure_player
from bot.engine.island_engine import get_farms_status, get_island_snapshot
from bot.engine.quest_engine import format_quest_credit_note, record_quest_action
from bot.engine.race_engine import format_race_credit_note, record_race_action
from bot.engine.skill_engine import get_active_training, get_dragon_effective_skills
from bot.engine.vip_engine import get_player_vip_level, vip_badge
from bot.views.dragon_views import (
    CARD_DROPDOWN_PAGE_SIZE,
    DragonDetailView,
    build_dragon_card_embed,
    sort_and_filter_dragons,
)
from bot.views.m1_views import (
    BreedingView,
    FarmView,
    IslandView,
    build_farm_embed,
)
from bot.views.team_training_views import SkillTrainingView, build_training_embed

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


class CoreLoopCog(commands.Cog):
    def __init__(self, bot: "DragonRealmBot") -> None:
        self.bot = bot

    @app_commands.command(name="dao", description="Xem Đảo Bay của bạn, thu vàng, xây và nâng cấp chuồng rồng.")
    @app_commands.describe(so_dao="Số thứ tự hòn đảo (1-5)")
    async def cmd_island(self, interaction: discord.Interaction, so_dao: int = 1) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        snap = await get_island_snapshot(self.bot.db, self.bot.catalog, interaction.user.id, max(1, min(5, so_dao)))
        png = await self.bot.renderer.render_island_view(
            username=snap["username"],
            island_slot=snap["island_slot"],
            max_islands=snap["max_islands"],
            gold=snap["gold"],
            food=snap["food"],
            gems=snap["gems"],
            arena_elo=snap["arena_elo"],
            habitats=snap["habitats"],
        )
        view = IslandView(self.bot, interaction.user.id, island_slot=snap["island_slot"], max_islands=snap["max_islands"])
        st_cur = await self.bot.db.execute(
            "SELECT COUNT(*) FROM player_dragons WHERE user_id = ? AND habitat_id IS NULL",
            (interaction.user.id,),
        )
        in_storage = int((await st_cur.fetchone())[0])
        vip_lv = await get_player_vip_level(self.bot.db, interaction.user.id)
        vip_tag = f"{vip_badge(vip_lv)} • " if vip_lv > 0 else ""
        storage_note = f" • 📦 Kho: **{in_storage} rồng** (bấm *Xếp Rồng Từ Kho*)" if in_storage > 0 else ""
        await interaction.followup.send(
            content=f"{vip_tag}🏝️ Đảo #{snap['island_slot']}/{snap['max_islands']} • Chờ thu: **{snap['total_collectable']:,} 🪙**{storage_note}",
            file=self.bot.renderer.discord_file(png, "island"),
            view=view,
        )

    @app_commands.command(name="nongtrai", description="Quản lý Trang Trại trồng Trái Cây (Food) cho rồng ăn.")
    async def cmd_farm(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        p = await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        farms = await get_farms_status(self.bot.db, interaction.user.id)
        emb = build_farm_embed(interaction.user.display_name, farms, int(p["gold"]), int(p["food"]), int(p["gems"]))
        await interaction.followup.send(embed=emb, view=FarmView(self.bot, interaction.user.id, interaction.user.display_name))

    async def _dragon_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        dragons.sort(
            key=lambda d: (
                int(RARITY_META.get(d["rarity"], {}).get("order", 0)),
                int(d["level"]),
                int(d["stars"]),
                int(d["species_id"]),
            ),
            reverse=True,
        )
        q = (current or "").strip().lower().lstrip("#")
        choices: list[app_commands.Choice[str]] = []
        for d in dragons:
            loc = "Kho" if d["habitat_id"] is None else "Đảo"
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            el_emojis = "".join(self.bot.catalog.elements[e].emoji for e in d["elements"] if e in self.bot.catalog.elements)
            el_search = " ".join(
                f"{self.bot.catalog.elements[e].name_vi} {e}".lower()
                for e in d["elements"]
                if e in self.bot.catalog.elements
            )
            label = f"#{d['species_id']} {d['name_vi']} {el_emojis} ({d['rarity']} • Lv.{d['level']}{star_txt} • {loc})"
            if not q or q in label.lower() or q in d["species_id"] or q in el_search:
                choices.append(app_commands.Choice(name=label[:100], value=d["dragon_uid"]))
            if len(choices) >= 25:
                break
        return choices

    async def _breedable_dragon_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        min_lv = int(self.bot.catalog.breeding_config.get("min_parent_level", 4))
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        eligible = [d for d in dragons if int(d["level"]) >= min_lv and d["status"] == "IDLE"]
        eligible.sort(
            key=lambda d: (
                int(RARITY_META.get(d["rarity"], {}).get("order", 0)),
                int(d["level"]),
                int(d["stars"]),
                int(d["species_id"]),
            ),
            reverse=True,
        )
        q = (current or "").strip().lower().lstrip("#")
        choices: list[app_commands.Choice[str]] = []
        for d in eligible:
            loc = "Kho" if d["habitat_id"] is None else "Đảo"
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            label = f"#{d['species_id']} {d['name_vi']} ({d['rarity']} • Lv.{d['level']}{star_txt} • {loc})"
            if not q or q in label.lower() or q in d["species_id"]:
                choices.append(app_commands.Choice(name=label[:100], value=d["dragon_uid"]))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(name="rong", description="Xem Thẻ Rồng HD, Bộ Sưu Tập lọc theo Hệ/Vị trí, cho ăn, xếp chuồng & rèn skill.")
    @app_commands.describe(
        rong="Chọn rồng từ danh sách (gõ mã ID, tên hoặc tên hệ vd: lửa, thuần khiết)",
        he="Lọc nhanh danh sách rồng theo Hệ nguyên tố",
    )
    @app_commands.choices(
        he=[
            app_commands.Choice(name="🔥 Hệ Lửa (FL)", value="FL"),
            app_commands.Choice(name="🌊 Hệ Biển (SE)", value="SE"),
            app_commands.Choice(name="🌿 Hệ Tự Nhiên (NA)", value="NA"),
            app_commands.Choice(name="🪨 Hệ Đất (TE)", value="TE"),
            app_commands.Choice(name="⚡ Hệ Sấm (EL)", value="EL"),
            app_commands.Choice(name="❄️ Hệ Băng (IC)", value="IC"),
            app_commands.Choice(name="☀️ Hệ Ánh Sáng (LI)", value="LI"),
            app_commands.Choice(name="🌑 Hệ Bóng Tối (DA)", value="DA"),
            app_commands.Choice(name="🌀 Hệ Hỗn Mang (CH)", value="CH"),
            app_commands.Choice(name="⏳ Hệ Thời Không (TI)", value="TI"),
            app_commands.Choice(name="✨ Hệ Thuần Khiết (PU)", value="PU"),
            app_commands.Choice(name="🦖 Hệ Nguyên Thủy (PR)", value="PR"),
        ]
    )
    @app_commands.autocomplete(rong=_dragon_autocomplete)
    async def cmd_dragon(self, interaction: discord.Interaction, rong: str | None = None, he: str | None = None) -> None:
        await interaction.response.defer()
        p = await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        if not dragons:
            await interaction.followup.send("Bạn chưa sở hữu con rồng nào!")
            return
        element_filter = (he or "ALL").upper()
        if rong:
            d = resolve_player_dragon(dragons, rong)
            if d is None:
                await interaction.followup.send(
                    f"⚠️ Không tìm thấy rồng khớp `{rong}`. Hãy chọn trực tiếp từ danh sách gợi ý hoặc dùng `/rong` để mở Bộ Sưu Tập!",
                    ephemeral=True,
                )
                return
            if element_filter != "ALL" and element_filter not in d.get("elements", []):
                element_filter = "ALL"
        else:
            filtered = sort_and_filter_dragons(dragons, sort_mode="id", filter_mode="all", element_filter=element_filter)
            if not filtered:
                el_meta = self.bot.catalog.elements.get(element_filter)
                el_label = f"{el_meta.emoji} **{el_meta.name_vi}**" if el_meta else element_filter
                await interaction.followup.send(
                    f"⚠️ Bạn chưa sở hữu con rồng nào mang hệ {el_label}! Hãy thử dùng `/rong` không lọc để xem toàn bộ.",
                    ephemeral=True,
                )
                return
            d = filtered[0]

        ordered = sort_and_filter_dragons(dragons, sort_mode="id", filter_mode="all", element_filter=element_filter)
        tcur = await self.bot.db.execute(
            "SELECT slot_index, dragon_uid FROM player_arena_teams WHERE user_id = ?",
            (interaction.user.id,),
        )
        team_slots = {str(r["dragon_uid"]): int(r["slot_index"]) for r in await tcur.fetchall()}
        cur_idx = next((i for i, x in enumerate(ordered) if x["dragon_uid"] == d["dragon_uid"]), 0)
        dd_pages = max(1, (len(ordered) + CARD_DROPDOWN_PAGE_SIZE - 1) // CARD_DROPDOWN_PAGE_SIZE)
        dd_page = (cur_idx // CARD_DROPDOWN_PAGE_SIZE) + 1

        emb = build_dragon_card_embed(
            self.bot.catalog,
            interaction.user.display_name,
            d,
            dragons,
            food_balance=int(p["food"]),
            team_slot=team_slots.get(d["dragon_uid"]),
            sort_mode="id",
            cur_position=cur_idx + 1,
            total_shown=len(ordered),
            dropdown_page=dd_page,
            dropdown_pages=dd_pages,
            element_filter=element_filter,
        )
        png = await self.bot.renderer.render_dragon_card(
            d["species_id"],
            level=d["level"],
            stars=d["stars"],
            is_shiny=d["is_shiny"],
            nickname=d["nickname"],
            custom_skills=d["skills"],
            skill_levels=d["skill_levels"],
            kills=d.get("kills", 0),
            perks=d.get("perks"),
        )
        view = DragonDetailView(
            self.bot,
            interaction.user.id,
            interaction.user.display_name,
            d["dragon_uid"],
            dragons=dragons,
            team_slots=team_slots,
            element_filter=element_filter,
        )
        emb.set_image(url=self.bot.renderer.attachment_url("dragon_card"))
        await interaction.followup.send(
            embed=emb,
            file=self.bot.renderer.discord_file(png, "dragon_card"),
            view=view,
        )

    @app_commands.command(name="muarong", description="Mua rồng thuần chủng bằng Vàng (vào Nhà Ấp Trứng).")
    @app_commands.describe(ma_rong="Mã rồng từ 001 đến 008 (vd: 002 Thủy Long, 003 Mộc Long)")
    async def cmd_buy_dragon(self, interaction: discord.Interaction, ma_rong: str) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        sid = ma_rong.zfill(3)
        try:
            res = await buy_gold_shop_dragon(self.bot.db, self.bot.catalog, interaction.user.id, sid)
            await interaction.followup.send(
                f"🥚 Đã mua trứng **{res['name_vi']}** (-{res['cost_gold']:,} 🪙) → đưa vào **Ô Ấp #{res['slot_index']}** "
                f"(~{res['hatch_seconds']//60} phút). Dùng `/aptrung` để theo dõi!",
                ephemeral=True,
            )
        except (ValueError, InsufficientFundsError) as exc:
            shop_hint = ", ".join(f"`{k}` ({self.bot.catalog.dragons[k].name_vi}: {v['cost_gold']:,}🪙)" for k, v in GOLD_SHOP_DRAGONS.items())
            await interaction.followup.send(f"⚠️ {exc}\nDanh sách Shop Vàng: {shop_hint}", ephemeral=True)

    @app_commands.command(name="lai", description="Ghép đôi 2 con rồng (≥ Lv.4) vào Hang Lai Tạo.")
    @app_commands.describe(rong_1="Chọn rồng bố/mẹ 1 từ danh sách (hoặc nhập ID vd: 001)", rong_2="Chọn rồng bố/mẹ 2 từ danh sách (hoặc nhập ID vd: 004)", dung_da_bao_toan="Dùng 1 Đá Bảo Toàn (+20% tỉ lệ ra bậc cao)")
    @app_commands.autocomplete(rong_1=_breedable_dragon_autocomplete, rong_2=_breedable_dragon_autocomplete)
    async def cmd_breed(self, interaction: discord.Interaction, rong_1: str, rong_2: str, dung_da_bao_toan: bool = False) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        d1 = resolve_player_dragon(dragons, rong_1)
        d2 = resolve_player_dragon(dragons, rong_2)
        if d1 is None or d2 is None:
            await interaction.followup.send("⚠️ Không tìm thấy con rồng bạn chọn — hãy chọn trực tiếp từ danh sách gợi ý của `/lai`!", ephemeral=True)
            return
        try:
            res = await start_breeding(
                self.bot.db,
                self.bot.catalog,
                interaction.user.id,
                d1["dragon_uid"],
                d2["dragon_uid"],
                use_breed_stone=dung_da_bao_toan,
            )
            r_res = await record_race_action(self.bot.db, interaction.user.id, "breed_or_hatch", amount=1)
            a_res = await record_alliance_action(self.bot.db, interaction.user.id, "breed", amount=1)
            q_res = await record_quest_action(self.bot.db, interaction.user.id, "breed_or_hatch", amount=1)
            race_note = format_race_credit_note(r_res) + format_alliance_credit_note(a_res) + format_quest_credit_note(q_res)
            state = await get_breeding_and_hatchery_state(self.bot.db, self.bot.catalog, interaction.user.id)
            png = await self.bot.renderer.render_breeding_hatchery(interaction.user.display_name, state)
            hrs = res["duration_sec"] // 3600
            mins = (res["duration_sec"] % 3600) // 60
            pity_txt = (
                "✨ **Pity: 10/10 SẴN SÀNG** *(lai công thức Legendary hoặc 2 rồng E+ trở lên sẽ chắc chắn nổ 100% L!)*"
                if res["pity_after"] >= 10
                else f"Pity: **{res['pity_after']}/10**"
            )
            hype = (
                f"🔥🚨 **BÁO ĐỘNG HUYỀN THOẠI!** **{interaction.user.display_name}** vừa lai ra quả trứng bí ẩn thời gian **{hrs} giờ {mins:02d} phút**!! (-{res['cost_gold']:,} 🪙) Cả server vào hóng nào!"
                if res["is_legendary_hype"]
                else f"❤️ Đã đưa 2 rồng vào Hang Lai (-{res['cost_gold']:,} 🪙)! Thời gian bí ẩn: **{hrs}h {mins:02d}p** • {pity_txt}."
            ) + race_note
            await interaction.followup.send(
                content=hype,
                file=self.bot.renderer.discord_file(png, "breeding"),
                view=BreedingView(self.bot, interaction.user.id, interaction.user.display_name),
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="aptrung", description="Xem Hang Lai Tạo & Nhà Ấp Trứng, nở trứng hoặc tăng tốc bằng Gems.")
    async def cmd_hatchery(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        state = await get_breeding_and_hatchery_state(self.bot.db, self.bot.catalog, interaction.user.id)
        png = await self.bot.renderer.render_breeding_hatchery(interaction.user.display_name, state)
        pity_txt = (
            "✨ **Pity: 10/10 SẴN SÀNG** *(lai công thức Legendary hoặc 2 rồng E+ trở lên để chắc chắn nổ 100% L!)*"
            if state["pity_breed"] >= 10
            else f"Pity: **{state['pity_breed']}/10**"
        )
        await interaction.followup.send(
            content=f"🥚 Hang Lai & Nhà Ấp của **{interaction.user.display_name}** • {pity_txt}",
            file=self.bot.renderer.discord_file(png, "breeding"),
            view=BreedingView(self.bot, interaction.user.id, interaction.user.display_name),
        )

    @app_commands.command(
        name="renluyen",
        description="Trung Tâm Rèn Luyện Kỹ Năng (Dragon City): đổi chiêu thức theo hệ & rèn tăng cấp Lv.1→Lv.5.",
    )
    @app_commands.describe(rong="Chọn rồng từ danh sách (hoặc bỏ trống để chọn trên bảng)")
    @app_commands.autocomplete(rong=_dragon_autocomplete)
    async def cmd_training(self, interaction: discord.Interaction, rong: str | None = None) -> None:
        await interaction.response.defer()
        p = await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        if not dragons:
            await interaction.followup.send("Bạn chưa sở hữu con rồng nào để rèn luyện!")
            return
        d = resolve_player_dragon(dragons, rong)
        if d is None:
            await interaction.followup.send(
                f"⚠️ Không tìm thấy rồng khớp `{rong}`. Hãy chọn trực tiếp từ danh sách gợi ý!",
                ephemeral=True,
            )
            return
        skills_detail = await get_dragon_effective_skills(
            self.bot.db, self.bot.catalog, d["dragon_uid"], d["species_id"], d["level"]
        )
        active = await get_active_training(self.bot.db, self.bot.catalog, interaction.user.id)
        emb = build_training_embed(
            self.bot.catalog,
            interaction.user.display_name,
            d,
            skills_detail,
            active,
            int(p["gold"]),
            int(p["gems"]),
        )
        card = await self.bot.renderer.render_dragon_card(
            d["species_id"],
            level=d["level"],
            stars=d["stars"],
            is_shiny=d["is_shiny"],
            nickname=d["nickname"],
            custom_skills=d["skills"],
            skill_levels=d["skill_levels"],
        )
        emb.set_image(url=self.bot.renderer.attachment_url("dragon_training"))
        view = SkillTrainingView(self.bot, interaction.user.id, interaction.user.display_name, d["dragon_uid"], dragons)
        await interaction.followup.send(
            embed=emb,
            file=self.bot.renderer.discord_file(card, "dragon_training"),
            view=view,
        )


async def setup(bot: "DragonRealmBot") -> None:
    await bot.add_cog(CoreLoopCog(bot))
