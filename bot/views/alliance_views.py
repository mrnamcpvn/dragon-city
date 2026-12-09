from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.alliance_engine import (
    ALLIANCE_DEFS,
    ALLIANCES_BY_ID,
    CHEST_TIERS,
    MIN_PERSONAL_POINTS_FOR_CHEST,
    MVP_BONUS_FOOD,
    MVP_BONUS_GOLD,
    MVP_BONUS_JOKER,
    VICTORY_BONUS_FOOD,
    VICTORY_BONUS_GOLD,
    VICTORY_BONUS_JOKER,
    VICTORY_BONUS_PERKS,
    claim_alliance_chest,
    format_chest_tier_summary,
    get_alliance_hub_snapshot,
    join_or_switch_alliance,
)
from bot.engine.alliance_roles import (
    ROLE_LADDER,
    ROLE_SPECS,
    ensure_alliance_leaders,
    get_alliance_room_snapshot,
    kick_alliance_member,
    leave_alliance,
    set_member_role,
    update_alliance_notice,
)
from bot.engine.economy import InsufficientFundsError, ensure_player
from bot.engine.guild_boss_engine import GUILD_BOSS_SUMMON_ENERGY, fight_guild_boss_auto
from bot.engine.guild_mine_engine import claim_guild_mine_yields
from bot.engine.guild_tech_engine import donate_to_guild
from bot.engine.perk_rank_engine import PERK_SPECS

if TYPE_CHECKING:
    from bot.main import DragonRealmBot

FACTION_COLORS: dict[str, discord.Color] = {
    "solar_vanguard": discord.Color.from_rgb(249, 115, 22),  # Đỏ Cam Rực Lửa
    "frost_legion": discord.Color.from_rgb(56, 189, 248),    # Xanh Băng Nguyệt
}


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


