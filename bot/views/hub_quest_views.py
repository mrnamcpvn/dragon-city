from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import discord

from bot.engine.breeding_engine import get_breeding_and_hatchery_state
from bot.engine.hub_engine import collect_all_hub_resources, get_player_hub_snapshot
from bot.engine.island_engine import get_farms_status, get_island_snapshot
from bot.engine.quest_engine import (
    STREAK_REWARDS,
    claim_all_quests_and_pass,
    claim_daily_checkin,
    format_reward_summary,
    get_quest_hub_state,
)
from bot.views.harvest_guard_views import guard_harvest_interaction
from bot.views.m1_views import BreedingView, FarmView, IslandView, build_farm_embed

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _prog_bar(cur: int, total: int, width: int = 8) -> str:
    pct = max(0.0, min(1.0, cur / max(1, total)))
    filled = int(round(pct * width))
    return f"{'🟦' * filled}{'⬜' * (width - filled)}"


def build_hub_embed(snap: dict[str, Any]) -> discord.Embed:
    """Zero-lag 1-Click Dragon Realm Command Center Embed."""
    vip_prefix = f"{snap['vip_tag']} • " if snap.get("vip_tag") else ""
    emb = discord.Embed(
        title=f"🏰 Trung Tâm Vương Quốc — {snap['username']}",
        description=(
            f"{vip_prefix}🪙 **`{snap['gold']:,}`** • 🍖 **`{snap['food']:,}`** • "
            f"💎 **`{snap['gems']:,}`** • 🏆 **`{snap['arena_elo']} ELO`**\n"
            f"🐉 Sở hữu: **{snap['total_dragons']} rồng** ({snap['storage_dragons']} trong Kho) • "
            f"🏝️ **{snap['max_islands']} Đảo** ({snap['habitat_count']} chuồng)"
        ),
        color=discord.Color.blurple(),
    )

    # Field 1: Kinh tế & Thu hoạch
    gold_icon = "🔴" if snap["full_habitats"] > 0 else ("🟡" if snap["island_collectable_gold"] > 0 else "⚪")
    farm_txt = (
        f"🟢 **{snap['farms_ready']} ô chín!**"
        if snap["farms_ready"] > 0
        else (f"🌱 {snap['farms_growing']} đang trồng" if snap["farms_growing"] > 0 else f"⚪ {snap['farms_empty']} ô trống")
    )
    emb.add_field(
        name="💰 Kinh Tế & Nông Trại",
        value=(
            f"{gold_icon} Vàng chờ thu: **`{snap['island_collectable_gold']:,} 🪙`**"
            + (f" *({snap['full_habitats']} chuồng đầy!)*" if snap["full_habitats"] > 0 else "")
            + f"\n🌾 Trang trại: {farm_txt}"
        ),
        inline=True,
    )

    # Field 2: Lai tạo, Ấp trứng & Rèn skill
    bh_lines = []
    if snap["breed_ready"] > 0:
        bh_lines.append(f"🟢 **{snap['breed_ready']} trứng lai xong!**")
    elif snap["breed_running"] > 0:
        bh_lines.append(f"⏳ {snap['breed_running']} cặp đang lai")
    else:
        bh_lines.append("⚪ Hang lai rảnh")
    if snap["hatch_ready"] > 0:
        bh_lines.append(f"🐣 **{snap['hatch_ready']} trứng nở ngay!**")
    elif snap["hatch_running"] > 0:
        bh_lines.append(f"🥚 {snap['hatch_running']} trứng đang ấp")
    else:
        bh_lines.append("⚪ Nhà ấp trống")
    if snap["train_ready"]:
        bh_lines.append("🟢 **Rèn Skill xong (`/renluyen`)!**")
    elif snap["train_running"]:
        bh_lines.append("🏋️ Đang rèn Skill")
    emb.add_field(name="🥚 Lai Tạo & Rèn Luyện", value="\n".join(bh_lines), inline=True)

    # Field 3: Chiến Đấu & PvE
    boss_bar = int(snap.get("boss_current_bar", 1))
    boss_broken = int(snap.get("boss_bars_broken", 0))
    boss_broken_tag = f" (đã phá {boss_broken})" if boss_broken > 0 else ""
    boss_line = (
        f"🎁 **Boss đã hạ Thanh #1{boss_broken_tag} — Nhận Quà (`/boss`)!**"
        if snap["boss_can_claim"]
        else (
            "🏆 Boss hôm nay đã bị hạ"
            if snap["boss_defeated"]
            else f"👹 Boss Thanh #{boss_bar}{boss_broken_tag}: **{snap['boss_hp_pct']}% HP** • còn `{snap['boss_attacks_left']}/{snap['boss_attacks_max']}` lượt"
        )
    )
    exp_line = (
        "🟢 **Thám Hiểm xong (`/thamhiem`)!**"
        if snap["exp_ready"]
        else ("🧭 Đang Thám Hiểm" if snap["exp_running"] else "⚪ Chưa đi Thám Hiểm (`/thamhiem`)")
    )
    emb.add_field(
        name="⚔️ Chiến Đấu & Sự Kiện",
        value=(
            f"⚡ Arena: **`{snap['arena_energy']}/{snap['arena_max_energy']}`** *({snap['arena_rule_name']})*\n"
            f"{boss_line}\n"
            f"🏰 Phó Bản tuần: `{snap['dungeon_cleared']}/{snap['dungeon_total']}` ải • {exp_line}"
        ),
        inline=False,
    )

    # Field 4: Điểm Danh & Nhiệm Vụ
    checkin_txt = (
        f"✅ Đã điểm danh hôm nay (Chuỗi **Ngày {snap['current_streak']}/7**)"
        if snap["checked_in_today"]
        else f"🔔 **Chưa điểm danh!** Bấm nút bên dưới nhận quà **Ngày {snap['next_streak_day']}/7**"
    )
    claim_total = snap["claimable_quests"] + snap["claimable_pass"]
    claim_txt = (
        f"🎁 Có **`{claim_total}` phần quà** chờ nhận trong `/nhiemvu`!"
        if claim_total > 0
        else f"🎖️ Dragon Pass tháng: **`{snap['pass_points']}/{snap['pass_max_points']} XP`**"
    )
    emb.add_field(
        name="🎯 Điểm Danh & Nhiệm Vụ",
        value=f"{checkin_txt}\n{claim_txt}",
        inline=False,
    )
    emb.set_footer(text="Bấm ⚡ Thu Vàng & Farm để thu sạch toàn bộ đảo & nông trại trong 1 click!")
    return emb


