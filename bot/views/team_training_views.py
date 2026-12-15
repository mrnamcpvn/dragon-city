from __future__ import annotations

import io
from typing import TYPE_CHECKING, Any

import discord

from bot.engine.arena_rules import ArenaRule, get_current_week_info, validate_team_for_rule
from bot.engine.catalog import GameCatalog
from bot.engine.dragon_engine import calc_dragon_power, list_player_dragons
from bot.engine.economy import InsufficientFundsError
from bot.engine.skill_engine import (
    MAX_SKILL_LEVEL,
    SKILL_SWAP_COST_GOLD,
    SKILL_TRAINING_MAX_SLOTS,
    SKILL_TRAINING_SECOND_SLOT_GEMS,
    claim_skill_training,
    get_active_training,
    get_active_trainings,
    get_dragon_effective_skills,
    get_training_slot_capacity,
    list_available_swap_skills,
    speedup_skill_training,
    start_skill_training,
    swap_dragon_skill,
    unlock_second_training_slot,
)
from bot.engine.team_engine import (
    SQUAD_NAMES_VI,
    auto_fill_all_squads_for_rule,
    auto_fill_team_for_rule,
    clear_player_team,
    get_player_squads,
    get_player_team,
    set_squad_slot,
    set_team_slot,
    swap_player_squads,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _png_file(data: bytes, filename: str) -> discord.File:
    return discord.File(io.BytesIO(data), filename=filename)


def _fmt_duration_vi(seconds: int) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m = rem // 60
    if h > 0 and m > 0:
        return f"{h}g {m:02d}p"
    if h > 0:
        return f"{h} giờ"
    return f"{max(1, m)} phút"


class _OwnerGuardView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, timeout: float = 240.0) -> None:
        super().__init__(timeout=timeout)
        self.bot = bot
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Bảng điều khiển này thuộc về người chơi khác — hãy mở lệnh riêng của bạn nhé!",
                ephemeral=True,
            )
            return False
        return True


# ==================== CUSTOM ARENA TEAM BUILDER (/doihinh) ====================


