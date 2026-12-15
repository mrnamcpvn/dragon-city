from __future__ import annotations

import io
from pathlib import Path
from typing import TYPE_CHECKING, Any

import discord

from bot.engine.arena_rules import RULES_BY_ID, get_current_week_info
from bot.engine.battle_engine import BattleState, run_auto_battle
from bot.engine.catalog import GameCatalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.dungeon_engine import (
    DUNGEON_WINGS,
    WING_ORDER,
    DungeonStage,
    build_dungeon_battle,
    claim_dungeon_stage_victory,
    get_dungeon_overview,
)
from bot.engine.economy import InsufficientFundsError, ensure_player
from bot.engine.perk_rank_engine import record_dragon_kills
from bot.engine.quest_engine import format_quest_credit_note, record_quest_action
from bot.engine.team_engine import get_player_team, resolve_battle_team
from bot.engine.world_boss_engine import (
    CLEAR_REWARD_FOOD,
    CLEAR_REWARD_GOLD,
    CLEAR_REWARD_ORBS,
    RANK_BONUSES,
    WORLD_BOSS_EXTRA_ATTEMPT_GEMS,
    attack_world_boss,
    buy_world_boss_attempt,
    claim_world_boss_clear_reward,
    claim_world_boss_milestone,
    get_world_boss_snapshot,
)
from bot.views.m2_views import Battle3v3View
from bot.views.team_training_views import TeamBuilderView, build_team_embed

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _png(data: bytes, name: str) -> discord.File:
    return discord.File(io.BytesIO(data), filename=name)


def _bar(cur: int, total: int, width: int = 10) -> str:
    ratio = max(0.0, min(1.0, cur / max(1, total)))
    filled = int(round(ratio * width))
    return "█" * filled + "░" * (width - filled)


def _format_stage_rewards(catalog: GameCatalog, stage: DungeonStage) -> str:
    parts: list[str] = []
    if stage.gold_reward:
        parts.append(f"**+{stage.gold_reward:,} 🪙**")
    if stage.food_reward:
        parts.append(f"**+{stage.food_reward:,} 🍖**")
    if stage.gems_reward:
        parts.append(f"**+{stage.gems_reward} 💎**")
    if stage.orb_species_id and stage.orb_amount:
        sp = catalog.dragons.get(stage.orb_species_id)
        sp_name = sp.name_vi if sp else f"#{stage.orb_species_id}"
        parts.append(f"**+{stage.orb_amount} Mảnh {sp_name}**")
    if stage.breed_stones_reward:
        parts.append(f"**+{stage.breed_stones_reward} 🔮 Đá Bảo Toàn Lai**")
    if stage.golden_nets_reward:
        parts.append(f"**+{stage.golden_nets_reward} 🕸️ Lưới Hoàng Kim**")
    return " • ".join(parts) or "Không có"


def format_dungeon_reward_summary(res: dict[str, Any]) -> str:
    if res.get("already_cleared"):
        return f"✅ Ải {res['stage_no']} tuần này đã được nhận thưởng trước đó."
    parts: list[str] = []
    if res.get("gold_reward"):
        parts.append(f"**+{res['gold_reward']:,} 🪙**")
    if res.get("food_reward"):
        parts.append(f"**+{res['food_reward']:,} 🍖**")
    if res.get("orb_amount"):
        parts.append(f"**+{res['orb_amount']} Mảnh {res.get('orb_name', '')}**")
    if res.get("breed_stones_reward"):
        parts.append(f"**+{res['breed_stones_reward']} 🔮 Đá Bảo Toàn**")
    if res.get("golden_nets_reward"):
        parts.append(f"**+{res['golden_nets_reward']} 🕸️ Lưới Hoàng Kim**")
    clear_tag = "\n🏆 **CHINH PHỤC HOÀN TOÀN 6/6 ẢI THÁP NÀY TUẦN NÀY!**" if res.get("wing_completed") else ""
    return f"🎉 **VƯỢT ẢI THÀNH CÔNG: {res['stage_title']}!**\n🎁 Thưởng: {' • '.join(parts)}{clear_tag}"


