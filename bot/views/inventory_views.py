from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

import discord

from bot.engine.catalog import RARITY_META
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.empower_engine import summon_dragon_from_orbs
from bot.engine.inventory_engine import get_player_inventory_snapshot
from bot.engine.perk_rank_engine import PERK_ORDER, PERK_SPECS, get_player_perks
from bot.engine.shop_engine import SHOP_ITEMS
from bot.views.progression_views import PerkHubView, build_perk_hub_embed

if TYPE_CHECKING:
    from bot.main import DragonRealmBot

ORBS_PAGE_SIZE = 10

RARITY_ICON = {
    "H": "🟡",
    "M": "🩷",
    "L": "🟠",
    "E": "🟣",
    "VR": "🟢",
    "R": "🔵",
    "C": "⚪",
}


def _bar(cur: int, total: int, width: int = 6) -> str:
    ratio = max(0.0, min(1.0, cur / max(1, total)))
    filled = int(round(ratio * width))
    return "█" * filled + "░" * (width - filled)


def _fmt_time_short(sec: int) -> str:
    if sec <= 0:
        return "Không kích hoạt"
    d, rem = divmod(sec, 86400)
    h, rem2 = divmod(rem, 3600)
    m = rem2 // 60
    if d > 0:
        return f"còn {d} ngày {h}h"
    if h > 0:
        return f"còn {h}h {m:02d}p"
    return f"còn {max(1, m)} phút"