def build_quest_embed(username: str, state: dict[str, Any], tab: str = "daily") -> discord.Embed:
    """Render 4-tab Quest, Weekly, Dragon Pass & 7-Day Streak Embed (0ms image lag)."""
    checkin_tag = (
        f"✅ Đã điểm danh (Ngày {state['current_streak']}/7)"
        if state["checked_in_today"]
        else f"🔔 Chưa điểm danh (Sẵn sàng Ngày {state['next_streak_day']}/7)"
    )
    header = (
        f"{checkin_tag} • 🎖️ Pass Tháng `{state['season_key']}`: "
        f"**`{state['pass_points']}/{state['pass_max_points']} XP`**\n"
        f"{_prog_bar(state['pass_points'], state['pass_max_points'], width=12)}"
    )

    if tab == "weekly":
        emb = discord.Embed(
            title=f"📆 Nhiệm Vụ Tuần ({state['weekly_key']}) — {username}",
            description=header,
            color=discord.Color.purple(),
        )
        lines = []
        for q in state["weekly"]:
            icon = "✅" if q["claimed"] else ("🎁" if q["claimable"] else "⏳")
            lines.append(
                f"{icon} **{q['title_vi']}** — `{q['progress']}/{q['target']}`\n"
                f"　┗ Quà: {q['reward_text']}"
            )
        emb.add_field(name="Danh Sách Nhiệm Vụ Tuần (Reset Thứ 2 00:00)", value="\n".join(lines), inline=False)

    elif tab == "pass":
        emb = discord.Embed(
            title=f"🎖️ Dragon Pass Tháng {state['season_key']} — {username}",
            description=header,
            color=discord.Color.gold(),
        )
        tier_lines = []
        for t in state["pass_tiers"]:
            icon = "✅" if t["claimed"] else ("🎁" if t["claimable"] else "🔒")
            tier_lines.append(f"{icon} **Mốc {t['tier']:02d}** (`{t['points_required']} XP`): {t['reward_text']}")
        emb.add_field(name="Mốc 01 – 08", value="\n".join(tier_lines[:8]), inline=False)
        emb.add_field(name="Mốc 09 – 15 (Siêu Thưởng Cuối Mùa)", value="\n".join(tier_lines[8:]), inline=False)

    elif tab == "streak":
        emb = discord.Embed(
            title=f"🎁 Chuỗi Điểm Danh 7 Ngày — {username}",
            description=f"{header}\nTổng số ngày đã điểm danh: **`{state['total_checkins']}` ngày**",
            color=discord.Color.green(),
        )
        s_lines = []
        for sp in STREAK_REWARDS:
            if state["checked_in_today"] and sp.day <= state["current_streak"]:
                icon = "✅"
            elif (not state["checked_in_today"]) and sp.day == state["next_streak_day"]:
                icon = "🔔"
            elif (not state["checked_in_today"]) and sp.day <= state["current_streak"]:
                icon = "✅"
            else:
                icon = "⬜"
            rew = format_reward_summary(
                gold=sp.gold,
                food=sp.food,
                breed_stones=sp.breed_stones,
                golden_nets=sp.golden_nets,
                joker_orbs={sp.joker_rarity: sp.joker_amount} if sp.joker_rarity else None,
                perks={sp.perk_type: sp.perk_amount} if sp.perk_type else None,
                pass_xp=sp.pass_xp,
            )
            s_lines.append(f"{icon} **Ngày {sp.day}**: {rew}")
        emb.add_field(name="Bảng Quà Điểm Danh Liên Tiếp (Reset nếu nghỉ ≥ 1 ngày)", value="\n".join(s_lines), inline=False)

    else:
        emb = discord.Embed(
            title=f"📅 Nhiệm Vụ Ngày ({state['day_str']}) — {username}",
            description=header,
            color=discord.Color.blue(),
        )
        lines = []
        for q in state["daily"]:
            icon = "✅" if q["claimed"] else ("🎁" if q["claimable"] else "⏳")
            lines.append(
                f"{icon} **{q['title_vi']}** — `{q['progress']}/{q['target']}`\n"
                f"　┗ Quà: {q['reward_text']}"
            )
        emb.add_field(name="Danh Sách Nhiệm Vụ Hôm Nay (Reset 00:00 UTC+7)", value="\n".join(lines), inline=False)

    emb.set_footer(text=f"Đang chờ nhận: {state['total_claimable']} phần quà • Bấm 🎁 Nhận Tất Cả Quà để gom sạch trong 1 click!")
    return emb