def build_dungeon_embed(
    catalog: GameCatalog,
    username: str,
    overview: dict[str, Any],
    selected_wing_id: str,
) -> discord.Embed:
    wings_by_id = {w["dungeon_id"]: w for w in overview["wings"]}
    sel = wings_by_id.get(selected_wing_id) or overview["wings"][0]

    progress_lines: list[str] = []
    for w in overview["wings"]:
        mark = "👉 " if w["dungeon_id"] == sel["dungeon_id"] else "▫️ "
        done_tag = " ✅" if w["completed"] else ""
        bar = _bar(w["cleared_stage"], w["total_stages"], width=6)
        progress_lines.append(
            f"{mark}{w['emoji']} **{w['name_vi']}** `{bar}` **{w['cleared_stage']}/{w['total_stages']}**{done_tag}"
        )

    emb = discord.Embed(
        title=f"🏰 PHÓ BẢN VƯỢT ẢI TUẦN {overview['week_id']} — {username}",
        description=(
            f"Vượt 3 nhánh Phó Bản mỗi tuần (reset **00:00 Thứ 2**) để săn Mảnh Rồng, Trái Cây & Vàng!\n"
            f"*(Thua trận không tốn lượt hay mất gì — cứ chỉnh đội hình khắc hệ x2.0 rồi thử lại nhé!)*\n\n"
            + "\n".join(progress_lines)
        ),
        color=discord.Color.green() if sel["completed"] else discord.Color.purple(),
    )

    stage: DungeonStage | None = sel["next_stage"]
    if stage is None:
        emb.add_field(
            name=f"{sel['emoji']} {sel['name_vi']} — ĐÃ HOÀN THÀNH!",
            value="🏆 Bạn đã chinh phục toàn bộ **6/6 ải** nhánh này trong tuần! Hãy chọn nhánh khác ở menu bên dưới hoặc chờ Thứ 2 tuần sau reset.",
            inline=False,
        )
    else:
        enemy_lines: list[str] = []
        for idx, (sid, lv, stars) in enumerate(stage.enemies, start=1):
            sp = catalog.dragons[sid]
            el_txt = "".join(catalog.elements[e].emoji for e in sp.elements)
            star_txt = f" {stars}★" if stars else ""
            enemy_lines.append(f"`#{idx}` {el_txt} **{sp.name_vi}** `Lv.{lv}{star_txt}` *(Rarity {sp.rarity})*")
        emb.add_field(
            name=f"{sel['emoji']} Ải Kế Tiếp: {stage.title_vi} ({sel['cleared_stage'] + 1}/{sel['total_stages']})",
            value=(
                f"*{sel['description_vi']}*\n\n"
                f"**🐉 Đội Hình Canh Ải:**\n" + "\n".join(enemy_lines) + "\n\n"
                f"**🎁 Phần Thưởng Vượt Ải:**\n{_format_stage_rewards(catalog, stage)}"
            ),
            inline=False,
        )
    emb.set_footer(text="Dùng Đội Hình /doihinh của bạn (không bị giới hạn luật tuần Arena) • Chọn Đánh Tay để điều khiển skill hoặc Đánh Nhanh!")
    return emb