def build_team_embed(
    catalog: GameCatalog,
    username: str,
    team_info: dict[str, Any],
    week_id: str,
    rule: ArenaRule,
    active_slot: int | None = None,
    squads_info: dict[str, Any] | None = None,
    active_squad: int = 1,
) -> discord.Embed:
    if squads_info is not None:
        sq_obj = squads_info["squads"][active_squad]
        slots = sq_obj["slots"]
        sq_dragons = sq_obj["dragons"]
        all_ok = True
        bad_errs: list[str] = []
        has_any = False
        for i in (1, 2, 3):
            dr_list = squads_info["squads"][i]["dragons"]
            if dr_list:
                has_any = True
                ok_i, err_i = validate_team_for_rule(catalog, rule, [d["species_id"] for d in dr_list])
                if not ok_i:
                    all_ok = False
                    bad_errs.append(f"{SQUAD_NAMES_VI[i]}: {err_i}")
        status_line = (
            f"✅ **Hợp lệ Bo3** cho Luật Tuần `{week_id}` (*{rule.name_vi}*)"
            if (has_any and all_ok)
            else (f"⚠️ **Chưa hợp lệ:** {' | '.join(bad_errs)}" if bad_errs else f"🤖 Chưa xếp rồng — `/dau` sẽ tự chia Top 9 rồng vào 3 đội.")
        )
        color = discord.Color.green() if (has_any and all_ok) else (discord.Color.orange() if bad_errs else discord.Color.blurple())
        summary_parts = [
            f"{'👉 ' if i == active_squad else ''}**{SQUAD_NAMES_VI[i]}** ({len(squads_info['squads'][i]['dragons'])}/3 • `{squads_info['squads'][i]['total_power']:,} CP`)"
            for i in (1, 2, 3)
        ]
        emb = discord.Embed(
            title=f"🛡️ Đội Hình Bo3 (Trước / Giữa / Sau) của {username}",
            description=f"{' | '.join(summary_parts)}\n{status_line}\n*Luật tuần:* {rule.description_vi}\n\n📋 **Đang chỉnh: {SQUAD_NAMES_VI[active_squad]}**",
            color=color,
        )
        role_names = {1: "⚔️ Slot 1 (Tiên Phong)", 2: "🛡️ Slot 2 (Trung Quân)", 3: "🔥 Slot 3 (Hậu Vệ)"}
        for idx in (1, 2, 3):
            d = slots.get(idx)
            active_mark = "  👈 Đang chọn" if active_slot == idx else ""
            if d is None:
                emb.add_field(name=f"{role_names[idx]}{active_mark}", value="⬜ *Trống*", inline=False)
                continue
            sp = catalog.dragons[d["species_id"]]
            els = "".join(catalog.elements[e].emoji for e in sp.elements)
            cp = calc_dragon_power(d["stats"])
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            shiny_txt = " ✨" if d["is_shiny"] else ""
            emb.add_field(
                name=f"{role_names[idx]} — `#{d['species_id']}` {d['name_vi']}{shiny_txt} ({d['rarity']}){active_mark}",
                value=f"{els} **Lv.{d['level']}{star_txt}** • 💪 `{cp:,} CP` (❤️{d['stats']['hp']:,} ⚔️{d['stats']['atk']:,} ⚡{d['stats']['spd']})",
                inline=False,
            )
        emb.set_footer(text="Chọn Đội Trước/Giữa/Sau → chọn Slot 1..3 → chọn rồng • Nút Đổi Vị Trí giúp xoay đội nhanh!")
        return emb

    slots = team_info["slots"]
    has_custom = team_info["has_custom_team"]
    role_names = {1: "⚔️ Slot 1 (Tiên Phong)", 2: "🛡️ Slot 2 (Trung Quân)", 3: "🔥 Slot 3 (Hậu Vệ)"}

    if has_custom:
        ok, err = validate_team_for_rule(catalog, rule, [d["species_id"] for d in team_info["dragons"]])
        status_line = (
            f"✅ **Hợp lệ** cho Luật Tuần `{week_id}` (*{rule.name_vi}*)"
            if ok
            else f"⚠️ **Chưa hợp lệ Luật Tuần `{week_id}`:** {err}"
        )
        color = discord.Color.green() if ok else discord.Color.orange()
        mode_line = f"🎯 Chế độ: **Đội Hình Tự Chọn** (dùng cho cả Công `/dau` & Thủ PvP) • Tổng Lực Chiến: **`{team_info['total_power']:,} CP`**"
    else:
        status_line = f"🤖 Chưa gán thủ công — `/dau` sẽ tạm lấy **Top 3 rồng mạnh nhất hợp Luật Tuần** (*{rule.name_vi}*)."
        color = discord.Color.blurple()
        mode_line = "💡 Bấm chọn **Slot 1 / 2 / 3** rồi chọn rồng ở menu bên dưới, hoặc bấm **⚡ Auto Xếp Hợp Luật**!"

    emb = discord.Embed(
        title=f"🛡️ Đội Hình Đấu Trường 3v3 của {username}",
        description=f"{mode_line}\n{status_line}\n*Luật tuần:* {rule.description_vi}",
        color=color,
    )

    for idx in (1, 2, 3):
        d = slots.get(idx)
        active_mark = "  👈 Đang chọn" if active_slot == idx else ""
        if d is None:
            emb.add_field(
                name=f"{role_names[idx]}{active_mark}",
                value="⬜ *Trống — chọn rồng ở menu bên dưới*",
                inline=False,
            )
            continue
        sp = catalog.dragons[d["species_id"]]
        els = "".join(catalog.elements[e].emoji for e in sp.elements)
        cp = calc_dragon_power(d["stats"])
        star_txt = f" {d['stars']}★" if d["stars"] else ""
        shiny_txt = " ✨" if d["is_shiny"] else ""
        sk_parts = []
        for sk_id, sk_lv in zip(d.get("skills", sp.skills), d.get("skill_levels", [1, 1, 1, 1])):
            sk = catalog.skills[sk_id]
            lv_badge = f" Lv.{sk_lv}" if sk_lv > 1 else ""
            sk_parts.append(f"{catalog.elements[sk.element].emoji}{sk.name_vi}{lv_badge}")
        emb.add_field(
            name=f"{role_names[idx]} — `#{d['species_id']}` {d['name_vi']}{shiny_txt} ({d['rarity']}){active_mark}",
            value=(
                f"{els} **Lv.{d['level']}{star_txt}** • 💪 `{cp:,} CP` "
                f"(❤️{d['stats']['hp']:,} ⚔️{d['stats']['atk']:,} ⚡{d['stats']['spd']})\n"
                f"Skill: {' • '.join(sk_parts)}"
            ),
            inline=False,
        )

    emb.set_footer(text="Mẹo: Chọn rồng đang ở slot khác sẽ tự hoán đổi 2 slot • Dùng nút Trang Trước/Sau để chọn mọi con rồng!")
    return emb


_TEAM_DRAGONS_PER_PAGE = 15


def _is_dragon_banned_by_rule(catalog: GameCatalog, species_id: str, rule: ArenaRule) -> bool:
    sp = catalog.dragons[species_id]
    return (sp.rarity in rule.banned_rarities) or any(el in rule.banned_elements for el in sp.elements)


class _SquadSwitchButton(discord.ui.Button):
    def __init__(self, squad_index: int, is_active: bool, count: int) -> None:
        short = {1: "1.Trước", 2: "2.Giữa", 3: "3.Sau"}[squad_index]
        super().__init__(
            label=f"{short} ({count}/3)",
            style=discord.ButtonStyle.primary if is_active else discord.ButtonStyle.secondary,
            row=0,
        )
        self.squad_index = squad_index

    async def callback(self, interaction: discord.Interaction) -> None:
        view: TeamBuilderView = self.view
        await interaction.response.defer()
        view.active_squad = self.squad_index
        await view.refresh(interaction)


class _TeamSlotButton(discord.ui.Button):
    def __init__(self, slot_index: int, is_active: bool, has_dragon: bool) -> None:
        icons = {1: "⚔️", 2: "🛡️", 3: "🔥"}
        label = f"S{slot_index}" + ("✓" if has_dragon else "")
        super().__init__(
            label=label,
            emoji=icons[slot_index],
            style=discord.ButtonStyle.primary if is_active else discord.ButtonStyle.secondary,
            row=1,
        )
        self.slot_index = slot_index

    async def callback(self, interaction: discord.Interaction) -> None:
        view: TeamBuilderView = self.view
        await interaction.response.defer()
        view.active_slot = self.slot_index
        await view.refresh(interaction)