def build_alliance_room_embed(username: str, room: dict[str, Any]) -> discord.Embed:
    """Dedicated guild room embed for a single Alliance with Level/XP, Notice, & full Role Hierarchy."""
    adef = room["spec"]
    aid = room["alliance_id"]
    cyc = room["cycle"]
    theme = cyc["theme"]

    lv = room["level"]
    xp = room["total_xp"]
    nxt_xp = room["next_level_xp"]
    xp_txt = f"`{_bar(xp, nxt_xp, 6)}` `{xp:,}/{nxt_xp:,} XP`" if nxt_xp else f"`MAX Lv.10` (`{xp:,} XP`)"

    my_pts = int(room["cycle_points"])
    rival_pts = int(room["rival_points"])
    rival_def = room["rival_spec"]
    if my_pts > rival_pts:
        vs_txt = f"📈 Đang dẫn trước {rival_def.emoji} {rival_def.name_vi} **+{my_pts - rival_pts:,}đ**"
    elif rival_pts > my_pts:
        vs_txt = f"📉 Kém {rival_def.emoji} {rival_def.name_vi} **-{rival_pts - my_pts:,}đ** — anh em tăng tốc!"
    else:
        vs_txt = f"⚖️ Đang hòa điểm với {rival_def.emoji} {rival_def.name_vi} (`{my_pts:,}đ`)"

    viewer_role = room.get("viewer_role")
    role_badge = (
        f"Chức vụ của bạn: **{ROLE_SPECS[viewer_role].emoji} {ROLE_SPECS[viewer_role].name_vi}**"
        if viewer_role
        else (
            "*(Bạn đang xem phòng Bang đối thủ)*"
            if room.get("viewer_alliance_id")
            else "*(Bạn chưa gia nhập Bang nào — bấm nút Gia Nhập bên dưới!)*"
        )
    )

    emb = discord.Embed(
        title=f"{adef.emoji} ĐẠI BẢN DOANH — {adef.name_vi.upper()} (Lv.{lv})",
        description=(
            f"📢 **Thông Báo Bang:** *\"{room['notice_vi']}\"*\n\n"
            f"🏛️ **Cấp Bang:** `Lv.{lv}` {xp_txt}\n"
            f"🏆 **Chiến Tích:** `{room['wins']}` lần thắng Đại Chiến • 💪 **Tổng Lực Chiến:** `{room['total_guild_cp']:,} CP`\n"
            f"👤 {role_badge}"
        ),
        color=FACTION_COLORS.get(aid, discord.Color.gold()),
    )

    # Structured Role Hierarchy: Bang Chủ -> Bang Phó -> Trưởng Lão -> Thành Viên
    by_role: dict[str, list[dict[str, Any]]] = {"leader": [], "co_leader": [], "elder": [], "member": []}
    for m in room["members"]:
        by_role.setdefault(m["role"], []).append(m)

    def _fmt_member(m: dict[str, Any]) -> str:
        return (
            f"**{m['username']}** — `{m['cycle_points']:,}đ` kỳ này "
            f"*(Tổng: {m['lifetime_points']:,}đ • 💪 {m['top3_cp']:,} CP)*"
        )

    leader_lines = [_fmt_member(m) for m in by_role["leader"]] or ["*Chưa có Bang Chủ*"]
    co_lines = [_fmt_member(m) for m in by_role["co_leader"]] or ["*Chưa bổ nhiệm (tối đa 2)*"]
    elder_lines = [_fmt_member(m) for m in by_role["elder"]] or ["*Chưa bổ nhiệm (tối đa 2)*"]
    mem_lines = [f"• {_fmt_member(m)}" for m in by_role["member"]] or ["*Chưa có thành viên thường*"]

    roster_block = (
        f"👑 **Bang Chủ (1/1):**\n" + "\n".join(f"• {x}" for x in leader_lines) + "\n\n"
        f"⚔️ **Bang Phó ({len(by_role['co_leader'])}/2):**\n" + "\n".join(f"• {x}" for x in co_lines) + "\n\n"
        f"🛡️ **Trưởng Lão ({len(by_role['elder'])}/2):**\n" + "\n".join(f"• {x}" for x in elder_lines) + "\n\n"
        f"🐉 **Thành Viên ({len(by_role['member'])}):**\n" + "\n".join(mem_lines)
    )
    emb.add_field(
        name=f"👥 Cơ Cấu Nhân Sự Bang ({room['member_count']} thành viên)",
        value=roster_block[:1020],
        inline=False,
    )

    cur_t = room["current_tier"]
    nxt_t = room["next_tier"]
    tier_no = cur_t.tier if cur_t else 0
    if nxt_t is not None:
        chest_prog = f"📦 **Rương Cấp {tier_no}/6** `{_bar(my_pts, nxt_t.points_needed, 8)}` (`{my_pts}/{nxt_t.points_needed}đ` → Cấp {nxt_t.tier})"
    else:
        chest_prog = f"👑 **Rương MAX Cấp 6/6!** (`{my_pts:,}đ`)"

    emb.add_field(
        name=f"{theme.emoji} Rương 3 Ngày ({cyc['cycle_id']}) — {theme.name_vi}",
        value=(
            f"📌 {theme.rule_vi}\n"
            f"⏳ Còn lại: **{_fmt_remaining(cyc['remaining_sec'])}** • {vs_txt}\n"
            f"{chest_prog}\n"
            f"🎁 Mốc hiện tại: {format_chest_tier_summary(cur_t)}"
        ),
        inline=False,
    )

    sk = room.get("skill_levels") or {}
    binfo = room.get("boss_info") or {"tier": 1, "status": "IDLE", "current_hp": 180000, "max_hp": 180000}
    b_stat_vi = (
        f"🔥 Đang xuất hiện ({binfo['current_hp']:,}/{binfo['max_hp']:,} HP)"
        if binfo["status"] == "ACTIVE"
        else ("🏆 Đã hạ đợt này" if binfo["status"] == "DEFEATED" else "💤 Chờ triệu hồi")
    )
    aura_note = " • ✨ **Hào Quang +10% Mỏ**" if room.get("boss_aura_active") else ""
    emb.add_field(
        name="🏛️ Hệ Thống Bang Hội Mở Rộng (Chi tiết tại /web → Bang Hội)",
        value=(
            f"💰 **Quỹ Bang:** `{int(room.get('guild_fund', 0)):,}` • ⛏️ **Mỏ đang giữ:** `{int(room.get('owned_mines', 0))}/3`{aura_note}\n"
            f"🐉 **Thần Thú Tầng {binfo['tier']}:** {b_stat_vi} • ⚡ NL: `{int(room.get('boss_energy', 0))}/{GUILD_BOSS_SUMMON_ENERGY}`\n"
            f"⚡ **Kỹ Năng:** ⚔️ATK `Lv.{sk.get('atk', 0)}` • ❤️HP `Lv.{sk.get('hp', 0)}` • 🛡️DEF `Lv.{sk.get('def', 0)}` • "
            f"⚡SPD `Lv.{sk.get('spd', 0)}` • 🎯Boss `Lv.{sk.get('boss_crit', 0)}` • 💰Kinh Tế `Lv.{sk.get('economy', 0)}`"
        ),
        inline=False,
    )
    emb.set_footer(
        text=f"{username} • Dùng /web → Bang Hội để Công Mỏ 3v3, đánh Thần Thú TCG 8 hiệp, nâng Kỹ Năng & mua Tiệm Bang!"
    )
    return emb


