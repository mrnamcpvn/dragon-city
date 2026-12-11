from __future__ import annotations

import asyncio
import io
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable

import discord

from bot.engine.alliance_engine import format_alliance_credit_note, record_alliance_action
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import (
    ARENA_REFILL_GEMS,
    BattleState,
    execute_battle_turn,
    refill_arena_energy_with_gems,
    run_auto_battle,
    settle_arena_match,
)
from bot.engine.economy import InsufficientFundsError, ensure_player
from bot.engine.perk_rank_engine import record_dragon_kills
from bot.engine.quest_engine import format_quest_credit_note, record_quest_action
from bot.engine.race_engine import format_race_credit_note, record_race_action
from bot.engine.wild_spawn import (
    attempt_catch_wild,
    get_wild_user_attempt_state,
    issue_wild_user_challenge,
)
from bot.renderer.kinetic_captcha import generate_kinetic_captcha_gif

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _png(data: bytes, name: str) -> discord.File:
    return discord.File(io.BytesIO(data), filename=name)


def _hp_bar(hp: int, max_hp: int, width: int = 10) -> str:
    pct = max(0.0, min(1.0, hp / max(1, max_hp)))
    filled = int(round(pct * width))
    fill_sq = "🟥" if pct <= 0.25 else ("🟨" if pct <= 0.55 else "🟩")
    return f"{fill_sq * filled}{'⬛' * (width - filled)} `{int(pct * 100)}%`"


def build_fast_battle_embed(catalog: Any, state: BattleState, title: str) -> discord.Embed:
    """Instant (<1ms) rich Discord Embed battle view for zero-lag turn-by-turn combat."""
    st_labels = {
        "burn": "🔥Đốt",
        "poison": "☠️Độc",
        "stun": "💫Choáng",
        "freeze": "❄️Băng",
        "stasis": "⏳Trệ",
        "paralyze": "⚡Tê",
        "blind": "☀️Chói",
        "vulnerable": "💔Yếu",
        "buff_atk": "⚔️+ATK",
        "buff_spd": "💨+SPD",
        "buff_dr": "🛡️+DEF",
        "debuff_atk": "⬇️-ATK",
        "debuff_spd": "🐌-SPD",
        "anti_heal": "🚫Hồi",
    }

    def _side_block(team: list[Any], active_idx: int) -> str:
        act = team[active_idx]
        els = "".join(catalog.elements[e].emoji for e in act.elements)
        lines = [
            f"{els} **{act.name_vi}** *(Lv.{act.level} • {act.stars}★ • {act.rarity} • ⚡{act.spd} SPD)*",
            f"HP: `{act.hp:,}/{act.max_hp:,}`\n{_hp_bar(act.hp, act.max_hp)}",
        ]
        tags: list[str] = []
        if act.titan_shield_active:
            tags.append("🛡️Titan")
        if act.shield > 0:
            tags.append(f"💠Khiên {act.shield:,}")
        for k in act.statuses.keys():
            tags.append(st_labels.get(k, k))
        if tags:
            lines.append(" • ".join(tags))
        bench = [u for i, u in enumerate(team) if i != active_idx]
        if bench:
            b_txt = " | ".join(
                f"{'🟢' if u.alive else '💀'} {u.name_vi} ({int(u.hp / max(1, u.max_hp) * 100)}%)"
                for u in bench
            )
            lines.append(f"Dự bị: {b_txt}")
        return "\n".join(lines)

    p1_pips = "".join("🟢" if u.alive else "⚫" for u in state.p1_team)
    p2_pips = "".join("🟢" if u.alive else "⚫" for u in state.p2_team)
    emb = discord.Embed(
        title=f"⚡ Đấu Nhanh 3v3 — {title}",
        description=f"Lượt **{state.turn}** • Chế độ siêu tốc không render ảnh (ảnh HD tự hiện khi kết thúc trận)",
        color=discord.Color.gold() if state.winner_side is None else discord.Color.green(),
    )
    emb.add_field(name=f"🛡️ {state.p1_name} {p1_pips}", value=_side_block(state.p1_team, state.p1_active), inline=True)
    emb.add_field(name=f"⚔️ {state.p2_name} {p2_pips}", value=_side_block(state.p2_team, state.p2_active), inline=True)
    if state.logs:
        emb.add_field(
            name="📜 Diễn Biến Gần Nhất",
            value="\n".join(f"• {line}" for line in state.logs[-3:]),
            inline=False,
        )
    return emb


