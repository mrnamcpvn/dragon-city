from __future__ import annotations

import io
import math
from collections import Counter
from typing import TYPE_CHECKING, Any

import discord

from bot.engine.catalog import GameCatalog, MAX_LEVEL, RARITY_META
from bot.engine.dragon_engine import awaken_dragon_shiny, calc_dragon_power, feed_dragon, list_player_dragons
from bot.engine.economy import InsufficientFundsError
from bot.engine.island_engine import list_compatible_habitats_for_dragon
from bot.engine.perk_rank_engine import SHINY_AWAKEN_GEM_COST, format_perk_short, get_rank_spec
from bot.engine.quest_engine import format_quest_credit_note, record_quest_action
from bot.engine.race_engine import format_race_credit_note, record_race_action

if TYPE_CHECKING:
    from bot.main import DragonRealmBot

CARD_DROPDOWN_PAGE_SIZE = 25
LIST_PAGE_SIZE = 10

STAGE_LABEL_VI = {
    "baby": "Ấu Long",
    "warrior": "Chiến Binh",
    "lord": "Chúa Tể",
}

RARITY_BADGE = {
    "C": "⚪",
    "R": "🔵",
    "VR": "🟢",
    "E": "🟣",
    "L": "🟠",
    "M": "🩷",
    "H": "🟡",
}

SORT_LABELS = {
    "id": "Mã ID (#)",
    "power": "Lực Chiến (CP)",
    "level": "Cấp Độ (Lv)",
}

FILTER_LABELS = {
    "all": "Tất cả",
    "island": "Trên Đảo",
    "storage": "Trong Kho",
    "dupes": "Rồng Trùng",
}

SORT_CYCLE = ("id", "power", "level")


def _png_file(data: bytes, filename: str) -> discord.File:
    return discord.File(io.BytesIO(data), filename=filename)


def next_feed_milestone_delta(level: int, level_cap: int = 40) -> tuple[int, int]:
    """Return (levels_to_add, target_level) for 1-click evolution/milestone feeding."""
    lv = max(1, int(level))
    cap = max(40, min(MAX_LEVEL, int(level_cap or 40)))
    if lv >= cap:
        return (0, cap)
    if lv < 10:
        return (10 - lv, 10)
    if lv < 25:
        return (25 - lv, 25)
    if lv < 40:
        target = min(40, lv + 10)
        return (target - lv, target)
    target = min(cap, lv + 5)
    return (target - lv, target)


def _hex_to_discord_color(hex_str: str) -> discord.Color:
    try:
        return discord.Color(int(hex_str.lstrip("#"), 16))
    except Exception:
        return discord.Color.blurple()


def sort_and_filter_dragons(
    dragons: list[dict[str, Any]],
    sort_mode: str = "id",
    filter_mode: str = "all",
    element_filter: str = "ALL",
) -> list[dict[str, Any]]:
    """Filter (location/dupes + element) and sort a player's dragon collection deterministically."""
    if filter_mode == "island":
        filtered = [d for d in dragons if d["habitat_id"] is not None]
    elif filter_mode == "storage":
        filtered = [d for d in dragons if d["habitat_id"] is None]
    elif filter_mode == "dupes":
        counts = Counter(d["species_id"] for d in dragons)
        filtered = [d for d in dragons if counts[d["species_id"]] >= 2]
    else:
        filtered = list(dragons)

    el_code = (element_filter or "ALL").upper()
    if el_code != "ALL":
        filtered = [d for d in filtered if el_code in d.get("elements", [])]

    if sort_mode == "power":
        filtered.sort(
            key=lambda d: (calc_dragon_power(d["stats"]), d["level"], d["stars"], -int(d["species_id"])),
            reverse=True,
        )
    elif sort_mode == "level":
        filtered.sort(
            key=lambda d: (d["level"], d["stars"], calc_dragon_power(d["stats"]), -int(d["species_id"])),
            reverse=True,
        )
    else:
        filtered.sort(key=lambda d: (int(d["species_id"]), d["stable_id"]))
    return filtered


