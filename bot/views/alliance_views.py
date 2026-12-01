from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.alliance_engine import (
    ALLIANCE_DEFS,
    ALLIANCES_BY_ID,
    CHEST_TIERS,
    MIN_PERSONAL_POINTS_FOR_CHEST,
    claim_alliance_chest,
    format_chest_tier_summary,
    get_alliance_hub_snapshot,
    join_or_switch_alliance,
)
from bot.engine.economy import ensure_player
from bot.engine.perk_rank_engine import PERK_SPECS

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _bar(cur: int, total: int, width: int = 8) -> str:
    ratio = max(0.0, min(1.0, cur / max(1, total)))
    filled = int(round(ratio * width))
    return "█" * filled + "░" * (width - filled)


def _fmt_remaining(sec: int) -> str:
    s = max(0, int(sec))
    d, rem = divmod(s, 86400)
    h, rem2 = divmod(rem, 3600)
    m = rem2 // 60
    if d > 0:
        return f"{d} ngày {h} giờ"
    return f"{h} giờ {m:02d} phút"


def build_alliance_hub_embed(username: str, snap: dict[str, Any]) -> discord.Embed:
    cyc = snap["cycle"]
    theme = cyc["theme"]
    my_aid = snap["my_alliance_id"]
    factions = snap["factions"]

    f1 = factions["solar_vanguard"]
    f2 = factions["frost_legion"]
    p1, p2 = int(f1["total_points"]), int(f2["total_points"])

    if p1 > p2:
        lead_txt = f"🔥 **Hỏa Diệm Hội** đang dẫn trước **+{p1 - p2:,} điểm**!"
    elif p2 > p1:
        lead_txt = f"❄️ **Băng Nguyệt Hội** đang dẫn trước **+{p2 - p1:,} điểm**!"
    else:
        lead_txt = "⚖️ **Hai Bang Hội đang hòa điểm kịch tính!**"

    my_line = (
        f"Bạn đang chiến đấu cho: **{ALLIANCES_BY_ID[my_aid].emoji} {ALLIANCES_BY_ID[my_aid].name_vi}**"
        if my_aid
        else "⚠️ *Bạn chưa gia nhập Bang Hội nào — hãy chọn 1 trong 2 Bang bên dưới để tích điểm Rương 3 Ngày!*"
    )

    emb = discord.Embed(
        title=f"⚔️ ĐẠI CHIẾN 2 BANG HỘI — RƯƠNG 3 NGÀY ({cyc['cycle_id']})",
        description=(
            f"**Chủ Đề Chu Kỳ Này:** {theme.emoji} **{theme.name_vi}**\n"
            f"📌 {theme.rule_vi}\n"
            f"⏳ Thời gian còn lại: **{_fmt_remaining(cyc['remaining_sec'])}**\n"
            f"🏁 {lead_txt}\n"
            f"👤 {my_line}"
        ),
        color=discord.Color.from_rgb(249, 115, 22) if p1 >= p2 else discord.Color.from_rgb(56, 189, 248),
    )

    for adef in ALLIANCE_DEFS:
        f = factions[adef.alliance_id]
        pts = int(f["total_points"])
        cur_t = f["current_tier"]
        nxt_t = f["next_tier"]
        tier_no = cur_t.tier if cur_t else 0
        if nxt_t is not None:
            prog_bar = _bar(pts, nxt_t.points_needed, width=8)
            tier_line = f"📦 **Rương Cấp {tier_no}/6** `{prog_bar}` (`{pts}/{nxt_t.points_needed}đ` → Cấp {nxt_t.tier})"
        else:
            tier_line = f"👑 **Rương MAX Cấp 6/6!** (`{pts:,}đ`)"

        top_lines = []
        for idx, m in enumerate(f["members"][:7], start=1):
            m_name = m["username"] or f"Player {m['user_id']}"
            top_lines.append(f"`{idx}.` **{m_name}** — `{int(m['pts']):,}đ`")
        mem_txt = "\n".join(top_lines) if top_lines else "*Chưa có thành viên — hãy là người tiên phong!*"

        star_me = " ⭐" if my_aid == adef.alliance_id else ""
        emb.add_field(
            name=f"{adef.emoji} {adef.name_vi}{star_me} ({f['member_count']} TV • 🏆 {f['wins']} thắng)",
            value=(
                f"*{adef.motto_vi}*\n"
                f"{tier_line}\n"
                f"🎁 Mốc hiện tại: {format_chest_tier_summary(cur_t)}\n\n"
                f"**Thành viên đóng góp:**\n{mem_txt}"
            ),
            inline=True,
        )

    claimable = snap.get("claimable_cycle")
    if claimable is not None:
        c_aid = claimable["alliance_id"]
        c_def = ALLIANCES_BY_ID[c_aid]
        win_txt = " • 🏆 **THẮNG BANG (+Quà Độc Quyền)!**" if claimable["won_rivalry"] else ""
        t_no = claimable["tier"].tier if claimable["tier"] else 0
        emb.add_field(
            name=f"🎁 RƯƠNG CHU KỲ TRƯỚC ({claimable['cycle_id']}) ĐÃ SẴN SÀNG!",
            value=(
                f"{c_def.emoji} **{c_def.name_vi}** đạt **Rương Cấp {t_no}/6**{win_txt}\n"
                f"Đóng góp của bạn: `{claimable['personal_points']}đ` → Bấm nút **🎁 Nhận Rương Chu Kỳ Trước** bên dưới!"
            ),
            inline=False,
        )

    t6 = CHEST_TIERS[-1]
    emb.add_field(
        name="🏆 Cơ Chế Cạnh Tranh 2 Bang & Phần Thưởng (0 Gems — 100% Fairplay!)",
        value=(
            f"• **Đóng góp tối thiểu:** `{MIN_PERSONAL_POINTS_FOR_CHEST} điểm`/chu kỳ để mở Rương Bang Hội (chống ăn ké).\n"
            f"• **Rương Cấp 6 ({t6.points_needed}đ):** `+{t6.gold:,} 🪙`, `+{t6.food:,} 🍖`, `+35 🃏(L)`, `+20 🃏(M)`, `+1 🔥Ngọc Phượng`, `+1 ⚔️Ngọc Công`.\n"
            f"• **🏆 Quà Thắng Bang (Bang nhiều điểm hơn sau 3 ngày):** mỗi thành viên đóng góp ≥10đ nhận THÊM `+10,000 🪙`, `+5,000 🍖`, `+15 🃏(L)` & `+1 🔥Ngọc Phượng Hoàng`!\n"
            f"• **⚖️ Luật Cân Bằng:** 2 bang không lệch quá 1 người & đổi bang chờ **7 ngày** (chống nhảy kèo cuối kỳ)."
        ),
        inline=False,
    )
    emb.set_footer(text=f"{username} • Bất kỳ ai cũng có thể bấm nút bên dưới để chọn Bang, nhận Rương hoặc làm mới bảng điểm!")
    return emb


