from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.arena_rules import CAMPAIGN_RESONANCE_RULE
from bot.engine.battle_engine import BattleState
from bot.engine.campaign_engine import (
    fight_campaign_node,
    prepare_campaign_node,
    refill_campaign_energy_with_gems,
    settle_prepared_campaign_node,
)
from bot.engine.team_engine import auto_fill_all_squads_for_rule, copy_arena_squads_to_campaign
from bot.views.m2_views import Battle3v3View

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def build_campaign_hub_embed(ov: dict[str, Any], node_no: int | None = None) -> discord.Embed:
    am = ov["active_map"]
    pr = ov["progress"]
    en = ov["energy"]
    sq_cnt = int(am["squad_count"])
    target_n = int(node_no or pr["current_target_node"] or 1)
    node = next((n for n in ov["nodes"] if n["node_no"] == target_n), ov["nodes"][0])
    rw = node["rewards"]

    regen_str = "Đầy" if en["energy"] >= en["max_energy"] else f"Hồi +1 sau {max(1, en['next_regen_in_sec'] // 60)}p (30p/lượt)"
    vip_str = (
        f"🔓 VIP {ov['vip_level']} (Mở Đánh Nhanh)"
        if ov["quick_clear_unlocked"]
        else f"🔒 VIP {ov['vip_level']} (Đánh Nhanh từ VIP {ov['quick_clear_min_vip']})"
    )

    emb = discord.Embed(
        title=f"{am['emoji']} Chính Tuyến — {am['name_vi']}",
        description=(
            f"**Tiến độ:** `{pr['total_clears']}/{pr['total_nodes']}` tiết điểm • **Thể lực:** `{en['energy']}/{en['max_energy']}` ({regen_str})\n"
            f"**Chế độ:** `{sq_cnt} Đội Hình Khắc Chế` (Toàn bộ **{sq_cnt}/{sq_cnt}** thắng mới qua • Thua **0 mất thể lực**)\n"
            f"**Đặc quyền:** {vip_str}"
        ),
        color=discord.Color.gold(),
    )

    counters = " ".join(c["emoji"] for c in am.get("recommended_counters", []))
    emb.add_field(
        name=f"⛰️ Địa Hình: {am['terrain_name_vi']}",
        value=f"{am['terrain_desc_vi']}\nGợi ý hệ: {counters}",
        inline=False,
    )

    sq_map = ov["squads"]["squads"]
    lane_lines: list[str] = []
    for l_idx, ln in enumerate(node["lanes"], start=1):
        my_cp = int(sq_map[l_idx]["total_power"])
        my_cnt = len(sq_map[l_idx]["dragons"])
        el_str = "".join(e["emoji"] for e in ln["elements"])
        lane_lines.append(
            f"• **Làn {l_idx}** ({el_str}): Bạn `{my_cp:,}` ({my_cnt}/3) vs Địch `{ln['target_cp']:,}` CP"
        )
    emb.add_field(
        name=f"📍 Tiết Điểm {am['map_id']}-{node['node_no']} ({'Đã vượt ✓' if node['cleared'] else 'Mục tiêu'})",
        value="\n".join(lane_lines),
        inline=False,
    )

    rw_parts = [f"`+{rw['gold']:,}` 🪙", f"`+{rw['food']:,}` 🍖"]
    if rw.get("orb_species"):
        rw_parts.append(f"`+{rw['orb_amount']}` Mảnh **{rw['orb_species_name']}**")
    if rw.get("dragon_species"):
        rw_parts.append(f"🐉 Rồng L **{rw['dragon_species_name']}** *(Khóa Trade)*")
    emb.add_field(name="🎁 Phần Thưởng Vượt Lần Đầu", value=" • ".join(rw_parts), inline=False)
    emb.set_footer(text="Dùng Web Portal (/web) để xếp chi tiết từng rồng hoặc kéo thả Chương/Tiết điểm trực quan!")
    return emb


def _format_campaign_rewards_text(res: dict[str, Any]) -> str:
    lines = [res["message"]]
    rg = res.get("rewards_granted")
    if rg:
        parts = [f"+{rg['gold']:,} 🪙", f"+{rg['food']:,} 🍖"]
        if rg.get("orb_species"):
            parts.append(f"+{rg['orb_amount']} Mảnh {rg['orb_species_name']}")
        if rg.get("dragon_species"):
            parts.append(f"🐉 Rồng L {rg['dragon_species_name']} (Khóa Trade)")
        lines.append("🎁 Nhận thưởng: " + " • ".join(parts))
    return "\n".join(lines)


