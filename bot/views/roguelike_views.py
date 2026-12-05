from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.catalog import GameCatalog
from bot.engine.roguelike_engine import (
    RELIC_SPECS,
    ROGUELIKE_MAZE_ENABLED,
    ROGUELIKE_MAZE_LOCKED_MSG,
    fight_roguelike_floor_auto,
    get_roguelike_leaderboard,
    get_roguelike_state,
    pick_roguelike_relic,
    start_roguelike_run,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _hp_mini_bar(hp: int, max_hp: int, width: int = 8) -> str:
    pct = max(0.0, min(1.0, hp / max(1, max_hp)))
    filled = int(round(pct * width))
    sq = "🟥" if pct <= 0.25 else ("🟨" if pct <= 0.55 else "🟩")
    return f"{sq * filled}{'⬛' * (width - filled)} `{int(pct * 100)}%`"


def build_roguelike_embed(
    catalog: GameCatalog,
    username: str,
    state: dict[str, Any],
    leaderboard: list[dict[str, Any]],
) -> discord.Embed:
    status_vi = {
        "NONE": "⚪ Chưa vào tháp tuần này",
        "ACTIVE": f"⚔️ Đang ở **Tầng {state['current_floor']}**",
        "PICK_RELIC": f"✨ Vừa thắng **Tầng {state['current_floor']}** — Chọn 1 trong 3 Thẻ Cổ Vật!",
        "DEFEATED": f"💀 Đội hình gục ở **Tầng {state['current_floor']}** — Bấm Leo Lại để thử build mới!",
    }.get(state["status"], state["status"])

    emb = discord.Embed(
        title=f"🌀 Tháp Mê Cung Roguelike ({state['week_id']}) — {username}",
        description=(
            f"{status_vi}\n"
            f"🏆 Kỷ lục tuần của bạn: **Tầng {state['best_floor_this_week']}** • "
            f"Lượt này đã gom: **`{state['total_gold_earned']:,} 🪙`** & **`{state['total_food_earned']:,} 🍖`**"
        ),
        color=discord.Color.purple() if state["status"] != "DEFEATED" else discord.Color.red(),
    )

    if state["has_run"] and state["team"]:
        team_lines = []
        for idx, d in enumerate(state["team"]):
            sp = catalog.dragons[str(d["species_id"])]
            hp = int(state["team_hp"][idx]) if idx < len(state["team_hp"]) else 0
            mhp = int(state["team_max_hp"][idx]) if idx < len(state["team_max_hp"]) else max(1, hp)
            st_icon = "💀" if hp <= 0 else "🐉"
            team_lines.append(f"{st_icon} **{sp.name_vi}** (Lv.{d['level']}): `{hp:,}/{mhp:,}` {_hp_mini_bar(hp, mhp)}")
        emb.add_field(name="🛡️ Đội Hình Trong Tháp (HP Giữ Nguyên Qua Các Tầng)", value="\n".join(team_lines), inline=False)

        if state["relics"]:
            counts: dict[str, int] = {}
            for r in state["relics"]:
                counts[r] = counts.get(r, 0) + 1
            r_tags = [
                f"{RELIC_SPECS[r].emoji} **{RELIC_SPECS[r].name_vi}**" + (f" ×{c}" if c > 1 else "")
                for r, c in counts.items()
                if r in RELIC_SPECS
            ]
            emb.add_field(name=f"✨ Cổ Vật Đang Kích Hoạt ({len(state['relics'])})", value=" • ".join(r_tags), inline=False)

    if state["status"] == "PICK_RELIC" and state["pending_relics"]:
        choices_txt = []
        for idx, rid in enumerate(state["pending_relics"], 1):
            sp = RELIC_SPECS[rid]
            choices_txt.append(f"`{idx}.` {sp.emoji} **{sp.name_vi}** — {sp.description_vi}")
        emb.add_field(name="🃏 Chọn 1 Trong 3 Thẻ Cổ Vật Để Tiến Lên Tầng Tiếp", value="\n".join(choices_txt), inline=False)

    if leaderboard:
        lb_lines = [
            f"`#{i}` **{r['username']}** — 🌀 **Tầng {r['best_floor']}**"
            for i, r in enumerate(leaderboard[:5], 1)
        ]
        emb.add_field(name="🏆 Top Leo Tháp Tuần Này", value="\n".join(lb_lines), inline=False)

    emb.set_footer(text="Mốc Tầng 5 / 10 / 15 thưởng thêm 🃏 Mảnh Vạn Năng (VR / E / L) lần đầu mỗi tuần!")
    return emb


class RoguelikeTowerView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        state: dict[str, Any],
        leaderboard: list[dict[str, Any]],
    ) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        self._sync_buttons(state)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not ROGUELIKE_MAZE_ENABLED:
            await interaction.response.send_message(ROGUELIKE_MAZE_LOCKED_MSG, ephemeral=True)
            return False
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Hãy gõ `/mecung` riêng của bạn để leo Tháp nhé!", ephemeral=True)
            return False
        return True

    def _sync_buttons(self, state: dict[str, Any]) -> None:
        self.clear_items()
        st = state["status"]
        if st in ("NONE", "DEFEATED"):
            b_start = discord.ui.Button(
                label="Bắt Đầu Leo Tầng 1" if st == "NONE" else "Leo Lại Từ Tầng 1",
                emoji="🌀",
                style=discord.ButtonStyle.success,
                row=0,
            )
            b_start.callback = self._on_start
            self.add_item(b_start)
        elif st == "PICK_RELIC":
            for rid in state["pending_relics"]:
                sp = RELIC_SPECS[rid]
                btn = discord.ui.Button(
                    label=sp.name_vi[:80],
                    emoji=sp.emoji,
                    style=discord.ButtonStyle.primary,
                    row=0,
                )
                btn.callback = self._make_pick_cb(rid)
                self.add_item(btn)
        else:
            b_fight = discord.ui.Button(
                label=f"Đánh Tầng {state['current_floor']}",
                emoji="⚔️",
                style=discord.ButtonStyle.danger,
                row=0,
            )
            b_fight.callback = self._on_fight
            self.add_item(b_fight)

            b_reset = discord.ui.Button(label="Leo Lại Tầng 1", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
            b_reset.callback = self._on_start
            self.add_item(b_reset)

    async def _refresh(self, interaction: discord.Interaction, note: str | None = None) -> None:
        st = await get_roguelike_state(self.bot.db, self.bot.catalog, self.owner_id)
        lb = await get_roguelike_leaderboard(self.bot.db)
        self._sync_buttons(st)
        await interaction.edit_original_response(
            content=note,
            embed=build_roguelike_embed(self.bot.catalog, self.username, st, lb),
            view=self,
        )

    async def _on_start(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            await start_roguelike_run(self.bot.db, self.bot.catalog, self.owner_id)
            await self._refresh(interaction, note="🌀 Đã mở lượt leo **Tháp Mê Cung** mới từ **Tầng 1**! Chúc bạn chọn được combo Cổ Vật cực cháy!")
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_fight(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            res = await fight_roguelike_floor_auto(self.bot.db, self.bot.catalog, self.owner_id)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return

        if res["won"]:
            rew_parts = []
            if res["gold_reward"] > 0:
                rew_parts.append(f"**+{res['gold_reward']:,} 🪙**")
            if res["food_reward"] > 0:
                rew_parts.append(f"**+{res['food_reward']:,} 🍖**")
            if res["joker_reward"]:
                jr, ja = res["joker_reward"]
                rew_parts.append(f"**+{ja} 🃏 Mảnh Vạn Năng ({jr})**")
            rew_str = f" • Nhận {' & '.join(rew_parts)}" if rew_parts else " *(đã nhận quà mốc tuần này)*"
            note = f"🏆 **Vượt Tầng {res['floor_cleared']} thành công!**{rew_str}\n👉 Chọn 1 trong 3 **Thẻ Cổ Vật** bên dưới để lên tầng tiếp!"
        else:
            note = f"💀 **Thất bại tại Tầng {res['floor_attempted']}!** Hãy bấm **🔄 Leo Lại Từ Tầng 1** để thử đội hình & combo Cổ Vật khác nhé."
        await self._refresh(interaction, note=note)

    def _make_pick_cb(self, relic_id: str):
        async def _cb(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            try:
                res = await pick_roguelike_relic(self.bot.db, self.owner_id, relic_id)
                sp = res["relic_picked"]
                note = f"✨ Đã kích hoạt {sp.emoji} **{sp.name_vi}**! Sẵn sàng tiến lên **Tầng {res['current_floor']}**!"
            except ValueError as exc:
                await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
                return
            await self._refresh(interaction, note=note)
        return _cb