async def _get_team_slot_map(db, user_id: int) -> dict[str, int]:
    cur = await db.execute(
        "SELECT slot_index, dragon_uid FROM player_arena_teams WHERE user_id = ?",
        (user_id,),
    )
    return {str(r["dragon_uid"]): int(r["slot_index"]) for r in await cur.fetchall()}


def build_dragon_card_embed(
    catalog: GameCatalog,
    username: str,
    dragon: dict[str, Any],
    all_dragons: list[dict[str, Any]],
    food_balance: int,
    team_slot: int | None = None,
    sort_mode: str = "id",
    cur_position: int = 1,
    total_shown: int = 1,
    dropdown_page: int = 1,
    dropdown_pages: int = 1,
    element_filter: str = "ALL",
) -> discord.Embed:
    """Build a clean, Rarity-framed Embed wrapping the HD Dragon Card PNG (no cluttered text wall)."""
    rmeta = RARITY_META[dragon["rarity"]]
    stage_vi = STAGE_LABEL_VI.get(dragon["stage"], dragon["stage"])
    shiny_txt = " ✨" if dragon["is_shiny"] else ""
    star_txt = f" • {'★' * dragon['stars']}" if dragon["stars"] else ""
    display_name = dragon.get("nickname") or dragon["name_vi"]
    cp = calc_dragon_power(dragon["stats"])

    emb = discord.Embed(
        title=f"{RARITY_BADGE.get(dragon['rarity'], '🐉')} #{dragon['species_id']} {display_name}{shiny_txt} — Lv.{dragon['level']} ({stage_vi}){star_txt}",
        color=_hex_to_discord_color(rmeta["color"]),
    )

    loc_txt = "🏝️ Trên Đảo" if dragon["habitat_id"] is not None else "📦 Trong Kho"
    team_txt = f"\n🛡️ **Đội Hình Slot {team_slot}**" if team_slot else ""
    kills = int(dragon.get("kills", 0))
    rk = get_rank_spec(kills)
    rk_txt = f"\n{rk.emoji} Hạng **{rk.name_vi}** (+{int(round(rk.stat_bonus_pct * 100))}%)" if rk.short_label else ""
    pks = dragon.get("perks") or []
    pk_txt = ("\n💎 " + " • ".join(format_perk_short(p["perk_type"], p["perk_level"]) for p in pks)) if pks else ""
    emb.add_field(
        name="📍 Vị Trí & Lực Chiến",
        value=f"{loc_txt} • 💪 **`{cp:,} CP`**{team_txt}{rk_txt}{pk_txt}",
        inline=True,
    )

    if dragon["level"] >= MAX_LEVEL:
        feed_txt = "👑 **Đạt trần Lv.40**"
    else:
        feed_txt = f"Cần **`{dragon['next_level_food']:,} 🍖`**"
    emb.add_field(
        name="🍖 Lên Cấp Tiếp",
        value=f"{feed_txt}\nTrái cây: `{food_balance:,} 🍖`",
        inline=True,
    )

    on_island = sum(1 for x in all_dragons if x["habitat_id"] is not None)
    in_storage = len(all_dragons) - on_island
    unique_species = len({x["species_id"] for x in all_dragons})
    emb.add_field(
        name="📚 Bộ Sưu Tập",
        value=f"**{cur_position}/{total_shown}** • `{unique_species}` loài\n🏝️ {on_island} Đảo • 📦 {in_storage} Kho",
        inline=True,
    )

    emb.set_image(url="attachment://dragon_card.png")
    el_hint = ""
    if element_filter != "ALL" and element_filter in catalog.elements:
        el_spec = catalog.elements[element_filter]
        el_hint = f" • Hệ: {el_spec.emoji}{el_spec.name_vi}"
    page_hint = f" • Menu Trang {dropdown_page}/{dropdown_pages}" if dropdown_pages > 1 else ""
    emb.set_footer(
        text=f"{username} • Xếp: {SORT_LABELS.get(sort_mode, 'Mã ID')}{el_hint}{page_hint} • Chọn Hệ ở dưới để lọc nhanh"
    )
    return emb