class CampaignHubView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, overview: dict[str, Any], node_no: int | None = None) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.ov = overview
        self.map_id = int(overview["active_map"]["map_id"])
        self.node_no = int(node_no or overview["progress"]["current_target_node"] or 1)
        self._sync_controls()

    def _sync_controls(self) -> None:
        unlocked_maps = [m for m in self.ov["maps"] if m["unlocked"]]
        max_unlk_map = max((m["map_id"] for m in unlocked_maps), default=1)
        self.btn_prev_map.disabled = self.map_id <= 1
        self.btn_next_map.disabled = self.map_id >= max_unlk_map

        cur_node_obj = next((n for n in self.ov["nodes"] if n["node_no"] == self.node_no), self.ov["nodes"][0])
        self.btn_quick.disabled = not bool(self.ov["quick_clear_unlocked"])
        self.btn_quick.label = (
            f"Đánh Nhanh {self.map_id}-{self.node_no}"
            if self.ov["quick_clear_unlocked"]
            else f"Đánh Nhanh (Cần VIP {self.ov['quick_clear_min_vip']})"
        )
        self.btn_fight.label = f"Chiến Đấu {self.map_id}-{self.node_no}" + (" (Tập)" if cur_node_obj["cleared"] else "")

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Bảng Chính Tuyến này của người chơi khác — hãy dùng `/chiendich` nhé!", ephemeral=True)
            return False
        return True

    async def _refresh(self, interaction: discord.Interaction, map_id: int | None = None, node_no: int | None = None) -> None:
        from bot.engine.campaign_engine import get_campaign_overview

        req_map = int(map_id if map_id is not None else self.map_id)
        self.ov = await get_campaign_overview(self.bot.db, self.bot.catalog, self.owner_id, map_id=req_map)
        self.map_id = int(self.ov["active_map"]["map_id"])
        if node_no is not None:
            self.node_no = int(node_no)
        else:
            self.node_no = int(self.ov["progress"]["current_target_node"] or 1)
        self._sync_controls()
        emb = build_campaign_hub_embed(self.ov, self.node_no)
        if interaction.message is not None:
            await interaction.message.edit(embed=emb, view=self)
        else:
            await interaction.edit_original_response(embed=emb, view=self)

    @discord.ui.button(label="Chương Trước", emoji="◀️", style=discord.ButtonStyle.secondary, row=0)
    async def btn_prev_map(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self._refresh(interaction, map_id=max(1, self.map_id - 1))

    @discord.ui.button(label="Chương Sau", emoji="▶️", style=discord.ButtonStyle.secondary, row=0)
    async def btn_next_map(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self._refresh(interaction, map_id=min(len(self.ov["maps"]), self.map_id + 1))

    @discord.ui.button(label="Auto Xếp Đội", emoji="⚡", style=discord.ButtonStyle.primary, row=0)
    async def btn_autofill(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await auto_fill_all_squads_for_rule(
            self.bot.db, self.bot.catalog, self.owner_id, CAMPAIGN_RESONANCE_RULE, table_name="campaign_squads"
        )
        await self._refresh(interaction, map_id=self.map_id, node_no=self.node_no)

    @discord.ui.button(label="Chép Đấu Trường", emoji="📋", style=discord.ButtonStyle.secondary, row=0)
    async def btn_copy_arena(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await copy_arena_squads_to_campaign(self.bot.db, self.bot.catalog, self.owner_id)
        await self._refresh(interaction, map_id=self.map_id, node_no=self.node_no)

    @discord.ui.button(label="Chiến Đấu", emoji="⚔️", style=discord.ButtonStyle.success, row=1)
    async def btn_fight(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        prep = await prepare_campaign_node(self.bot.db, self.bot.catalog, self.owner_id, self.map_id, self.node_no)
        if not prep.get("ok"):
            await interaction.followup.send(prep.get("message", "Không thể vào trận."), ephemeral=True)
            return

        lane_states: list[BattleState] = prep["lane_states"]
        sq_cnt = len(lane_states)
        allow_auto = bool(self.ov["quick_clear_unlocked"])
        map_id, node_no = self.map_id, self.node_no

        async def _launch_lane(lane_idx: int, send_fn: Any) -> None:
            st = lane_states[lane_idx]
            title = f"Chính Tuyến {map_id}-{node_no} · Làn {lane_idx + 1}/{sq_cnt}"

            async def _on_lane_done(finished_st: BattleState, ctx_inter: discord.Interaction) -> str:
                if finished_st.winner_side != 1 or (lane_idx + 1 >= sq_cnt):
                    settled = await settle_prepared_campaign_node(
                        self.bot.db, self.bot.catalog, self.owner_id, map_id, node_no, lane_states
                    )
                    return _format_campaign_rewards_text(settled)
                await _launch_lane(lane_idx + 1, ctx_inter.followup.send)
                return f"✅ Thắng **Làn {lane_idx + 1}/{sq_cnt}**! Đang chuyển sang Làn {lane_idx + 2}..."

            view = Battle3v3View(
                self.bot,
                self.owner_id,
                None,
                st.rule_id,
                st,
                title_override=title,
                allow_auto=allow_auto,
                on_finish_ctx=_on_lane_done,
            )
            png = await self.bot.renderer.render_battle_3v3(st, title)
            await send_fn(
                content=f"⚔️ **Chính Tuyến {map_id}-{node_no} · Làn {lane_idx + 1}/{sq_cnt}** — Chọn chiêu thi đấu!",
                file=self.bot.renderer.discord_file(png, "battle"),
                view=view,
            )

        await _launch_lane(0, interaction.followup.send)

    @discord.ui.button(label="Đánh Nhanh", emoji="⚡", style=discord.ButtonStyle.danger, row=1)
    async def btn_quick(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        res = await fight_campaign_node(
            self.bot.db, self.bot.catalog, self.owner_id, self.map_id, self.node_no, quick_clear=True
        )
        if not res.get("ok"):
            await interaction.followup.send(res.get("message", "Không thể đánh nhanh."), ephemeral=True)
            return
        last_st = res["lane_states"][-1]
        png = await self.bot.renderer.render_battle_3v3(last_st, f"Chính Tuyến {self.map_id}-{self.node_no}")
        await interaction.followup.send(
            content=_format_campaign_rewards_text(res),
            file=self.bot.renderer.discord_file(png, "battle"),
        )
        next_map = self.map_id + 1 if (res["won"] and self.node_no == 40 and self.map_id < 12) else self.map_id
        await self._refresh(interaction, map_id=next_map)

    @discord.ui.button(label="Hồi Đầy (25 Gems)", emoji="💎", style=discord.ButtonStyle.secondary, row=1)
    async def btn_refill(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        res = await refill_campaign_energy_with_gems(self.bot.db, self.owner_id)
        await interaction.followup.send(res["message"], ephemeral=True)
        if res.get("ok"):
            await self._refresh(interaction, map_id=self.map_id, node_no=self.node_no)