class _TeamFilterButton(discord.ui.Button):
    def __init__(self, only_legal: bool) -> None:
        super().__init__(
            label="Hợp Luật" if only_legal else "Lọc Luật",
            emoji="🎯" if only_legal else "🔍",
            style=discord.ButtonStyle.success if only_legal else discord.ButtonStyle.secondary,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: TeamBuilderView = self.view
        await interaction.response.defer()
        view.only_legal = not view.only_legal
        view.page = 0
        await view.refresh(interaction)


class _TeamPageButton(discord.ui.Button):
    def __init__(self, delta: int, label: str, disabled: bool) -> None:
        super().__init__(
            label=label,
            style=discord.ButtonStyle.secondary,
            disabled=disabled,
            row=3,
        )
        self.delta = delta

    async def callback(self, interaction: discord.Interaction) -> None:
        view: TeamBuilderView = self.view
        await interaction.response.defer()
        view.page = max(0, view.page + self.delta)
        await view.refresh(interaction)


class _TeamSlotSelect(discord.ui.Select):
    def __init__(
        self,
        catalog: GameCatalog,
        squad_index: int,
        slot_index: int,
        page_dragons: list[dict[str, Any]],
        assigned_map: dict[str, tuple[int, int]],
        current_uid: str | None,
        rule: ArenaRule,
        page: int,
        total_pages: int,
    ) -> None:
        self.squad_index = squad_index
        self.slot_index = slot_index
        options: list[discord.SelectOption] = []
        for d in page_dragons[:_TEAM_DRAGONS_PER_PAGE]:
            sp = catalog.dragons[d["species_id"]]
            banned = _is_dragon_banned_by_rule(catalog, d["species_id"], rule)
            cp = calc_dragon_power(d["stats"])
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            assigned = assigned_map.get(d["dragon_uid"])
            slot_tag = f" [Đ{assigned[0]}•S{assigned[1]}]" if assigned else ""
            prefix = "🚫" if banned else "✅"
            els = "/".join(catalog.elements[e].name_vi for e in sp.elements)
            options.append(
                discord.SelectOption(
                    label=f"#{d['species_id']} {d['name_vi']} (Lv.{d['level']}{star_txt} • {d['rarity']}){slot_tag}"[:100],
                    value=d["dragon_uid"],
                    emoji=prefix,
                    description=f"{cp:,} CP • {els}"[:100],
                    default=(d["dragon_uid"] == current_uid),
                )
            )
        page_suffix = f" ({page + 1}/{total_pages})" if total_pages > 1 else ""
        super().__init__(
            placeholder=f"{SQUAD_NAMES_VI[squad_index]} • Chọn Rồng Slot {slot_index}{page_suffix}...",
            options=options,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: TeamBuilderView = self.view
        await interaction.response.defer()
        try:
            res = await set_squad_slot(
                view.bot.db, view.bot.catalog, view.owner_id, self.squad_index, self.slot_index, self.values[0]
            )
            swap_from = res.get("swapped_from")
            swap_note = f" (hoán đổi Đ{swap_from[0]}•S{swap_from[1]})" if swap_from else ""
            sq_slots = res["squads"]["squads"][self.squad_index]["slots"]
            for candidate in (1, 2, 3):
                if sq_slots.get(candidate) is None:
                    view.active_slot = candidate
                    break
            await view.refresh(
                interaction,
                note=f"✅ Đã xếp **{res['dragon_name']}** vào **{SQUAD_NAMES_VI[self.squad_index]} • Slot {self.slot_index}**{swap_note}!",
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class _TeamActionButton(discord.ui.Button):
    def __init__(self, action: str, label: str, emoji: str, style: discord.ButtonStyle, row: int) -> None:
        super().__init__(label=label, emoji=emoji, style=style, row=row)
        self.action = action

    async def callback(self, interaction: discord.Interaction) -> None:
        view: TeamBuilderView = self.view
        await interaction.response.defer()
        if self.action == "auto_fill":
            _, rule = get_current_week_info()
            try:
                await auto_fill_all_squads_for_rule(view.bot.db, view.bot.catalog, view.owner_id, rule)
                await view.refresh(
                    interaction,
                    note=f"⚡ Đã tự động xếp Top 9 rồng vào 3 đội hợp Luật Tuần **{rule.name_vi}**!",
                )
            except ValueError as exc:
                await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
        elif self.action == "clear_slot":
            await set_squad_slot(view.bot.db, view.bot.catalog, view.owner_id, view.active_squad, view.active_slot, "")
            await view.refresh(
                interaction,
                note=f"🗑️ Đã bỏ trống **{SQUAD_NAMES_VI[view.active_squad]} • Slot {view.active_slot}**.",
            )
        elif self.action == "swap_1_2":
            await swap_player_squads(view.bot.db, view.bot.catalog, view.owner_id, 1, 2)
            await view.refresh(interaction, note="⇄ Đã đổi vị trí **Đội Trước ↔ Đội Giữa**!")
        elif self.action == "swap_2_3":
            await swap_player_squads(view.bot.db, view.bot.catalog, view.owner_id, 2, 3)
            await view.refresh(interaction, note="⇄ Đã đổi vị trí **Đội Giữa ↔ Đội Sau**!")
        else:
            await view.refresh(interaction)


class TeamBuilderView(_OwnerGuardView):
    """Single-select paginated 3-squad team builder (keeps Discord component payload < 4 KB)."""

    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        dragons: list[dict[str, Any]],
        team_info: dict[str, Any],
        rule: ArenaRule,
        active_slot: int | None = None,
        squads_info: dict[str, Any] | None = None,
        active_squad: int = 1,
    ) -> None:
        super().__init__(bot, owner_id)
        self.username = username
        self.active_squad = active_squad if active_squad in (1, 2, 3) else 1
        if squads_info is None:
            squads_info = {
                "squads": {
                    1: {"squad_index": 1, "name_vi": SQUAD_NAMES_VI[1], "slots": team_info["slots"], "dragons": team_info["dragons"], "total_power": team_info["total_power"]},
                    2: {"squad_index": 2, "name_vi": SQUAD_NAMES_VI[2], "slots": {1: None, 2: None, 3: None}, "dragons": [], "total_power": 0},
                    3: {"squad_index": 3, "name_vi": SQUAD_NAMES_VI[3], "slots": {1: None, 2: None, 3: None}, "dragons": [], "total_power": 0},
                },
                "assigned_map": {d["dragon_uid"]: (1, idx) for idx, d in team_info["slots"].items() if d is not None},
            }
        cur_slots = squads_info["squads"][self.active_squad]["slots"]
        if active_slot in (1, 2, 3):
            self.active_slot = active_slot
        else:
            self.active_slot = next((i for i in (1, 2, 3) if cur_slots.get(i) is None), 1)
        self.page = 0
        self.only_legal = False
        self._rebuild_ui(dragons, squads_info, rule)

    def _filtered_sorted_dragons(
        self, dragons: list[dict[str, Any]], rule: ArenaRule
    ) -> list[dict[str, Any]]:
        pool = dragons
        if self.only_legal:
            legal = [d for d in dragons if not _is_dragon_banned_by_rule(self.bot.catalog, d["species_id"], rule)]
            if legal:
                pool = legal
        return sorted(
            pool,
            key=lambda d: (
                calc_dragon_power(d["stats"]),
                int(d["level"]),
                int(d["stars"]),
            ),
            reverse=True,
        )

    def _rebuild_ui(
        self,
        dragons: list[dict[str, Any]],
        squads_info: dict[str, Any],
        rule: ArenaRule,
    ) -> None:
        self.clear_items()
        slots = squads_info["squads"][self.active_squad]["slots"]
        assigned_map = squads_info["assigned_map"]

        # Row 0: Squad selector (Trước / Giữa / Sau) + 2 quick position swap buttons
        for sq_idx in (1, 2, 3):
            self.add_item(
                _SquadSwitchButton(
                    squad_index=sq_idx,
                    is_active=(sq_idx == self.active_squad),
                    count=len(squads_info["squads"][sq_idx]["dragons"]),
                )
            )
        self.add_item(_TeamActionButton("swap_1_2", "Trước↔Giữa", "🔀", discord.ButtonStyle.secondary, row=0))
        self.add_item(_TeamActionButton("swap_2_3", "Giữa↔Sau", "🔀", discord.ButtonStyle.secondary, row=0))

        # Row 1: Slot switcher + filter + Auto 3-squad fill (5 buttons total)
        for idx in (1, 2, 3):
            self.add_item(
                _TeamSlotButton(
                    slot_index=idx,
                    is_active=(idx == self.active_slot),
                    has_dragon=(slots.get(idx) is not None),
                )
            )
        self.add_item(_TeamFilterButton(only_legal=self.only_legal))
        self.add_item(_TeamActionButton("auto_fill", "Auto 3 Đội", "⚡", discord.ButtonStyle.success, row=1))

        # Row 2: Single paginated dragon selector (max 15 options -> compact < 6KB payload)
        ranked = self._filtered_sorted_dragons(dragons, rule)
        total_pages = max(1, (len(ranked) + _TEAM_DRAGONS_PER_PAGE - 1) // _TEAM_DRAGONS_PER_PAGE)
        self.page = max(0, min(self.page, total_pages - 1))
        start = self.page * _TEAM_DRAGONS_PER_PAGE
        page_dragons = ranked[start : start + _TEAM_DRAGONS_PER_PAGE]
        cur_d = slots.get(self.active_slot)
        if page_dragons:
            self.add_item(
                _TeamSlotSelect(
                    self.bot.catalog,
                    squad_index=self.active_squad,
                    slot_index=self.active_slot,
                    page_dragons=page_dragons,
                    assigned_map=assigned_map,
                    current_uid=cur_d["dragon_uid"] if cur_d else None,
                    rule=rule,
                    page=self.page,
                    total_pages=total_pages,
                )
            )

        # Row 3: Pagination + Slot Clear/Refresh (keeps total Discord components strictly at 4 rows)
        if total_pages > 1:
            self.add_item(_TeamPageButton(-1, "◀️ Trước", disabled=(self.page <= 0)))
            self.add_item(
                discord.ui.Button(
                    label=f"{self.page + 1}/{total_pages}",
                    style=discord.ButtonStyle.secondary,
                    disabled=True,
                    row=3,
                )
            )
            self.add_item(_TeamPageButton(1, "Sau ▶️", disabled=(self.page >= total_pages - 1)))

        self.add_item(_TeamActionButton("clear_slot", "Bỏ Slot", "🗑️", discord.ButtonStyle.danger, row=3))
        self.add_item(_TeamActionButton("refresh", "Làm Mới", "🔄", discord.ButtonStyle.secondary, row=3))

    async def refresh(self, interaction: discord.Interaction, note: str = "") -> None:
        week_id, rule = get_current_week_info()
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        team_info = await get_player_team(self.bot.db, self.bot.catalog, self.owner_id)
        squads_info = await get_player_squads(self.bot.db, self.bot.catalog, self.owner_id)
        self._rebuild_ui(dragons, squads_info, rule)
        emb = build_team_embed(
            self.bot.catalog,
            self.username,
            team_info,
            week_id,
            rule,
            active_slot=self.active_slot,
            squads_info=squads_info,
            active_squad=self.active_squad,
        )
        await interaction.edit_original_response(content=note or "", embed=emb, view=self)


class TeamQuickFixView(_OwnerGuardView):
    """Inline 1-click recovery buttons shown when /dau rejects a custom lineup violating the Weekly Rule."""

    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str) -> None:
        super().__init__(bot, owner_id, timeout=180.0)
        self.username = username

    @discord.ui.button(label="Auto Xếp 3 Đội Hợp Luật (1 Click)", emoji="⚡", style=discord.ButtonStyle.success)
    async def btn_auto_fix(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        week_id, rule = get_current_week_info()
        try:
            sq_info = await auto_fill_all_squads_for_rule(self.bot.db, self.bot.catalog, self.owner_id, rule)
            cnt = sum(len(sq_info["squads"][i]["dragons"]) for i in (1, 2, 3))
            await interaction.followup.send(
                f"✅ Đã tự động xếp **{cnt} rồng** vào 3 đội Trước/Giữa/Sau hợp Luật Tuần `{week_id}` ({rule.name_vi})!\n"
                "👉 Gõ `/dau` ngay để chiến Bo3!",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Mở Bảng Chỉnh 3 Đội Hình", emoji="🛡️", style=discord.ButtonStyle.primary)
    async def btn_open_builder(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        week_id, rule = get_current_week_info()
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        team_info = await get_player_team(self.bot.db, self.bot.catalog, self.owner_id)
        squads_info = await get_player_squads(self.bot.db, self.bot.catalog, self.owner_id)
        view = TeamBuilderView(
            self.bot, self.owner_id, self.username, dragons, team_info, rule, squads_info=squads_info
        )
        emb = build_team_embed(
            self.bot.catalog,
            self.username,
            team_info,
            week_id,
            rule,
            active_slot=view.active_slot,
            squads_info=squads_info,
            active_squad=view.active_squad,
        )
        await interaction.followup.send(embed=emb, view=view, ephemeral=True)


# ==================== SKILL SWAP & TRAINING CENTER (/renluyen) ====================


def build_training_embed(
    catalog: GameCatalog,
    username: str,
    dragon: dict[str, Any],
    skills_detail: list[dict[str, Any]],
    active_training: dict[str, Any] | None,
    gold: int,
    gems: int,
    *,
    active_trainings: list[dict[str, Any]] | None = None,
    max_slots: int = 1,
) -> discord.Embed:
    sp = catalog.dragons[dragon["species_id"]]
    els = " ".join(f"{catalog.elements[e].emoji} {catalog.elements[e].name_vi}" for e in sp.elements)
    active_list = active_trainings if active_trainings is not None else ([active_training] if active_training else [])

    if not active_list:
        train_box = f"🏋️ **Trung Tâm Rèn Luyện ({len(active_list)}/{max_slots} ô):** ⬜ Đang rảnh — sẵn sàng rèn kỹ năng!"
        color = discord.Color.blue()
    else:
        lines: list[str] = [f"🏋️ **Trung Tâm Rèn Luyện ({len(active_list)}/{max_slots} ô đang dùng):**"]
        any_ready = False
        for idx, item in enumerate(active_list, start=1):
            if item["ready"]:
                any_ready = True
                lines.append(
                    f"• Ô #{idx} 🎉 **HOÀN TẤT!** `{item['dragon_name']}` — "
                    f"{item['element_emoji']} **{item['skill_name']}** "
                    f"(`Lv.{item['from_level']} → Lv.{item['target_level']}`, "
                    f"Power `{item['from_power']} → {item['target_power']}`)"
                )
            else:
                rem_txt = _fmt_duration_vi(item["remaining_sec"])
                lines.append(
                    f"• Ô #{idx} ⏳ **({item['progress_pct']}%):** `{item['dragon_name']}` — "
                    f"{item['element_emoji']} **{item['skill_name']}** "
                    f"(`Lv.{item['from_level']} → Lv.{item['target_level']}`) • "
                    f"Còn **~{rem_txt}** (`{item['speedup_gems']} 💎`)"
                )
        if any_ready:
            lines.append("👉 Bấm **✅ Nhận Kết Quả Rèn** ngay!")
        train_box = "\n".join(lines)
        color = discord.Color.green() if any_ready else discord.Color.gold()

    emb = discord.Embed(
        title=f"🏋️ Trung Tâm Rèn Luyện Kỹ Năng — {username}",
        description=(
            f"🪙 Vàng: **{gold:,}** | 💎 Gems: **{gems:,}**\n"
            f"🐉 Đang chọn: **`#{dragon['species_id']}` {dragon['name_vi']}** (Lv.{dragon['level']} • {els})\n\n"
            f"{train_box}"
        ),
        color=color,
    )

    for s in skills_detail:
        slot_no = s["slot_index"] + 1
        sig_tag = " ⭐ĐỘC QUYỀN" if s["is_signature"] else (" 🔀Đã đổi" if s["is_custom"] else "")
        if not s["unlocked"]:
            val = f"🔒 Mở khóa ở **Lv.{s['unlock_lv']}** *(Power {s['base_power']} • CD {s['cooldown']})*\n{s['description_vi']}"
        elif s["skill_level"] >= MAX_SKILL_LEVEL:
            val = (
                f"👑 **Lv.{s['skill_level']}/{MAX_SKILL_LEVEL} (MAX)** • Sức mạnh: **`{s['effective_power']}`** "
                f"(+40% • CD {s['cooldown']})\n{s['description_vi']}"
            )
        else:
            dur = _fmt_duration_vi(s["next_duration_sec"])
            val = (
                f"⭐ **Lv.{s['skill_level']}/{MAX_SKILL_LEVEL}** • Sức mạnh: **`{s['effective_power']}`** "
                f"(Lên Lv.{s['skill_level']+1}: `{s['next_power']}` • **{s['next_cost_gold']:,} 🪙** • {dur})\n"
                f"{s['description_vi']}"
            )
        emb.add_field(
            name=f"Ô #{slot_no}: {s['element_emoji']} {s['name_vi']}{sig_tag}",
            value=val,
            inline=False,
        )

    emb.set_footer(
        text=(
            f"Đổi Skill: {SKILL_SWAP_COST_GOLD:,} Vàng (theo hệ rồng, reset ô về Lv.1) • "
            "Rèn cấp: 6g → 12g → 24g → 48g (+10% Power/cấp, max +40%) • Tăng tốc: 1 Gem/giờ."
        )
    )
    return emb


class _SwapSkillPickSelect(discord.ui.Select):
    def __init__(
        self,
        parent_view: "SkillTrainingView",
        dragon_uid: str,
        slot_index: int,
        candidates: list[dict[str, Any]],
    ) -> None:
        self.parent_view = parent_view
        self.dragon_uid = dragon_uid
        self.slot_index = slot_index
        options = []
        for c in candidates[:25]:
            tag = " [Mặc định]" if c["is_default"] else ""
            options.append(
                discord.SelectOption(
                    label=f"{c['name_vi']}{tag} (P{c['power']} • CD{c['cooldown']})"[:100],
                    value=c["skill_id"],
                    emoji=c["element_emoji"],
                    description=c["description_vi"][:100],
                )
            )
        super().__init__(placeholder=f"Chọn chiêu mới cho Ô #{slot_index + 1} ({SKILL_SWAP_COST_GOLD:,} Vàng)...", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            res = await swap_dragon_skill(
                self.parent_view.bot.db,
                self.parent_view.bot.catalog,
                self.parent_view.owner_id,
                self.dragon_uid,
                self.slot_index,
                self.values[0],
            )
            await interaction.followup.send(
                f"🔀 Đã đổi **Ô #{self.slot_index + 1}** của **{res['dragon_name']}**: "
                f"`{res['old_skill_name']}` → **`{res['new_skill_name']}` (Lv.1)** "
                f"(-{res['cost_gold']:,} 🪙 | Còn: {res['new_gold_balance']:,} 🪙)!\n"
                "👉 Bấm **🔄 Làm Mới** trên bảng Trung Tâm Rèn Luyện (hoặc `/rong`) để xem thẻ rồng mới.",
                ephemeral=True,
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class _SwapSlotSelect(discord.ui.Select):
    def __init__(
        self,
        parent_view: "SkillTrainingView",
        dragon: dict[str, Any],
        skills_detail: list[dict[str, Any]],
    ) -> None:
        self.parent_view = parent_view
        self.dragon = dragon
        self.skills_detail = skills_detail
        options = []
        for s in skills_detail:
            if not s["unlocked"]:
                continue
            warn = f" (⚠️ đang Lv.{s['skill_level']} sẽ reset về Lv.1)" if s["skill_level"] > 1 else ""
            options.append(
                discord.SelectOption(
                    label=f"Ô #{s['slot_index'] + 1}: {s['name_vi']} (Lv.{s['skill_level']} • P{s['effective_power']})"[:100],
                    value=str(s["slot_index"]),
                    emoji=s["element_emoji"],
                    description=f"Đổi chiêu ở Ô #{s['slot_index'] + 1}{warn}"[:100],
                )
            )
        super().__init__(placeholder="Bước 1: Chọn Ô kỹ năng muốn đổi...", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        slot_idx = int(self.values[0])
        cur_skills = [s["skill_id"] for s in self.skills_detail]
        cands = list_available_swap_skills(
            self.parent_view.bot.catalog, self.dragon["species_id"], cur_skills, slot_idx
        )
        if not cands:
            await interaction.response.send_message(
                "⚠️ Rồng này đã trang bị hết tất cả chiêu thức thuộc Nguyên Tố của nó (không còn chiêu khác để đổi)!",
                ephemeral=True,
            )
            return
        v = discord.ui.View(timeout=60)
        v.add_item(_SwapSkillPickSelect(self.parent_view, self.dragon["dragon_uid"], slot_idx, cands))
        cur_s = self.skills_detail[slot_idx]
        warn = (
            f"\n⚠️ *Lưu ý:* Ô #{slot_idx + 1} đang ở **Lv.{cur_s['skill_level']}**, đổi sang chiêu mới sẽ bắt đầu lại từ **Lv.1**."
            if cur_s["skill_level"] > 1
            else ""
        )
        await interaction.response.send_message(
            f"Bước 2: Chọn chiêu mới thay cho **{cur_s['name_vi']}** ở **Ô #{slot_idx + 1}** (Phí: **{SKILL_SWAP_COST_GOLD:,} 🪙**):{warn}",
            view=v,
            ephemeral=True,
        )


class _TrainSlotSelect(discord.ui.Select):
    def __init__(
        self,
        parent_view: "SkillTrainingView",
        dragon: dict[str, Any],
        skills_detail: list[dict[str, Any]],
    ) -> None:
        self.parent_view = parent_view
        self.dragon = dragon
        options = []
        for s in skills_detail:
            if not s["unlocked"] or s["skill_level"] >= MAX_SKILL_LEVEL:
                continue
            dur = _fmt_duration_vi(s["next_duration_sec"])
            options.append(
                discord.SelectOption(
                    label=f"Ô #{s['slot_index'] + 1}: {s['name_vi']} (Lv.{s['skill_level']} → Lv.{s['skill_level']+1})"[:100],
                    value=str(s["slot_index"]),
                    emoji=s["element_emoji"],
                    description=f"Power {s['effective_power']}→{s['next_power']} • {s['next_cost_gold']:,} Vàng • {dur}"[:100],
                )
            )
        super().__init__(placeholder="Chọn kỹ năng để bắt đầu Rèn Luyện (+1 Cấp)...", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        slot_idx = int(self.values[0])
        try:
            res = await start_skill_training(
                self.parent_view.bot.db,
                self.parent_view.bot.catalog,
                self.parent_view.owner_id,
                self.dragon["dragon_uid"],
                slot_idx,
            )
            dur = _fmt_duration_vi(res["duration_sec"])
            await interaction.followup.send(
                f"🏋️ Đã đưa **{res['dragon_name']}** vào Trung Tâm Rèn Luyện!\n"
                f"• Kỹ năng: **{res['skill_name']}** (`Lv.{res['from_level']} → Lv.{res['target_level']}`, "
                f"Power `{res['from_power']} → {res['target_power']}`)\n"
                f"• Chi phí: **-{res['cost_gold']:,} 🪙** (Còn: {res['new_gold_balance']:,} 🪙) • Thời gian: **{dur}** (`⚡ {res['speedup_gems']} 💎`)\n"
                "👉 Bấm **🔄 Làm Mới** trên bảng `/renluyen` để theo dõi!",
                ephemeral=True,
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class _TrainingDragonSelect(discord.ui.Select):
    def __init__(self, dragons: list[dict[str, Any]], current_uid: str) -> None:
        options = []
        for d in dragons[:25]:
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            max_sk = max(d.get("skill_levels", [1]))
            sk_tag = f" • MaxSkill Lv.{max_sk}" if max_sk > 1 else ""
            options.append(
                discord.SelectOption(
                    label=f"#{d['species_id']} {d['name_vi']} (Lv.{d['level']}{star_txt})"[:100],
                    value=d["dragon_uid"],
                    emoji="🐉",
                    description=f"Bậc {d['rarity']}{sk_tag}"[:100],
                    default=(d["dragon_uid"] == current_uid),
                )
            )
        super().__init__(placeholder="Chọn rồng để Đổi / Rèn Luyện Kỹ Năng...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SkillTrainingView = self.view
        await interaction.response.defer()
        view.dragon_uid = self.values[0]
        await view.refresh(interaction)


class SkillTrainingView(_OwnerGuardView):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        dragon_uid: str,
        dragons: list[dict[str, Any]],
    ) -> None:
        super().__init__(bot, owner_id)
        self.username = username
        self.dragon_uid = dragon_uid
        self._selector: _TrainingDragonSelect | None = None
        self._rebuild_selector(dragons)

    def _rebuild_selector(self, dragons: list[dict[str, Any]]) -> None:
        if self._selector is not None:
            self.remove_item(self._selector)
            self._selector = None
        if dragons:
            self._selector = _TrainingDragonSelect(dragons, self.dragon_uid)
            self.add_item(self._selector)

    async def refresh(self, interaction: discord.Interaction, note: str = "") -> None:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        d = next((x for x in dragons if x["dragon_uid"] == self.dragon_uid), dragons[0])
        self.dragon_uid = d["dragon_uid"]
        self._rebuild_selector(dragons)

        skills_detail = await get_dragon_effective_skills(
            self.bot.db, self.bot.catalog, d["dragon_uid"], d["species_id"], d["level"]
        )
        active_list = await get_active_trainings(self.bot.db, self.bot.catalog, self.owner_id)
        max_slots = await get_training_slot_capacity(self.bot.db, self.owner_id)
        pcur = await self.bot.db.execute("SELECT gold, gems FROM players WHERE user_id = ?", (self.owner_id,))
        prow = await pcur.fetchone()
        emb = build_training_embed(
            self.bot.catalog,
            self.username,
            d,
            skills_detail,
            active_list[0] if active_list else None,
            int(prow["gold"]),
            int(prow["gems"]),
            active_trainings=active_list,
            max_slots=max_slots,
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
        await interaction.edit_original_response(
            content=note or None,
            embed=emb,
            attachments=[self.bot.renderer.discord_file(card, "dragon_training")],
            view=self,
        )

    @discord.ui.button(label=f"Đổi Skill ({SKILL_SWAP_COST_GOLD}🪙)", emoji="🔀", style=discord.ButtonStyle.primary, row=1)
    async def btn_swap_skill(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        d = next((x for x in dragons if x["dragon_uid"] == self.dragon_uid), None)
        if d is None:
            await interaction.response.send_message("⚠️ Không tìm thấy rồng!", ephemeral=True)
            return
        skills_detail = await get_dragon_effective_skills(
            self.bot.db, self.bot.catalog, d["dragon_uid"], d["species_id"], d["level"]
        )
        v = discord.ui.View(timeout=60)
        v.add_item(_SwapSlotSelect(self, d, skills_detail))
        await interaction.response.send_message(
            f"🔀 **Đổi Kỹ Năng cho {d['name_vi']}** (chọn trong các chiêu thuộc hệ của rồng, phí **{SKILL_SWAP_COST_GOLD:,} 🪙**):",
            view=v,
            ephemeral=True,
        )

    @discord.ui.button(label="Rèn Luyện (+1 Cấp)", emoji="🏋️", style=discord.ButtonStyle.success, row=1)
    async def btn_train_skill(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        active_list = await get_active_trainings(self.bot.db, self.bot.catalog, self.owner_id)
        max_slots = await get_training_slot_capacity(self.bot.db, self.owner_id)
        if len(active_list) >= max_slots:
            ready_one = next((x for x in active_list if x["ready"]), None)
            if ready_one is not None:
                await interaction.response.send_message(
                    "🎉 Có phiên rèn luyện đã xong! Hãy bấm **✅ Nhận Kết Quả Rèn** trước khi rèn chiêu mới.",
                    ephemeral=True,
                )
            else:
                hint = (
                    f" hoặc bấm **🔓 Mở Ô #2 ({SKILL_TRAINING_SECOND_SLOT_GEMS}💎)**!"
                    if max_slots < SKILL_TRAINING_MAX_SLOTS
                    else "!"
                )
                await interaction.response.send_message(
                    f"⏳ Trung Tâm Rèn Luyện đang bận ({len(active_list)}/{max_slots} ô). "
                    f"Bấm **⚡ Tăng Tốc (Gems)**{hint}",
                    ephemeral=True,
                )
            return

        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        d = next((x for x in dragons if x["dragon_uid"] == self.dragon_uid), None)
        if d is None:
            await interaction.response.send_message("⚠️ Không tìm thấy rồng!", ephemeral=True)
            return
        skills_detail = await get_dragon_effective_skills(
            self.bot.db, self.bot.catalog, d["dragon_uid"], d["species_id"], d["level"]
        )
        trainable = [s for s in skills_detail if s["unlocked"] and s["skill_level"] < MAX_SKILL_LEVEL]
        if not trainable:
            await interaction.response.send_message(
                "👑 Tất cả kỹ năng đã mở khóa của rồng này đều đã đạt cấp tối đa Lv.5! Hãy tăng cấp rồng lên Lv.10/Lv.25 để mở thêm ô skill.",
                ephemeral=True,
            )
            return
        v = discord.ui.View(timeout=60)
        v.add_item(_TrainSlotSelect(self, d, skills_detail))
        await interaction.response.send_message(
            f"🏋️ Chọn kỹ năng của **{d['name_vi']}** để đưa vào Trung Tâm Rèn Luyện:",
            view=v,
            ephemeral=True,
        )

    @discord.ui.button(label="Nhận Kết Quả Rèn", emoji="✅", style=discord.ButtonStyle.success, row=2)
    async def btn_claim(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await claim_skill_training(self.bot.db, self.bot.catalog, self.owner_id)
            self.dragon_uid = res["dragon_uid"]
            await self.refresh(
                interaction,
                note=(
                    f"🎉 **{res['dragon_name']}** đã hoàn tất rèn luyện **{res['skill_name']}**: "
                    f"**Lv.{res['old_level']} → Lv.{res['new_level']}** "
                    f"(Power `{res['old_power']} → {res['new_power']}`)!"
                ),
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Tăng Tốc (Gems)", emoji="⚡", style=discord.ButtonStyle.danger, row=2)
    async def btn_speedup(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await speedup_skill_training(self.bot.db, self.owner_id)
            await self.refresh(
                interaction,
                note=f"⚡ Đã tăng tốc hoàn thành rèn luyện (-{res['gems_spent']} 💎 | Còn: {res['new_gems_balance']:,} 💎)! Bấm **✅ Nhận Kết Quả Rèn** ngay.",
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=2)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self.refresh(interaction)

    @discord.ui.button(
        label=f"Mở Ô #2 ({SKILL_TRAINING_SECOND_SLOT_GEMS}💎)",
        emoji="🔓",
        style=discord.ButtonStyle.primary,
        row=2,
    )
    async def btn_unlock_slot_2(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await unlock_second_training_slot(self.bot.db, self.owner_id)
            await self.refresh(
                interaction,
                note=f"🔓 Đã mở khóa vĩnh viễn **Ô Rèn Luyện Kỹ Năng thứ 2** (`-{res['gems_spent']} 💎` | Còn: `{res['new_gems_balance']:,} 💎`)!",
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
