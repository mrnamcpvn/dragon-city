from __future__ import annotations

import asyncio
import io
import logging
import random
import time
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.config import settings
from bot.engine.alliance_engine import format_alliance_credit_note, record_alliance_action
from bot.engine.arena_rules import get_current_week_info, validate_team_for_rule
from bot.engine.battle_engine import (
    ARENA_COOLDOWN_SEC,
    ARENA_MAX_ENERGY,
    ARENA_REFILL_GEMS,
    ARENA_REGEN_SEC,
    consume_arena_energy,
    create_battle,
    get_arena_energy,
    run_auto_battle,
    run_bo3_arena_battle,
    settle_arena_match,
)
from bot.engine.campaign_engine import get_campaign_overview
from bot.engine.catalog import RARITY_META, GameCatalog, load_catalog
from bot.engine.dragon_engine import list_player_dragons, resolve_player_dragon
from bot.engine.dungeon_engine import WING_ORDER, get_dungeon_overview
from bot.engine.duel_engine import create_live_duel, get_duel_bet_summary
from bot.engine.economy import ensure_player, player_exists
from bot.engine.perk_rank_engine import record_dragon_kills
from bot.engine.quest_engine import format_quest_credit_note, record_quest_action
from bot.engine.race_engine import format_race_credit_note, record_race_action
from bot.engine.roguelike_engine import (
    ROGUELIKE_MAZE_ENABLED,
    ROGUELIKE_MAZE_LOCKED_MSG,
    get_roguelike_leaderboard,
    get_roguelike_state,
)
from bot.engine.team_engine import (
    SQUAD_NAMES_VI,
    get_player_squads,
    get_player_team,
    pick_auto_team_for_rule,
    resolve_arena_bo3_squads,
    resolve_battle_team,
    set_team_slot,
)
from bot.engine.vip_engine import get_party_buff_until
from bot.engine.wild_spawn import mark_wild_spawn_sent, record_wild_spawn_activity, spawn_wild_dragon
from bot.engine.world_boss_engine import get_world_boss_snapshot
from bot.views.campaign_views import CampaignHubView, build_campaign_hub_embed
from bot.views.duel_views import DuelLobbyView, build_duel_lobby_embed
from bot.views.m2_views import ArenaRefillView, Battle3v3View, WildSpawnView
from bot.views.pve_views import (
    DungeonHubView,
    WorldBossView,
    build_dungeon_embed,
    build_world_boss_embed,
    get_boss_sprite_path,
)
from bot.views.roguelike_views import RoguelikeTowerView, build_roguelike_embed
from bot.views.team_training_views import TeamBuilderView, TeamQuickFixView, build_team_embed

if TYPE_CHECKING:
    from bot.main import DragonRealmBot

log = logging.getLogger("dragon_realm.wild")


