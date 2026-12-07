from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import (
    BattleState,
    choose_ai_action,
    create_battle,
    execute_battle_turn,
)
from bot.engine.duel_engine import (
    accept_live_duel,
    cancel_live_duel,
    get_duel_bet_summary,
    place_spectator_bet,
    settle_live_duel,
)
from bot.engine.economy import InsufficientFundsError, ensure_player
from bot.engine.team_engine import resolve_battle_team
from bot.views.m2_views import build_fast_battle_embed

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def build_duel_lobby_embed(duel: dict[str, Any], bets: dict[str, Any]) -> discord.Embed:
    wager = int(duel["wager_gold"])
    wager_txt = f"🪙 **`{wager:,} Vàng`** mỗi bên (Tổng thưởng **`{wager * 2:,} 🪙`**)" if wager > 0 else "🤝 **Giao Hữu (0 Vàng)**"
    emb = discord.Embed(
        title=f"⚔️ Kèo Thách Đấu Trực Tiếp 3v3 — {duel['p1_name']} vs {duel['p2_name']}",
        description=(
            f"**Mức cược đấu thủ:** {wager_txt}\n"
            f"👉 Mời **{duel['p2_name']}** bấm **⚔️ Chấp Nhận** để khai chiến!\n"
            f"📣 *11 khán giả còn lại có thể bấm nút đặt cược Vàng bên dưới trước khi trận bắt đầu!*"
        ),
        color=discord.Color.orange(),
    )
    emb.add_field(
        name=f"🛡️ Quỹ Khán Giả: {duel['p1_name']}",
        value=f"🪙 **`{bets['pool_1']:,}`** ({bets['count_1']} người cược)",
        inline=True,
    )
    emb.add_field(
        name=f"⚔️ Quỹ Khán Giả: {duel['p2_name']}",
        value=f"🪙 **`{bets['pool_2']:,}`** ({bets['count_2']} người cược)",
        inline=True,
    )
    emb.set_footer(text="Đặt cược khán giả chia đều tổng quỹ theo tỷ lệ — nếu chỉ 1 bên có cược sẽ hoàn trả 100%!")
    return emb