class QuestHubView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str, state: dict[str, Any], tab: str = "daily") -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        self.tab = tab
        self._sync_buttons(state)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Hãy gõ `/nhiemvu` riêng của bạn nhé!", ephemeral=True)
            return False
        return True

    def _sync_buttons(self, state: dict[str, Any]) -> None:
        self.clear_items()
        # Row 0: Tabs
        for key, label, emoji in (
            ("daily", f"Ngày ({state['claimable_daily']})", "📅"),
            ("weekly", f"Tuần ({state['claimable_weekly']})", "📆"),
            ("pass", f"Pass ({state['claimable_pass']})", "🎖️"),
            ("streak", "Chuỗi 7 Ngày", "🎁"),
        ):
            btn = discord.ui.Button(
                label=label,
                emoji=emoji,
                style=discord.ButtonStyle.primary if self.tab == key else discord.ButtonStyle.secondary,
                row=0,
            )
            btn.callback = self._make_tab_cb(key)
            self.add_item(btn)

        # Row 1: Actions
        b_checkin = discord.ui.Button(
            label="Đã Điểm Danh" if state["checked_in_today"] else f"Điểm Danh Ngày {state['next_streak_day']}",
            emoji="✅" if state["checked_in_today"] else "📅",
            style=discord.ButtonStyle.secondary if state["checked_in_today"] else discord.ButtonStyle.success,
            disabled=state["checked_in_today"],
            row=1,
        )
        b_checkin.callback = self._on_checkin
        self.add_item(b_checkin)

        total_c = int(state["total_claimable"])
        b_claim = discord.ui.Button(
            label=f"Nhận Tất Cả Quà ({total_c})" if total_c > 0 else "Chưa Có Quà Nhận",
            emoji="🎁",
            style=discord.ButtonStyle.success if total_c > 0 else discord.ButtonStyle.secondary,
            disabled=(total_c <= 0),
            row=1,
        )
        b_claim.callback = self._on_claim_all
        self.add_item(b_claim)

        b_hub = discord.ui.Button(label="Về Trung Tâm /hub", emoji="🏰", style=discord.ButtonStyle.secondary, row=1)
        b_hub.callback = self._on_back_hub
        self.add_item(b_hub)

    def _make_tab_cb(self, tab_key: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            self.tab = tab_key
            st = await get_quest_hub_state(self.bot.db, self.owner_id)
            self._sync_buttons(st)
            await interaction.edit_original_response(content=None, embed=build_quest_embed(self.username, st, self.tab), view=self)
        return _cb

    async def _on_checkin(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            res = await claim_daily_checkin(self.bot.db, self.owner_id)
            rew = format_reward_summary(
                gold=res["gold"],
                food=res["food"],
                breed_stones=res["breed_stones"],
                golden_nets=res["golden_nets"],
                joker_orbs={res["joker_rarity"]: res["joker_amount"]} if res["joker_rarity"] else None,
                perks={res["perk_type"]: res["perk_amount"]} if res["perk_type"] else None,
                pass_xp=res["pass_xp"],
            )
            note = f"🎉 **Điểm danh Ngày {res['streak_day']}/7 thành công!** Nhận: {rew}"
        except ValueError as exc:
            note = f"⚠️ {exc}"
        st = await get_quest_hub_state(self.bot.db, self.owner_id)
        self._sync_buttons(st)
        await interaction.edit_original_response(content=note, embed=build_quest_embed(self.username, st, self.tab), view=self)

    async def _on_claim_all(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        res = await claim_all_quests_and_pass(self.bot.db, self.owner_id)
        if res["quests_claimed"] == 0 and res["pass_tiers_claimed"] == 0:
            note = "ℹ️ Chưa có nhiệm vụ hay mốc Dragon Pass nào sẵn sàng nhận."
        else:
            note = (
                f"🎁 **Đã nhận {res['quests_claimed']} Nhiệm Vụ + {res['pass_tiers_claimed']} Mốc Pass!**\n"
                f"👉 Tổng quà: {res['summary']}"
            )
        st = await get_quest_hub_state(self.bot.db, self.owner_id)
        self._sync_buttons(st)
        await interaction.edit_original_response(content=note, embed=build_quest_embed(self.username, st, self.tab), view=self)

    async def _on_back_hub(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        snap = await get_player_hub_snapshot(self.bot.db, self.bot.catalog, self.owner_id)
        view = PlayerHubView(self.bot, self.owner_id, self.username, snap)
        await interaction.edit_original_response(content=None, embed=build_hub_embed(snap), view=view)


class PlayerHubView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str, snap: dict[str, Any]) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        self.view_created_ms = int(time.time() * 1000)
        self._sync_buttons(snap)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Hãy gõ `/hub` riêng của bạn nhé!", ephemeral=True)
            return False
        return True

    def _sync_buttons(self, snap: dict[str, Any]) -> None:
        self.clear_items()
        has_harvest = snap["island_collectable_gold"] > 0 or snap["farms_ready"] > 0
        b_collect = discord.ui.Button(
            label="Thu Vàng & Farm (1-Click)",
            emoji="⚡",
            style=discord.ButtonStyle.success if has_harvest else discord.ButtonStyle.secondary,
            row=0,
        )
        b_collect.callback = self._on_collect_all
        self.add_item(b_collect)

        b_checkin = discord.ui.Button(
            label="Đã Điểm Danh" if snap["checked_in_today"] else f"Điểm Danh N{snap['next_streak_day']}",
            emoji="✅" if snap["checked_in_today"] else "📅",
            style=discord.ButtonStyle.secondary if snap["checked_in_today"] else discord.ButtonStyle.primary,
            disabled=snap["checked_in_today"],
            row=0,
        )
        b_checkin.callback = self._on_checkin
        self.add_item(b_checkin)

        claim_n = snap["claimable_quests"] + snap["claimable_pass"]
        b_quest = discord.ui.Button(
            label=f"Nhiệm Vụ & Pass ({claim_n})" if claim_n > 0 else "Nhiệm Vụ & Pass",
            emoji="🎯",
            style=discord.ButtonStyle.success if claim_n > 0 else discord.ButtonStyle.primary,
            row=0,
        )
        b_quest.callback = self._on_open_quests
        self.add_item(b_quest)

        b_ref = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
        b_ref.callback = self._on_refresh
        self.add_item(b_ref)

        # Row 1: Quick Jump shortcuts
        b_island = discord.ui.Button(label="Mở Đảo HD", emoji="🏝️", style=discord.ButtonStyle.secondary, row=1)
        b_island.callback = self._on_open_island
        self.add_item(b_island)

        b_farm = discord.ui.Button(label="Mở Nông Trại", emoji="🌾", style=discord.ButtonStyle.secondary, row=1)
        b_farm.callback = self._on_open_farm
        self.add_item(b_farm)

        b_breed = discord.ui.Button(label="Mở Ấp Trứng", emoji="🥚", style=discord.ButtonStyle.secondary, row=1)
        b_breed.callback = self._on_open_hatchery
        self.add_item(b_breed)

    async def _refresh_view(self, interaction: discord.Interaction, note: str | None = None) -> None:
        snap = await get_player_hub_snapshot(self.bot.db, self.bot.catalog, self.owner_id)
        self._sync_buttons(snap)
        await interaction.edit_original_response(content=note, embed=build_hub_embed(snap), view=self)
        self.view_created_ms = int(time.time() * 1000)

    async def _collect_hub_and_note(self) -> str:
        try:
            res = await collect_all_hub_resources(self.bot.db, self.bot.catalog, self.owner_id)
        except ValueError as exc:
            return str(exc)
        parts: list[str] = []
        if res["collected_gold"] > 0:
            parts.append(f"**+{res['collected_gold']:,} 🪙** ({res['habitats_collected']} chuồng)")
        if res["harvested_food"] > 0:
            parts.append(f"**+{res['harvested_food']:,} 🍖** ({res['farms_harvested']} ô farm)")
        if parts:
            note = f"⚡ **Thu Hoạch 1-Click thành công:** {' • '.join(parts)}"
            if res["bonus_note"]:
                note += f"\n{res['bonus_note']}"
            return note
        return "ℹ️ Hiện chưa có Vàng hoặc Nông Trại chín để thu hoạch!"

    async def _on_collect_all(self, interaction: discord.Interaction) -> None:
        allowed = await guard_harvest_interaction(
            self.bot,
            interaction,
            owner_id=self.owner_id,
            action="collect_hub",
            view_created_ms=self.view_created_ms,
            on_verified=self._collect_hub_and_note,
        )
        if not allowed:
            return
        await interaction.response.defer()
        note = await self._collect_hub_and_note()
        await self._refresh_view(interaction, note=note)

    async def _on_checkin(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            res = await claim_daily_checkin(self.bot.db, self.owner_id)
            rew = format_reward_summary(
                gold=res["gold"],
                food=res["food"],
                breed_stones=res["breed_stones"],
                golden_nets=res["golden_nets"],
                joker_orbs={res["joker_rarity"]: res["joker_amount"]} if res["joker_rarity"] else None,
                perks={res["perk_type"]: res["perk_amount"]} if res["perk_type"] else None,
                pass_xp=res["pass_xp"],
            )
            note = f"🎉 **Điểm danh Ngày {res['streak_day']}/7 thành công!** Nhận: {rew}"
        except ValueError as exc:
            note = f"⚠️ {exc}"
        await self._refresh_view(interaction, note=note)

    async def _on_open_quests(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        st = await get_quest_hub_state(self.bot.db, self.owner_id)
        view = QuestHubView(self.bot, self.owner_id, self.username, st, tab="daily")
        await interaction.edit_original_response(content=None, embed=build_quest_embed(self.username, st, "daily"), view=view)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await self._refresh_view(interaction, note=None)

    async def _on_open_island(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        snap = await get_island_snapshot(self.bot.db, self.bot.catalog, self.owner_id, 1)
        img = await self.bot.renderer.render_island_view(
            username=snap["username"],
            island_slot=snap["island_slot"],
            max_islands=snap["max_islands"],
            gold=snap["gold"],
            food=snap["food"],
            gems=snap["gems"],
            arena_elo=snap["arena_elo"],
            habitats=snap["habitats"],
        )
        view = IslandView(self.bot, self.owner_id, island_slot=snap["island_slot"], max_islands=snap["max_islands"])
        await interaction.followup.send(
            content=f"🏝️ Đảo #{snap['island_slot']}/{snap['max_islands']} • Chờ thu: **{snap['total_collectable']:,} 🪙**",
            file=self.bot.renderer.discord_file(img, "island"),
            view=view,
        )

    async def _on_open_farm(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        pcur = await self.bot.db.execute("SELECT gold, food, gems FROM players WHERE user_id = ?", (self.owner_id,))
        p = await pcur.fetchone()
        farms = await get_farms_status(self.bot.db, self.owner_id)
        emb = build_farm_embed(self.username, farms, int(p["gold"]), int(p["food"]), int(p["gems"]))
        await interaction.followup.send(embed=emb, view=FarmView(self.bot, self.owner_id, self.username))

    async def _on_open_hatchery(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        state = await get_breeding_and_hatchery_state(self.bot.db, self.bot.catalog, self.owner_id)
        img = await self.bot.renderer.render_breeding_hatchery(self.username, state)
        await interaction.followup.send(
            content=f"🥚 Hang Lai & Nhà Ấp của **{self.username}** • Pity: **{state['pity_breed']}/10**",
            file=self.bot.renderer.discord_file(img, "breeding"),
            view=BreedingView(self.bot, self.owner_id, self.username),
        )