class CombatWildCog(commands.Cog):
    def __init__(self, bot: "DragonRealmBot") -> None:
        self.bot = bot
        self._spawn_lock = asyncio.Lock()
        self.party_buff_until = 0

    def _build_valid_team(self, dragons: list[dict], rule) -> list[dict]:
        """Pick top up to 3 dragons complying with the current Weekly Arena Rule."""
        return pick_auto_team_for_rule(self.bot.catalog, dragons, rule)

    async def _dragon_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        dragons.sort(
            key=lambda d: (
                int(RARITY_META.get(d["rarity"], {}).get("order", 0)),
                int(d["level"]),
                int(d["stars"]),
                int(d["species_id"]),
            ),
            reverse=True,
        )
        q = (current or "").strip().lower().lstrip("#")
        choices: list[app_commands.Choice[str]] = []
        for d in dragons:
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            label = f"#{d['species_id']} {d['name_vi']} ({d['rarity']} • Lv.{d['level']}{star_txt})"
            if not q or q in label.lower() or q in d["species_id"]:
                choices.append(app_commands.Choice(name=label[:100], value=d["dragon_uid"]))
            if len(choices) >= 25:
                break
        return choices

    def _pve_catalog(self) -> GameCatalog:
        cat = getattr(self.bot, "pve_catalog", None)
        if cat is None:
            cat = load_catalog(settings.data_dir, active_phase=4)
            try:
                self.bot.pve_catalog = cat
            except Exception:
                pass
        return cat

    def _generate_bot_opponent(self, avg_level: int, rule, count: int = 3) -> list[dict]:
        k = max(1, min(3, int(count)))
        pve_cat = self._pve_catalog()
        pool = [
            sp
            for sp in pve_cat.dragons.values()
            if sp.rarity not in rule.banned_rarities
            and not any(el in rule.banned_elements for el in sp.elements)
            and sp.rarity in ("C", "R", "VR", "E")
        ]
        picks = random.sample(pool, k=min(k, len(pool)))
        if k == 3 and rule.require_min_common_or_rare > 0:
            low_pool = [sp for sp in pool if sp.rarity in ("C", "R")]
            lows = sum(1 for sp in picks if sp.rarity in ("C", "R"))
            if lows < rule.require_min_common_or_rare and low_pool:
                picks[-1] = random.choice(low_pool)
        return [
            {"species_id": sp.id, "level": max(1, min(40, avg_level + random.randint(-2, 2))), "stars": 0}
            for sp in picks
        ]

    def _generate_bot_bo3_squads(self, p1_squads: list[list[dict]], rule) -> list[list[dict]]:
        all_p1 = [d for sq in p1_squads for d in sq]
        fallback_lv = int(sum(d["level"] for d in all_p1) / max(1, len(all_p1))) if all_p1 else 10
        out: list[list[dict]] = []
        for sq in p1_squads:
            if not sq:
                out.append(self._generate_bot_opponent(fallback_lv, rule, count=1))
            else:
                sq_lv = int(sum(d["level"] for d in sq) / max(1, len(sq)))
                out.append(self._generate_bot_opponent(sq_lv, rule, count=len(sq)))
        return out

    async def _handle_wild_channel_activity(self, channel: discord.abc.Messageable) -> None:
        channel_id = getattr(channel, "id", 0)
        if not channel_id or channel_id != settings.wild_spawn_channel_id:
            return
        async with self._spawn_lock:
            res = await record_wild_spawn_activity(self.bot.db, channel_id)
        if res["should_spawn"]:
            log.info(
                "[WILD] Auto-spawn triggered in channel %s! Next random cooldown: %ds",
                channel_id,
                res["next_interval_sec"],
            )
            await self._trigger_wild_spawn(channel)
        elif res["msg_count"] % 25 == 0:
            log.info(
                "[WILD] Channel %s activity: %d/%d msgs | cooldown left: %ds",
                channel_id,
                res["msg_count"],
                res["threshold"],
                res["cooldown_left_sec"],
            )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not settings.wild_spawn_channel_id:
            return
        if message.channel.id != settings.wild_spawn_channel_id:
            return
        await self._handle_wild_channel_activity(message.channel)

    @commands.Cog.listener()
    async def on_app_command_completion(
        self,
        interaction: discord.Interaction,
        command: app_commands.Command | app_commands.ContextMenu,
    ) -> None:
        if not settings.wild_spawn_channel_id or interaction.channel_id != settings.wild_spawn_channel_id:
            return
        if getattr(interaction.user, "bot", False) or getattr(command, "name", "") == "ronglac":
            return
        if interaction.channel is not None:
            await self._handle_wild_channel_activity(interaction.channel)

    async def _trigger_wild_spawn(
        self,
        channel: discord.abc.Messageable,
        forced_rarity: str | None = None,
    ) -> dict:
        db_party_until = await get_party_buff_until(self.bot.db)
        party_on = int(time.time()) < max(self.party_buff_until, db_party_until)
        sp = await spawn_wild_dragon(
            self.bot.db,
            self.bot.catalog,
            getattr(channel, "id", 0),
            party_buff_active=party_on,
            forced_rarity=forced_rarity,
        )
        # Public wild spawn card intentionally omits CAPTCHA to defeat on_message pre-solvers;
        # each player receives a unique Ephemeral Kinetic Animated GIF after clicking an element.
        png = await self.bot.renderer.render_wild_spawn(
            sp["species_id"],
            is_shiny=sp["is_shiny"],
            party_buff_active=party_on,
            captcha_code="",
            challenge=None,
        )
        view = WildSpawnView(self.bot, sp["spawn_id"], sp["choices"])
        await channel.send(
            content="🕸️ **Một con Rồng Lạc bí ẩn vừa bay ngang qua!** Nhanh tay bấm đúng **Nguyên Tố** theo vòng hào quang để nhận **mã GIF động xác minh** & bắt ngay!",
            file=self.bot.renderer.discord_file(png, "wild_spawn"),
            view=view,
        )
        await mark_wild_spawn_sent(self.bot.db, sp["spawn_id"])
        return sp

    @app_commands.command(name="ronglac", description="[Admin] Thả ngay 1 con Rồng Lạc sự kiện trên kênh (tùy chọn C/R/VR/E/L).")
    @app_commands.describe(do_hiem="Chọn độ hiếm Rồng Lạc muốn thả (bỏ trống để ngẫu nhiên theo tỷ lệ chuẩn)")
    @app_commands.choices(
        do_hiem=[
            app_commands.Choice(name="⚪ Common (C)", value="C"),
            app_commands.Choice(name="🔵 Rare (R)", value="R"),
            app_commands.Choice(name="🟣 Very Rare (VR)", value="VR"),
            app_commands.Choice(name="🟠 Epic (E)", value="E"),
            app_commands.Choice(name="🟡 Legendary (L)", value="L"),
        ]
    )
    @app_commands.default_permissions(administrator=True)
    async def cmd_spawn_wild(
        self,
        interaction: discord.Interaction,
        do_hiem: str | None = None,
    ) -> None:
        perms = getattr(interaction.user, "guild_permissions", None)
        if not interaction.guild or not perms or not perms.administrator:
            await interaction.response.send_message(
                "🚫 Chỉ **Admin** mới có quyền dùng `/ronglac`! Rồng Lạc sẽ tự xuất hiện ngẫu nhiên khi mọi người chat trong kênh.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            sp = await self._trigger_wild_spawn(interaction.channel, forced_rarity=do_hiem)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return
        shiny_tag = " ✨ Shiny" if sp["is_shiny"] else ""
        await interaction.followup.send(
            f"✅ Đã thả Rồng Lạc sự kiện **#{sp['species_id']} {sp['name_vi']} ({sp['rarity']}{shiny_tag})** lên kênh!",
            ephemeral=True,
        )

    @app_commands.command(name="arena", description="Xem Luật Đấu Trường tuần này và Bảng Xếp Hạng ELO 13 người.")
    async def cmd_arena(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        week_id, rule = get_current_week_info()
        cur = await self.bot.db.execute(
            "SELECT username, arena_elo FROM players ORDER BY arena_elo DESC LIMIT 13"
        )
        rows = await cur.fetchall()
        lb = "\n".join(
            f"`#{i+1:02d}` **{r['username'] or 'Player'}** — 🏆 `{r['arena_elo']} ELO`"
            for i, r in enumerate(rows)
        ) or "Chưa có dữ liệu xếp hạng."
        en = await get_arena_energy(self.bot.db, interaction.user.id)
        if en["energy"] < en["max_energy"]:
            mins, secs = divmod(en["next_regen_in_sec"], 60)
            energy_line = f"⚡ Thể Lực Đấu Trường của bạn: **{en['energy']}/{en['max_energy']}** *(hồi +1 sau {mins}p {secs:02d}s)*"
        else:
            energy_line = f"⚡ Thể Lực Đấu Trường của bạn: **{en['energy']}/{en['max_energy']}** *(đầy)*"
        team_info = await get_player_team(self.bot.db, self.bot.catalog, interaction.user.id)
        if team_info["has_custom_team"]:
            slot_str = " → ".join(
                f"S{idx}: **{team_info['slots'][idx]['name_vi']}** (Lv.{team_info['slots'][idx]['level']})"
                for idx in (1, 2, 3)
                if team_info["slots"].get(idx) is not None
            )
            team_line = f"🛡️ Đội hình tự chọn (Công & Thủ): {slot_str}"
        else:
            team_line = "🛡️ Đội hình: *Chưa tự gán (tự lấy Top 3 mạnh nhất — dùng `/doihinh` để build team Slot 1→3)*"
        emb = discord.Embed(
            title=f"⚔️ Đấu Trường Tuần {week_id} — {rule.name_vi}",
            description=(
                f"**Luật tuần này:** {rule.description_vi}\n"
                f"{energy_line}\n"
                f"{team_line}\n"
                f"*(Tối đa {ARENA_MAX_ENERGY} lượt • Hồi 1 lượt/{ARENA_REGEN_SEC // 60}p • Chờ {ARENA_COOLDOWN_SEC}s/trận • Tái đấu cùng 1 người cách 30p)*\n\n"
                f"**🏆 Bảng Xếp Hạng ELO Server:**\n{lb}"
            ),
            color=discord.Color.gold(),
        )
        emb.set_footer(text=f"Dùng /doihinh để xếp team 1→3 • /dau để chiến 3v3 • Hết lượt nạp {ARENA_MAX_ENERGY} lượt bằng {ARENA_REFILL_GEMS} Gems!")
        await interaction.followup.send(
            embed=emb,
            view=ArenaRefillView(
                self.bot,
                interaction.user.id,
                username=interaction.user.display_name,
                show_refill=(en["energy"] < en["max_energy"]),
            ),
        )

    @app_commands.command(
        name="doihinh",
        description="Tự xây đội hình Đấu Trường 3v3 (gán Slot 1 → Slot 3, dùng cho cả Công & Thủ PvP).",
    )
    @app_commands.describe(
        slot_1="Gán nhanh rồng vào Slot 1 (Tiên Phong — tùy chọn)",
        slot_2="Gán nhanh rồng vào Slot 2 (Trung Quân — tùy chọn)",
        slot_3="Gán nhanh rồng vào Slot 3 (Hậu Vệ — tùy chọn)",
    )
    @app_commands.autocomplete(slot_1=_dragon_autocomplete, slot_2=_dragon_autocomplete, slot_3=_dragon_autocomplete)
    async def cmd_team(
        self,
        interaction: discord.Interaction,
        slot_1: str | None = None,
        slot_2: str | None = None,
        slot_3: str | None = None,
    ) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        if not dragons:
            await interaction.followup.send("Bạn chưa sở hữu con rồng nào để xếp đội hình!")
            return

        notes: list[str] = []
        for idx, query in ((1, slot_1), (2, slot_2), (3, slot_3)):
            if not query:
                continue
            d = resolve_player_dragon(dragons, query)
            if d is None:
                await interaction.followup.send(
                    f"⚠️ Không tìm thấy rồng khớp `{query}` cho Slot {idx}. Hãy chọn từ danh sách gợi ý!",
                    ephemeral=True,
                )
                return
            res = await set_team_slot(self.bot.db, self.bot.catalog, interaction.user.id, idx, d["dragon_uid"])
            notes.append(f"Slot {idx} → **{res['dragon_name']}**")

        week_id, rule = get_current_week_info()
        team_info = await get_player_team(self.bot.db, self.bot.catalog, interaction.user.id)
        squads_info = await get_player_squads(self.bot.db, self.bot.catalog, interaction.user.id)
        view = TeamBuilderView(
            self.bot,
            interaction.user.id,
            interaction.user.display_name,
            dragons,
            team_info,
            rule,
            squads_info=squads_info,
        )
        emb = build_team_embed(
            self.bot.catalog,
            interaction.user.display_name,
            team_info,
            week_id,
            rule,
            active_slot=view.active_slot,
            squads_info=squads_info,
            active_squad=view.active_squad,
        )
        if notes:
            await interaction.followup.send(
                content=f"✅ Đã cập nhật đội hình: {' • '.join(notes)}", embed=emb, view=view
            )
        else:
            await interaction.followup.send(embed=emb, view=view)

    @app_commands.command(name="dau", description="Đấu Trường Bo3 (3 Đội: Trước/Giữa/Sau, thắng 2 ván thắng trận • tốn 1 Thể Lực).")
    @app_commands.describe(
        doi_thu="Thách đấu đồng đội trong team (bỏ trống để đánh Bot Arena)",
        vi_tri="Đảo thứ tự 3 đội cho trận này (tùy chọn, mặc định Trước-Giữa-Sau)",
        danh_nhanh="Bật True để Auto đánh xong ngay",
    )
    @app_commands.choices(
        vi_tri=[
            app_commands.Choice(name="1-2-3: Trước • Giữa • Sau (Mặc định)", value="1-2-3"),
            app_commands.Choice(name="2-1-3: Giữa • Trước • Sau", value="2-1-3"),
            app_commands.Choice(name="3-2-1: Sau • Giữa • Trước", value="3-2-1"),
            app_commands.Choice(name="2-3-1: Giữa • Sau • Trước", value="2-3-1"),
            app_commands.Choice(name="3-1-2: Sau • Trước • Giữa", value="3-1-2"),
            app_commands.Choice(name="1-3-2: Trước • Sau • Giữa", value="1-3-2"),
        ]
    )
    async def cmd_battle(
        self,
        interaction: discord.Interaction,
        doi_thu: discord.Member | None = None,
        vi_tri: str | None = None,
        danh_nhanh: bool = False,
    ) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        week_id, rule = get_current_week_info()
        sq_order = [int(x) for x in vi_tri.split("-")] if vi_tri else None
        p1_res = await resolve_arena_bo3_squads(
            self.bot.db, self.bot.catalog, interaction.user.id, rule, for_defense=False, squad_order=sq_order
        )
        if not p1_res["ok"]:
            if p1_res["source"] == "CUSTOM":
                await interaction.followup.send(
                    f"⚠️ **Đội hình Bo3 của bạn chưa hợp lệ cho Luật Tuần `{week_id}` ({rule.name_vi}):**\n"
                    f"👉 {p1_res['error']}\n"
                    "Bấm nút bên dưới để **Auto Xếp 3 Đội Hợp Luật** hoặc mở `/doihinh` chỉnh lại nhé!",
                    view=TeamQuickFixView(self.bot, interaction.user.id, interaction.user.display_name),
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(f"⚠️ Đội hình của bạn chưa hợp lệ cho luật tuần này: {p1_res['error']}", ephemeral=True)
            return
        p1_squads = p1_res["squads"]

        target_pvp_id = doi_thu.id if (doi_thu and not doi_thu.bot and doi_thu.id != interaction.user.id) else None
        if target_pvp_id is not None and not await player_exists(self.bot.db, target_pvp_id):
            await interaction.followup.send(
                f"⚠️ Người chơi **{doi_thu.display_name}** chưa tham gia Dragon Realm — không thể khiêu chiến!",
                ephemeral=True,
            )
            return
        energy_res = await consume_arena_energy(self.bot.db, interaction.user.id, target_user_id=target_pvp_id)
        if not energy_res["ok"]:
            if energy_res.get("reason") == "NO_ENERGY":
                await interaction.followup.send(
                    energy_res["message"],
                    view=ArenaRefillView(self.bot, interaction.user.id, username=interaction.user.display_name),
                    ephemeral=True,
                )
            else:
                await interaction.followup.send(energy_res["message"], ephemeral=True)
            return
        energy_tag = f"⚡ Thể Lực còn: **{energy_res['energy_left']}/{energy_res['max_energy']}**"

        p2_id: int | None = None
        if doi_thu and not doi_thu.bot and doi_thu.id != interaction.user.id:
            p2_res = await resolve_arena_bo3_squads(self.bot.db, self.bot.catalog, doi_thu.id, rule, for_defense=True)
            p2_squads = p2_res["squads"] if p2_res["ok"] else []
            p2_name = doi_thu.display_name
            p2_id = doi_thu.id
            if not any(p2_squads):
                p2_squads = self._generate_bot_bo3_squads(p1_squads, rule)
                p2_name = "Đội Hộ Vệ Arena"
                p2_id = None
        else:
            p2_squads = self._generate_bot_bo3_squads(p1_squads, rule)
            p2_name = "Đội Hộ Vệ Arena"

        bo3 = run_bo3_arena_battle(
            self._pve_catalog(), rule, interaction.user.display_name, p1_squads, p2_name, p2_squads
        )
        sweep_win = bool(bo3["winner_side"] == 1 and bo3["is_sweep"])
        settled = await settle_arena_match(
            self.bot.db,
            match_id=bo3["match_id"],
            week_id=week_id,
            rule_id=rule.rule_id,
            p1_id=interaction.user.id,
            p2_id=p2_id,
            winner_side=bo3["winner_side"],
            state_summary={"bo3": True, "score": f"{bo3['p1_wins']}-{bo3['p2_wins']}", "winner_side": bo3["winner_side"]},
            sweep_bonus=sweep_win,
        )
        race_note = ""
        if bo3["winner_side"] == 1 and not settled.get("already_settled"):
            r_res = await record_race_action(self.bot.db, interaction.user.id, "win_arena", amount=1) if p2_id is not None else {}
            a_res = await record_alliance_action(
                self.bot.db, interaction.user.id, "arena_win", amount=1, opponent_user_id=p2_id
            )
            played_uids = list(dict.fromkeys(u.uid for rnd in bo3["rounds"] if rnd.get("state") for u in rnd["state"].p1_team))
            rk_ups = (
                await record_dragon_kills(self.bot.db, played_uids, kills_delta=1)
                if (settled.get("is_pvp") and played_uids)
                else []
            )
            rk_note = " • 🏅 **Thăng Hạng Chiến Đấu!**" if rk_ups else ""
            q_res = await record_quest_action(self.bot.db, interaction.user.id, "win_arena", amount=1)
            race_note = (
                format_race_credit_note(r_res)
                + format_alliance_credit_note(a_res)
                + format_quest_credit_note(q_res)
                + rk_note
            )

        last_state = next((rnd["state"] for rnd in reversed(bo3["rounds"]) if rnd.get("state") is not None), None)
        round_lines = "\n".join(rnd["note"] for rnd in bo3["rounds"])
        sweep_tag = "\n🔥 **THƯỞNG QUÉT SẠCH 2-0:** +20% Vàng!" if sweep_win else ""
        elo_line = (
            f"🎖️ ELO: **{settled['p1_elo_before']} → {settled['p1_elo_after']}**"
            if settled.get("is_pvp")
            else f"🤖 **Bot Arena:** ELO giữ nguyên (**{settled['p1_elo_before']}**) *(chỉ PvP mới tính ELO, Rank Rồng, Đua Rồng & Đua Bang)*"
        )
        emb = discord.Embed(
            title=f"⚔️ Kết Quả Đấu Trường Bo3: {interaction.user.display_name} ({bo3['p1_wins']} - {bo3['p2_wins']}) {p2_name}",
            description=(
                f"{round_lines}{sweep_tag}\n\n"
                f"{elo_line} | "
                f"Thưởng: **+{settled['gold_reward']:,} 🪙**, **+{settled['food_reward']:,} 🍖** | {energy_tag}{race_note}"
            ),
            color=discord.Color.green() if bo3["winner_side"] == 1 else discord.Color.red(),
        )
        if last_state is not None:
            png = await self.bot.renderer.render_battle_3v3(last_state, f"{rule.name_vi} (Ván quyết định)")
            await interaction.followup.send(embed=emb, file=self.bot.renderer.discord_file(png, "battle"))
        else:
            await interaction.followup.send(embed=emb)
        return

    @app_commands.command(
        name="phoban",
        description="Phó Bản Vượt Ải Tuần (3 Tháp × 6 Ải): săn Mảnh Rồng, Trái Cây & Vàng!",
    )
    async def cmd_dungeon(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        overview = await get_dungeon_overview(self.bot.db, interaction.user.id)
        selected = next((w["dungeon_id"] for w in overview["wings"] if not w["completed"]), WING_ORDER[0])
        emb = build_dungeon_embed(self.bot.catalog, interaction.user.display_name, overview, selected)
        view = DungeonHubView(self.bot, interaction.user.id, interaction.user.display_name, overview, selected)
        await interaction.followup.send(embed=emb, view=view)

    @app_commands.command(
        name="boss",
        description="Boss Thế Giới Co-op 13 Người: cả server hợp lực đánh Boss săn Mảnh Boss, Vàng & Trái Cây!",
    )
    async def cmd_world_boss(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        snap = await get_world_boss_snapshot(self.bot.db, self.bot.catalog, interaction.user.id)
        sprite = get_boss_sprite_path(self.bot.renderer.assets_dir, self.bot.catalog, snap["boss"]["species_id"])
        emb = build_world_boss_embed(
            self.bot.catalog, interaction.user.display_name, snap, has_thumbnail=(sprite is not None)
        )
        view = WorldBossView(self.bot, snap)
        if sprite is not None:
            await interaction.followup.send(
                embed=emb,
                file=discord.File(str(sprite), filename="boss_sprite.webp"),
                view=view,
            )
        else:
            await interaction.followup.send(embed=emb, view=view)

    @app_commands.command(
        name="thachdau",
        description="Thách Đấu Trực Tiếp 3v3 theo lượt (chọn chiêu bí mật) + Cược Vàng & Khán Giả Đặt Cược!",
    )
    @app_commands.describe(
        doi_thu="Tag người chơi bạn muốn thách đấu trực tiếp",
        cuoc_vang="Mức cược Vàng mỗi bên (0 – 50,000 🪙, mặc định 0 = giao hữu)",
    )
    async def cmd_live_duel(
        self,
        interaction: discord.Interaction,
        doi_thu: discord.Member,
        cuoc_vang: int = 0,
    ) -> None:
        if doi_thu.bot or doi_thu.id == interaction.user.id:
            await interaction.response.send_message("⚠️ Hãy chọn một đồng đội thật trong server để thách đấu nhé!", ephemeral=True)
            return
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        if not await player_exists(self.bot.db, doi_thu.id):
            await interaction.followup.send(
                f"⚠️ Người chơi **{doi_thu.display_name}** chưa tham gia Dragon Realm — không thể thách đấu!",
                ephemeral=True,
            )
            return
        try:
            duel = await create_live_duel(
                self.bot.db,
                interaction.user.id,
                interaction.user.display_name,
                doi_thu.id,
                doi_thu.display_name,
                wager_gold=cuoc_vang,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return
        bets = await get_duel_bet_summary(self.bot.db, duel["duel_id"])
        view = DuelLobbyView(self.bot, duel)
        await interaction.followup.send(
            content=f"📣 {doi_thu.mention} nhận được lời thách đấu trực tiếp từ **{interaction.user.display_name}**!",
            embed=build_duel_lobby_embed(duel, bets),
            view=view,
        )

    @app_commands.command(
        name="mecung",
        description="[Tạm khóa] Tháp Mê Cung Roguelike Tuần đang bảo trì & nâng cấp.",
    )
    async def cmd_roguelike(self, interaction: discord.Interaction) -> None:
        if not ROGUELIKE_MAZE_ENABLED:
            await interaction.response.send_message(ROGUELIKE_MAZE_LOCKED_MSG, ephemeral=True)
            return
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        st = await get_roguelike_state(self.bot.db, self.bot.catalog, interaction.user.id)
        lb = await get_roguelike_leaderboard(self.bot.db)
        view = RoguelikeTowerView(self.bot, interaction.user.id, interaction.user.display_name, st, lb)
        await interaction.followup.send(
            embed=build_roguelike_embed(self.bot.catalog, interaction.user.display_name, st, lb),
            view=view,
        )

    @app_commands.command(
        name="chiendich",
        description="Chinh phục Chính Tuyến 12 Chương × 40 Tiết điểm, săn Mảnh & Rồng L cố định!",
    )
    @app_commands.describe(chuong="Chọn chương muốn mở (1-12, bỏ trống = chương hiện tại)")
    async def cmd_campaign(self, interaction: discord.Interaction, chuong: int | None = None) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            ov = await get_campaign_overview(self.bot.db, self._pve_catalog(), interaction.user.id, map_id=chuong)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return
        node_no = int(ov["progress"]["current_target_node"] or 1)
        view = CampaignHubView(self.bot, interaction.user.id, ov, node_no=node_no)
        await interaction.followup.send(embed=build_campaign_hub_embed(ov, node_no), view=view)


async def setup(bot: "DragonRealmBot") -> None:
    await bot.add_cog(CombatWildCog(bot))