class _WingSelect(discord.ui.Select):
    def __init__(self, overview: dict[str, Any], selected_wing_id: str) -> None:
        options = []
        for w in overview["wings"]:
            status = "Đã Xong 6/6 ✅" if w["completed"] else f"Tiến độ {w['cleared_stage']}/{w['total_stages']}"
            options.append(
                discord.SelectOption(
                    label=f"{w['name_vi']} ({status})"[:100],
                    value=w["dungeon_id"],
                    emoji=w["emoji"],
                    description=w["description_vi"][:100],
                    default=(w["dungeon_id"] == selected_wing_id),
                )
            )
        super().__init__(placeholder="Chọn nhánh Phó Bản Tuần...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: DungeonHubView = self.view
        view.selected_wing_id = self.values[0]
        await view.refresh_message(interaction)


class DungeonHubView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        overview: dict[str, Any],
        selected_wing_id: str = WING_ORDER[0],
    ) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        self.overview = overview
        self.selected_wing_id = selected_wing_id
        self._rebuild_items()

    def _current_wing(self) -> dict[str, Any]:
        for w in self.overview["wings"]:
            if w["dungeon_id"] == self.selected_wing_id:
                return w
        return self.overview["wings"][0]

    def _rebuild_items(self) -> None:
        self.clear_items()
        self.add_item(_WingSelect(self.overview, self.selected_wing_id))
        done = self._current_wing()["completed"]

        btn_manual = discord.ui.Button(
            label="Đánh Tay (3v3)", emoji="⚔️", style=discord.ButtonStyle.primary, disabled=done, row=1
        )
        btn_manual.callback = self._on_manual_fight
        self.add_item(btn_manual)

        btn_auto = discord.ui.Button(
            label="Đánh Nhanh (Auto)", emoji="⚡", style=discord.ButtonStyle.success, disabled=done, row=1
        )
        btn_auto.callback = self._on_auto_fight
        self.add_item(btn_auto)

        btn_team = discord.ui.Button(label="Đội Hình", emoji="🛡️", style=discord.ButtonStyle.secondary, row=1)
        btn_team.callback = self._on_team
        self.add_item(btn_team)

        btn_refresh = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
        btn_refresh.callback = self._on_refresh
        self.add_item(btn_refresh)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Bảng Phó Bản này thuộc về người chơi khác — hãy gõ `/phoban` để vào phó bản riêng của bạn!",
                ephemeral=True,
            )
            return False
        return True

    async def refresh_message(self, interaction: discord.Interaction) -> None:
        self.overview = await get_dungeon_overview(self.bot.db, self.owner_id)
        self._rebuild_items()
        emb = build_dungeon_embed(self.bot.catalog, self.username, self.overview, self.selected_wing_id)
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=emb, view=self)
        else:
            await interaction.response.edit_message(embed=emb, view=self)

    async def _resolve_team(self) -> list[dict[str, Any]]:
        res = await resolve_battle_team(
            self.bot.db, self.bot.catalog, self.owner_id, RULES_BY_ID["open_masters"], for_defense=False
        )
        return res["team"] if res["ok"] else []

    async def _on_manual_fight(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.overview = await get_dungeon_overview(self.bot.db, self.owner_id)
        wing_info = self._current_wing()
        stage: DungeonStage | None = wing_info["next_stage"]
        if stage is None:
            await interaction.followup.send("🏆 Bạn đã vượt xong 6/6 ải nhánh này tuần này!", ephemeral=True)
            return
        team = await self._resolve_team()
        if not team:
            await interaction.followup.send("⚠️ Bạn chưa có rồng nào trong đội hình để vào Phó Bản!", ephemeral=True)
            return

        dungeon_id = wing_info["dungeon_id"]
        stage_no = stage.stage_no
        state, _ = build_dungeon_battle(self.bot.catalog, self.username, team, dungeon_id, stage_no)
        title = f"{wing_info['emoji']} {stage.title_vi}"
        png = await self.bot.renderer.render_battle_3v3(state, title)

        async def _settle_pve(final_state: BattleState) -> str:
            if final_state.winner_side == 1:
                claimed = await claim_dungeon_stage_victory(
                    self.bot.db, self.bot.catalog, self.owner_id, dungeon_id, stage_no
                )
                await record_dragon_kills(self.bot.db, [u.uid for u in final_state.p1_team], kills_delta=1)
                return format_dungeon_reward_summary(claimed)
            return "💀 **Thất bại!** Đội hình chưa đủ sức vượt ải này — hãy nâng cấp rồng, đổi skill khắc hệ x2.0 (`/doihinh`, `/renluyen`) rồi thử lại miễn phí nhé!"

        battle_view = Battle3v3View(
            self.bot,
            self.owner_id,
            None,
            self.overview["week_id"],
            state,
            on_finish=_settle_pve,
            title_override=title,
        )
        await interaction.followup.send(
            content=f"🏰 **Phó Bản {wing_info['name_vi']} — {stage.title_vi}** • Chọn chiêu thức hoặc bấm **⚡ Tự Đánh Nốt**!",
            file=self.bot.renderer.discord_file(png, "battle"),
            view=battle_view,
        )

    async def _on_auto_fight(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.overview = await get_dungeon_overview(self.bot.db, self.owner_id)
        wing_info = self._current_wing()
        stage: DungeonStage | None = wing_info["next_stage"]
        if stage is None:
            await interaction.followup.send("🏆 Bạn đã vượt xong 6/6 ải nhánh này tuần này!", ephemeral=True)
            return
        team = await self._resolve_team()
        if not team:
            await interaction.followup.send("⚠️ Bạn chưa có rồng nào trong đội hình để vào Phó Bản!", ephemeral=True)
            return

        dungeon_id = wing_info["dungeon_id"]
        stage_no = stage.stage_no
        state, _ = build_dungeon_battle(self.bot.catalog, self.username, team, dungeon_id, stage_no)
        run_auto_battle(self.bot.catalog, state)
        title = f"{wing_info['emoji']} {stage.title_vi}"
        png = await self.bot.renderer.render_battle_3v3(state, title)

        if state.winner_side == 1:
            claimed = await claim_dungeon_stage_victory(
                self.bot.db, self.bot.catalog, self.owner_id, dungeon_id, stage_no
            )
            await record_dragon_kills(self.bot.db, [u.uid for u in state.p1_team], kills_delta=1)
            outcome = format_dungeon_reward_summary(claimed)
        else:
            outcome = (
                f"💀 **Thất bại tại {stage.title_vi}!** "
                "Đừng lo — không mất lượt! Hãy thử **⚔️ Đánh Tay** để canh chiêu hoặc chỉnh đội hình khắc hệ x2.0 nhé."
            )

        await self.refresh_message(interaction)
        await interaction.followup.send(
            content=f"{state.logs[-1]}\n{outcome}",
            file=self.bot.renderer.discord_file(png, "battle"),
        )

    async def _on_team(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        week_id, rule = get_current_week_info()
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        team_info = await get_player_team(self.bot.db, self.bot.catalog, self.owner_id)
        emb = build_team_embed(self.bot.catalog, self.username, team_info, week_id, rule)
        view = TeamBuilderView(self.bot, self.owner_id, self.username, dragons, team_info, rule)
        await interaction.followup.send(embed=emb, view=view, ephemeral=True)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await self.refresh_message(interaction)


# ---------------------------------------------------------------------------
# WORLD BOSS CO-OP UI (/boss)
# ---------------------------------------------------------------------------


def get_boss_sprite_path(assets_dir: Path, catalog: GameCatalog, species_id: str) -> Path | None:
    sp = catalog.dragons.get(species_id)
    if sp is None:
        return None
    p = Path(assets_dir) / "dragons" / f"{sp.id}_{sp.slug}" / "lord.webp"
    return p if p.exists() else None


def build_world_boss_embed(
    catalog: GameCatalog,
    username: str,
    snap: dict[str, Any],
    has_thumbnail: bool = False,
) -> discord.Embed:
    boss = snap["boss"]
    sp = snap["species"]
    defeated = boss["status"] == "DEFEATED"
    bars_broken = int(snap.get("bars_broken") or boss.get("bars_broken") or 0)
    current_bar = int(snap.get("current_bar") or (bars_broken + 1))
    total_dmg_dealt = int(snap.get("total_damage_dealt") or boss.get("total_damage_dealt") or 0)
    el_str = " ".join(f"{catalog.elements[e].emoji} {catalog.elements[e].name_vi}" for e in sp.elements)
    weak_str = (
        " • ".join(f"{e.emoji} **{e.name_vi}**" for e in snap["weak_elements"])
        or "Không khắc chế cứng"
    )
    hp_bar = _bar(int(boss["current_hp"]), int(boss["max_hp"]), width=14)
    if defeated:
        status_block = (
            f"🏆 **BOSS ĐÃ BỊ TIÊU DIỆT!**\n"
            f"⚔️ Đòn kết thúc hạ gục Boss bởi: **{snap['killer_name']}**\n"
            f"🎁 Tất cả đồng đội đã tham chiến hãy bấm **🎁 Nhận Quà Hạ Boss** bên dưới!"
        )
    else:
        bar_clear_banner = ""
        if bars_broken >= 1:
            killer_txt = f" *(phá Thanh #1: **{snap['killer_name']}**)*" if snap.get("killer_name") else ""
            bar_clear_banner = (
                f"🏆 **ĐÃ PHÁ {bars_broken} THANH MÁU!**{killer_txt} — "
                f"Bấm ngay **🎁 Nhận Quà Hạ Boss** & **🎯 Nhận Mốc**!\n"
                f"🔄 *Chế độ Đa Thanh Máu: Boss mở tiếp **Thanh #{current_bar}** (+15% HP/thanh) để đồng đội chưa đánh vẫn tham chiến được.*\n"
            )
        status_block = (
            f"{bar_clear_banner}"
            f"❤️ **HP Chung Toàn Server (Thanh #{current_bar}):** `{hp_bar}` **{int(boss['current_hp']):,} / {int(boss['max_hp']):,}** (`{snap['hp_pct']}%`)\n"
            f"💥 **Tiến độ server:** Đã phá **{bars_broken} thanh** • Tổng ST: **{total_dmg_dealt:,}**\n"
            f"⚔️ **Khắc Hệ Gây Sát Thương x2.0:** {weak_str}"
        )

    lb_lines: list[str] = []
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    for idx, row in enumerate(snap["leaderboard"][:10], start=1):
        medal = medals.get(idx, f"`#{idx:02d}`")
        lb_lines.append(
            f"{medal} **{row['username'] or 'Player'}** — 💥 `{int(row['total_damage']):,}` dmg ({row['attacks_used']} lượt)"
        )
    lb_text = "\n".join(lb_lines) if lb_lines else "*Chưa ai mở combat hôm nay — hãy là người tiên phong!*"

    cd_note = f" • ⏳ Hồi chiêu `{snap['cooldown_left_sec']}s`" if snap["cooldown_left_sec"] > 0 and not defeated else ""
    claim_note = " • 🎁 **Sẵn sàng nhận quà!**" if snap["can_claim_clear"] else (" • ✅ Đã nhận quà" if snap["claimed_clear"] else "")
    ready_ms = [
        m for m in (list(snap.get("personal_milestones") or []) + list(snap.get("server_milestones") or []))
        if m.get("can_claim")
    ]
    ms_note = f" • 🎯 **{len(ready_ms)} mốc sẵn sàng nhận!**" if ready_ms else ""

    emb = discord.Embed(
        title=f"🐉 BOSS THẾ GIỚI ({boss['day_key']}) — {boss['boss_name']} [Thanh #{current_bar}]",
        description=(
            f"**Chủng loài:** `#{sp.id}` **{sp.name_vi}** *(Rarity {sp.rarity} • Lv.{boss['boss_level']} — tự động scale theo lực chiến server)*\n"
            f"**Nguyên tố:** {el_str}\n\n"
            f"{status_block}"
        ),
        color=discord.Color.green() if (defeated or bars_broken >= 1) else discord.Color.dark_red(),
    )
    emb.add_field(name="🏆 Bảng Sát Thương Co-op Toàn Server", value=lb_text, inline=False)
    emb.add_field(
        name=f"📊 Chiến Tích Của {username}",
        value=(
            f"💥 Tổng sát thương: **{snap['my_damage']:,}** • "
            f"⚔️ Lượt hôm nay: **{snap['attacks_left']}/{snap['attacks_max']}**{cd_note}{claim_note}{ms_note}"
        ),
        inline=False,
    )
    r1, r2, r3 = RANK_BONUSES[1], RANK_BONUSES[2], RANK_BONUSES[3]
    emb.add_field(
        name="🎁 Cơ Chế Phần Thưởng Co-op (Đa Thanh Máu — Không Khóa Người Đến Sau!)",
        value=(
            f"• **Mỗi lượt đánh:** `+1,500 → 12,000 🪙` & `+400 → 4,500 🍖` theo sát thương.\n"
            f"• **Quà Hạ Thanh #1 (Mọi người tham chiến):** `+{CLEAR_REWARD_ORBS} Mảnh {sp.name_vi}`, `+{CLEAR_REWARD_GOLD:,} 🪙`, `+{CLEAR_REWARD_FOOD:,} 🍖`.\n"
            f"• **🥇 Top 1 Sát Thương:** thêm `+{r1['orbs']} Mảnh`, `+{r1['gold']:,} 🪙`, `+{r1['food']:,} 🍖`\n"
            f"• **🥈 Top 2 Sát Thương:** thêm `+{r2['orbs']} Mảnh`, `+{r2['gold']:,} 🪙`, `+{r2['food']:,} 🍖`\n"
            f"• **🥉 Top 3 Sát Thương:** thêm `+{r3['orbs']} Mảnh`, `+{r3['gold']:,} 🪙`, `+{r3['food']:,} 🍖`\n"
            f"• **🎯 Mốc Cá Nhân & Phá 1/3/5/8 Thanh Server:** Bấm **🎯 Nhận Mốc** (hoặc `/web`) nhận thêm Vàng, Xu Vinh Quang, Mảnh Boss & Joker!"
        ),
        inline=False,
    )
    if has_thumbnail:
        emb.set_thumbnail(url="attachment://boss_sprite.webp")
    emb.set_footer(text="Boss Đa Thanh Máu: hạ hết Thanh #1 sẽ mở Quà Hạ Boss và tiếp tục sang Thanh #2 (+15% HP) cho cả server đua sát thương! Reset 00:00 mỗi ngày.")
    return emb


class WorldBossView(discord.ui.View):
    """Shared Co-op World Boss Board — any server member can attack, refresh, or claim clear rewards!"""

    def __init__(self, bot: "DragonRealmBot", snap: dict[str, Any]) -> None:
        super().__init__(timeout=600.0)
        self.bot = bot
        self._sync_buttons(snap)

    def _sync_buttons(self, snap: dict[str, Any]) -> None:
        defeated = snap["boss"]["status"] == "DEFEATED"
        bars_broken = int(snap.get("bars_broken") or snap["boss"].get("bars_broken") or 0)
        bar1_cleared = defeated or bars_broken >= 1
        self.btn_attack.disabled = defeated
        self.btn_claim.disabled = not bar1_cleared
        if hasattr(self, "btn_buy_attempt"):
            self.btn_buy_attempt.disabled = defeated

    async def _refresh_board(self, interaction: discord.Interaction, user_id: int, username: str) -> dict[str, Any]:
        snap = await get_world_boss_snapshot(self.bot.db, self.bot.catalog, user_id)
        self._sync_buttons(snap)
        sprite = get_boss_sprite_path(self.bot.renderer.assets_dir, self.bot.catalog, snap["boss"]["species_id"])
        emb = build_world_boss_embed(self.bot.catalog, username, snap, has_thumbnail=(sprite is not None))
        files = [discord.File(str(sprite), filename="boss_sprite.webp")] if sprite is not None else []
        try:
            await interaction.message.edit(embed=emb, attachments=files, view=self)
        except Exception:
            pass
        return snap

    @discord.ui.button(label="Đánh Boss (3v3)", emoji="⚔️", style=discord.ButtonStyle.danger, row=0)
    async def btn_attack(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        uid = interaction.user.id
        uname = interaction.user.display_name
        await ensure_player(self.bot.db, uid, uname)

        team_res = await resolve_battle_team(
            self.bot.db, self.bot.catalog, uid, RULES_BY_ID["open_masters"], for_defense=False
        )
        if not team_res["ok"]:
            await interaction.followup.send("⚠️ Bạn chưa có rồng nào trong đội hình để đánh Boss!", ephemeral=True)
            return

        try:
            res = await attack_world_boss(self.bot.db, self.bot.catalog, uid, uname, team_res["team"])
            await record_dragon_kills(self.bot.db, [u.uid for u in res["battle_state"].p1_team], kills_delta=1)
            q_res = await record_quest_action(self.bot.db, uid, "attack_boss", amount=1)
            q_note = format_quest_credit_note(q_res)
        except ValueError as exc:
            await self._refresh_board(interaction, uid, uname)
            await interaction.followup.send(f"{exc}", ephemeral=True)
            return

        await self._refresh_board(interaction, uid, uname)
        png = await self.bot.renderer.render_battle_3v3(res["battle_state"], res["boss_name"])
        hp_pct = max(0, min(100, int(round(res["hp_after"] / max(1, res["max_hp"]) * 100))))

        cur_bar = int(res.get("current_bar") or 1)
        broken_now = int(res.get("bars_broken_this_hit") or 0)
        if res["killed"]:
            msg = (
                f"🏆🔥 **PHÁ VỠ {max(1, broken_now)} THANH MÁU!** **{uname}** vừa tung đòn quyết định gây **{res['damage_dealt']:,} sát thương** lên **{res['boss_name']}**!\n"
                f"🔄 Boss chuyển sang **Thanh #{cur_bar}** (**{res['hp_after']:,}/{res['max_hp']:,} HP**, `{hp_pct}%`) để đồng đội chưa đánh vẫn tham chiến được • Lượt còn lại: **{res['attacks_left']}/{res.get('attacks_max', 3)}**\n"
                f"🎁 Thưởng lượt đánh: **+{res['hit_gold']:,} 🪙**, **+{res['hit_food']:,} 🍖**{q_note}\n"
                f"📣 *Tất cả đồng đội đã tham gia đánh Boss hôm nay hãy bấm nút **🎁 Nhận Quà Hạ Boss** & **🎯 Nhận Mốc** trên bảng Boss để nhận thưởng + thưởng Top 1–3 Sát Thương!*"
            )
        else:
            msg = (
                f"⚔️ **{uname}** xuất kích gây **{res['damage_dealt']:,} sát thương** lên **{res['boss_name']}**!\n"
                f"❤️ HP Thanh #{cur_bar} còn lại: **{res['hp_after']:,}/{res['max_hp']:,}** (`{hp_pct}%`) • "
                f"Lượt còn lại của bạn: **{res['attacks_left']}/{res.get('attacks_max', 3)}**\n"
                f"🎁 Thưởng lượt đánh: **+{res['hit_gold']:,} 🪙**, **+{res['hit_food']:,} 🍖**{q_note}"
            )
        await interaction.followup.send(content=msg, file=self.bot.renderer.discord_file(png, "boss_battle"))

    @discord.ui.button(label="Nhận Quà Hạ Boss", emoji="🎁", style=discord.ButtonStyle.success, row=0)
    async def btn_claim(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        uid = interaction.user.id
        uname = interaction.user.display_name
        await ensure_player(self.bot.db, uid, uname)
        try:
            res = await claim_world_boss_clear_reward(self.bot.db, self.bot.catalog, uid)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return

        await self._refresh_board(interaction, uid, uname)
        rank_labels = {
            1: "\n🥇 **TOP 1 SÁT THƯƠNG (MVP)!** *(Đã cộng thưởng Hạng 1!)*",
            2: "\n🥈 **TOP 2 SÁT THƯƠNG!** *(Đã cộng thưởng Hạng 2!)*",
            3: "\n🥉 **TOP 3 SÁT THƯƠNG!** *(Đã cộng thưởng Hạng 3!)*",
        }
        rank_tag = rank_labels.get(int(res.get("rank", 0)), "")
        await interaction.followup.send(
            f"🎁 **Đã nhận Quà Hạ Boss {res['boss_name']}!**{rank_tag}\n"
            f"Nhận: **+{res['orbs_reward']} Mảnh {res['species_name']}** • **+{res['gold_reward']:,} 🪙** • **+{res['food_reward']:,} 🍖**!",
            ephemeral=True,
        )

    @discord.ui.button(label="Nhận Mốc", emoji="🎯", style=discord.ButtonStyle.primary, row=0)
    async def btn_claim_milestones(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        uid = interaction.user.id
        uname = interaction.user.display_name
        await ensure_player(self.bot.db, uid, uname)
        snap = await get_world_boss_snapshot(self.bot.db, self.bot.catalog, uid)
        ready = [
            m for m in (list(snap.get("personal_milestones") or []) + list(snap.get("server_milestones") or []))
            if m.get("can_claim")
        ]
        if not ready:
            await interaction.followup.send(
                "🎯 Bạn chưa có Mốc Sát Thương Cá Nhân hoặc Rương Phá Thanh Server nào sẵn sàng nhận hôm nay.",
                ephemeral=True,
            )
            return

        total_gold = total_food = total_coins = total_orbs = 0
        jokers: dict[str, int] = {}
        labels: list[str] = []
        for m in ready:
            try:
                res = await claim_world_boss_milestone(self.bot.db, self.bot.catalog, uid, str(m["key"]))
            except ValueError:
                continue
            labels.append(str(res["label"]))
            total_gold += int(res["gold"])
            total_food += int(res["food"])
            total_coins += int(res["arena_coins"])
            total_orbs += int(res["boss_orbs"])
            if res.get("joker_rarity") and int(res.get("joker_qty") or 0) > 0:
                jr = str(res["joker_rarity"])
                jokers[jr] = jokers.get(jr, 0) + int(res["joker_qty"])

        if not labels:
            await interaction.followup.send("⚠️ Các mốc thưởng này đã được nhận trước đó rồi!", ephemeral=True)
            return

        await self._refresh_board(interaction, uid, uname)
        parts = [f"**+{total_gold:,} 🪙**", f"**+{total_food:,} 🍖**", f"**+{total_coins} 🏅 Xu**"]
        if total_orbs > 0:
            parts.append(f"**+{total_orbs} 🔮 Mảnh Boss**")
        for jr, jq in jokers.items():
            parts.append(f"**+{jq} 🃏 Joker ({jr})**")
        await interaction.followup.send(
            f"🎯 **Đã nhận {len(labels)} Mốc Boss** ({', '.join(labels)})!\n"
            f"🎁 Tổng thưởng: {' • '.join(parts)}",
            ephemeral=True,
        )

    @discord.ui.button(label="Đội Hình", emoji="🛡️", style=discord.ButtonStyle.secondary, row=0)
    async def btn_team(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        uid = interaction.user.id
        uname = interaction.user.display_name
        await ensure_player(self.bot.db, uid, uname)
        week_id, rule = get_current_week_info()
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, uid)
        team_info = await get_player_team(self.bot.db, self.bot.catalog, uid)
        emb = build_team_embed(self.bot.catalog, uname, team_info, week_id, rule)
        view = TeamBuilderView(self.bot, uid, uname, dragons, team_info, rule)
        await interaction.followup.send(embed=emb, view=view, ephemeral=True)

    @discord.ui.button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        await self._refresh_board(interaction, interaction.user.id, interaction.user.display_name)

    @discord.ui.button(
        label=f"Mua Lượt ({WORLD_BOSS_EXTRA_ATTEMPT_GEMS}💎)",
        emoji="➕",
        style=discord.ButtonStyle.primary,
        row=1,
    )
    async def btn_buy_attempt(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        uid = interaction.user.id
        uname = interaction.user.display_name
        await ensure_player(self.bot.db, uid, uname)
        try:
            res = await buy_world_boss_attempt(self.bot.db, self.bot.catalog, uid)
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return
        await self._refresh_board(interaction, uid, uname)
        await interaction.followup.send(
            f"⚔️ Đã mua thêm **+1 lượt đánh Boss Thế Giới** (`-{res['gems_spent']} 💎` | Còn `{res['new_gems_balance']:,} 💎`)!\n"
            f"• Lượt đánh hôm nay: **{res['attacks_left']}/{res['attacks_max']}** (đã mua {res['extra_bought']}/{res['extra_max']} lượt thêm).",
            ephemeral=True,
        )