class _BlindMoveSelectView(discord.ui.View):
    """Ephemeral move picker so the opponent cannot see the chosen skill before turn resolution."""

    def __init__(self, parent: "LivePvpBattleView", side: int) -> None:
        super().__init__(timeout=60.0)
        self.parent = parent
        self.side = side
        u = parent.state.active_unit(side)
        unlocked = set(u.unlocked_skills())
        has_avail = bool(u.available_skills())
        fallback_sk = (
            min(u.unlocked_skills(), key=lambda s: u.cooldowns.get(s, 0))
            if not has_avail and u.unlocked_skills()
            else None
        )
        for idx, sk_id in enumerate(u.skills):
            sk = parent.bot.catalog.skills[sk_id]
            el = parent.bot.catalog.elements[sk.element]
            cd = u.cooldowns.get(sk_id, 0)
            locked = sk_id not in unlocked
            eff_p = u.effective_skill_power(parent.bot.catalog, sk_id)
            suffix = "🔒" if locked else (f"CD{cd}" if cd > 0 else f"P{eff_p}")
            btn = discord.ui.Button(
                label=f"{sk.name_vi} ({suffix})"[:80],
                emoji=el.emoji,
                style=discord.ButtonStyle.primary,
                disabled=(locked or (cd > 0 and sk_id != fallback_sk)),
                row=0 if idx < 2 else 1,
            )
            btn.callback = self._make_skill_cb(sk_id, sk.name_vi)
            self.add_item(btn)

        alive_others = [
            i for i, unit in enumerate(parent.state.team(side))
            if unit.alive and i != (parent.state.p1_active if side == 1 else parent.state.p2_active)
        ]
        for slot_idx in alive_others:
            other = parent.state.team(side)[slot_idx]
            sb = discord.ui.Button(
                label=f"Đổi → {other.name_vi} ({int(other.hp/max(1, other.max_hp)*100)}%)"[:80],
                emoji="🔄",
                style=discord.ButtonStyle.secondary,
                row=2,
            )
            sb.callback = self._make_swap_cb(slot_idx, other.name_vi)
            self.add_item(sb)

    def _make_skill_cb(self, sk_id: str, sk_name: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await interaction.response.edit_message(content=f"✅ Đã chốt chiêu **{sk_name}** (bí mật)!", view=None)
            await self.parent.submit_action(self.side, {"type": "skill", "skill_id": sk_id})
        return _cb

    def _make_swap_cb(self, slot_idx: int, name_vi: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await interaction.response.edit_message(content=f"✅ Đã chốt đổi sang **{name_vi}** (bí mật)!", view=None)
            await self.parent.submit_action(self.side, {"type": "swap", "slot_index": slot_idx})
        return _cb


class LivePvpBattleView(discord.ui.View):
    """Real-time simultaneous turn-by-turn 3v3 PvP between 2 human players."""

    def __init__(
        self,
        bot: "DragonRealmBot",
        duel: dict[str, Any],
        state: BattleState,
        message: discord.Message,
    ) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.duel = duel
        self.state = state
        self.message = message
        self.p1_id = int(duel["p1_id"])
        self.p2_id = int(duel["p2_id"])
        self.pending: dict[int, dict[str, Any]] = {}
        self.fast_mode = False
        self._settled = False
        self._rebuild_buttons()

    def _rebuild_buttons(self) -> None:
        self.clear_items()
        if self.state.winner_side is not None:
            return
        b_pick = discord.ui.Button(
            label=f"Chọn Chiêu Lượt {self.state.turn} (Ẩn)",
            emoji="🎯",
            style=discord.ButtonStyle.primary,
            row=0,
        )
        b_pick.callback = self._on_pick_move
        self.add_item(b_pick)

        b_auto = discord.ui.Button(label="AI Chọn Hộ Lượt Này", emoji="🤖", style=discord.ButtonStyle.secondary, row=0)
        b_auto.callback = self._on_ai_pick
        self.add_item(b_auto)

        b_fast = discord.ui.Button(
            label="Siêu Nhanh: BẬT" if self.fast_mode else "Siêu Nhanh",
            emoji="🚀",
            style=discord.ButtonStyle.success if self.fast_mode else discord.ButtonStyle.secondary,
            row=0,
        )
        b_fast.callback = self._on_toggle_fast
        self.add_item(b_fast)

        b_ff = discord.ui.Button(label="Đầu Hàng", emoji="🏳️", style=discord.ButtonStyle.danger, row=0)
        b_ff.callback = self._on_forfeit
        self.add_item(b_ff)

    def _status_line(self) -> str:
        s1 = "✅ Đã chốt" if 1 in self.pending else "⏳ Đang chọn"
        s2 = "✅ Đã chốt" if 2 in self.pending else "⏳ Đang chọn"
        last = self.state.logs[-1] if self.state.logs else "Khai chiến!"
        return f"⚔️ **PvP Trực Tiếp — Lượt {self.state.turn}** • {self.state.p1_name}: {s1} | {self.state.p2_name}: {s2}\n{last}"

    async def _push_update(self, final_note: str | None = None) -> None:
        self._rebuild_buttons()
        title = "⚔️ Thách Đấu Trực Tiếp 3v3"
        if self.fast_mode and self.state.winner_side is None:
            emb = build_fast_battle_embed(self.bot.catalog, self.state, title)
            await self.message.edit(content=final_note or self._status_line(), embed=emb, attachments=[], view=self)
            return
        img = await self.bot.renderer.render_battle_3v3(self.state, title)
        await self.message.edit(
            content=final_note or self._status_line(),
            embed=None,
            attachments=[self.bot.renderer.discord_file(img, "live_duel")],
            view=self,
        )

    async def submit_action(self, side: int, action: dict[str, Any]) -> None:
        if self.state.winner_side is not None:
            return
        self.pending[side] = action
        if 1 in self.pending and 2 in self.pending:
            a1, a2 = self.pending.pop(1), self.pending.pop(2)
            execute_battle_turn(self.bot.catalog, self.state, a1, a2)
            if self.state.winner_side is not None:
                await self._finish_match()
                return
            await self._push_update()
        else:
            await self.message.edit(content=self._status_line(), view=self)

    async def _finish_match(self) -> None:
        if self._settled or self.state.winner_side is None:
            return
        self._settled = True
        res = await settle_live_duel(self.bot.db, self.duel["duel_id"], self.state.winner_side)
        lines = [
            f"🏆🔥 **CHIẾN THẮNG PVP TRỰC TIẾP: {res['winner_name']}!** (sau {self.state.turn} lượt)",
        ]
        if res["wager_payout"] > 0:
            lines.append(f"💰 Nhận toàn bộ tiền cược đấu thủ: **+{res['wager_payout']:,} 🪙**!")
        if res["total_bet_pool"] > 0:
            if res["bets_refunded"]:
                lines.append(f"🎟️ Quỹ khán giả ({res['total_bet_pool']:,} 🪙) chỉ cược 1 cửa → đã **hoàn trả 100%**!")
            else:
                lines.append(
                    f"🎟️ Quỹ khán giả (**{res['total_bet_pool']:,} 🪙**) đã chia thưởng cho **{len(res['bet_payouts'])}** người đoán đúng!"
                )
        await self._push_update(final_note="\n".join(lines))

    async def _on_pick_move(self, interaction: discord.Interaction) -> None:
        if interaction.user.id == self.p1_id:
            side = 1
        elif interaction.user.id == self.p2_id:
            side = 2
        else:
            await interaction.response.send_message("Chỉ 2 đấu thủ mới được chọn chiêu!", ephemeral=True)
            return
        await interaction.response.send_message(
            f"🎯 Chọn chiêu thức bí mật cho **Lượt {self.state.turn}** (*{self.state.active_unit(side).name_vi}*):",
            view=_BlindMoveSelectView(self, side),
            ephemeral=True,
        )

    async def _on_ai_pick(self, interaction: discord.Interaction) -> None:
        if interaction.user.id == self.p1_id:
            side = 1
        elif interaction.user.id == self.p2_id:
            side = 2
        else:
            await interaction.response.send_message("Chỉ 2 đấu thủ mới dùng nút này!", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        act = choose_ai_action(self.bot.catalog, self.state, side=side)
        await interaction.followup.send("🤖 AI đã chốt chiêu tối ưu cho bạn ở lượt này!", ephemeral=True)
        await self.submit_action(side, act)

    async def _on_toggle_fast(self, interaction: discord.Interaction) -> None:
        if interaction.user.id not in (self.p1_id, self.p2_id):
            await interaction.response.send_message("Chỉ 2 đấu thủ mới đổi chế độ hiển thị!", ephemeral=True)
            return
        await interaction.response.defer()
        self.fast_mode = not self.fast_mode
        await self._push_update()

    async def _on_forfeit(self, interaction: discord.Interaction) -> None:
        if interaction.user.id == self.p1_id:
            self.state.winner_side = 2
            self.state.logs.append(f"🏳️ **{self.state.p1_name}** đã nhận thua!")
        elif interaction.user.id == self.p2_id:
            self.state.winner_side = 1
            self.state.logs.append(f"🏳️ **{self.state.p2_name}** đã nhận thua!")
        else:
            await interaction.response.send_message("Chỉ 2 đấu thủ mới có thể đầu hàng!", ephemeral=True)
            return
        await interaction.response.defer()
        await self._finish_match()


class DuelLobbyView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", duel: dict[str, Any]) -> None:
        super().__init__(timeout=120.0)
        self.bot = bot
        self.duel = duel
        self.closed = False

        b_acc = discord.ui.Button(label="Chấp Nhận Chiến", emoji="⚔️", style=discord.ButtonStyle.success, row=0)
        b_acc.callback = self._on_accept
        self.add_item(b_acc)

        b_can = discord.ui.Button(label="Từ Chối / Hủy", emoji="❌", style=discord.ButtonStyle.danger, row=0)
        b_can.callback = self._on_cancel
        self.add_item(b_can)

        p1_short = duel["p1_name"][:14]
        p2_short = duel["p2_name"][:14]
        for side, lbl, amt, style in (
            (1, f"Cược {p1_short} +1k", 1_000, discord.ButtonStyle.primary),
            (1, f"Cược {p1_short} +5k", 5_000, discord.ButtonStyle.primary),
            (2, f"Cược {p2_short} +1k", 1_000, discord.ButtonStyle.secondary),
            (2, f"Cược {p2_short} +5k", 5_000, discord.ButtonStyle.secondary),
        ):
            btn = discord.ui.Button(label=lbl, emoji="🪙", style=style, row=1)
            btn.callback = self._make_bet_cb(side, amt)
            self.add_item(btn)

    def _make_bet_cb(self, side: int, amt: int):
        async def _cb(interaction: discord.Interaction) -> None:
            await interaction.response.defer(ephemeral=True)
            await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
            try:
                res = await place_spectator_bet(
                    self.bot.db,
                    self.duel["duel_id"],
                    interaction.user.id,
                    interaction.user.display_name,
                    side=side,
                    amount_gold=amt,
                )
                target_name = self.duel["p1_name"] if side == 1 else self.duel["p2_name"]
                await interaction.message.edit(embed=build_duel_lobby_embed(self.duel, res), view=self)
                await interaction.followup.send(
                    f"🎟️ Đã đặt cược **+{amt:,} 🪙** cho **{target_name}** (Tổng cược của bạn: **{res['user_total_bet']:,} 🪙**)!",
                    ephemeral=True,
                )
            except (ValueError, InsufficientFundsError) as exc:
                await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
        return _cb

    async def _on_accept(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != int(self.duel["p2_id"]):
            await interaction.response.send_message(
                f"Chỉ **{self.duel['p2_name']}** mới có thể bấm Chấp Nhận kèo này!", ephemeral=True
            )
            return
        await interaction.response.defer()
        rule = RULES_BY_ID["open_masters"]
        p1_res = await resolve_battle_team(self.bot.db, self.bot.catalog, int(self.duel["p1_id"]), rule, for_defense=False)
        p2_res = await resolve_battle_team(self.bot.db, self.bot.catalog, int(self.duel["p2_id"]), rule, for_defense=False)
        if not p1_res["ok"] or not p2_res["ok"]:
            await interaction.followup.send("⚠️ Một trong hai bên chưa có đội hình hợp lệ để đấu!", ephemeral=True)
            return
        try:
            active_duel = await accept_live_duel(self.bot.db, self.duel["duel_id"], interaction.user.id)
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return

        self.closed = True
        state = create_battle(
            self.bot.catalog,
            rule,
            self.duel["p1_name"],
            p1_res["team"],
            self.duel["p2_name"],
            p2_res["team"],
        )
        battle_view = LivePvpBattleView(self.bot, active_duel, state, interaction.message)
        await battle_view._push_update()

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        if interaction.user.id not in (int(self.duel["p1_id"]), int(self.duel["p2_id"])):
            await interaction.response.send_message("Chỉ 2 đấu thủ mới được hủy kèo!", ephemeral=True)
            return
        await interaction.response.defer()
        self.closed = True
        await cancel_live_duel(self.bot.db, self.duel["duel_id"], reason="declined")
        await interaction.edit_original_response(
            content=f"❌ Kèo thách đấu giữa **{self.duel['p1_name']}** & **{self.duel['p2_name']}** đã hủy (hoàn 100% tiền cược khán giả).",
            embed=None,
            view=None,
        )

    async def on_timeout(self) -> None:
        if not self.closed:
            await cancel_live_duel(self.bot.db, self.duel["duel_id"], reason="timeout")