def build_dragon_roster_embed(
    catalog: GameCatalog,
    username: str,
    filtered_dragons: list[dict[str, Any]],
    all_dragons: list[dict[str, Any]],
    team_slots_by_uid: dict[str, int],
    sort_mode: str = "id",
    filter_mode: str = "all",
    page: int = 1,
    page_size: int = LIST_PAGE_SIZE,
    element_filter: str = "ALL",
) -> tuple[discord.Embed, list[dict[str, Any]], int, int]:
    """Build a crisp paginated Roster Table Embed (10 dragons/page) scalable to hundreds of dragons."""
    total_all = len(all_dragons)
    on_island = sum(1 for x in all_dragons if x["habitat_id"] is not None)
    in_storage = total_all - on_island
    unique_species = len({x["species_id"] for x in all_dragons})
    species_counts = Counter(x["species_id"] for x in all_dragons)

    total_filtered = len(filtered_dragons)
    total_pages = max(1, math.ceil(total_filtered / page_size))
    safe_page = max(1, min(page, total_pages))
    start = (safe_page - 1) * page_size
    page_items = filtered_dragons[start : start + page_size]

    el_txt = ""
    if element_filter != "ALL" and element_filter in catalog.elements:
        el_s = catalog.elements[element_filter]
        el_txt = f" + {el_s.emoji} **{el_s.name_vi}**"

    header = (
        f"Tổng: **{total_all} rồng** (`{unique_species}` loài • 🏝️ {on_island} Đảo • 📦 {in_storage} Kho)\n"
        f"🔍 Lọc: **{FILTER_LABELS.get(filter_mode, 'Tất cả')}**{el_txt} ({total_filtered}) • "
        f"🔀 Sắp xếp: **{SORT_LABELS.get(sort_mode, 'Mã ID')}**"
    )

    if not page_items:
        body = "\n\n*Không có con rồng nào khớp bộ lọc hiện tại.*"
    else:
        lines: list[str] = []
        for idx, d in enumerate(page_items, start=start + 1):
            badge = RARITY_BADGE.get(d["rarity"], "🐉")
            loc = "🏝️" if d["habitat_id"] is not None else "📦"
            shiny = "✨" if d["is_shiny"] else ""
            star = f" {d['stars']}★" if d["stars"] else ""
            cp = calc_dragon_power(d["stats"])
            tslot = team_slots_by_uid.get(d["dragon_uid"])
            team_tag = f" `🛡️S{tslot}`" if tslot else ""
            dupe_cnt = species_counts[d["species_id"]]
            dupe_tag = f" `×{dupe_cnt}`" if (filter_mode == "dupes" and dupe_cnt >= 2) else ""
            max_sk = max(d.get("skill_levels", [1]))
            sk_tag = f" `⚡S{max_sk}`" if max_sk > 1 else ""
            els = "".join(catalog.elements[e].emoji for e in d["elements"])
            name = d.get("nickname") or d["name_vi"]
            lines.append(
                f"`{idx:02d}.` {badge} `#{d['species_id']}` **{name}**{shiny} {els} — "
                f"**Lv.{d['level']}{star}** • `{cp:,} CP` • {loc}{team_tag}{sk_tag}{dupe_tag}"
            )
        body = "\n\n" + "\n".join(lines)

    emb = discord.Embed(
        title=f"📋 Bộ Sưu Tập Rồng của {username}",
        description=header + body,
        color=discord.Color.from_rgb(56, 189, 248),
    )
    emb.set_footer(
        text=f"Trang {safe_page}/{total_pages} • Chọn 1 con rồng ở menu bên dưới để mở Thẻ HD, cho ăn, xếp chuồng hoặc rèn skill."
    )
    return emb, page_items, safe_page, total_pages


