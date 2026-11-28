from __future__ import annotations

import io
import random
import time
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.config import settings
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
    settle_arena_match,
)
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import ensure_player
from bot.engine.race_engine import format_race_credit_note, record_race_action
from bot.engine.wild_spawn import spawn_wild_dragon
from bot.views.m2_views import ArenaRefillView, Battle3v3View, WildSpawnView

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


class CombatWildCog(commands.Cog):
    def __init__(self, bot: "DragonRealmBot") -> None:
        self.bot = bot
        self._msg_count = 0
        self._last_spawn_ts = 0
        self.party_buff_until = 0

    def _build_valid_team(self, dragons: list[dict], rule) -> list[dict]:
        """Pick top up to 3 dragons complying with the current Weekly Arena Rule."""
        eligible = []
        for d in dragons:
            sp = self.bot.catalog.dragons[d["species_id"]]
            if sp.rarity in rule.banned_rarities:
                continue
            if any(el in rule.banned_elements for el in sp.elements):
                continue
            eligible.append(d)
        if not eligible:
            return []
        # Always pick the player's strongest eligible dragons for Arena regardless of stable ID roster order
        eligible.sort(
            key=lambda d: (d["level"], d["stars"], d["stats"]["atk"] + d["stats"]["hp"]),
            reverse=True,
        )
        team: list[dict] = []
        mythics = 0
        for d in eligible:
            sp = self.bot.catalog.dragons[d["species_id"]]
            if sp.rarity == "M" and rule.max_mythics is not None and mythics >= rule.max_mythics:
                continue
            if sp.rarity == "M":
                mythics += 1
            team.append(d)
            if len(team) == 3:
                break
        return team

    def _generate_bot_opponent(self, avg_level: int, rule) -> list[dict]:
        pool = [
            sp
            for sp in self.bot.catalog.dragons.values()
            if sp.rarity not in rule.banned_rarities
            and not any(el in rule.banned_elements for el in sp.elements)
            and sp.rarity in ("C", "R", "VR", "E")
        ]
        picks = random.sample(pool, k=min(3, len(pool)))
        return [
            {"species_id": sp.id, "level": max(1, min(40, avg_level + random.randint(-2, 2))), "stars": 0}
            for sp in picks
        ]

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or not settings.wild_spawn_channel_id:
            return
        if message.channel.id != settings.wild_spawn_channel_id:
            return
        self._msg_count += 1
        now = int(time.time())
        if self._msg_count >= 35 and (now - self._last_spawn_ts) >= 1200:
            self._msg_count = 0
            self._last_spawn_ts = now
            await self._trigger_wild_spawn(message.channel)

    async def _trigger_wild_spawn(self, channel: discord.abc.Messageable) -> None:
        party_on = int(time.time()) < self.party_buff_until
        sp = await spawn_wild_dragon(
            self.bot.db, self.bot.catalog, getattr(channel, "id", 0), party_buff_active=party_on
        )
        png = await self.bot.renderer.render_wild_spawn(
            sp["species_id"], is_shiny=sp["is_shiny"], party_buff_active=party_on
        )
        view = WildSpawnView(self.bot, sp["spawn_id"], sp["choices"])
        await channel.send(
            content="🕸️ **Một con Rồng Lạc bí ẩn vừa bay ngang qua!** Ai nhanh tay chọn đúng Nguyên Tố Chính sẽ bắt được!",
            file=discord.File(io.BytesIO(png), filename="wild_spawn.png"),
            view=view,
        )

    @app_commands.command(name="ronglac", description="[Admin] Thả ngay 1 con Rồng Lạc sự kiện trên kênh hiện tại.")
    @app_commands.default_permissions(administrator=True)
    async def cmd_spawn_wild(self, interaction: discord.Interaction) -> None:
        perms = getattr(interaction.user, "guild_permissions", None)
        if not interaction.guild or not perms or not perms.administrator:
            await interaction.response.send_message(
                "🚫 Chỉ **Admin** mới có quyền dùng `/ronglac`! Rồng Lạc sẽ tự xuất hiện ngẫu nhiên khi mọi người chat trong kênh.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        await self._trigger_wild_spawn(interaction.channel)
        await interaction.followup.send("✅ Đã thả Rồng Lạc sự kiện lên kênh!", ephemeral=True)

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
        emb = discord.Embed(
            title=f"⚔️ Đấu Trường Tuần {week_id} — {rule.name_vi}",
            description=(
                f"**Luật tuần này:** {rule.description_vi}\n"
                f"{energy_line}\n"
                f"*(Tối đa {ARENA_MAX_ENERGY} lượt • Hồi 1 lượt/{ARENA_REGEN_SEC // 60}p • Chờ {ARENA_COOLDOWN_SEC}s/trận • Tái đấu cùng 1 người cách 30p)*\n\n"
                f"**🏆 Bảng Xếp Hạng ELO Server:**\n{lb}"
            ),
            color=discord.Color.gold(),
        )
        emb.set_footer(text=f"Dùng /dau để giao chiến 3v3 • Hết lượt có thể nạp đầy {ARENA_MAX_ENERGY} lượt bằng {ARENA_REFILL_GEMS} Gems!")
        if en["energy"] < en["max_energy"]:
            await interaction.followup.send(embed=emb, view=ArenaRefillView(self.bot, interaction.user.id))
        else:
            await interaction.followup.send(embed=emb)

    @app_commands.command(name="dau", description="Đấu Trường 3v3 theo Luật Tuần (tốn 1 Thể Lực Đấu Trường, tối đa 6/6, hồi 1 lượt/30p).")
    @app_commands.describe(doi_thu="Thách đấu đồng đội trong team (bỏ trống để đánh Bot Arena)", danh_nhanh="Bật True để Auto đánh xong ngay trong 1 giây")
    async def cmd_battle(
        self,
        interaction: discord.Interaction,
        doi_thu: discord.Member | None = None,
        danh_nhanh: bool = False,
    ) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        week_id, rule = get_current_week_info()
        p1_all = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        p1_team = self._build_valid_team(p1_all, rule)
        ok, err = validate_team_for_rule(self.bot.catalog, rule, [d["species_id"] for d in p1_team])
        if not ok:
            await interaction.followup.send(f"⚠️ Đội hình của bạn chưa hợp lệ cho luật tuần này: {err}", ephemeral=True)
            return

        target_pvp_id = doi_thu.id if (doi_thu and not doi_thu.bot and doi_thu.id != interaction.user.id) else None
        energy_res = await consume_arena_energy(self.bot.db, interaction.user.id, target_user_id=target_pvp_id)
        if not energy_res["ok"]:
            if energy_res.get("reason") == "NO_ENERGY":
                await interaction.followup.send(
                    energy_res["message"], view=ArenaRefillView(self.bot, interaction.user.id), ephemeral=True
                )
            else:
                await interaction.followup.send(energy_res["message"], ephemeral=True)
            return
        energy_tag = f"⚡ Thể Lực còn: **{energy_res['energy_left']}/{energy_res['max_energy']}**"

        p2_id: int | None = None
        if doi_thu and not doi_thu.bot and doi_thu.id != interaction.user.id:
            await ensure_player(self.bot.db, doi_thu.id, doi_thu.display_name)
            p2_all = await list_player_dragons(self.bot.db, self.bot.catalog, doi_thu.id)
            p2_team = self._build_valid_team(p2_all, rule)
            p2_name = doi_thu.display_name
            p2_id = doi_thu.id
            if not p2_team:
                p2_team = self._generate_bot_opponent(int(sum(d["level"] for d in p1_team) / len(p1_team)), rule)
                p2_name = "Đội Hộ Vệ Arena"
                p2_id = None
        else:
            avg_lv = int(sum(d["level"] for d in p1_team) / len(p1_team))
            p2_team = self._generate_bot_opponent(avg_lv, rule)
            p2_name = "Đội Hộ Vệ Arena"

        state = create_battle(
            self.bot.catalog, rule, interaction.user.display_name, p1_team, p2_name, p2_team
        )
        if danh_nhanh:
            run_auto_battle(self.bot.catalog, state)
            settled = await settle_arena_match(
                self.bot.db,
                match_id=state.match_id,
                week_id=week_id,
                rule_id=rule.rule_id,
                p1_id=interaction.user.id,
                p2_id=p2_id,
                winner_side=state.winner_side,
                state_summary={"turns": state.turn, "winner_side": state.winner_side},
            )
            race_note = ""
            if state.winner_side == 1 and not settled.get("already_settled"):
                r_res = await record_race_action(self.bot.db, interaction.user.id, "win_arena", amount=1)
                race_note = format_race_credit_note(r_res)
            png = await self.bot.renderer.render_battle_3v3(state, rule.name_vi)
            note = (
                f"{state.logs[-1]}\n🎖️ ELO: **{settled['p1_elo_before']} → {settled['p1_elo_after']}** | "
                f"Thưởng: **+{settled['gold_reward']:,} 🪙**, **+{settled['food_reward']:,} 🍖** | {energy_tag}{race_note}"
            )
            await interaction.followup.send(content=note, file=discord.File(io.BytesIO(png), filename="battle.png"))
            return

        png = await self.bot.renderer.render_battle_3v3(state, rule.name_vi)
        view = Battle3v3View(self.bot, interaction.user.id, p2_id, week_id, state)
        await interaction.followup.send(
            content=f"⚔️ **Trận 3v3 ({rule.name_vi})** • {energy_tag} — Chọn chiêu thức bên dưới hoặc bấm **⚡ Tự Đánh Nốt**!",
            file=discord.File(io.BytesIO(png), filename="battle.png"),
            view=view,
        )


async def setup(bot: "DragonRealmBot") -> None:
    await bot.add_cog(CombatWildCog(bot))