def build_alliance_hub_embed(username: str, snap: dict[str, Any]) -> discord.Embed:
    """Head-to-Head 2-Alliance Rivalry & 3-Day Chest Overview embed."""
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
        else "⚠️ *Bạn chưa gia nhập Bang Hội nào — hãy chọn 1 trong 2 Bang bên dưới!*"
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
        color=FACTION_COLORS["solar_vanguard"] if p1 >= p2 else FACTION_COLORS["frost_legion"],
    )

    for adef in ALLIANCE_DEFS:
        f = factions[adef.alliance_id]
        pts = int(f["total_points"])
        cur_t = f["current_tier"]
        nxt_t = f["next_tier"]
        tier_no = cur_t.tier if cur_t else 0
        if nxt_t is not None:
            tier_line = f"📦 **Rương Cấp {tier_no}/6** `{_bar(pts, nxt_t.points_needed, 7)}` (`{pts}/{nxt_t.points_needed}đ`)"
        else:
            tier_line = f"👑 **Rương MAX Cấp 6/6!** (`{pts:,}đ`)"

        top_lines = [
            f"`{idx}.` **{m['username'] or m['user_id']}** — `{int(m['pts']):,}đ`"
            for idx, m in enumerate(f["members"][:7], start=1)
        ]
        mem_txt = "\n".join(top_lines) if top_lines else "*Chưa có thành viên*"
        star_me = " ⭐" if my_aid == adef.alliance_id else ""
        emb.add_field(
            name=f"{adef.emoji} {adef.name_vi}{star_me} ({f['member_count']} TV • 🏆 {f['wins']})",
            value=f"{tier_line}\n\n**Top Đóng Góp:**\n{mem_txt}",
            inline=True,
        )

    claimable = snap.get("claimable_cycle")
    if claimable is not None:
        c_def = ALLIANCES_BY_ID[claimable["alliance_id"]]
        win_txt = " • 🏆 **THẮNG BANG (+Quà Độc Quyền)!**" if claimable["won_rivalry"] else ""
        mvp_txt = " • 👑 **MVP TOP 1 BANG THẮNG!**" if claimable.get("is_mvp") else ""
        t_no = claimable["tier"].tier if claimable["tier"] else 0
        emb.add_field(
            name=f"🎁 RƯƠNG CHU KỲ TRƯỚC ({claimable['cycle_id']}) ĐÃ SẴN SÀNG!",
            value=f"{c_def.emoji} **{c_def.name_vi}** đạt **Rương Cấp {t_no}/6**{win_txt}{mvp_txt} → Bấm **🎁 Nhận Rương Chu Kỳ Trước**!",
            inline=False,
        )

    t6 = CHEST_TIERS[-1]
    vj_txt = ", ".join(f"`+{a} 🃏({r})`" for r, a in VICTORY_BONUS_JOKER)
    vp_txt = ", ".join(f"`+{a} {PERK_SPECS[p].emoji}{PERK_SPECS[p].name_vi}`" for p, a in VICTORY_BONUS_PERKS)
    mj_txt = ", ".join(f"`+{a} 🃏({r})`" for r, a in MVP_BONUS_JOKER)
    emb.add_field(
        name="🏆 Luật Đại Chiến & Phần Thưởng (0 Gems — 100% Fairplay!)",
        value=(
            f"• **Chống ăn ké:** đóng góp tối thiểu **`{MIN_PERSONAL_POINTS_FOR_CHEST:,} điểm`** / chu kỳ để mở Rương.\n"
            f"• **Rương Cấp 6 ({t6.points_needed}đ):** `+{t6.gold:,} 🪙`, `+{t6.food:,} 🍖`, `+35 🃏(L)`, `+20 🃏(M)`, `+1 🔥Phượng`, `+1 ⚔️Công`.\n"
            f"• **🏆 Quà Thắng Bang:** thêm `+{VICTORY_BONUS_GOLD:,} 🪙`, `+{VICTORY_BONUS_FOOD:,} 🍖`, {vj_txt}, {vp_txt}!\n"
            f"• **👑 Quà MVP Bang Thắng (Top 1 đóng góp):** thưởng riêng thêm `+{MVP_BONUS_GOLD:,} 🪙`, `+{MVP_BONUS_FOOD:,} 🍖`, {mj_txt}!\n"
            f"• **⚖️ Luật Cân Bằng:** 2 bang lệch tối đa **1 người** & đổi bang chờ **7 ngày**."
        ),
        inline=False,
    )
    emb.set_footer(text=f"{username} • Bấm nút từng Bang bên dưới để vào Đại Bản Doanh riêng xem Bang Chủ, Bang Phó & Trưởng Lão!")
    return emb