async def _execute_wild_catch(
    bot: "DragonRealmBot",
    view: discord.ui.View,
    spawn_message: discord.Message | None,
    interaction: discord.Interaction,
    spawn_id: int,
    element_code: str,
    use_golden: bool,
    captcha_input: str | None,
    clicked_at_ms: int | None = None,
) -> None:
    await ensure_player(bot.db, interaction.user.id, interaction.user.display_name)
    res = await attempt_catch_wild(
        bot.db,
        bot.catalog,
        interaction.user.id,
        spawn_id,
        element_code,
        use_golden_net=use_golden,
        captcha_input=captcha_input,
        enforce_antibot=True,
        clicked_at_ms=clicked_at_ms,
        username=interaction.user.display_name,
    )
    if res["status"] != "CAUGHT":
        await interaction.followup.send(res["message"], ephemeral=True)
        return

    for child in view.children:
        child.disabled = True
    shiny_txt = " ✨ **SHINY ĐỘT BIẾN!**" if res["is_shiny"] else ""
    deliv = (
        f"vào **Ô Ấp #{res['hatch_slot_index']}**"
        if res["delivered_as"] == "EGG"
        else f"quy đổi thành **+{res['orbs_granted']} Mảnh Rồng** (do Nhà Ấp đầy)"
    )
    r_res = await record_race_action(bot.db, interaction.user.id, "catch_wild", amount=1)
    race_note = format_race_credit_note(r_res)
    react_sec = res.get("reaction_ms", 0) / 1000.0
    speed_tag = f" • ⏱️ `{react_sec:.1f}s`" if react_sec > 0 else ""
    card = await bot.renderer.render_dragon_card(res["species_id"], level=1, stars=0, is_shiny=res["is_shiny"])
    if spawn_message is not None:
        try:
            await spawn_message.edit(
                content=f"🎉 **{interaction.user.display_name}** đã bắt thành công **{res['name_vi']}** ({res['rarity']}){shiny_txt} ({deliv}){speed_tag}!{race_note}",
                attachments=[bot.renderer.discord_file(card, "caught")],
                view=view,
            )
        except Exception:
            pass
    await interaction.followup.send(f"🕸️ Bắt thành công **{res['name_vi']}** {deliv}{speed_tag}!{race_note}", ephemeral=True)


class _WildCatchCaptchaModal(discord.ui.Modal, title="🔐 Xác Minh Bắt Rồng Lạc"):
    code_input = discord.ui.TextInput(
        label="Nhập 4 ký tự trong ảnh GIF động",
        placeholder="Gõ 4 ký tự bạn thấy trong ảnh động (không phân biệt hoa/thường)...",
        required=True,
        min_length=1,
        max_length=8,
    )

    def __init__(
        self,
        bot: "DragonRealmBot",
        view: discord.ui.View,
        spawn_message: discord.Message | None,
        spawn_id: int,
        element_code: str,
        use_golden: bool,
        clicked_at_ms: int,
    ) -> None:
        super().__init__()
        self.bot = bot
        self.parent_view = view
        self.spawn_message = spawn_message
        self.spawn_id = spawn_id
        self.element_code = element_code
        self.use_golden = use_golden
        self.clicked_at_ms = clicked_at_ms

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        await _execute_wild_catch(
            self.bot,
            self.parent_view,
            self.spawn_message,
            interaction,
            self.spawn_id,
            self.element_code,
            self.use_golden,
            captcha_input=self.code_input.value,
            clicked_at_ms=self.clicked_at_ms,
        )


class _WildVerifyAnswerButton(discord.ui.Button):
    def __init__(
        self,
        bot: "DragonRealmBot",
        parent_view: discord.ui.View,
        spawn_message: discord.Message | None,
        spawn_id: int,
        element_code: str,
        use_golden: bool,
        clicked_at_ms: int,
        owner_id: int,
    ) -> None:
        super().__init__(
            label="🔐 Nhập Mã Xác Minh",
            style=discord.ButtonStyle.success,
        )
        self.bot = bot
        self.parent_view = parent_view
        self.spawn_message = spawn_message
        self.spawn_id = spawn_id
        self.element_code = element_code
        self.use_golden = use_golden
        self.clicked_at_ms = clicked_at_ms
        self.owner_id = owner_id

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("🚫 Mã xác minh này không dành cho bạn!", ephemeral=True)
            return
        att = await get_wild_user_attempt_state(self.bot.db, self.spawn_id, interaction.user.id)
        if att["locked"]:
            await interaction.response.send_message(
                "🚫 Bạn đã đoán sai ở con Rồng Lạc này nên mất lượt rồi — chờ con tiếp theo nhé!",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            _WildCatchCaptchaModal(
                self.bot,
                self.parent_view,
                self.spawn_message,
                self.spawn_id,
                self.element_code,
                self.use_golden,
                clicked_at_ms=self.clicked_at_ms,
            )
        )


