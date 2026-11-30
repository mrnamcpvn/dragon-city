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
from bot.engine.race_engine import format_race_credit_note, record_race_action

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
        race_note = ""
        if res["collected_gold"] > 0:
            r_res = await record_race_action(
                self.bot.db, self.owner_id, "collect_gold", amount=max(1, int(res["habitats_collected"]))
            )
            race_note = format_race_credit_note(r_res)
        msg = (
            f"💰 Đã thu hoạch **{res['collected_gold']:,} 🪙** từ {res['habitats_collected']} chuồng!{race_note}"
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

    @discord.ui.button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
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

    async def _refresh(self, interaction: discord.Interaction, note: str = "") -> None:
        farms = await get_farms_status(self.bot.db, self.owner_id)
        cur = await self.bot.db.execute("SELECT gold, food, gems FROM players WHERE user_id = ?", (self.owner_id,))
        row = await cur.fetchone()
        emb = build_farm_embed(self.username, farms, int(row["gold"]), int(row["food"]), int(row["gems"]))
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
        race_note = ""
        if res["harvested_slots"] > 0:
            r_res = await record_race_action(
                self.bot.db, self.owner_id, "harvest_food", amount=int(res["harvested_slots"])
            )
            race_note = format_race_credit_note(r_res)
        msg = (
            f"🍖 Đã thu hoạch **{res['food_gained']:,} Trái Cây** từ {res['harvested_slots']} ô!{race_note}"
            if res["harvested_slots"] > 0
            else "⏳ Chưa có ô nào chín để thu hoạch!"
        )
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


class DragonSwitchSelect(discord.ui.Select):
    """Dropdown directly inside /rong to switch between any owned dragon sorted stably by Dragon ID."""

    def __init__(self, dragons: list[dict], current_uid: str) -> None:
        options: list[discord.SelectOption] = []
        for d in dragons[:25]:
            loc = "📦 Kho" if d["habitat_id"] is None else "🏝️ Đảo"
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            shiny_txt = " ✨" if d["is_shiny"] else ""
            options.append(
                discord.SelectOption(
                    label=f"#{d['species_id']} {d['name_vi']}{shiny_txt} (Lv.{d['level']}{star_txt})"[:100],
                    value=d["dragon_uid"],
                    emoji="📦" if d["habitat_id"] is None else "🐉",
                    description=f"{loc} • Bậc {d['rarity']} • ID cố định #{d['species_id']}",
                    default=(d["dragon_uid"] == current_uid),
                )
            )
        super().__init__(placeholder="Chọn nhanh rồng khác trong bộ sưu tập...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: DragonDetailView = self.view
        await interaction.response.defer()
        chosen_uid = self.values[0]
        dragons = await list_player_dragons(view.bot.db, view.bot.catalog, view.owner_id)
        d = next((x for x in dragons if x["dragon_uid"] == chosen_uid), None)
        if d is None:
            await interaction.followup.send("⚠️ Không tìm thấy con rồng này.", ephemeral=True)
            return
        view.dragon_uid = d["dragon_uid"]
        view.rebuild_selector(dragons)
        png = await view.bot.renderer.render_dragon_card(
            d["species_id"],
            level=d["level"],
            stars=d["stars"],
            is_shiny=d["is_shiny"],
            nickname=d["nickname"],
            custom_skills=d["skills"],
            skill_levels=d["skill_levels"],
        )
        loc_tag = "📦 Trong Kho" if d["habitat_id"] is None else "🏝️ Trên Đảo"
        roster_line = " • ".join(
            f"`#{x['species_id']}` {'📦' if x['habitat_id'] is None else '🏝️'}{x['name_vi']} (Lv.{x['level']})"
            for x in dragons[:8]
        )
        await interaction.edit_original_response(
            content=(
                f"🐉 Đang xem **`#{d['species_id']}` {d['name_vi']}** ({loc_tag} • "
                f"Cần **{d['next_level_food']:,} 🍖** lên cấp tiếp • Tổng: {len(dragons)} rồng)\n{roster_line}"
            ),
            attachments=[_png_file(png, "dragon_card.png")],
            view=view,
        )


class DragonDetailView(OwnerGuardView):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        dragon_uid: str,
        dragons: list[dict] | None = None,
    ) -> None:
        super().__init__(bot, owner_id)
        self.username = username
        self.dragon_uid = dragon_uid
        self._selector: DragonSwitchSelect | None = None
        if dragons:
            self.rebuild_selector(dragons)

    def rebuild_selector(self, dragons: list[dict]) -> None:
        if self._selector is not None:
            self.remove_item(self._selector)
            self._selector = None
        if dragons:
            self._selector = DragonSwitchSelect(dragons, self.dragon_uid)
            self.add_item(self._selector)

    async def _do_feed(self, interaction: discord.Interaction, levels: int) -> None:
        await interaction.response.defer()
        try:
            res = await feed_dragon(self.bot.db, self.bot.catalog, self.owner_id, self.dragon_uid, levels=levels)
            r_res = await record_race_action(self.bot.db, self.owner_id, "feed_dragon", amount=max(1, levels))
            race_note = format_race_credit_note(r_res)
            dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
            cur_d = next((x for x in dragons if x["dragon_uid"] == self.dragon_uid), None)
            self.rebuild_selector(dragons)
            card_png = await self.bot.renderer.render_dragon_card(
                res["species_id"],
                level=res["new_level"],
                stars=res["stars"],
                is_shiny=res["is_shiny"],
                nickname=cur_d["nickname"] if cur_d else None,
                custom_skills=cur_d["skills"] if cur_d else None,
                skill_levels=cur_d["skill_levels"] if cur_d else None,
            )
            msg = (
                f"🍖 **`#{res['species_id']}` {res['name_vi']}** đã lên **Lv.{res['new_level']}** "
                f"(-{res['food_spent']:,} 🍖 | Còn: {res['new_food_balance']:,} 🍖){race_note}"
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

    @discord.ui.button(label="Cho Ăn +1 Cấp", emoji="🍖", style=discord.ButtonStyle.success, row=1)
    async def btn_feed1(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_feed(interaction, 1)

    @discord.ui.button(label="Cho Ăn +5 Cấp", emoji="🍗", style=discord.ButtonStyle.primary, row=1)
    async def btn_feed5(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_feed(interaction, 5)

    @discord.ui.button(label="Xếp Chuồng / Kho", emoji="🏝️", style=discord.ButtonStyle.secondary, row=1)
    async def btn_move_habitat(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        all_dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        d = next((x for x in all_dragons if x["dragon_uid"] == self.dragon_uid), None)
        if d is None:
            await interaction.response.send_message("⚠️ Không tìm thấy con rồng này.", ephemeral=True)
            return
        habs = await list_compatible_habitats_for_dragon(self.bot.db, self.bot.catalog, self.owner_id, self.dragon_uid)
        on_island = d["habitat_id"] is not None
        if not habs and not on_island:
            els = ", ".join(
                f"{self.bot.catalog.elements[e].emoji} **{self.bot.catalog.elements[e].name_vi}**" for e in d["elements"]
            )
            await interaction.response.send_message(
                f"⚠️ **{d['name_vi']}** đang ở trong **📦 Kho**, nhưng bạn chưa có chuồng trống hợp hệ ({els}).\n"
                "👉 Hãy dùng `/dao` → bấm **🏗️ Xây Chuồng** hoặc **⬆️ Nâng Chuồng** rồi thả vào nhé!",
                ephemeral=True,
            )
            return
        v = discord.ui.View(timeout=60)
        v.add_item(DragonHabitatMoveSelect(self.bot, self.owner_id, self.dragon_uid, d["name_vi"], habs, on_island))
        loc = "🏝️ Đang ở trên Đảo" if on_island else "📦 Đang ở trong Kho"
        await interaction.response.send_message(
            f"**{d['name_vi']}** ({loc}) — chọn chuồng đích hoặc cất vào Kho:",
            view=v,
            ephemeral=True,
        )

    @discord.ui.button(label="Đổi / Rèn Skill", emoji="🏋️", style=discord.ButtonStyle.secondary, row=1)
    async def btn_open_training(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        from bot.engine.skill_engine import get_active_training, get_dragon_effective_skills
        from bot.views.team_training_views import SkillTrainingView, build_training_embed

        await interaction.response.defer(ephemeral=True)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        d = next((x for x in dragons if x["dragon_uid"] == self.dragon_uid), None)
        if d is None:
            await interaction.followup.send("⚠️ Không tìm thấy con rồng này.", ephemeral=True)
            return
        skills_detail = await get_dragon_effective_skills(
            self.bot.db, self.bot.catalog, d["dragon_uid"], d["species_id"], d["level"]
        )
        active = await get_active_training(self.bot.db, self.bot.catalog, self.owner_id)
        pcur = await self.bot.db.execute("SELECT gold, gems FROM players WHERE user_id = ?", (self.owner_id,))
        prow = await pcur.fetchone()
        emb = build_training_embed(
            self.bot.catalog, self.username, d, skills_detail, active, int(prow["gold"]), int(prow["gems"])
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
        emb.set_image(url="attachment://dragon_training.png")
        view = SkillTrainingView(self.bot, self.owner_id, self.username, d["dragon_uid"], dragons)
        await interaction.followup.send(
            embed=emb,
            file=_png_file(card, "dragon_training.png"),
            view=view,
            ephemeral=True,
        )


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
            r_res = await record_race_action(self.bot.db, self.owner_id, "breed_or_hatch", amount=1)
            race_note = format_race_credit_note(r_res)
            card = await self.bot.renderer.render_dragon_card(res["species_id"], level=1, stars=0, is_shiny=res["is_shiny"])
            shiny_txt = " ✨ **SHINY ĐỘT BIẾN!**" if res["is_shiny"] else ""
            loc_txt = "(đã vào Kho Rồng vì chưa có chuồng trống phù hợp)" if res["placed_in_storage"] else "(đã tự động đưa vào Chuồng)"
            await self._refresh(interaction, note=f"🐣 Chúc mừng nở ra **{res['name_vi']}** ({res['rarity']}){shiny_txt} {loc_txt}!{race_note}")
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