class AllianceNoticeModal(discord.ui.Modal, title="📝 Sửa Thông Báo / Khẩu Hiệu Bang"):
    notice_input = discord.ui.TextInput(
        label="Thông Báo / Khẩu Hiệu Bang (tối đa 160 ký tự)",
        style=discord.TextStyle.paragraph,
        placeholder="VD: Anh em tập trung đánh Arena lấy Rương Cấp 6 tuần này nhé!",
        max_length=160,
        required=True,
    )

    def __init__(self, bot: "DragonRealmBot", parent_view: "AllianceManageView", current_notice: str) -> None:
        super().__init__()
        self.bot = bot
        self.parent_view = parent_view
        self.notice_input.default = current_notice[:160]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            res = await update_alliance_notice(self.bot.db, interaction.user.id, str(self.notice_input.value))
            await interaction.followup.send(
                f"✅ Đã cập nhật Thông Báo của {res['alliance_emoji']} **{res['alliance_name']}**:\n> *\"{res['notice_vi']}\"*",
                ephemeral=True,
            )
            await self.parent_view.refresh_manage(interaction)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class _ManageMemberSelect(discord.ui.Select):
    def __init__(self, members: list[dict[str, Any]], actor_id: int, selected_uid: int | None) -> None:
        options = []
        for m in members[:25]:
            rs = m["role_spec"]
            me_tag = " (Bạn)" if m["user_id"] == actor_id else ""
            options.append(
                discord.SelectOption(
                    label=f"{m['username']}{me_tag} — {rs.name_vi}"[:100],
                    value=str(m["user_id"]),
                    emoji=rs.emoji,
                    description=f"Kỳ này: {m['cycle_points']}đ • Tổng: {m['lifetime_points']}đ • CP: {m['top3_cp']:,}"[:100],
                    default=(m["user_id"] == selected_uid),
                )
            )
        super().__init__(placeholder="Chọn thành viên trong Bang để bổ nhiệm / giáng chức...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: AllianceManageView = self.view
        view.selected_target_id = int(self.values[0])
        await view.refresh_manage(interaction)


class AllianceManageView(discord.ui.View):
    """Ephemeral Guild Management Console for Bang Chủ & Bang Phó (and Leave button for members)."""

    def __init__(self, bot: "DragonRealmBot", owner_id: int, room: dict[str, Any], selected_target_id: int | None = None) -> None:
        super().__init__(timeout=180.0)
        self.bot = bot
        self.owner_id = owner_id
        self.room = room
        others = [m["user_id"] for m in room["members"] if m["user_id"] != owner_id]
        self.selected_target_id = selected_target_id or (others[0] if others else owner_id)
        self._rebuild()

    def _target_member(self) -> dict[str, Any] | None:
        for m in self.room["members"]:
            if m["user_id"] == self.selected_target_id:
                return m
        return self.room["members"][0] if self.room["members"] else None

    def _build_embed(self) -> discord.Embed:
        adef = self.room["spec"]
        my_role = self.room.get("viewer_role") or "member"
        rs = ROLE_SPECS[my_role]
        tgt = self._target_member()
        tgt_txt = (
            f"🎯 Đang chọn: **{tgt['role_spec'].emoji} {tgt['username']}** (`{tgt['role_spec'].name_vi}`)"
            if tgt
            else "Chưa có thành viên nào."
        )
        perm_txt = (
            "👑 **Quyền Bang Chủ:** Thăng/Giáng mọi chức vụ (`Bang Phó`, `Trưởng Lão`, `Thành Viên`), Nhường Ngôi, Sửa Thông Báo & **👢 Kick Khỏi Bang** mọi cấp dưới."
            if my_role == "leader"
            else (
                "⚔️ **Quyền Bang Phó:** Thăng/Giáng **Trưởng Lão ↔ Thành Viên**, Sửa Thông Báo & **👢 Kick Khỏi Bang** Trưởng Lão / Thành Viên."
                if my_role == "co_leader"
                else "ℹ️ Bạn đang giữ chức **" + rs.name_vi + "** (chỉ Bang Chủ / Bang Phó được quản lý chức vụ & kick; bạn vẫn có thể tự Rời Bang bên dưới)."
            )
        )
        return discord.Embed(
            title=f"⚙️ QUẢN LÝ BANG — {adef.emoji} {adef.name_vi}",
            description=f"{perm_txt}\n\n📢 Thông báo hiện tại: *\"{self.room['notice_vi']}\"*\n{tgt_txt}",
            color=FACTION_COLORS.get(self.room["alliance_id"], discord.Color.gold()),
        )

    def _rebuild(self) -> None:
        self.clear_items()
        my_role = self.room.get("viewer_role") or "member"
        is_leader = my_role == "leader"
        can_manage = my_role in ("leader", "co_leader")
        tgt = self._target_member()
        valid_target = tgt is not None and tgt["user_id"] != self.owner_id

        if self.room["members"]:
            self.add_item(_ManageMemberSelect(self.room["members"], self.owner_id, self.selected_target_id))

        if can_manage:
            b_prom = discord.ui.Button(
                label="Thăng Chức", emoji="⬆️", style=discord.ButtonStyle.success, disabled=(not valid_target), row=1
            )
            b_prom.callback = self._on_promote
            self.add_item(b_prom)

            b_dem = discord.ui.Button(
                label="Giáng Chức", emoji="⬇️", style=discord.ButtonStyle.secondary, disabled=(not valid_target), row=1
            )
            b_dem.callback = self._on_demote
            self.add_item(b_dem)

            b_notice = discord.ui.Button(label="Sửa Thông Báo", emoji="📝", style=discord.ButtonStyle.primary, row=1)
            b_notice.callback = self._on_edit_notice
            self.add_item(b_notice)

            if is_leader:
                b_tr = discord.ui.Button(
                    label="Nhường Ngôi Bang Chủ", emoji="👑", style=discord.ButtonStyle.danger, disabled=(not valid_target), row=2
                )
                b_tr.callback = self._on_transfer_leader
                self.add_item(b_tr)

            b_kick = discord.ui.Button(
                label="Kick Khỏi Bang", emoji="👢", style=discord.ButtonStyle.danger, disabled=(not valid_target), row=2
            )
            b_kick.callback = self._on_kick
            self.add_item(b_kick)

        b_leave = discord.ui.Button(label="Rời Bang Này", emoji="🚪", style=discord.ButtonStyle.secondary, row=2)
        b_leave.callback = self._on_leave
        self.add_item(b_leave)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id

    async def refresh_manage(self, interaction: discord.Interaction, note: str | None = None) -> None:
        self.room = await get_alliance_room_snapshot(
            self.bot.db, self.bot.catalog, self.room["alliance_id"], self.owner_id
        )
        self._rebuild()
        emb = self._build_embed()
        if interaction.response.is_done():
            await interaction.edit_original_response(content=note, embed=emb, view=self)
        else:
            await interaction.response.edit_message(content=note, embed=emb, view=self)

    async def _on_promote(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        tgt = self._target_member()
        if not tgt:
            return
        idx = ROLE_LADDER.index(tgt["role"])
        max_idx = 2 if self.room.get("viewer_role") == "leader" else 1  # leader->co_leader(2), co_leader->elder(1)
        if idx >= max_idx:
            await interaction.followup.send(
                "⚠️ Thành viên này đã đạt chức vụ cao nhất bạn có thể thăng (muốn nhường Bang Chủ hãy bấm **👑 Nhường Ngôi**)!",
                ephemeral=True,
            )
            return
        nxt_role = ROLE_LADDER[idx + 1]
        try:
            res = await set_member_role(self.bot.db, self.owner_id, tgt["user_id"], nxt_role)
            rs = ROLE_SPECS[nxt_role]
            await self.refresh_manage(interaction, note=f"✅ Đã bổ nhiệm **{res['target_name']}** lên chức {rs.emoji} **{rs.name_vi}**!")
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_demote(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        tgt = self._target_member()
        if not tgt:
            return
        idx = ROLE_LADDER.index(tgt["role"])
        if idx <= 0:
            await interaction.followup.send("⚠️ Thành viên này đã ở cấp thấp nhất (**🐉 Thành Viên**).", ephemeral=True)
            return
        prev_role = ROLE_LADDER[idx - 1]
        try:
            res = await set_member_role(self.bot.db, self.owner_id, tgt["user_id"], prev_role)
            rs = ROLE_SPECS[prev_role]
            await self.refresh_manage(interaction, note=f"⬇️ Đã điều chỉnh **{res['target_name']}** về chức {rs.emoji} **{rs.name_vi}**.")
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_transfer_leader(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        tgt = self._target_member()
        if not tgt:
            return
        try:
            res = await set_member_role(self.bot.db, self.owner_id, tgt["user_id"], "leader")
            await self.refresh_manage(
                interaction,
                note=f"👑 Đã chính thức **Nhường Ngôi Bang Chủ** cho **{res['target_name']}**! Bạn chuyển sang chức **⚔️ Bang Phó**.",
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_edit_notice(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(AllianceNoticeModal(self.bot, self, self.room["notice_vi"]))

    async def _on_kick(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        tgt = self._target_member()
        if not tgt:
            return
        try:
            res = await kick_alliance_member(self.bot.db, self.owner_id, tgt["user_id"])
            # Advance selection to the next remaining member (avoid snapping back onto self)
            remaining = [m["user_id"] for m in self.room["members"] if m["user_id"] not in (self.owner_id, tgt["user_id"])]
            self.selected_target_id = remaining[0] if remaining else self.owner_id
            await self.refresh_manage(
                interaction,
                note=(
                    f"👢 Đã kick **{res['target_name']}** khỏi {res['alliance_emoji']} **{res['alliance_name']}** "
                    f"(bị chặn vào lại bang này trong **{res['rejoin_cooldown_hours']} giờ**)."
                ),
            )
            # Post a clear public announcement in the channel so the kicked member & guild are notified
            if interaction.channel is not None:
                try:
                    actor_rs = ROLE_SPECS[res["actor_role"]]
                    await interaction.channel.send(
                        f"👢 {actor_rs.emoji} **{actor_rs.name_vi} {interaction.user.display_name}** đã kick "
                        f"<@{res['target_id']}> (**{res['target_name']}**) khỏi {res['alliance_emoji']} **{res['alliance_name']}**!"
                    )
                except Exception:
                    pass
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_leave(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            res = await leave_alliance(self.bot.db, self.owner_id)
            extra = " (Ngôi Bang Chủ đã tự động bàn giao cho người kế nhiệm cao nhất trong Bang!)" if res["was_leader"] else ""
            await interaction.edit_original_response(
                content=f"🚪 Bạn đã rời khỏi {res['alliance_emoji']} **{res['alliance_name']}**{extra}. Gõ `/banghoi` để xem lại bảng 2 Bang!",
                embed=None,
                view=None,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class AllianceHubView(discord.ui.View):
    """Multi-tab 2-Alliance Hub: Private Room for Solar, Private Room for Frost, 2-Faction War Board & Manage Console!"""

    def __init__(self, bot: "DragonRealmBot", snap: dict[str, Any], initial_tab: str = "war") -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.active_tab = initial_tab  # 'solar_vanguard' | 'frost_legion' | 'war'
        self._sync_buttons(snap)

    def _sync_buttons(self, snap: dict[str, Any]) -> None:
        f1 = snap["factions"]["solar_vanguard"]["member_count"]
        f2 = snap["factions"]["frost_legion"]["member_count"]
        self.btn_tab_solar.label = f"Hỏa Diệm Hội ({f1})"
        self.btn_tab_solar.style = (
            discord.ButtonStyle.danger if self.active_tab == "solar_vanguard" else discord.ButtonStyle.secondary
        )
        self.btn_tab_frost.label = f"Băng Nguyệt Hội ({f2})"
        self.btn_tab_frost.style = (
            discord.ButtonStyle.primary if self.active_tab == "frost_legion" else discord.ButtonStyle.secondary
        )
        self.btn_tab_war.style = (
            discord.ButtonStyle.success if self.active_tab == "war" else discord.ButtonStyle.secondary
        )

    async def _render_current(self, interaction: discord.Interaction) -> None:
        await ensure_alliance_leaders(self.bot.db)
        snap = await get_alliance_hub_snapshot(self.bot.db, interaction.user.id)
        self._sync_buttons(snap)
        if self.active_tab in ("solar_vanguard", "frost_legion"):
            room = await get_alliance_room_snapshot(
                self.bot.db, self.bot.catalog, self.active_tab, interaction.user.id
            )
            emb = build_alliance_room_embed(interaction.user.display_name, room)
        else:
            emb = build_alliance_hub_embed(interaction.user.display_name, snap)
        await interaction.edit_original_response(embed=emb, view=self)

    # Row 0: Room Switchers (Each Alliance gets its OWN dedicated room + War Overview!)
    @discord.ui.button(label="Hỏa Diệm Hội", emoji="🔥", style=discord.ButtonStyle.danger, row=0)
    async def btn_tab_solar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        self.active_tab = "solar_vanguard"
        await self._render_current(interaction)

    @discord.ui.button(label="Băng Nguyệt Hội", emoji="❄️", style=discord.ButtonStyle.primary, row=0)
    async def btn_tab_frost(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        self.active_tab = "frost_legion"
        await self._render_current(interaction)

    @discord.ui.button(label="Đại Chiến 2 Bang", emoji="⚔️", style=discord.ButtonStyle.secondary, row=0)
    async def btn_tab_war(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        self.active_tab = "war"
        await self._render_current(interaction)

    @discord.ui.button(label="Quản Lý Bang", emoji="⚙️", style=discord.ButtonStyle.secondary, row=0)
    async def btn_manage(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        await ensure_alliance_leaders(self.bot.db)
        snap = await get_alliance_hub_snapshot(self.bot.db, interaction.user.id)
        my_aid = snap["my_alliance_id"]
        if not my_aid:
            await interaction.followup.send(
                "⚠️ Bạn chưa gia nhập Bang Hội nào! Hãy bấm **🔥 Gia Nhập Hỏa Diệm** hoặc **❄️ Gia Nhập Băng Nguyệt** trước nhé.",
                ephemeral=True,
            )
            return
        room = await get_alliance_room_snapshot(self.bot.db, self.bot.catalog, my_aid, interaction.user.id)
        mview = AllianceManageView(self.bot, interaction.user.id, room)
        await interaction.followup.send(embed=mview._build_embed(), view=mview, ephemeral=True)

    # Row 1: Join / Claim Chest / Refresh
    async def _do_join(self, interaction: discord.Interaction, alliance_id: str) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            res = await join_or_switch_alliance(self.bot.db, interaction.user.id, alliance_id)
            await ensure_alliance_leaders(self.bot.db)
            verb = "chuyển sang" if res["switched"] else "gia nhập"
            role_note = " — bạn trở thành **👑 Bang Chủ Sáng Lập**!" if res.get("assigned_role") == "leader" else ""
            self.active_tab = alliance_id
            try:
                snap = await get_alliance_hub_snapshot(self.bot.db, interaction.user.id)
                self._sync_buttons(snap)
                room = await get_alliance_room_snapshot(self.bot.db, self.bot.catalog, alliance_id, interaction.user.id)
                await interaction.message.edit(embed=build_alliance_room_embed(interaction.user.display_name, room), view=self)
            except Exception:
                pass
            await interaction.followup.send(
                f"🎉 Chúc mừng **{interaction.user.display_name}** đã {verb} {res['emoji']} **{res['name_vi']}**{role_note}",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Gia Nhập Hỏa Diệm", emoji="🔥", style=discord.ButtonStyle.danger, row=1)
    async def btn_join_solar(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._do_join(interaction, "solar_vanguard")

    @discord.ui.button(label="Gia Nhập Băng Nguyệt", emoji="❄️", style=discord.ButtonStyle.primary, row=1)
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
            mvp_tag = "\n👑 **MVP TOP 1 BANG THẮNG — ĐÃ CỘNG THƯỞNG MVP!**" if res.get("is_mvp") else ""
            parts = [f"**+{res['gold_reward']:,} 🪙**", f"**+{res['food_reward']:,} 🍖**"]
            if j_txt:
                parts.append(f"**{j_txt}**")
            if p_txt:
                parts.append(f"**{p_txt}**")
            await interaction.followup.send(
                f"🎁 **Mở Rương Bang Hội ({res['cycle_id']}) — {res['alliance_emoji']} {res['alliance_name']} (Cấp {res['tier']}/6)!**{win_tag}{mvp_tag}\n"
                f"Phần thưởng: {' • '.join(parts)}",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        await self._render_current(interaction)

    # Row 2: Guild Expansion Quick Actions (Donate, Harvest Mines, Quick Guild Boss)
    @discord.ui.button(label="Cống Hiến Vàng (50k)", emoji="🪙", style=discord.ButtonStyle.primary, row=2)
    async def btn_donate_gold(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            res = await donate_to_guild(self.bot.db, interaction.user.id, currency="gold")
            await interaction.followup.send(
                f"🏛️ Cống hiến **50,000 🪙** thành công! **+{res['fund_added']} Quỹ Bang** • "
                f"**+{res['coins_gained']} Xu Bang** • **+{res['xp_added']} XP** • **+{res['boss_energy_added']} NL Thần Thú** "
                f"*(còn {res['donations_left']}/5 lượt hôm nay)*",
                ephemeral=True,
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Cống Hiến Food (20k)", emoji="🍖", style=discord.ButtonStyle.primary, row=2)
    async def btn_donate_food(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            res = await donate_to_guild(self.bot.db, interaction.user.id, currency="food")
            await interaction.followup.send(
                f"🏛️ Cống hiến **20,000 🍖** thành công! **+{res['fund_added']} Quỹ Bang** • "
                f"**+{res['coins_gained']} Xu Bang** • **+{res['xp_added']} XP** • **+{res['boss_energy_added']} NL Thần Thú** "
                f"*(còn {res['donations_left']}/5 lượt hôm nay)*",
                ephemeral=True,
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Thu Hoạch Mỏ", emoji="⛏️", style=discord.ButtonStyle.success, row=2)
    async def btn_claim_mines(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            res = await claim_guild_mine_yields(self.bot.db, interaction.user.id)
            parts = []
            if res["gold_gained"] > 0:
                parts.append(f"**+{res['gold_gained']:,} 🪙**")
            if res["food_gained"] > 0:
                parts.append(f"**+{res['food_gained']:,} 🍖**")
            if res["fund_added"] > 0:
                parts.append(f"**+{res['fund_added']:,} Quỹ Bang**")
            await interaction.followup.send(f"⛏️ Thu hoạch Mỏ Khoáng: {' • '.join(parts)}!", ephemeral=True)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Đánh Thần Thú", emoji="🐉", style=discord.ButtonStyle.danger, row=2)
    async def btn_quick_guild_boss(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            res = await fight_guild_boss_auto(self.bot.db, self.bot.catalog, interaction.user.id)
            kill_tag = f"\n🏆 **KẾT LIỄU TẦNG {res['cleared_tier']}!** (+{res['clear_fund_bonus']:,} Quỹ Bang & Hào Quang Mỏ 24h!)" if res["defeated_now"] else ""
            await interaction.followup.send(
                f"🐉 Gây **{res['damage_dealt']:,} sát thương** lên Thần Thú Bang ({res['breaks_triggered']} lần Phá Giáp) • "
                f"+{res['hit_coins']} Xu Bang • +{res['hit_gold']:,} 🪙 *(còn {res['attacks_left']}/2 lượt)*{kill_tag}",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