class _WildVerifyPromptView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        parent_view: discord.ui.View,
        spawn_message: discord.Message | None,
        spawn_id: int,
        element_code: str,
        use_golden: bool,
        clicked_at_ms: int,
        owner_id: int,
    ) -> None:
        super().__init__(timeout=180.0)
        self.add_item(
            _WildVerifyAnswerButton(
                bot,
                parent_view,
                spawn_message,
                spawn_id,
                element_code,
                use_golden,
                clicked_at_ms,
                owner_id,
            )
        )


class WildElementButton(discord.ui.Button):
    def __init__(self, bot: "DragonRealmBot", spawn_id: int, element_code: str, use_golden: bool = False, row: int = 0) -> None:
        el = bot.catalog.elements[element_code]
        lbl = f"✨ {el.name_vi} (Lưới Vàng)" if use_golden else el.name_vi
        super().__init__(
            label=lbl,
            emoji=el.emoji,
            style=discord.ButtonStyle.success if use_golden else discord.ButtonStyle.primary,
            row=row,
        )
        self.bot = bot
        self.spawn_id = spawn_id
        self.element_code = element_code
        self.use_golden = use_golden

    async def callback(self, interaction: discord.Interaction) -> None:
        clicked_ms = int(time.time() * 1000)
        att = await get_wild_user_attempt_state(self.bot.db, self.spawn_id, interaction.user.id)
        if att["locked"]:
            await interaction.response.send_message(
                "🚫 Bạn đã đoán sai ở con Rồng Lạc này nên mất lượt rồi — chờ con tiếp theo nhé!",
                ephemeral=True,
            )
            return
        if att["verified"]:
            await interaction.response.defer(ephemeral=True)
            await _execute_wild_catch(
                self.bot,
                self.view,
                interaction.message,
                interaction,
                self.spawn_id,
                self.element_code,
                self.use_golden,
                captcha_input=None,
                clicked_at_ms=clicked_ms,
            )
            return

        await interaction.response.defer(ephemeral=True)
        ch = await issue_wild_user_challenge(
            self.bot.db,
            self.spawn_id,
            interaction.user.id,
            now_ms=clicked_ms,
        )
        if ch["status"] == "ALREADY_VERIFIED":
            await _execute_wild_catch(
                self.bot,
                self.view,
                interaction.message,
                interaction,
                self.spawn_id,
                self.element_code,
                self.use_golden,
                captcha_input=None,
                clicked_at_ms=clicked_ms,
            )
            return
        if ch["status"] != "ISSUED":
            await interaction.followup.send(ch["message"], ephemeral=True)
            return

        gif_bytes = await asyncio.to_thread(generate_kinetic_captcha_gif, ch["code"], ch["mode"])
        el = self.bot.catalog.elements[self.element_code]
        net_lbl = "✨ Lưới Vàng (100%)" if self.use_golden else "🕸️ Lưới Thường"
        verify_view = _WildVerifyPromptView(
            self.bot,
            self.view,
            interaction.message,
            self.spawn_id,
            self.element_code,
            self.use_golden,
            clicked_at_ms=int(ch["issued_ms"]),
            owner_id=interaction.user.id,
        )
        await interaction.followup.send(
            content=(
                f"🔐 **Xác Minh Bắt Rồng Lạc** • Bạn chọn: {el.emoji} **{el.name_vi}** ({net_lbl})\n"
                f"{ch['prompt_vi']}\n"
                f"*(Mã GIF riêng cho bạn — sai hệ hoặc sai mã sẽ mất lượt con này!)*"
            ),
            file=discord.File(io.BytesIO(gif_bytes), filename="xacminh.gif"),
            view=verify_view,
            ephemeral=True,
        )


class WildSpawnView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", spawn_id: int, choices: list[str]) -> None:
        super().__init__(timeout=300.0)
        for el in choices:
            self.add_item(WildElementButton(bot, spawn_id, el, use_golden=False, row=0))
        for el in choices:
            self.add_item(WildElementButton(bot, spawn_id, el, use_golden=True, row=1))


class SkillButton(discord.ui.Button):
    def __init__(self, bot: "DragonRealmBot", skill_id: str, label: str, emoji: str, disabled: bool, row: int = 0) -> None:
        super().__init__(label=label, emoji=emoji, style=discord.ButtonStyle.primary, disabled=disabled, row=row)
        self.bot = bot
        self.skill_id = skill_id

    async def callback(self, interaction: discord.Interaction) -> None:
        view: Battle3v3View = self.view
        await view.handle_turn(interaction, {"type": "skill", "skill_id": self.skill_id})


