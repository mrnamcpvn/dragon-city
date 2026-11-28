from __future__ import annotations

import io
from typing import TYPE_CHECKING

import discord

from bot.engine.breeding_engine import (
    claim_breeding_to_hatchery,
    get_breeding_and_hatchery_state,
    hatch_egg,
    speedup_breeding,
    speedup_hatch,
    start_breeding,
)
from bot.engine.dragon_engine import (
    feed_dragon,
    list_player_dragons,
)
from bot.engine.economy import InsufficientFundsError
from bot.engine.island_engine import (
    FARM_CROPS,
    build_habitat,
    collect_all_gold,
    get_farms_status,
    get_island_snapshot,
    harvest_ready_farms,
    plant_crop,
    unlock_farm_slot,
    unlock_next_island,
    upgrade_habitat,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _png_file(data: bytes, filename: str) -> discord.File:
    return discord.File(io.BytesIO(data), filename=filename)


class OwnerGuardView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, timeout: float = 300.0) -> None:
        super().__init__(timeout=timeout)
        self.bot = bot
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Bảng điều khiển này thuộc về người chơi khác — hãy dùng lệnh riêng của bạn nhé!",
                ephemeral=True,
            )
            return False
        return True


class BuildHabitatSelect(discord.ui.Select):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, island_slot: int, free_grid_slot: int) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.island_slot = island_slot
        self.free_grid_slot = free_grid_slot
        options = []
        for code, el in bot.catalog.elements.items():
            if el.unlock_phase <= 1:
                options.append(
                    discord.SelectOption(
                        label=f"Chuồng {el.name_vi} ({el.habitat.base_cost_gold:,} Vàng)",
                        value=code,
                        emoji=el.emoji,
                        description=f"Sức chứa {el.habitat.base_capacity_gold:,} Vàng • {el.habitat.max_dragons_lv1} rồng",
                    )
                )
        super().__init__(placeholder=f"Chọn hệ Chuồng để xây vào Ô #{free_grid_slot}...", options=options[:25])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            res = await build_habitat(
                self.bot.db, self.bot.catalog, self.owner_id, self.island_slot, self.free_grid_slot, self.values[0]
            )
            el = self.bot.catalog.elements[res["element"]]
            await interaction.followup.send(
                f"✅ Đã xây **Chuồng {el.emoji} {el.name_vi}** tại Đảo #{self.island_slot} Ô #{self.free_grid_slot} "
                f"(-{res['cost_gold']:,} 🪙 | Còn: {res['new_gold_balance']:,} 🪙). Bấm **Làm Mới** để xem Đảo!",
                ephemeral=True,
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class IslandView(OwnerGuardView):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, island_slot: int = 1) -> None:
        super().__init__(bot, owner_id)
        self.island_slot = island_slot

    async def _refresh_island(self, interaction: discord.Interaction, note: str = "") -> None:
        snap = await get_island_snapshot(self.bot.db, self.bot.catalog, self.owner_id, self.island_slot)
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
        content = note or f"🏝️ Đảo #{snap['island_slot']}/{snap['max_islands']} • Chờ thu: **{snap['total_collectable']:,} 🪙**"
        await interaction.edit_original_response(content=content, attachments=[_png_file(png, "island.png")], view=self)

    @discord.ui.button(label="Thu Vàng", emoji="💰", style=discord.ButtonStyle.success)
    async def btn_collect(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        res = await collect_all_gold(self.bot.db, self.bot.catalog, self.owner_id)
        msg = (
            f"💰 Đã thu hoạch **{res['collected_gold']:,} 🪙** từ {res['habitats_collected']} chuồng!"
            if res["collected_gold"] > 0
            else "⏳ Chưa có vàng mới để thu hoạch, hãy chờ vài phút nhé!"
        )
        await self._refresh_island(interaction, note=msg)

    @discord.ui.button(label="Xây Chuồng", emoji="🏗️", style=discord.ButtonStyle.primary)
    async def btn_build(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        snap = await get_island_snapshot(self.bot.db, self.bot.catalog, self.owner_id, self.island_slot)
        used = {h["grid_slot"] for h in snap["habitats"]}
        free = next((i for i in range(1, 7) if i not in used), None)
        if free is None:
            await interaction.response.send_message(
                "🏝️ Đảo này đã kín cả 6 ô đất! Hãy mở Đảo mới hoặc nâng cấp chuồng hiện tại.",
                ephemeral=True,
            )
            return
        v = discord.ui.View(timeout=60)
        v.add_item(BuildHabitatSelect(self.bot, self.owner_id, self.island_slot, free))
        await interaction.response.send_message("Chọn hệ Chuồng muốn xây:", view=v, ephemeral=True)

    @discord.ui.button(label="Nâng Chuồng #1", emoji="⬆️", style=discord.ButtonStyle.secondary)
    async def btn_upgrade(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        snap = await get_island_snapshot(self.bot.db, self.bot.catalog, self.owner_id, self.island_slot)
        upgradeable = [h for h in snap["habitats"] if h["level"] < 3]
        if not upgradeable:
            await self._refresh_island(interaction, note="✨ Tất cả chuồng trên đảo này đã đạt cấp tối đa Lv.3!")
            return
        try:
            target = upgradeable[0]
            res = await upgrade_habitat(self.bot.db, self.bot.catalog, self.owner_id, target["habitat_id"])
            await self._refresh_island(
                interaction,
                note=f"⬆️ Đã nâng Chuồng Ô #{target['grid_slot']} lên **Lv.{res['new_level']}** "
                f"(Sức chứa {res['new_capacity']:,} 🪙, tối đa {res['new_max_dragons']} rồng)!",
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Mở Đảo Mới", emoji="🔓", style=discord.ButtonStyle.secondary)
    async def btn_unlock_island(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await unlock_next_island(self.bot.db, self.owner_id)
            self.island_slot = res["island_slot"]
            await self._refresh_island(
                interaction,
                note=f"🎉 Chúc mừng mở khóa **Đảo #{res['island_slot']} — {res['name_vi']}**!",
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self._refresh_island(interaction)


def build_farm_embed(username: str, farms: list[dict], gold: int, food: int) -> discord.Embed:
    embed = discord.Embed(
        title=f"🌾 Trang Trại Trái Cây của {username}",
        description=f"🪙 Vàng: **{gold:,}** | 🍖 Trái Cây: **{food:,}** | Ô Trại: **{len(farms)}/6**",
        color=discord.Color.green(),
    )
    for f in farms:
        if f["state"] == "EMPTY":
            val = "⬜ Trống — Sẵn sàng gieo hạt"
        elif f["state"] == "READY":
            val = f"✅ **{f['crop_name']}** (+{f['yield_food']:,} 🍖) — **THU HOẠCH NGAY!**"
        else:
            mins = max(1, f["remaining_sec"] // 60)
            val = f"⏳ **{f['crop_name']}** (+{f['yield_food']:,} 🍖) — còn ~{mins} phút"
        embed.add_field(name=f"Ô Trại #{f['slot_index']}", value=val, inline=True)
    return embed


class FarmView(OwnerGuardView):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str) -> None:
        super().__init__(bot, owner_id)
        self.username = username

    async def _refresh(self, interaction: discord.Interaction, note: str = "") -> None:
        farms = await get_farms_status(self.bot.db, self.owner_id)
        cur = await self.bot.db.execute("SELECT gold, food FROM players WHERE user_id = ?", (self.owner_id,))
        row = await cur.fetchone()
        emb = build_farm_embed(self.username, farms, int(row["gold"]), int(row["food"]))
        await interaction.edit_original_response(content=note or None, embed=emb, view=self)

    async def _do_plant(self, interaction: discord.Interaction, crop_key: str) -> None:
        await interaction.response.defer()
        try:
            res = await plant_crop(self.bot.db, self.owner_id, crop_key)
            await self._refresh(
                interaction,
                note=f"🌱 Đã gieo **{res['crop_name']}** trên {len(res['planted_slots'])} ô (-{res['total_cost_gold']:,} 🪙)!",
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Thu Hoạch", emoji="🌾", style=discord.ButtonStyle.success, row=0)
    async def btn_harvest(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        res = await harvest_ready_farms(self.bot.db, self.owner_id)
        msg = (
            f"🍖 Đã thu hoạch **{res['food_gained']:,} Trái Cây** từ {res['harvested_slots']} ô!"
            if res["harvested_slots"] > 0
            else "⏳ Chưa có ô nào chín để thu hoạch!"
        )
        await self._refresh(interaction, note=msg)

    @discord.ui.button(label="Mở Ô Trại", emoji="➕", style=discord.ButtonStyle.secondary, row=0)
    async def btn_unlock(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await unlock_farm_slot(self.bot.db, self.owner_id)
            await self._refresh(interaction, note=f"🎉 Mở thành công **Ô Trại #{res['slot_index']}** (-{res['cost_gold']:,} 🪙)!")
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="15p (150🪙)", emoji="🍓", style=discord.ButtonStyle.primary, row=1)
    async def btn_15m(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_plant(interaction, "berry_15m")

    @discord.ui.button(label="2h (1.2k🪙)", emoji="🍎", style=discord.ButtonStyle.primary, row=1)
    async def btn_2h(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_plant(interaction, "apple_2h")

    @discord.ui.button(label="8h (6k🪙)", emoji="🍉", style=discord.ButtonStyle.primary, row=1)
    async def btn_8h(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_plant(interaction, "melon_8h")

    @discord.ui.button(label="24h (25k🪙)", emoji="⭐", style=discord.ButtonStyle.primary, row=1)
    async def btn_24h(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_plant(interaction, "starfruit_24h")


class DragonDetailView(OwnerGuardView):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str, dragon_uid: str) -> None:
        super().__init__(bot, owner_id)
        self.username = username
        self.dragon_uid = dragon_uid

    async def _do_feed(self, interaction: discord.Interaction, levels: int) -> None:
        await interaction.response.defer()
        try:
            res = await feed_dragon(self.bot.db, self.bot.catalog, self.owner_id, self.dragon_uid, levels=levels)
            card_png = await self.bot.renderer.render_dragon_card(
                res["species_id"], level=res["new_level"], stars=res["stars"], is_shiny=res["is_shiny"]
            )
            msg = (
                f"🍖 **{res['name_vi']}** đã lên **Lv.{res['new_level']}** "
                f"(-{res['food_spent']:,} 🍖 | Còn: {res['new_food_balance']:,} 🍖)"
            )
            await interaction.edit_original_response(content=msg, attachments=[_png_file(card_png, "dragon.png")], view=self)

            if res["evolved"]:
                splash = await self.bot.renderer.render_evolution_splash(
                    username=self.username,
                    species_id=res["species_id"],
                    old_level=res["old_level"],
                    new_level=res["new_level"],
                    stars=res["stars"],
                    is_shiny=res["is_shiny"],
                )
                await interaction.followup.send(
                    content=f"🎉⚡ **{self.username}** vừa giúp **{res['name_vi']}** LỘT XÁC TIẾN HÓA lên **Lv.{res['new_level']}**!",
                    file=_png_file(splash, "evolution.png"),
                )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Cho Ăn +1 Cấp", emoji="🍖", style=discord.ButtonStyle.success)
    async def btn_feed1(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_feed(interaction, 1)

    @discord.ui.button(label="Cho Ăn +5 Cấp", emoji="🍗", style=discord.ButtonStyle.primary)
    async def btn_feed5(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_feed(interaction, 5)


class BreedingView(OwnerGuardView):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str) -> None:
        super().__init__(bot, owner_id)
        self.username = username

    async def _refresh(self, interaction: discord.Interaction, note: str = "") -> None:
        state = await get_breeding_and_hatchery_state(self.bot.db, self.bot.catalog, self.owner_id)
        png = await self.bot.renderer.render_breeding_hatchery(self.username, state)
        await interaction.edit_original_response(
            content=note or f"❤️ Hang Lai & Nhà Ấp • Pity: **{state['pity_breed']}/10**",
            attachments=[_png_file(png, "breeding.png")],
            view=self,
        )

    @discord.ui.button(label="Chuyển Trứng Sang Ấp", emoji="🥚", style=discord.ButtonStyle.primary)
    async def btn_claim_breed(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        state = await get_breeding_and_hatchery_state(self.bot.db, self.bot.catalog, self.owner_id)
        ready = [b for b in state["breeding_slots"] if b["ready"]]
        if not ready:
            await interaction.followup.send("⏳ Chưa có lượt lai nào xong để chuyển sang Nhà Ấp!", ephemeral=True)
            return
        try:
            res = await claim_breeding_to_hatchery(self.bot.db, self.bot.catalog, self.owner_id, ready[0]["slot_id"])
            await self._refresh(
                interaction,
                note=f"🥚 Đã chuyển trứng vào **Ô Ấp #{res['hatch_slot_index']}** và giải phóng 2 rồng bố mẹ!",
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Nở Trứng Xong", emoji="🐣", style=discord.ButtonStyle.success)
    async def btn_hatch(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        state = await get_breeding_and_hatchery_state(self.bot.db, self.bot.catalog, self.owner_id)
        ready = [h for h in state["hatchery_slots"] if h["ready"]]
        if not ready:
            await interaction.followup.send("⏳ Chưa có quả trứng nào nở xong!", ephemeral=True)
            return
        try:
            res = await hatch_egg(self.bot.db, self.bot.catalog, self.owner_id, ready[0]["slot_id"])
            card = await self.bot.renderer.render_dragon_card(res["species_id"], level=1, stars=0, is_shiny=res["is_shiny"])
            shiny_txt = " ✨ **SHINY ĐỘT BIẾN!**" if res["is_shiny"] else ""
            loc_txt = "(đã vào Kho Rồng vì chưa có chuồng trống phù hợp)" if res["placed_in_storage"] else "(đã tự động đưa vào Chuồng)"
            await self._refresh(interaction, note=f"🐣 Chúc mừng nở ra **{res['name_vi']}** ({res['rarity']}){shiny_txt} {loc_txt}!")
            await interaction.followup.send(
                content=f"🎉 **{self.username}** vừa ấp nở **{res['name_vi']}** ({res['rarity']}){shiny_txt}!",
                file=_png_file(card, "hatched.png"),
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Tăng Tốc (Gems)", emoji="💎", style=discord.ButtonStyle.danger)
    async def btn_speedup(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        state = await get_breeding_and_hatchery_state(self.bot.db, self.bot.catalog, self.owner_id)
        running_b = [b for b in state["breeding_slots"] if not b["ready"]]
        running_h = [h for h in state["hatchery_slots"] if not h["ready"]]
        try:
            if running_b:
                res = await speedup_breeding(self.bot.db, self.owner_id, running_b[0]["slot_id"])
                await self._refresh(interaction, note=f"💎 Đã tăng tốc Hang Lai (-{res['gems_spent']} 💎)! Bấm **Chuyển Trứng Sang Ấp** ngay.")
            elif running_h:
                res = await speedup_hatch(self.bot.db, self.owner_id, running_h[0]["slot_id"])
                await self._refresh(interaction, note=f"💎 Đã tăng tốc Nhà Ấp (-{res['gems_spent']} 💎)! Bấm **Nở Trứng Xong** ngay.")
            else:
                await interaction.followup.send("✨ Không có bộ đếm nào cần tăng tốc!", ephemeral=True)
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self._refresh(interaction)