class _DragonPageSelect(discord.ui.Select):
    def __init__(
        self,
        dragons_slice: list[dict[str, Any]],
        current_uid: str | None,
        placeholder: str,
        team_slots: dict[str, int],
    ) -> None:
        options: list[discord.SelectOption] = []
        for d in dragons_slice[:25]:
            loc = "📦 Kho" if d["habitat_id"] is None else "🏝️ Đảo"
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            shiny_txt = " ✨" if d["is_shiny"] else ""
            cp = calc_dragon_power(d["stats"])
            tslot = team_slots.get(d["dragon_uid"])
            slot_txt = f" • 🛡️Slot {tslot}" if tslot else ""
            options.append(
                discord.SelectOption(
                    label=f"#{d['species_id']} {d['name_vi']}{shiny_txt} (Lv.{d['level']}{star_txt})"[:100],
                    value=d["dragon_uid"],
                    emoji=RARITY_BADGE.get(d["rarity"], "🐉"),
                    description=f"{d['rarity']} • {cp:,} CP • {loc}{slot_txt}"[:100],
                    default=(d["dragon_uid"] == current_uid),
                )
            )
        super().__init__(placeholder=placeholder[:150], options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: DragonDetailView = self.view
        await interaction.response.defer()
        view.dragon_uid = self.values[0]
        view.mode = "card"
        await view.render_current(interaction)


class _ElementFilterSelect(discord.ui.Select):
    def __init__(
        self,
        catalog: GameCatalog,
        all_dragons: list[dict[str, Any]],
        current_element: str = "ALL",
        row: int = 3,
    ) -> None:
        el_counts: Counter[str] = Counter()
        for d in all_dragons:
            for e in d.get("elements", []):
                el_counts[e] += 1

        options: list[discord.SelectOption] = [
            discord.SelectOption(
                label=f"Tất cả hệ ({len(all_dragons)} rồng)",
                value="ALL",
                emoji="🌐",
                description="Hiển thị toàn bộ rồng không phân biệt hệ",
                default=(current_element == "ALL"),
            )
        ]
        for code, el in catalog.elements.items():
            cnt = el_counts.get(code, 0)
            options.append(
                discord.SelectOption(
                    label=f"Hệ {el.name_vi} ({cnt} rồng)"[:100],
                    value=code,
                    emoji=el.emoji,
                    description=f"Chỉ xem rồng mang hệ {el.name_vi} ({code})"[:100],
                    default=(current_element == code),
                )
            )
        cur_lbl = (
            f"Hệ: {catalog.elements[current_element].name_vi}"
            if current_element != "ALL" and current_element in catalog.elements
            else "Lọc nhanh theo Hệ (Tất cả)"
        )
        super().__init__(placeholder=cur_lbl[:150], options=options[:25], row=row)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: DragonDetailView = self.view
        await interaction.response.defer()
        view.element_filter = self.values[0]
        view.list_page = 1
        await view.render_current(interaction)


class DragonDetailView(discord.ui.View):
    """Pro Discord /rong collection browser: sleek HD Card mode + paginated/filterable Roster List mode."""

    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        dragon_uid: str,
        dragons: list[dict[str, Any]] | None = None,
        team_slots: dict[str, int] | None = None,
        mode: str = "card",
        sort_mode: str = "id",
        filter_mode: str = "all",
        element_filter: str = "ALL",
        list_page: int = 1,
    ) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        self.dragon_uid = dragon_uid
        self.mode = mode
        self.sort_mode = sort_mode
        self.filter_mode = filter_mode
        self.element_filter = element_filter
        self.list_page = list_page
        self.dropdown_page = 1
        self._build_components(dragons or [], team_slots or {})

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Bảng bộ sưu tập này thuộc về người chơi khác — hãy dùng `/rong` riêng của bạn nhé!",
                ephemeral=True,
            )
            return False
        return True

    def _build_components(self, all_dragons: list[dict[str, Any]], team_slots: dict[str, int]) -> None:
        self.clear_items()
        if self.mode == "list":
            self._build_list_components(all_dragons, team_slots)
        else:
            self._build_card_components(all_dragons, team_slots)

    def _build_card_components(self, all_dragons: list[dict[str, Any]], team_slots: dict[str, int]) -> None:
        ordered = sort_and_filter_dragons(
            all_dragons, sort_mode=self.sort_mode, filter_mode="all", element_filter=self.element_filter
        )
        if not ordered and self.element_filter != "ALL":
            ordered = sort_and_filter_dragons(all_dragons, sort_mode=self.sort_mode, filter_mode="all")
        total = len(ordered)
        cur_idx = next((i for i, x in enumerate(ordered) if x["dragon_uid"] == self.dragon_uid), 0)
        dd_pages = max(1, math.ceil(total / CARD_DROPDOWN_PAGE_SIZE))
        # Keep dropdown page aligned to the currently viewed dragon when switching via Prev/Next
        self.dropdown_page = max(1, min((cur_idx // CARD_DROPDOWN_PAGE_SIZE) + 1, dd_pages))
        dd_start = (self.dropdown_page - 1) * CARD_DROPDOWN_PAGE_SIZE
        dd_slice = ordered[dd_start : dd_start + CARD_DROPDOWN_PAGE_SIZE]

        if dd_slice:
            ph = (
                f"Chọn nhanh rồng (Trang {self.dropdown_page}/{dd_pages} • {dd_start + 1}–{dd_start + len(dd_slice)}/{total})..."
                if dd_pages > 1
                else f"Chọn nhanh rồng khác ({total} con)..."
            )
            self.add_item(_DragonPageSelect(dd_slice, self.dragon_uid, ph, team_slots))

        # Row 1: Core Dragon Actions
        cur_dragon = ordered[cur_idx] if ordered else None
        cur_lv = int(cur_dragon["level"]) if cur_dragon else MAX_LEVEL
        ms_delta, ms_target = next_feed_milestone_delta(cur_lv)

        b_f1 = discord.ui.Button(label="Cho Ăn +1", emoji="🍖", style=discord.ButtonStyle.success, disabled=(cur_lv >= MAX_LEVEL), row=1)
        b_f1.callback = self._on_feed1
        self.add_item(b_f1)

        b_f5 = discord.ui.Button(label="Cho Ăn +5", emoji="🍗", style=discord.ButtonStyle.primary, disabled=(cur_lv >= MAX_LEVEL), row=1)
        b_f5.callback = self._on_feed5
        self.add_item(b_f5)

        b_fms = discord.ui.Button(
            label=f"Lên Lv.{ms_target}" if ms_delta > 0 else "Max Lv.40",
            emoji="⚡",
            style=discord.ButtonStyle.primary,
            disabled=(ms_delta <= 0),
            row=1,
        )
        b_fms.callback = self._on_feed_milestone
        self.add_item(b_fms)

        b_move = discord.ui.Button(label="Chuồng / Kho", emoji="🏝️", style=discord.ButtonStyle.secondary, row=1)
        b_move.callback = self._on_move_habitat
        self.add_item(b_move)

        b_train = discord.ui.Button(label="Đổi / Rèn Skill", emoji="🏋️", style=discord.ButtonStyle.secondary, row=1)
        b_train.callback = self._on_open_training
        self.add_item(b_train)

        # Row 2: Album Navigation + Roster Toggle + Sort + Dropdown Page Jump
        b_prev = discord.ui.Button(label="Trước", emoji="◀️", style=discord.ButtonStyle.secondary, disabled=(total <= 1), row=2)
        b_prev.callback = self._on_prev_dragon
        self.add_item(b_prev)

        b_next = discord.ui.Button(label="Sau", emoji="▶️", style=discord.ButtonStyle.secondary, disabled=(total <= 1), row=2)
        b_next.callback = self._on_next_dragon
        self.add_item(b_next)

        b_list = discord.ui.Button(label=f"Danh Sách ({total})", emoji="📋", style=discord.ButtonStyle.primary, row=2)
        b_list.callback = self._on_open_list
        self.add_item(b_list)

        b_sort = discord.ui.Button(label=f"Xếp: {SORT_LABELS[self.sort_mode].split(' ')[0]}", emoji="🔀", style=discord.ButtonStyle.secondary, row=2)
        b_sort.callback = self._on_cycle_sort
        self.add_item(b_sort)

        if dd_pages > 1:
            b_dd = discord.ui.Button(label=f"Menu {self.dropdown_page}/{dd_pages}", emoji="📄", style=discord.ButtonStyle.secondary, row=2)
            b_dd.callback = self._on_next_dropdown_page
            self.add_item(b_dd)

        # Row 3: Element Filter Dropdown
        self.add_item(_ElementFilterSelect(self.bot.catalog, all_dragons, current_element=self.element_filter, row=3))

        # Row 4: Shiny Awakening (+5% HP & ATK, 150 Gems)
        is_awakened = bool(cur_dragon and cur_dragon.get("shiny_awakened"))
        b_shiny = discord.ui.Button(
            label="✨ Đã Thức Tỉnh Shiny (+5%)" if is_awakened else f"✨ Thức Tỉnh Shiny ({SHINY_AWAKEN_GEM_COST}💎)",
            style=discord.ButtonStyle.success if is_awakened else discord.ButtonStyle.secondary,
            disabled=is_awakened,
            row=4,
        )
        b_shiny.callback = self._on_awaken_shiny
        self.add_item(b_shiny)

    def _build_list_components(self, all_dragons: list[dict[str, Any]], team_slots: dict[str, int]) -> None:
        filtered = sort_and_filter_dragons(
            all_dragons,
            sort_mode=self.sort_mode,
            filter_mode=self.filter_mode,
            element_filter=self.element_filter,
        )
        total_pages = max(1, math.ceil(len(filtered) / LIST_PAGE_SIZE))
        self.list_page = max(1, min(self.list_page, total_pages))
        start = (self.list_page - 1) * LIST_PAGE_SIZE
        page_items = filtered[start : start + LIST_PAGE_SIZE]

        if page_items:
            self.add_item(
                _DragonPageSelect(
                    page_items,
                    None,
                    f"Mở Thẻ HD của 1 con trên Trang {self.list_page}/{total_pages}...",
                    team_slots,
                )
            )

        # Row 1: Filter Tabs
        for fkey, flbl, femoji in (
            ("all", "Tất Cả", "🌐"),
            ("island", "Trên Đảo", "🏝️"),
            ("storage", "Trong Kho", "📦"),
            ("dupes", "Rồng Trùng", "♻️"),
        ):
            active = self.filter_mode == fkey
            btn = discord.ui.Button(
                label=flbl,
                emoji=femoji,
                style=discord.ButtonStyle.success if active else discord.ButtonStyle.secondary,
                row=1,
            )
            btn.callback = self._make_filter_cb(fkey)
            self.add_item(btn)

        # Row 2: Pagination + Sort + Back to HD Card
        b_prev = discord.ui.Button(
            label="Trang Trước", emoji="◀️", style=discord.ButtonStyle.secondary, disabled=(self.list_page <= 1), row=2
        )
        b_prev.callback = self._on_list_prev
        self.add_item(b_prev)

        b_next = discord.ui.Button(
            label="Trang Sau", emoji="▶️", style=discord.ButtonStyle.secondary, disabled=(self.list_page >= total_pages), row=2
        )
        b_next.callback = self._on_list_next
        self.add_item(b_next)

        b_sort = discord.ui.Button(
            label=f"Xếp: {SORT_LABELS[self.sort_mode].split(' ')[0]}", emoji="🔀", style=discord.ButtonStyle.secondary, row=2
        )
        b_sort.callback = self._on_cycle_sort
        self.add_item(b_sort)

        b_card = discord.ui.Button(label="Về Thẻ HD", emoji="🃏", style=discord.ButtonStyle.primary, row=2)
        b_card.callback = self._on_back_to_card
        self.add_item(b_card)

        # Row 3: Element Filter Dropdown
        self.add_item(_ElementFilterSelect(self.bot.catalog, all_dragons, current_element=self.element_filter, row=3))

    def _make_filter_cb(self, fkey: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            self.filter_mode = fkey
            self.list_page = 1
            await self.render_current(interaction)
        return _cb

    async def render_current(self, interaction: discord.Interaction, note: str | None = None) -> None:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        if not dragons:
            await interaction.edit_original_response(content="Bạn chưa sở hữu con rồng nào!", embed=None, attachments=[], view=None)
            return
        team_slots = await _get_team_slot_map(self.bot.db, self.owner_id)

        if self.mode == "list":
            filtered = sort_and_filter_dragons(
                dragons,
                sort_mode=self.sort_mode,
                filter_mode=self.filter_mode,
                element_filter=self.element_filter,
            )
            emb, _, safe_page, _ = build_dragon_roster_embed(
                self.bot.catalog,
                self.username,
                filtered,
                dragons,
                team_slots,
                sort_mode=self.sort_mode,
                filter_mode=self.filter_mode,
                page=self.list_page,
                element_filter=self.element_filter,
            )
            self.list_page = safe_page
            self._build_components(dragons, team_slots)
            await interaction.edit_original_response(content=note, embed=emb, attachments=[], view=self)
            return

        ordered = sort_and_filter_dragons(
            dragons, sort_mode=self.sort_mode, filter_mode="all", element_filter=self.element_filter
        )
        if not ordered:
            # No dragon matches selected element in Card mode -> switch cleanly to List mode to show notice & allow re-filter
            self.mode = "list"
            self.list_page = 1
            filtered = []
            emb, _, _, _ = build_dragon_roster_embed(
                self.bot.catalog,
                self.username,
                filtered,
                dragons,
                team_slots,
                sort_mode=self.sort_mode,
                filter_mode=self.filter_mode,
                page=1,
                element_filter=self.element_filter,
            )
            self._build_components(dragons, team_slots)
            await interaction.edit_original_response(content=note, embed=emb, attachments=[], view=self)
            return

        cur_idx = next((i for i, x in enumerate(ordered) if x["dragon_uid"] == self.dragon_uid), 0)
        d = ordered[cur_idx]
        self.dragon_uid = d["dragon_uid"]

        pcur = await self.bot.db.execute("SELECT food FROM players WHERE user_id = ?", (self.owner_id,))
        prow = await pcur.fetchone()
        food_bal = int(prow["food"]) if prow else 0

        self._build_components(dragons, team_slots)
        dd_pages = max(1, math.ceil(len(ordered) / CARD_DROPDOWN_PAGE_SIZE))
        emb = build_dragon_card_embed(
            self.bot.catalog,
            self.username,
            d,
            dragons,
            food_balance=food_bal,
            team_slot=team_slots.get(d["dragon_uid"]),
            sort_mode=self.sort_mode,
            cur_position=cur_idx + 1,
            total_shown=len(ordered),
            dropdown_page=self.dropdown_page,
            dropdown_pages=dd_pages,
            element_filter=self.element_filter,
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
        emb.set_image(url=self.bot.renderer.attachment_url("dragon_card"))
        await interaction.edit_original_response(
            content=note,
            embed=emb,
            attachments=[self.bot.renderer.discord_file(png, "dragon_card")],
            view=self,
        )

    async def _do_feed(self, interaction: discord.Interaction, levels: int) -> None:
        await interaction.response.defer()
        try:
            res = await feed_dragon(self.bot.db, self.bot.catalog, self.owner_id, self.dragon_uid, levels=levels)
            r_res = await record_race_action(self.bot.db, self.owner_id, "feed_dragon", amount=max(1, levels))
            q_res = await record_quest_action(self.bot.db, self.owner_id, "feed_dragon", amount=max(1, levels))
            race_note = format_race_credit_note(r_res) + format_quest_credit_note(q_res)
            msg = (
                f"🍖 **`#{res['species_id']}` {res['name_vi']}** đã lên **Lv.{res['new_level']}** "
                f"(-{res['food_spent']:,} 🍖 | Còn: {res['new_food_balance']:,} 🍖){race_note}"
            )
            await self.render_current(interaction, note=msg)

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
                    file=self.bot.renderer.discord_file(splash, "evolution"),
                )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_feed1(self, interaction: discord.Interaction) -> None:
        await self._do_feed(interaction, 1)

    async def _on_feed5(self, interaction: discord.Interaction) -> None:
        await self._do_feed(interaction, 5)

    async def _on_feed_milestone(self, interaction: discord.Interaction) -> None:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        d = next((x for x in dragons if x["dragon_uid"] == self.dragon_uid), None)
        if d is None:
            await interaction.response.send_message("⚠️ Không tìm thấy con rồng này!", ephemeral=True)
            return
        delta, _ = next_feed_milestone_delta(int(d["level"]))
        if delta <= 0:
            await interaction.response.send_message("👑 Rồng đã đạt cấp tối đa Lv.40!", ephemeral=True)
            return
        await self._do_feed(interaction, delta)

    async def _on_prev_dragon(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        ordered = sort_and_filter_dragons(
            dragons, sort_mode=self.sort_mode, filter_mode="all", element_filter=self.element_filter
        )
        if ordered:
            cur_idx = next((i for i, x in enumerate(ordered) if x["dragon_uid"] == self.dragon_uid), 0)
            self.dragon_uid = ordered[(cur_idx - 1) % len(ordered)]["dragon_uid"]
        await self.render_current(interaction)

    async def _on_next_dragon(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        ordered = sort_and_filter_dragons(
            dragons, sort_mode=self.sort_mode, filter_mode="all", element_filter=self.element_filter
        )
        if ordered:
            cur_idx = next((i for i, x in enumerate(ordered) if x["dragon_uid"] == self.dragon_uid), 0)
            self.dragon_uid = ordered[(cur_idx + 1) % len(ordered)]["dragon_uid"]
        await self.render_current(interaction)

    async def _on_next_dropdown_page(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        ordered = sort_and_filter_dragons(
            dragons, sort_mode=self.sort_mode, filter_mode="all", element_filter=self.element_filter
        )
        if ordered:
            dd_pages = max(1, math.ceil(len(ordered) / CARD_DROPDOWN_PAGE_SIZE))
            next_p = (self.dropdown_page % dd_pages) + 1
            target_idx = (next_p - 1) * CARD_DROPDOWN_PAGE_SIZE
            self.dragon_uid = ordered[min(target_idx, len(ordered) - 1)]["dragon_uid"]
        await self.render_current(interaction)

    async def _on_open_list(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.mode = "list"
        self.list_page = 1
        await self.render_current(interaction)

    async def _on_back_to_card(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.mode = "card"
        await self.render_current(interaction)

    async def _on_list_prev(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.list_page = max(1, self.list_page - 1)
        await self.render_current(interaction)

    async def _on_list_next(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.list_page += 1
        await self.render_current(interaction)

    async def _on_cycle_sort(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        idx = SORT_CYCLE.index(self.sort_mode) if self.sort_mode in SORT_CYCLE else 0
        self.sort_mode = SORT_CYCLE[(idx + 1) % len(SORT_CYCLE)]
        self.list_page = 1
        await self.render_current(interaction)

    async def _on_move_habitat(self, interaction: discord.Interaction) -> None:
        from bot.views.m1_views import DragonHabitatMoveSelect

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

    async def _on_open_training(self, interaction: discord.Interaction) -> None:
        from bot.engine.skill_engine import (
            get_active_trainings,
            get_dragon_effective_skills,
            get_training_slot_capacity,
        )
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
        view = SkillTrainingView(self.bot, self.owner_id, self.username, d["dragon_uid"], dragons)
        await interaction.followup.send(
            embed=emb,
            file=self.bot.renderer.discord_file(card, "dragon_training"),
            view=view,
            ephemeral=True,
        )

    async def _on_awaken_shiny(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            res = await awaken_dragon_shiny(self.bot.db, self.bot.catalog, self.owner_id, self.dragon_uid)
            await self.render_current(
                interaction,
                note=(
                    f"✨ **Thức Tỉnh Shiny thành công cho {res['name_vi']}!** "
                    f"(+{res['bonus_pct']}% HP & ATK vĩnh viễn • `-{res['gems_spent']} 💎` | Còn `{res['new_gems_balance']:,} 💎`)"
                ),
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