def build_inventory_embed(
    snap: dict[str, Any],
    tab: str = "overview",
    orbs_page: int = 1,
    orbs_filter: str = "all",
) -> tuple[discord.Embed, int, int, list[dict[str, Any]]]:
    """
    Build sleek, pro-grade Embed for any of the 4 `/tui` tabs:
    - overview: Complete bag dashboard (Resources, Special Items, Perks, Joker Orbs, Top Orbs)
    - orbs: Paginated full Species Orbs inventory with progress bars & summon readiness
    - perks: Detailed Dragon Perks (in-bag + equipped) & Joker Orbs + Happy Hour guide
    - profile: Player VIP, Alliance/Role, Infrastructure & Pity status
    Returns (embed, safe_page, total_pages, summonable_items_on_view).
    """
    uname = snap["username"]
    vip = snap["vip"]
    vip_tag = f"{vip['emoji']} VIP {vip['level']}" if vip["level"] > 0 else "▫️ Thành Viên"
    ally = snap["alliance"]
    ally_tag = f"{ally['emoji']} {ally['name_vi']} ({ally['role_emoji']} {ally['role_name']})" if ally else "Chưa vào Bang"

    # ---------------- TAB 1: TỔNG QUAN TÚI ĐỒ ----------------
    if tab == "overview":
        res = snap["resources"]
        it = snap["items"]
        pk = snap["perks"]
        jk = snap["joker_orbs"]

        emb = discord.Embed(
            title=f"🎒 TÚI ĐỒ & HÀNH TRANG — {uname}",
            description=f"{vip_tag} • {ally_tag} • 🏆 `{res['arena_elo']} ELO`",
            color=discord.Color.from_rgb(245, 158, 11),
        )

        emb.add_field(
            name="💰 Tài Nguyên",
            value=(
                f"🪙 Vàng: **`{res['gold']:,}`**\n"
                f"🍖 Trái Cây: **`{res['food']:,}`**\n"
                f"💎 Gems: **`{res['gems']:,}`**\n"
                f"⚡ Thể Lực Arena: **`{res['energy']}/{res['max_energy']}`**"
            ),
            inline=True,
        )

        pass_txt = f"✅ {_fmt_time_short(it['monthly_pass_left_sec'])}" if it["monthly_pass_left_sec"] > 0 else "⬜ Chưa có"
        sh_txt = f"🛡️ {_fmt_time_short(it['farm_shield_left_sec'])}" if it["farm_shield_left_sec"] > 0 else "⬜ Tắt"
        emb.add_field(
            name="🧰 Vật Phẩm Đặc Biệt",
            value=(
                f"✨ Lưới Hoàng Kim: **`{it['golden_nets']}`**\n"
                f"🔮 Đá Bảo Toàn Lai: **`{it['breed_stones']}`**\n"
                f"👑 Thẻ Tháng: {pass_txt}\n"
                f"🛡️ Khiên Vườn: {sh_txt}"
            ),
            inline=True,
        )

        pity_b_tag = "✨ SẴN SÀNG!" if it["pity_breed"] >= it["pity_breed_max"] else f"{it['pity_breed']}/{it['pity_breed_max']}"
        pity_g_tag = f"🌟 {it['pity_gacha']}/{it['pity_gacha_max']}" if it["pity_gacha"] >= 8 else f"{it['pity_gacha']}/{it['pity_gacha_max']}"
        dr = snap["dragons"]
        emb.add_field(
            name="🐉 Bộ Sưu Tập & Pity",
            value=(
                f"🐉 Rồng: **`{dr['total']}`** (`{dr['unique']}/{dr['catalog_size']}` loài)\n"
                f"✨ Shiny: **`{dr['shiny']}`** • 📦 Kho: **`{dr['in_storage']}`**\n"
                f"❤️ Pity Lai: `{pity_b_tag}`\n"
                f"🧰 Pity Mythic: `{pity_g_tag}`"
            ),
            inline=True,
        )

        # Dragon Perks summary
        perk_lines = []
        for pt in PERK_ORDER:
            sp = PERK_SPECS[pt]
            cnt = int(pk["bag"].get(pt, 0))
            eq = int(pk["equipped"].get(pt, 0))
            eq_txt = f" *(đang khảm {eq})*" if eq > 0 else ""
            perk_lines.append(f"{sp.emoji} {sp.name_vi.replace('Ngọc ', '')}: **`{cnt}`**{eq_txt}")
        emb.add_field(
            name=f"💎 Kho Ngọc Rồng (Trong túi: {pk['bag_total']} • Đang khảm: {pk['equipped_total']})",
            value=" • ".join(perk_lines[:2]) + "\n" + " • ".join(perk_lines[2:]),
            inline=False,
        )

        # Joker Orbs summary
        hh_tag = "🎉 **HAPPY HOUR ĐANG MỞ (dùng tới 99!)**" if snap["happy_hour"] else "📅 T2–T6 tối đa 20% • T7–CN tới 99"
        jk_parts = [f"{RARITY_ICON.get(r, '🃏')} **{r}:** `{a}`" for r, a in reversed(list(jk.items()))]
        jk_body = " • ".join(jk_parts) if jk_parts else "*Chưa có — săn tại `/bosuutap`, `/banghoi` hoặc `/shop`*"
        emb.add_field(
            name=f"🃏 Mảnh Vạn Năng — Joker Orbs (Tổng: {snap['joker_total']})",
            value=f"{jk_body}\n*{hh_tag}*",
            inline=False,
        )

        # Top Species Orbs preview
        top_orbs = snap["species_orbs"][:6]
        if top_orbs:
            orb_lines = []
            for o in top_orbs:
                ready = " ✅ **Đủ Triệu Hồi!**" if o["can_summon"] else ""
                orb_lines.append(
                    f"{RARITY_ICON.get(o['rarity'], '🔮')} `#{o['species_id']}` **{o['name_vi']}** ({o['rarity']}): "
                    f"**`{o['amount']}/{o['summon_cost']}`** mảnh{ready}"
                )
            more = len(snap["species_orbs"]) - len(top_orbs)
            if more > 0:
                orb_lines.append(f"*...và **{more} loài khác** — bấm tab **🔮 Kho Mảnh** bên dưới để xem toàn bộ!*")
            orb_val = "\n".join(orb_lines)
        else:
            orb_val = "*Chưa có Mảnh Rồng riêng loài — đi `/phoban`, đánh `/boss` hoặc `/phanra` rồng trùng!*"
        emb.add_field(
            name=f"🔮 Mảnh Rồng Theo Loài ({len(snap['species_orbs'])} loài • Tổng: {snap['species_orbs_total']:,} mảnh)",
            value=orb_val,
            inline=False,
        )
        emb.set_footer(text="Bấm các nút bên dưới để mở chi tiết Kho Mảnh, Kho Ngọc, Hồ Sơ hoặc Khảm Ngọc ngay!")
        return emb, 1, 1, [o for o in snap["species_orbs"] if o["can_summon"]]

    # ---------------- TAB 2: KHO MẢNH RỒNG (PHÂN TRANG) ----------------
    if tab == "orbs":
        all_orbs = snap["species_orbs"]
        filtered = [o for o in all_orbs if o["can_summon"]] if orbs_filter == "summonable" else all_orbs
        total_pages = max(1, math.ceil(len(filtered) / ORBS_PAGE_SIZE))
        safe_page = max(1, min(orbs_page, total_pages))
        start = (safe_page - 1) * ORBS_PAGE_SIZE
        page_items = filtered[start : start + ORBS_PAGE_SIZE]

        filter_lbl = "✅ Chỉ loài Đủ Triệu Hồi" if orbs_filter == "summonable" else "Tất cả loài đang có mảnh"
        hh_line = (
            "🎉 **Happy Hour Cuối Tuần ĐANG MỞ** (bù tối đa 99 🃏 Mảnh Vạn Năng!)"
            if snap["happy_hour"]
            else "📅 Ngày thường bù tối đa 20% 🃏 Mảnh Vạn Năng (Thứ 7–CN mở tới 99)"
        )
        header = (
            f"Tổng: **`{len(all_orbs)} loài`** (`{snap['species_orbs_total']:,}` mảnh) • "
            f"✅ Đủ triệu hồi ngay: **`{snap['summonable_count']}` loài**\n"
            f"🔍 Bộ lọc: **{filter_lbl}** • {hh_line}\n\n"
        )

        if not page_items:
            body = (
                "*Chưa có loài nào đủ mảnh triệu hồi lúc này — thử chuyển lọc về Tất cả hoặc cày thêm Mảnh Vạn Năng!*"
                if orbs_filter == "summonable"
                else "*Kho Mảnh Rồng của bạn đang trống!*"
            )
        else:
            lines = []
            for o in page_items:
                bar = _bar(o["amount"], o["summon_cost"], 6)
                icon = RARITY_ICON.get(o["rarity"], "🔮")
                if o["can_summon"] and not o["needs_joker_for_summon"]:
                    st_tag = "✅ **ĐỦ TRIỆU HỒI**"
                elif o["needs_joker_for_summon"]:
                    st_tag = f"✅ **ĐỦ (+{o['joker_needed']} 🃏)**"
                elif o["usable_joker"] > 0:
                    st_tag = f"*(+{o['usable_joker']} 🃏)*"
                else:
                    st_tag = ""
                lines.append(
                    f"{icon} `#{o['species_id']}` **{o['name_vi']}** {o['elements_emoji']} ({o['rarity']}) — "
                    f"`{bar}` **`{o['amount']}/{o['summon_cost']}`** {st_tag}"
                )
            body = "\n".join(lines)

        emb = discord.Embed(
            title=f"🔮 KHO MẢNH RỒNG CHI TIẾT — {uname}",
            description=header + body,
            color=discord.Color.purple(),
        )
        emb.set_footer(
            text=f"Trang {safe_page}/{total_pages} • Có thể chọn triệu hồi nhanh từ menu bên dưới (nếu đủ mảnh) hoặc dùng /nangsao!"
        )
        return emb, safe_page, total_pages, [o for o in all_orbs if o["can_summon"]]

    # ---------------- TAB 3: KHO NGỌC & MẢNH VẠN NĂNG ----------------
    if tab == "perks":
        pk = snap["perks"]
        jk = snap["joker_orbs"]
        emb = discord.Embed(
            title=f"💎 KHO NGỌC RỒNG & 🃏 MẢNH VẠN NĂNG — {uname}",
            description=(
                "Ngọc Rồng gắn vĩnh viễn vào 2 ô của từng con rồng (`Lv.1 = 1 viên` → `Lv.2 = +1 viên` → `Lv.3 MAX = +2 viên`). "
                "Tháo Ngọc được hoàn lại 1 viên vào túi!"
            ),
            color=discord.Color.from_rgb(168, 85, 247),
        )

        perk_blocks = []
        for pt in PERK_ORDER:
            sp = PERK_SPECS[pt]
            in_bag = int(pk["bag"].get(pt, 0))
            equipped = int(pk["equipped"].get(pt, 0))
            vals = "/".join(f"{int(round(v * 100))}%" for v in sp.values_by_level)
            perk_blocks.append(
                f"{sp.emoji} **{sp.name_vi}** — Trong túi: **`{in_bag}`** | Đang khảm: **`{equipped}`**\n"
                f"> *{sp.value_label}: `{vals}` — {sp.description_vi}*"
            )
        emb.add_field(
            name=f"💎 Chi Tiết 4 Loại Ngọc Rồng (Tổng trong túi: {pk['bag_total']})",
            value="\n".join(perk_blocks),
            inline=False,
        )

        jk_lines = []
        for rar in ("H", "M", "L", "E", "VR", "R", "C"):
            amt = int(jk.get(rar, 0))
            if amt > 0:
                rname = RARITY_META[rar]["name_vi"]
                jk_lines.append(f"{RARITY_ICON[rar]} **{rname} ({rar}):** **`{amt}`** mảnh vạn năng")
        hh_status = (
            "🎉 **HAPPY HOUR CUỐI TUẦN ĐANG MỞ:** Dùng tối đa **99 🃏 Mảnh Vạn Năng** (chỉ cần ≥1 mảnh thật)!"
            if snap["happy_hour"]
            else "📅 **Ngày thường:** Dùng tối đa **20%** chi phí mảnh. Chờ **Thứ 7 & Chủ Nhật** để mở khóa tối đa **99**!"
        )
        emb.add_field(
            name=f"🃏 Kho Mảnh Vạn Năng — Joker Orbs (Tổng: {snap['joker_total']})",
            value=("\n".join(jk_lines) if jk_lines else "*Chưa có Mảnh Vạn Năng nào trong túi.*") + f"\n\n{hh_status}",
            inline=False,
        )
        emb.set_footer(text="Bấm nút 💎 Khảm Ngọc Ngay bên dưới để gắn/nâng cấp Ngọc trực tiếp lên rồng của bạn!")
        return emb, 1, 1, []

    # ---------------- TAB 4: HỒ SƠ, VIP & HẠ TẦNG ----------------
    inf = snap["infra"]
    it = snap["items"]
    dr = snap["dragons"]
    res = snap["resources"]
    next_vip_txt = (
        f"Nạp thêm **`{vip['gems_to_next']:,} 💎`** để lên **VIP {vip['next_level']}**"
        if vip.get("next_level")
        else "👑 **ĐẠT CẤP VIP TỐI ĐA!**"
    )
    emb = discord.Embed(
        title=f"📊 HỒ SƠ NGƯỜI CHƠI & HẠ TẦNG — {uname}",
        description=f"{vip_tag} (`{vip['donated_gems']:,} 💎` tích lũy) • {next_vip_txt}\n{ally_tag}",
        color=discord.Color.teal(),
    )
    emb.add_field(
        name="🏗️ Hạ Tầng Đảo Bay",
        value=(
            f"🏝️ Số Đảo mở khóa: **`{inf['max_islands']}/5`**\n"
            f"❤️ Ô Hang Lai: **`{inf['max_breed_slots']}/2`**\n"
            f"🥚 Ô Nhà Ấp Trứng: **`{inf['max_hatch_slots']}/4`**\n"
            f"📦 Kho Rồng: **`{dr['in_storage']}/{inf.get('max_storage_slots', 50)}`**\n"
            f"🌾 Ô Trang Trại: **`{inf['farm_slots']}/6`**"
        ),
        inline=True,
    )
    emb.add_field(
        name="👑 Đặc Quyền VIP Đang Hưởng",
        value=(
            f"⏱️ Giảm thời gian chờ: **`-{int(round(vip['time_reduction'] * 100))}%`**\n"
            f"💰 Tăng Vàng & Food: **`+{int(round(vip['resource_bonus'] * 100))}%`**\n"
            f"⚡ Thể Lực Arena tối đa: **`{res['max_energy']}`**\n"
            f"🐉 Tiến độ Dragon Book: **`{dr['unique']}/{dr['catalog_size']}`** loài"
        ),
        inline=True,
    )
    emb.add_field(
        name="🎯 Bộ Đếm Bảo Hiểm (Pity) & Buff",
        value=(
            f"• **Pity Lai Tạo:** `{it['pity_breed']}/{it['pity_breed_max']}` *(đạt 10/10 chắc chắn nổ bậc cao khi lai cặp có Epic/Legendary)*\n"
            f"• **Pity Rương Mythic:** `{it['pity_gacha']}/{it['pity_gacha_max']}` *(lần thứ 10 chắc chắn nổ Mythic 100%)*\n"
            f"• **Thẻ Tháng Long Vương:** {_fmt_time_short(it['monthly_pass_left_sec'])}\n"
            f"• **Khiên Chống Trộm Vườn:** {_fmt_time_short(it['farm_shield_left_sec'])}"
        ),
        inline=False,
    )
    emb.set_footer(text="Dùng /vip để xem chi tiết mốc VIP 1→6 • /shop để mở rộng hạ tầng & mua vật phẩm!")
    return emb, 1, 1, []


