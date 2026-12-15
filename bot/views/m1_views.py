from __future__ import annotations

import io
import time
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
from bot.engine.quest_engine import format_quest_credit_note, record_quest_action
from bot.engine.island_engine import (
    FARM_CROPS,
    FARM_SLOT_COSTS_GEMS,
    FARM_SLOT_COSTS_GOLD,
    assign_dragon_to_habitat,
    auto_place_storage_dragons,
    build_habitat,
    collect_all_gold,
    get_farms_status,
    get_island_snapshot,
    harvest_ready_farms,
    list_compatible_habitats_for_dragon,
    plant_crop,
    speedup_growing_farms,
    unassign_dragon_to_storage,
    unlock_farm_slot,
    unlock_next_island,
    upgrade_habitat,
)
from bot.engine.alliance_engine import format_alliance_credit_note, record_alliance_action
from bot.engine.race_engine import format_race_credit_note, record_race_action
from bot.engine.vip_engine import get_player_vip_level, vip_badge
from bot.views.harvest_guard_views import guard_harvest_interaction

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


class DragonHabitatMoveSelect(discord.ui.Select):
    """Select target compatible habitat (or Storage) for a single dragon."""

    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        dragon_uid: str,
        dragon_name: str,
        habitats: list[dict],
        currently_on_island: bool,
    ) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self.dragon_uid = dragon_uid
        self.dragon_name = dragon_name
        options: list[discord.SelectOption] = []
        for h in habitats[:24]:
            options.append(
                discord.SelectOption(
                    label=f"Đảo #{h['island_slot']} Ô #{h['grid_slot']} • Chuồng {h['element_name']} Lv.{h['level']}",
                    value=f"hab:{h['habitat_id']}",
                    emoji=h["emoji"],
                    description=f"Đang chứa {h['occupied']}/{h['capacity']} rồng",
                )
            )
        if currently_on_island:
            options.append(
                discord.SelectOption(
                    label="Cất vào Kho Rồng (nhường chỗ trên Đảo)",
                    value="storage",
                    emoji="📦",
                    description="Rồng vẫn giữ nguyên cấp/sao và vẫn đi đánh Arena bình thường",
                )
            )
        super().__init__(placeholder=f"Chọn chuồng cho {dragon_name}...", options=options[:25])

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        val = self.values[0]
        try:
            if val == "storage":
                await unassign_dragon_to_storage(self.bot.db, self.owner_id, self.dragon_uid)
                await interaction.followup.send(
                    f"📦 Đã cất **{self.dragon_name}** vào **Kho Rồng**. Bấm **Làm Mới** trên `/dao` để cập nhật!",
                    ephemeral=True,
                )
            else:
                hab_id = int(val.split(":", 1)[1])
                res = await assign_dragon_to_habitat(self.bot.db, self.bot.catalog, self.owner_id, self.dragon_uid, hab_id)
                el = self.bot.catalog.elements[res["element"]]
                await interaction.followup.send(
                    f"✅ Đã đưa **{res['species_name']}** vào **Đảo #{res['island_slot']} Ô #{res['grid_slot']} "
                    f"(Chuồng {el.emoji} {el.name_vi})**! Bấm **Làm Mới** trên `/dao` để xem ngay.",
                    ephemeral=True,
                )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class StorageDragonPickSelect(discord.ui.Select):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, storage_dragons: list[dict]) -> None:
        self.bot = bot
        self.owner_id = owner_id
        self._by_uid = {d["dragon_uid"]: d for d in storage_dragons}
        options = []
        for d in storage_dragons[:25]:
            els = "/".join(bot.catalog.elements[e].name_vi for e in d["elements"])
            options.append(
                discord.SelectOption(
                    label=f"{d['name_vi']} (Lv.{d['level']} • {d['rarity']})",
                    value=d["dragon_uid"],
                    emoji="🐉",
                    description=f"Hệ: {els}",
                )
            )
        super().__init__(placeholder="Hoặc chọn 1 con rồng trong Kho để xếp thủ công...", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        uid = self.values[0]
        d = self._by_uid[uid]
        habs = await list_compatible_habitats_for_dragon(self.bot.db, self.bot.catalog, self.owner_id, uid)
        if not habs:
            els = ", ".join(
                f"{self.bot.catalog.elements[e].emoji} **{self.bot.catalog.elements[e].name_vi}**" for e in d["elements"]
            )
            await interaction.response.send_message(
                f"⚠️ Chưa có chuồng trống phù hợp cho **{d['name_vi']}**!\n"
                f"👉 Hãy bấm **🏗️ Xây Chuồng** ({els}) hoặc **⬆️ Nâng Chuồng** hiện có để thêm sức chứa.",
                ephemeral=True,
            )
            return
        v = discord.ui.View(timeout=60)
        v.add_item(DragonHabitatMoveSelect(self.bot, self.owner_id, uid, d["name_vi"], habs, currently_on_island=False))
        await interaction.response.send_message(
            f"Chọn chuồng để thả **{d['name_vi']}** vào Đảo:",
            view=v,
            ephemeral=True,
        )


class StoragePlaceView(OwnerGuardView):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, storage_dragons: list[dict]) -> None:
        super().__init__(bot, owner_id, timeout=90.0)
        self.add_item(StorageDragonPickSelect(bot, owner_id, storage_dragons))

    @discord.ui.button(label="Tự Động Xếp Tất Cả", emoji="✨", style=discord.ButtonStyle.success, row=1)
    async def btn_auto_place(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        res = await auto_place_storage_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        lines: list[str] = []
        if res["placed"]:
            lines.append(f"✅ **Đã đưa {len(res['placed'])} con rồng từ Kho lên Đảo:**")
            for p in res["placed"][:10]:
                lines.append(f"• **{p['species_name']}** → Đảo #{p['island_slot']} Ô #{p['grid_slot']} ({p['emoji']} {p['element_name']})")
        else:
            lines.append("⚠️ Chưa có con nào xếp được vào chuồng hiện có.")
        if res["unplaced"]:
            lines.append(f"\n📦 **Còn {len(res['unplaced'])} con trong Kho (thiếu chuồng trống hợp hệ):**")
            for u in res["unplaced"][:10]:
                lines.append(f"• **{u['species_name']}** — cần Chuồng {u['needed_elements']}")
            lines.append("👉 Hãy bấm **🏗️ Xây Chuồng** hoặc **⬆️ Nâng Chuồng** trên `/dao` rồi xếp tiếp!")
        else:
            lines.append("\n🎉 Kho Rồng đã gọn sạch! Bấm **🔄 Làm Mới** trên `/dao` để xem Đảo.")
        await interaction.followup.send("\n".join(lines), ephemeral=True)


class IslandView(OwnerGuardView):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, island_slot: int = 1, max_islands: int = 1) -> None:
        super().__init__(bot, owner_id)
        self.island_slot = island_slot
        self.max_islands = max(1, max_islands)
        self.view_created_ms = int(time.time() * 1000)
        self._sync_nav_buttons()

    def _sync_nav_buttons(self) -> None:
        can_prev = self.island_slot > 1
        can_next = self.island_slot < self.max_islands
        self.btn_prev_island.disabled = not can_prev
        self.btn_prev_island.label = f"Về Đảo #{self.island_slot - 1}" if can_prev else "Đảo Trước"
        self.btn_prev_island.style = discord.ButtonStyle.primary if can_prev else discord.ButtonStyle.secondary

        self.btn_next_island.disabled = not can_next
        self.btn_next_island.label = f"Sang Đảo #{self.island_slot + 1}" if can_next else "Đảo Sau"
        self.btn_next_island.style = discord.ButtonStyle.primary if can_next else discord.ButtonStyle.secondary

    async def _refresh_island(self, interaction: discord.Interaction, note: str = "") -> None:
        snap = await get_island_snapshot(self.bot.db, self.bot.catalog, self.owner_id, self.island_slot)
        self.island_slot = int(snap["island_slot"])
        self.max_islands = int(snap["max_islands"])
        self._sync_nav_buttons()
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
        vip_lv = await get_player_vip_level(self.bot.db, self.owner_id)
        vip_tag = f"{vip_badge(vip_lv)} • " if vip_lv > 0 else ""
        content = note or f"{vip_tag}🏝️ Đảo #{snap['island_slot']}/{snap['max_islands']} • Chờ thu: **{snap['total_collectable']:,} 🪙**"
        await interaction.edit_original_response(content=content, attachments=[self.bot.renderer.discord_file(png, "island")], view=self)
        self.view_created_ms = int(time.time() * 1000)

    async def _collect_gold_and_note(self) -> str:
        try:
            res = await collect_all_gold(self.bot.db, self.bot.catalog, self.owner_id)
        except ValueError as exc:
            return str(exc)
        race_note = ""
        if res["collected_gold"] > 0:
            r_res = await record_race_action(
                self.bot.db, self.owner_id, "collect_gold", amount=max(1, int(res["habitats_collected"]))
            )
            q_res = await record_quest_action(
                self.bot.db, self.owner_id, "collect_gold", amount=max(1, int(res["habitats_collected"]))
            )
            race_note = format_race_credit_note(r_res) + format_quest_credit_note(q_res)
        return (
            f"💰 Đã thu hoạch **{res['collected_gold']:,} 🪙** từ {res['habitats_collected']} chuồng!{race_note}"
            if res["collected_gold"] > 0
            else "⏳ Chưa có vàng mới để thu hoạch, hãy chờ vài phút nhé!"
        )

    @discord.ui.button(label="Thu Vàng", emoji="💰", style=discord.ButtonStyle.success)
    async def btn_collect(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        allowed = await guard_harvest_interaction(
            self.bot,
            interaction,
            owner_id=self.owner_id,
            action="collect_gold",
            view_created_ms=self.view_created_ms,
            on_verified=self._collect_gold_and_note,
        )
        if not allowed:
            return
        await interaction.response.defer()
        msg = await self._collect_gold_and_note()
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

    @discord.ui.button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self._refresh_island(interaction)

    @discord.ui.button(label="Đảo Trước", emoji="◀️", style=discord.ButtonStyle.secondary, row=1)
    async def btn_prev_island(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        if self.island_slot > 1:
            self.island_slot -= 1
        await self._refresh_island(interaction)

    @discord.ui.button(label="Đảo Sau", emoji="▶️", style=discord.ButtonStyle.secondary, row=1)
    async def btn_next_island(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        if self.island_slot < self.max_islands:
            self.island_slot += 1
        await self._refresh_island(interaction)

    @discord.ui.button(label="Xếp Rồng Từ Kho", emoji="📥", style=discord.ButtonStyle.success, row=1)
    async def btn_place_storage(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        all_dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        storage = [d for d in all_dragons if d["habitat_id"] is None]
        if not storage:
            await interaction.response.send_message(
                "📦 **Kho Rồng đang trống!** Tất cả rồng của bạn đã được xếp trên Đảo rồi.",
                ephemeral=True,
            )
            return
        preview = "\n".join(
            f"• **{d['name_vi']}** (Lv.{d['level']} • {d['rarity']}) — hệ "
            + "/".join(f"{self.bot.catalog.elements[e].emoji}{self.bot.catalog.elements[e].name_vi}" for e in d["elements"])
            for d in storage[:10]
        )
        view = StoragePlaceView(self.bot, self.owner_id, storage)
        await interaction.response.send_message(
            f"📦 **Kho Rồng hiện có {len(storage)} con đang chờ lên Đảo:**\n{preview}\n\n"
            "Bấm **✨ Tự Động Xếp Tất Cả** hoặc chọn từng con bên dưới:",
            view=view,
            ephemeral=True,
        )


def build_farm_embed(username: str, farms: list[dict], gold: int, food: int, gems: int | None = None) -> discord.Embed:
    gem_part = f" | 💎 Gems: **{gems:,}**" if gems is not None else ""
    next_slot = len(farms) + 1
    unlock_hint = (
        f"\n🔓 Mở Ô Trại #{next_slot}: **{FARM_SLOT_COSTS_GOLD[next_slot]:,} 🪙** hoặc **{FARM_SLOT_COSTS_GEMS[next_slot]} 💎**"
        if next_slot in FARM_SLOT_COSTS_GOLD
        else "\n✨ Đã mở tối đa 6/6 Ô Trại!"
    )
    embed = discord.Embed(
        title=f"🌾 Trang Trại Trái Cây của {username}",
        description=f"🪙 Vàng: **{gold:,}** | 🍖 Trái Cây: **{food:,}**{gem_part} | Ô Trại: **{len(farms)}/6**{unlock_hint}",
        color=discord.Color.green(),
    )
    total_speedup = 0
    for f in farms:
        if f["state"] == "EMPTY":
            val = "⬜ Trống — Sẵn sàng gieo hạt"
        elif f["state"] == "READY":
            val = f"✅ **{f['crop_name']}** (+{f['yield_food']:,} 🍖) — **THU HOẠCH NGAY!**"
        else:
            mins = max(1, f["remaining_sec"] // 60)
            sg = int(f.get("speedup_gems", 1))
            total_speedup += sg
            val = f"⏳ **{f['crop_name']}** (+{f['yield_food']:,} 🍖) — còn ~{mins} phút (`⚡ {sg} 💎`)"
        embed.add_field(name=f"Ô Trại #{f['slot_index']}", value=val, inline=True)
    if total_speedup > 0:
        embed.set_footer(text=f"⚡ Bấm Tăng Tốc (Gems) để làm chín ngay tất cả ô đang trồng ({total_speedup} Gems — 1 Gem/30p mỗi ô).")
    return embed


class FarmView(OwnerGuardView):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str) -> None:
        super().__init__(bot, owner_id)
        self.username = username
        self.view_created_ms = int(time.time() * 1000)

    async def _refresh(self, interaction: discord.Interaction, note: str = "") -> None:
        farms = await get_farms_status(self.bot.db, self.owner_id)
        cur = await self.bot.db.execute("SELECT gold, food, gems FROM players WHERE user_id = ?", (self.owner_id,))
        row = await cur.fetchone()
        emb = build_farm_embed(self.username, farms, int(row["gold"]), int(row["food"]), int(row["gems"]))
        await interaction.edit_original_response(content=note or None, embed=emb, view=self)
        self.view_created_ms = int(time.time() * 1000)

    async def _plant_crop_and_note(self, crop_key: str) -> str:
        res = await plant_crop(self.bot.db, self.owner_id, crop_key)
        return f"🌱 Đã gieo **{res['crop_name']}** trên {len(res['planted_slots'])} ô (-{res['total_cost_gold']:,} 🪙)!"

    async def _do_plant(self, interaction: discord.Interaction, crop_key: str) -> None:
        async def _verified_plant() -> str:
            try:
                return await self._plant_crop_and_note(crop_key)
            except (ValueError, InsufficientFundsError) as exc:
                return f"⚠️ {exc}"

        allowed = await guard_harvest_interaction(
            self.bot,
            interaction,
            owner_id=self.owner_id,
            action="plant_crop",
            view_created_ms=self.view_created_ms,
            on_verified=_verified_plant,
        )
        if not allowed:
            return
        await interaction.response.defer()
        try:
            note = await self._plant_crop_and_note(crop_key)
            await self._refresh(interaction, note=note)
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _harvest_food_and_note(self) -> str:
        try:
            res = await harvest_ready_farms(self.bot.db, self.owner_id)
        except ValueError as exc:
            return str(exc)
        race_note = ""
        if res["harvested_slots"] > 0:
            r_res = await record_race_action(
                self.bot.db, self.owner_id, "harvest_food", amount=int(res["harvested_slots"])
            )
            a_res = await record_alliance_action(
                self.bot.db, self.owner_id, "harvest_food", amount=int(res["harvested_slots"])
            )
            q_res = await record_quest_action(
                self.bot.db, self.owner_id, "harvest_food", amount=int(res["harvested_slots"])
            )
            race_note = format_race_credit_note(r_res) + format_alliance_credit_note(a_res) + format_quest_credit_note(q_res)
        stolen_note = (
            f"\n⚠️ *(Có đạo chích vừa vặt bớt **{res['stolen_deducted']:,} 🍖** trước khi bạn thu hoạch — dùng `/trom` để 🔥 Báo Thù hoặc mua 🛡️ Khiên!)*"
            if int(res.get("stolen_deducted", 0)) > 0
            else ""
        )
        return (
            f"🍖 Đã thu hoạch **{res['food_gained']:,} Trái Cây** từ {res['harvested_slots']} ô!{race_note}{stolen_note}"
            if res["harvested_slots"] > 0
            else "⏳ Chưa có ô nào chín để thu hoạch!"
        )

    @discord.ui.button(label="Thu Hoạch", emoji="🌾", style=discord.ButtonStyle.success, row=0)
    async def btn_harvest(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        allowed = await guard_harvest_interaction(
            self.bot,
            interaction,
            owner_id=self.owner_id,
            action="harvest_food",
            view_created_ms=self.view_created_ms,
            on_verified=self._harvest_food_and_note,
        )
        if not allowed:
            return
        await interaction.response.defer()
        msg = await self._harvest_food_and_note()
        await self._refresh(interaction, note=msg)

    @discord.ui.button(label="Mở Ô (Vàng)", emoji="🪙", style=discord.ButtonStyle.secondary, row=0)
    async def btn_unlock(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await unlock_farm_slot(self.bot.db, self.owner_id, currency="gold")
            await self._refresh(interaction, note=f"🎉 Mở thành công **Ô Trại #{res['slot_index']}** (-{res['cost_gold']:,} 🪙)!")
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Mở Ô (Gems)", emoji="💎", style=discord.ButtonStyle.secondary, row=0)
    async def btn_unlock_gems(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await unlock_farm_slot(self.bot.db, self.owner_id, currency="gems")
            await self._refresh(
                interaction,
                note=f"💎 Mở thành công **Ô Trại #{res['slot_index']}** (-{res['cost_gems']:,} 💎 | Còn: {res['new_gems_balance']:,} 💎)!",
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Tăng Tốc (Gems)", emoji="⚡", style=discord.ButtonStyle.danger, row=0)
    async def btn_speedup_farms(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await speedup_growing_farms(self.bot.db, self.owner_id)
            await self._refresh(
                interaction,
                note=(
                    f"⚡ Đã tăng tốc làm chín ngay **{len(res['sped_up_slots'])} ô trại** "
                    f"(-{res['gems_spent']} 💎 | Còn: {res['new_gems_balance']:,} 💎)! Bấm **🌾 Thu Hoạch** ngay."
                ),
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Khiên Vườn 8g (5💎)", emoji="🛡️", style=discord.ButtonStyle.secondary, row=0)
    async def btn_farm_shield(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        from bot.engine.raid_engine import buy_farm_shield

        await interaction.response.defer()
        try:
            res = await buy_farm_shield(self.bot.db, self.owner_id, "shield_8h")
            hrs = max(1, res["remaining_sec"] // 3600)
            await self._refresh(
                interaction,
                note=(
                    f"🛡️ Đã bật **{res['name_vi']}** (-{res['cost']:,} 💎 | Còn: {res['new_balance']:,} 💎) — "
                    f"chống trộm 100% trong ~{hrs} giờ (không cộng dồn)!"
                ),
            )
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


from bot.views.dragon_views import DragonDetailView  # noqa: F401 (re-exported for backward compatibility)


class BreedingView(OwnerGuardView):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str) -> None:
        super().__init__(bot, owner_id)
        self.username = username

    async def _refresh(self, interaction: discord.Interaction, note: str = "") -> None:
        state = await get_breeding_and_hatchery_state(self.bot.db, self.bot.catalog, self.owner_id)
        png = await self.bot.renderer.render_breeding_hatchery(self.username, state)
        pity_txt = (
            "✨ **Pity: 10/10 SẴN SÀNG** *(lai cặp có Epic/Legendary để chắc chắn nổ 100%!)*"
            if state["pity_breed"] >= 10
            else f"Pity: **{state['pity_breed']}/10**"
        )
        await interaction.edit_original_response(
            content=note or f"❤️ Hang Lai & Nhà Ấp • {pity_txt}",
            attachments=[self.bot.renderer.discord_file(png, "breeding")],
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
            r_res = await record_race_action(self.bot.db, self.owner_id, "breed_or_hatch", amount=1)
            a_res = await record_alliance_action(
                self.bot.db, self.owner_id, "hatch", amount=1, rarity=res["rarity"]
            )
            q_res = await record_quest_action(self.bot.db, self.owner_id, "breed_or_hatch", amount=1)
            race_note = format_race_credit_note(r_res) + format_alliance_credit_note(a_res) + format_quest_credit_note(q_res)
            card = await self.bot.renderer.render_dragon_card(res["species_id"], level=1, stars=0, is_shiny=res["is_shiny"])
            shiny_txt = " ✨ **SHINY ĐỘT BIẾN!**" if res["is_shiny"] else ""
            loc_txt = "(đã vào Kho Rồng vì chưa có chuồng trống phù hợp)" if res["placed_in_storage"] else "(đã tự động đưa vào Chuồng)"
            await self._refresh(interaction, note=f"🐣 Chúc mừng nở ra **{res['name_vi']}** ({res['rarity']}){shiny_txt} {loc_txt} (-{res['cost_gold']:,} 🪙)!{race_note}")
            await interaction.followup.send(
                content=f"🎉 **{self.username}** vừa ấp nở **{res['name_vi']}** ({res['rarity']}){shiny_txt}!",
                file=self.bot.renderer.discord_file(card, "hatched"),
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