class AllianceHubView(discord.ui.View):
    """Shared 2-Alliance Rivalry Board — any member can join a faction, claim their chest, or refresh!"""

    def __init__(self, bot: "DragonRealmBot", snap: dict[str, Any]) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self._sync_buttons(snap)

    def _sync_buttons(self, snap: dict[str, Any]) -> None:
        f1 = snap["factions"]["solar_vanguard"]["member_count"]
        f2 = snap["factions"]["frost_legion"]["member_count"]
        self.btn_join_solar.label = f"Vào Hỏa Diệm Hội ({f1})"
        self.btn_join_frost.label = f"Vào Băng Nguyệt Hội ({f2})"

    async def _refresh_board(self, interaction: discord.Interaction) -> None:
        snap = await get_alliance_hub_snapshot(self.bot.db, interaction.user.id)
        self._sync_buttons(snap)
        emb = build_alliance_hub_embed(interaction.user.display_name, snap)
        try:
            await interaction.message.edit(embed=emb, view=self)
        except Exception:
            pass

    async def _do_join(self, interaction: discord.Interaction, alliance_id: str) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            res = await join_or_switch_alliance(self.bot.db, interaction.user.id, alliance_id)
            verb = "chuyển sang" if res["switched"] else "gia nhập"
            await self._refresh_board(interaction)
            await interaction.followup.send(
                f"🎉 Chúc mừng **{interaction.user.display_name}** đã {verb} {res['emoji']} **{res['name_vi']}**! "
                "Mọi hoạt động đúng chủ đề chu kỳ sẽ tự động cộng điểm cho Bang của bạn!",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Vào Hỏa Diệm Hội", emoji="🔥", style=discord.ButtonStyle.danger, row=0)
    async def btn_join_solar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_join(interaction, "solar_vanguard")

    @discord.ui.button(label="Vào Băng Nguyệt Hội", emoji="❄️", style=discord.ButtonStyle.primary, row=0)
    async def btn_join_frost(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_join(interaction, "frost_legion")

    @discord.ui.button(label="Nhận Rương Chu Kỳ Trước", emoji="🎁", style=discord.ButtonStyle.success, row=1)
    async def btn_claim_chest(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            res = await claim_alliance_chest(self.bot.db, interaction.user.id)
            j_txt = ", ".join(f"+{a} 🃏({r})" for r, a in res["joker_rewards"].items())
            p_txt = ", ".join(f"+{a} {PERK_SPECS[p].emoji}{PERK_SPECS[p].name_vi}" for p, a in res["perk_rewards"].items())
            win_tag = "\n🏆 **ĐÃ CỘNG THÊM QUÀ THẮNG BANG!**" if res["won_rivalry"] else ""
            parts = [f"**+{res['gold_reward']:,} 🪙**", f"**+{res['food_reward']:,} 🍖**"]
            if j_txt:
                parts.append(f"**{j_txt}**")
            if p_txt:
                parts.append(f"**{p_txt}**")
            await self._refresh_board(interaction)
            await interaction.followup.send(
                f"🎁 **Mở Rương Bang Hội ({res['cycle_id']}) — {res['alliance_emoji']} {res['alliance_name']} (Cấp {res['tier']}/6)!**{win_tag}\n"
                f"Phần thưởng: {' • '.join(parts)}",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Làm Mới Bảng Điểm", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        await self._refresh_board(interaction)