class Battle3v3View(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        p2_id: int | None,
        week_id: str,
        state: BattleState,
        on_finish: Callable[[BattleState], Awaitable[str]] | None = None,
        title_override: str | None = None,
        allow_auto: bool = True,
        on_finish_ctx: Callable[[BattleState, discord.Interaction, "Battle3v3View"], Awaitable[str]] | None = None,
        catalog: Any | None = None,
    ) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.catalog = catalog or getattr(bot, "pve_catalog", None) or bot.catalog
        self.owner_id = owner_id
        self.p2_id = p2_id
        self.week_id = week_id
        self.state = state
        self.on_finish = on_finish
        self.on_finish_ctx = on_finish_ctx
        self.title_override = title_override
        self.allow_auto = bool(allow_auto)
        self._finish_settled = False
        self.fast_mode = False
        self._rebuild_buttons()

    def _rebuild_buttons(self) -> None:
        self.clear_items()
        if self.state.winner_side is not None:
            return
        u = self.state.active_unit(1)
        unlocked = set(u.unlocked_skills())
        has_avail = bool(u.available_skills())
        fallback_sk = (
            min(u.unlocked_skills(), key=lambda s: u.cooldowns.get(s, 0))
            if not has_avail and u.unlocked_skills()
            else None
        )
        for idx, sk_id in enumerate(u.skills):
            sk = self.catalog.skills[sk_id]
            el = self.catalog.elements[sk.element]
            cd = u.cooldowns.get(sk_id, 0)
            is_locked = sk_id not in unlocked
            disabled = is_locked or (cd > 0 and sk_id != fallback_sk)
            sk_lv = u.skill_level(sk_id)
            eff_p = u.effective_skill_power(self.catalog, sk_id)
            lv_tag = f" Lv{sk_lv}" if sk_lv > 1 else ""
            suffix = "🔒" if is_locked else (f"CD{cd}" if cd > 0 else f"P{eff_p}")
            self.add_item(
                SkillButton(
                    self.bot,
                    skill_id=sk_id,
                    label=f"{sk.name_vi}{lv_tag} ({suffix})"[:80],
                    emoji=el.emoji,
                    disabled=disabled,
                    row=0 if idx < 2 else 1,
                )
            )
        swap_btn = discord.ui.Button(label="Đổi Rồng", emoji="🔄", style=discord.ButtonStyle.secondary, row=2)
        swap_btn.callback = self._on_swap
        self.add_item(swap_btn)

        if self.allow_auto:
            auto_btn = discord.ui.Button(label="Tự Đánh Nốt", emoji="⚡", style=discord.ButtonStyle.danger, row=2)
            auto_btn.callback = self._on_auto
            self.add_item(auto_btn)

        fast_btn = discord.ui.Button(
            label="Siêu Nhanh: BẬT" if self.fast_mode else "Siêu Nhanh",
            emoji="🚀",
            style=discord.ButtonStyle.success if self.fast_mode else discord.ButtonStyle.secondary,
            row=2,
        )
        fast_btn.callback = self._on_toggle_fast
        self.add_item(fast_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Trận đấu này của người chơi khác!", ephemeral=True)
            return False
        return True

    async def _render_and_update(self, interaction: discord.Interaction) -> None:
        rule = RULES_BY_ID[self.state.rule_id]
        self._rebuild_buttons()
        title = self.title_override or rule.name_vi
        note = self.state.logs[-1] if self.state.logs else ""
        if self.state.winner_side is not None and not self._finish_settled:
            self._finish_settled = True
            if self.on_finish_ctx is not None:
                extra = await self.on_finish_ctx(self.state, interaction, self)
                if extra:
                    note = f"{note}\n{extra}" if note else extra
            elif self.on_finish is not None:
                extra = await self.on_finish(self.state)
                if extra:
                    note = f"{note}\n{extra}" if note else extra
            else:
                settled = await settle_arena_match(
                    self.bot.db,
                    match_id=self.state.match_id,
                    week_id=self.week_id,
                    rule_id=self.state.rule_id,
                    p1_id=self.owner_id,
                    p2_id=self.p2_id,
                    winner_side=self.state.winner_side,
                    state_summary={"turns": self.state.turn, "winner_side": self.state.winner_side},
                )
                if not settled.get("already_settled"):
                    race_note = ""
                    if self.state.winner_side == 1:
                        r_res = await record_race_action(self.bot.db, self.owner_id, "win_arena", amount=1) if self.p2_id is not None else {}
                        a_res = await record_alliance_action(
                            self.bot.db, self.owner_id, "arena_win", amount=1, opponent_user_id=self.p2_id
                        )
                        rk_ups = (
                            await record_dragon_kills(self.bot.db, [u.uid for u in self.state.p1_team], kills_delta=1)
                            if settled.get("is_pvp")
                            else []
                        )
                        rk_note = " • 🏅 **Thăng Hạng Chiến Đấu!**" if rk_ups else ""
                        q_res = await record_quest_action(self.bot.db, self.owner_id, "win_arena", amount=1)
                        race_note = (
                            format_race_credit_note(r_res)
                            + format_alliance_credit_note(a_res)
                            + format_quest_credit_note(q_res)
                            + rk_note
                        )
                    elo_txt = (
                        f"🎖️ ELO: **{settled['p1_elo_before']} → {settled['p1_elo_after']}**"
                        if settled.get("is_pvp")
                        else f"🤖 Bot Arena: ELO giữ nguyên (**{settled['p1_elo_before']}**)"
                    )
                    note += (
                        f"\n{elo_txt} | "
                        f"Thưởng: **+{settled['gold_reward']:,} 🪙**, **+{settled['food_reward']:,} 🍖**{race_note}"
                    )
        if self.fast_mode and self.state.winner_side is None:
            emb = build_fast_battle_embed(self.catalog, self.state, title)
            await interaction.edit_original_response(content=note, embed=emb, attachments=[], view=self)
            return
        png = await self.bot.renderer.render_battle_3v3(self.state, title)
        await interaction.edit_original_response(
            content=note,
            embed=None,
            attachments=[self.bot.renderer.discord_file(png, "battle")],
            view=self,
        )

    async def _on_toggle_fast(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.fast_mode = not self.fast_mode
        await self._render_and_update(interaction)

    async def handle_turn(self, interaction: discord.Interaction, action: dict[str, Any]) -> None:
        await interaction.response.defer()
        execute_battle_turn(self.catalog, self.state, action)
        await self._render_and_update(interaction)

    async def _on_swap(self, interaction: discord.Interaction) -> None:
        alive_others = [
            i for i, u in enumerate(self.state.p1_team) if u.alive and i != self.state.p1_active
        ]
        if not alive_others:
            await interaction.response.send_message("Không còn rồng dự bị nào còn sống để đổi!", ephemeral=True)
            return
        await self.handle_turn(interaction, {"type": "swap", "slot_index": alive_others[0]})

    async def _on_auto(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        run_auto_battle(self.catalog, self.state)
        await self._render_and_update(interaction)


class ArenaRefillView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str = "", show_refill: bool = True) -> None:
        super().__init__(timeout=180.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        if not show_refill:
            self.remove_item(self.btn_refill)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Nút này thuộc về người chơi khác — hãy dùng `/arena` riêng của bạn!", ephemeral=True)
            return False
        return True

    @discord.ui.button(label=f"Nạp Đầy 6 Lượt ({ARENA_REFILL_GEMS} Gems)", emoji="💎", style=discord.ButtonStyle.success)
    async def btn_refill(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            res = await refill_arena_energy_with_gems(self.bot.db, self.owner_id)
            button.disabled = True
            await interaction.followup.send(
                f"⚡ Đã nạp đầy **{res['energy']}/{res['max_energy']} lượt Đấu Trường** "
                f"(-{res['gems_spent']} 💎 | Còn: {res['new_gems_balance']:,} 💎)! Dùng `/dau` ngay thôi!",
                ephemeral=True,
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Chỉnh Đội Hình 3v3", emoji="🛡️", style=discord.ButtonStyle.primary)
    async def btn_team_builder(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        from bot.engine.arena_rules import get_current_week_info
        from bot.engine.dragon_engine import list_player_dragons
        from bot.engine.team_engine import get_player_team
        from bot.views.team_training_views import TeamBuilderView, build_team_embed

        await interaction.response.defer(ephemeral=True)
        week_id, rule = get_current_week_info()
        uname = self.username or interaction.user.display_name
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        team_info = await get_player_team(self.bot.db, self.bot.catalog, self.owner_id)
        emb = build_team_embed(self.bot.catalog, uname, team_info, week_id, rule)
        view = TeamBuilderView(self.bot, self.owner_id, uname, dragons, team_info, rule)
        await interaction.followup.send(embed=emb, view=view, ephemeral=True)
