from __future__ import annotations

import io
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.engine.breeding_engine import get_breeding_and_hatchery_state, start_breeding
from bot.engine.dragon_engine import GOLD_SHOP_DRAGONS, buy_gold_shop_dragon, list_player_dragons
from bot.engine.economy import InsufficientFundsError, ensure_player
from bot.engine.island_engine import get_farms_status, get_island_snapshot
from bot.engine.race_engine import format_race_credit_note, record_race_action
from bot.views.m1_views import (
    BreedingView,
    DragonDetailView,
    FarmView,
    IslandView,
    build_farm_embed,
)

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
        view = IslandView(self.bot, interaction.user.id, island_slot=snap["island_slot"])
        st_cur = await self.bot.db.execute(
            "SELECT COUNT(*) FROM player_dragons WHERE user_id = ? AND habitat_id IS NULL",
            (interaction.user.id,),
        )
        in_storage = int((await st_cur.fetchone())[0])
        storage_note = f" • 📦 Kho: **{in_storage} rồng** (bấm *Xếp Rồng Từ Kho*)" if in_storage > 0 else ""
        await interaction.followup.send(
            content=f"🏝️ Đảo #{snap['island_slot']}/{snap['max_islands']} • Chờ thu: **{snap['total_collectable']:,} 🪙**{storage_note}",
            file=discord.File(io.BytesIO(png), filename="island.png"),
            view=view,
        )

    @app_commands.command(name="nongtrai", description="Quản lý Trang Trại trồng Trái Cây (Food) cho rồng ăn.")
    async def cmd_farm(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        p = await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        farms = await get_farms_status(self.bot.db, interaction.user.id)
        emb = build_farm_embed(interaction.user.display_name, farms, int(p["gold"]), int(p["food"]), int(p["gems"]))
        await interaction.followup.send(embed=emb, view=FarmView(self.bot, interaction.user.id, interaction.user.display_name))

    @app_commands.command(name="rong", description="Xem thẻ Rồng HD, cho rồng ăn lên cấp và tiến hóa lột xác.")
    @app_commands.describe(so_thu_tu="Thứ tự con rồng trong danh sách của bạn (mặc định: 1)")
    async def cmd_dragon(self, interaction: discord.Interaction, so_thu_tu: int = 1) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        if not dragons:
            await interaction.followup.send("Bạn chưa sở hữu con rồng nào!")
            return
        idx = max(1, min(len(dragons), so_thu_tu)) - 1
        d = dragons[idx]
        png = await self.bot.renderer.render_dragon_card(
            d["species_id"], level=d["level"], stars=d["stars"], is_shiny=d["is_shiny"], nickname=d["nickname"]
        )
        roster_line = " • ".join(
            f"`#{i+1}` {'📦' if x['habitat_id'] is None else '🏝️'}{x['name_vi']} (Lv.{x['level']})"
            for i, x in enumerate(dragons[:8])
        )
        loc_tag = "📦 Trong Kho" if d["habitat_id"] is None else "🏝️ Trên Đảo"
        view = DragonDetailView(self.bot, interaction.user.id, interaction.user.display_name, d["dragon_uid"])
        await interaction.followup.send(
            content=f"🐉 Đang xem **#{idx+1}/{len(dragons)}**: **{d['name_vi']}** ({loc_tag} • Cần **{d['next_level_food']:,} 🍖** lên cấp tiếp)\n{roster_line}",
            file=discord.File(io.BytesIO(png), filename="dragon_card.png"),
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
    @app_commands.describe(rong_1="Số thứ tự rồng 1 trong danh sách /rong", rong_2="Số thứ tự rồng 2 trong danh sách /rong", dung_da_bao_toan="Dùng 1 Đá Bảo Toàn (+20% tỉ lệ ra bậc cao)")
    async def cmd_breed(self, interaction: discord.Interaction, rong_1: int, rong_2: int, dung_da_bao_toan: bool = False) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        if not (1 <= rong_1 <= len(dragons)) or not (1 <= rong_2 <= len(dragons)):
            await interaction.followup.send(f"⚠️ Bạn hiện có {len(dragons)} con rồng. Hãy chọn số từ 1 đến {len(dragons)}!", ephemeral=True)
            return
        try:
            res = await start_breeding(
                self.bot.db,
                self.bot.catalog,
                interaction.user.id,
                dragons[rong_1 - 1]["dragon_uid"],
                dragons[rong_2 - 1]["dragon_uid"],
                use_breed_stone=dung_da_bao_toan,
            )
            r_res = await record_race_action(self.bot.db, interaction.user.id, "breed_or_hatch", amount=1)
            race_note = format_race_credit_note(r_res)
            state = await get_breeding_and_hatchery_state(self.bot.db, self.bot.catalog, interaction.user.id)
            png = await self.bot.renderer.render_breeding_hatchery(interaction.user.display_name, state)
            hrs = res["duration_sec"] // 3600
            mins = (res["duration_sec"] % 3600) // 60
            hype = (
                f"🔥🚨 **BÁO ĐỘNG HUYỀN THOẠI!** **{interaction.user.display_name}** vừa lai ra quả trứng bí ẩn thời gian **{hrs} giờ {mins:02d} phút**!! Cả server vào hóng nào!"
                if res["is_legendary_hype"]
                else f"❤️ Đã đưa 2 rồng vào Hang Lai! Thời gian bí ẩn: **{hrs}h {mins:02d}p** (Pity: {res['pity_after']}/10)."
            ) + race_note
            await interaction.followup.send(
                content=hype,
                file=discord.File(io.BytesIO(png), filename="breeding.png"),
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
        await interaction.followup.send(
            content=f"🥚 Hang Lai & Nhà Ấp của **{interaction.user.display_name}** • Pity: **{state['pity_breed']}/10**",
            file=discord.File(io.BytesIO(png), filename="breeding.png"),
            view=BreedingView(self.bot, interaction.user.id, interaction.user.display_name),
        )


async def setup(bot: "DragonRealmBot") -> None:
    await bot.add_cog(CoreLoopCog(bot))