class _QuickSummonSelect(discord.ui.Select):
    def __init__(self, summonable: list[dict[str, Any]]) -> None:
        options = []
        for o in summonable[:25]:
            jk_hint = f" (+{o['joker_needed']} 🃏)" if o["needs_joker_for_summon"] else ""
            options.append(
                discord.SelectOption(
                    label=f"Triệu hồi #{o['species_id']} {o['name_vi']} ({o['rarity']})"[:100],
                    value=o["species_id"],
                    emoji=RARITY_ICON.get(o["rarity"], "🥚"),
                    description=f"Dùng {o['amount']}/{o['summon_cost']} mảnh{jk_hint} + {o.get('summon_gold_cost', 10000):,} 🪙"[:100],
                )
            )
        super().__init__(placeholder="🥚 Triệu Hồi Nhanh loài đã đủ mảnh...", options=options, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: InventoryHubView = self.view
        await interaction.response.defer()
        sid = self.values[0]
        try:
            res = await summon_dragon_from_orbs(view.bot.db, view.bot.catalog, view.target_user_id, sid)
            jk_note = (
                f" *(gồm {res['real_orbs_spent']} mảnh thật + {res['joker_orbs_used']} 🃏 Vạn Năng)*"
                if res.get("joker_orbs_used", 0) > 0
                else ""
            )
            note = (
                f"🥚 Đã triệu hồi trứng **{res['name_vi']} ({res['rarity']})** "
                f"(-{res['orbs_spent']} mảnh{jk_note} • -{res['cost_gold']:,} 🪙) vào **Ô Ấp #{res['slot_index']}**!"
            )
            await view.refresh(interaction, note=note)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class InventoryHubView(discord.ui.View):
    """Pro 4-Tab Personal Inventory Hub (/tui) with pagination, filters & 1-click Perk/Summon actions."""

    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        target_user_id: int,
        snap: dict[str, Any],
        tab: str = "overview",
    ) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.target_user_id = target_user_id
        self.is_self = (owner_id == target_user_id)
        self.snap = snap
        self.tab = tab
        self.orbs_page = 1
        self.orbs_total_pages = 1
        self.orbs_filter = "all"
        self.summonable: list[dict[str, Any]] = []
        self._rebuild()

    def _rebuild(self) -> None:
        self.clear_items()
        emb, safe_page, total_pages, summonable = build_inventory_embed(
            self.snap, tab=self.tab, orbs_page=self.orbs_page, orbs_filter=self.orbs_filter
        )
        self._last_embed = emb
        self.orbs_page = safe_page
        self.orbs_total_pages = total_pages
        self.summonable = summonable

        # Row 0: 4 Main Tabs
        tabs = (
            ("overview", "Tổng Quan", "🎒"),
            ("orbs", f"Kho Mảnh ({len(self.snap['species_orbs'])})", "🔮"),
            ("perks", f"Ngọc & Vạn Năng", "💎"),
            ("profile", "Hồ Sơ & VIP", "📊"),
        )
        for key, lbl, em in tabs:
            b = discord.ui.Button(
                label=lbl,
                emoji=em,
                style=discord.ButtonStyle.primary if self.tab == key else discord.ButtonStyle.secondary,
                row=0,
            )

            async def _make_tab_cb(interaction: discord.Interaction, tkey: str = key) -> None:
                await interaction.response.defer()
                self.tab = tkey
                self.orbs_page = 1
                await self.refresh(interaction)

            b.callback = _make_tab_cb
            self.add_item(b)

        # Row 1: Contextual Controls
        if self.tab == "orbs":
            b_prev = discord.ui.Button(
                label="Trang Trước", emoji="◀️", style=discord.ButtonStyle.secondary, disabled=(self.orbs_page <= 1), row=1
            )
            b_prev.callback = self._on_prev_page
            self.add_item(b_prev)

            b_next = discord.ui.Button(
                label="Trang Sau", emoji="▶️", style=discord.ButtonStyle.secondary, disabled=(self.orbs_page >= self.orbs_total_pages), row=1
            )
            b_next.callback = self._on_next_page
            self.add_item(b_next)

            flbl = "Lọc: Tất Cả" if self.orbs_filter == "summonable" else f"Lọc: Đủ Triệu Hồi ({self.snap['summonable_count']})"
            b_flt = discord.ui.Button(
                label=flbl,
                emoji="🔍",
                style=discord.ButtonStyle.success if self.orbs_filter == "summonable" else discord.ButtonStyle.secondary,
                row=1,
            )
            b_flt.callback = self._on_toggle_filter
            self.add_item(b_flt)
        elif self.is_self:
            b_perk = discord.ui.Button(label="Khảm Ngọc Ngay", emoji="💎", style=discord.ButtonStyle.success, row=1)
            b_perk.callback = self._on_open_perks
            self.add_item(b_perk)

            b_shop = discord.ui.Button(label="Xem Shop Gems", emoji="🏪", style=discord.ButtonStyle.secondary, row=1)
            b_shop.callback = self._on_open_shop
            self.add_item(b_shop)

        b_ref = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
        b_ref.callback = self._on_refresh
        self.add_item(b_ref)

        # Row 2: Quick Summon dropdown when on Orbs tab & player owns summonable species!
        if self.tab == "orbs" and self.is_self and self.summonable:
            self.add_item(_QuickSummonSelect(self.summonable))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Túi đồ này thuộc phiên xem của người khác — hãy gõ `/tui` riêng của bạn nhé!",
                ephemeral=True,
            )
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, note: str | None = None) -> None:
        self.snap = await get_player_inventory_snapshot(self.bot.db, self.bot.catalog, self.target_user_id)
        self._rebuild()
        await interaction.edit_original_response(content=note, embed=self._last_embed, view=self)

    async def _on_prev_page(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.orbs_page = max(1, self.orbs_page - 1)
        await self.refresh(interaction)

    async def _on_next_page(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.orbs_page = min(self.orbs_total_pages, self.orbs_page + 1)
        await self.refresh(interaction)

    async def _on_toggle_filter(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.orbs_filter = "summonable" if self.orbs_filter == "all" else "all"
        self.orbs_page = 1
        await self.refresh(interaction)

    async def _on_open_perks(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        perk_bag = await get_player_perks(self.bot.db, self.owner_id)
        pview = PerkHubView(self.bot, self.owner_id, interaction.user.display_name, dragons=dragons, perk_bag=perk_bag)
        emb = build_perk_hub_embed(self.bot.catalog, interaction.user.display_name, perk_bag, pview._selected_dragon())
        await interaction.followup.send(embed=emb, view=pview, ephemeral=True)

    async def _on_open_shop(self, interaction: discord.Interaction) -> None:
        lines = [
            f"`{k}` — **{v['name_vi']}** (`💎 {v['cost_gems']} Gems`)"
            for k, v in SHOP_ITEMS.items()
        ]
        emb = discord.Embed(
            title=f"💎 Cửa Hàng Gems (Bạn có: {self.snap['resources']['gems']:,} 💎)",
            description="\n".join(lines),
            color=discord.Color.magenta(),
        )
        emb.set_footer(text="Dùng lệnh /shop mua_ma:<chọn từ gợi ý> để mua ngay!")
        await interaction.response.send_message(embed=emb, ephemeral=True)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await self.refresh(interaction)
