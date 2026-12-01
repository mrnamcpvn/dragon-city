from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.economy import InsufficientFundsError
from bot.engine.raid_engine import (
    CAUGHT_PENALTY_GOLD,
    RAID_DAILY_ATTACK_LIMIT,
    RAID_DAILY_VICTIM_LIMIT,
    SHIELD_PACKAGES,
    attempt_farm_raid,
    buy_farm_shield,
    get_raid_hub_state,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _fmt_rem(seconds: int) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m = rem // 60
    if h > 0:
        return f"{h}g {m:02d}p"
    return f"{max(1, m)} phút"


def build_raid_hub_embed(username: str, state: dict[str, Any]) -> discord.Embed:
    guard = state["guard_dragon"]
    if state["shield_remaining_sec"] > 0:
        shield_str = f"🛡️ **Đang Bật** (còn ~{_fmt_rem(state['shield_remaining_sec'])})"
    else:
        shield_str = "🔓 **Chưa Bật** *(có thể bị rình trộm)*"

    cd_str = f" *(chờ ~{_fmt_rem(state['attack_cooldown_left_sec'])})*" if state["attack_cooldown_left_sec"] > 0 else " *(sẵn sàng)*"
    emb = discord.Embed(
        title=f"🥷 Hội Đạo Chích & Bảo Vệ Vườn — {username}",
        description=(
            f"🪙 Vàng: **{state['gold']:,}** | 🍖 Trái Cây: **{state['food']:,}** | 💎 Gems: **{state['gems']:,}**\n"
            f"🥷 Lượt trộm hôm nay: **{state['attacks_left']}/{state['attacks_max']}**{cd_str} • "
            f"📉 Bị trộm hôm nay: **{state['times_raided_today']}/{state['victim_daily_max']}**\n"
            f"{shield_str} • 🐉 Rồng Gác Vườn: **{guard['name_vi']}** (Lv.{guard['level']})"
        ),
        color=discord.Color.from_rgb(245, 158, 11),
    )

    targets = state["targets"]
    if targets:
        lines: list[str] = []
        for t in targets[:10]:
            rev_tag = " 🔥**BÁO THÙ (+15% • x1.5)**" if t["is_revenge"] else ""
            icon = "🎯" if t["can_raid"] else "🔒"
            lines.append(f"{icon} **{t['username']}** — {t['status_note']}{rev_tag}")
        emb.add_field(name="🔭 Radar Vườn Quanh Đảo", value="\n".join(lines), inline=False)
    else:
        emb.add_field(name="🔭 Radar Vườn Quanh Đảo", value="*Chưa có người chơi nào khác trên đảo.*", inline=False)

    logs = state["recent_logs"]
    if logs:
        log_lines: list[str] = []
        for r in logs[:4]:
            an = r["attacker_name"] or f"P{r['attacker_id']}"
            tn = r["target_name"] or f"P{r['target_id']}"
            if r["outcome"] == "SUCCESS":
                src = "vặt quả chín" if r["source"] == "FARM" else "lẻn kho"
                log_lines.append(f"• 🥷 **{an}** {src} nhà **{tn}** lấy **`+{int(r['food_stolen']):,} 🍖`**")
            else:
                log_lines.append(
                    f"• 🚨 **{an}** bị **{r['guard_dragon_name']}** nhà **{tn}** bắt quả tang (phạt `-{int(r['penalty_gold']):,} 🪙`)"
                )
        emb.add_field(name="📜 Nhật Ký Đạo Chích Gần Đây", value="\n".join(log_lines), inline=False)

    emb.set_footer(
        text=(
            f"Luật công bằng: Tối đa {RAID_DAILY_ATTACK_LIMIT} lượt đi trộm/ngày (cách 30p) • "
            f"Mỗi người bị trộm tối đa {RAID_DAILY_VICTIM_LIMIT} lần/ngày + tự bật Khiên Hồi Sức 2g • "
            f"Bị bắt phạt {CAUGHT_PENALTY_GOLD:,}🪙."
        )
    )
    return emb


def build_raid_outcome_embed(attacker_name: str, res: dict[str, Any]) -> discord.Embed:
    revenge_banner = "🔥 **BÁO THÙ NGỌT NGÀO (x1.5)!** " if res["is_revenge"] else ""
    rev_bonus = int(res.get("revenge_bonus", 0) or 0)
    rev_note = f" *(gồm +{rev_bonus:,} 🍖 thưởng Báo Thù x1.5)*" if rev_bonus > 0 else ""
    if res["outcome"] == "SUCCESS":
        if res["source"] == "FARM":
            desc = (
                f"{revenge_banner}Lợi dụng lúc Rồng Gác Vườn **{res['guard_dragon_name']}** đang ngủ gật, "
                f"**{attacker_name}** đã lẻn vào trang trại **{res['target_name']}** vặt trộm thành công "
                f"**`+{res['food_stolen']:,} 🍖 Trái Cây`** chín mọng!{rev_note}"
            )
            title = "🥷 Vặt Trộm Quả Chín Thành Công!"
        else:
            desc = (
                f"{revenge_banner}Qua mặt được Rồng Gác Vườn **{res['guard_dragon_name']}**, "
                f"**{attacker_name}** đã lẻn vào kho nhà **{res['target_name']}** cuỗm gọn "
                f"**`+{res['food_stolen']:,} 🍖 Trái Cây`**!{rev_note}"
            )
            title = "🥷 Đột Nhập Kho Trái Cây Thành Công!"
        emb = discord.Embed(title=title, description=desc, color=discord.Color.green())
        loot_val = f"**+{res['food_stolen']:,} 🍖**"
        if rev_bonus > 0:
            loot_val += f"\n🔥 *(+{rev_bonus:,} Báo Thù x1.5)*"
        emb.add_field(name="🍖 Chiến Lợi Phẩm", value=loot_val, inline=True)
        emb.add_field(name="🛡️ Hồi Sức Nạn Nhân", value="Tự bật Khiên **2 giờ**", inline=True)
        emb.add_field(name="🥷 Lượt Còn Hôm Nay", value=f"**{res['attacks_left_today']}/{RAID_DAILY_ATTACK_LIMIT}**", inline=True)
        emb.set_footer(text=f"Tỷ lệ thành công pha này: {res['success_prob']}% • {res['target_name']} có thể dùng /trom để 🔥 Báo Thù (+15% • x1.5) hoặc mua 🛡️ Khiên!")
        return emb

    fine_txt = (
        f"**{attacker_name}** phải nộp phạt **`{res['penalty_gold']:,} 🪙 Vàng`** tiền sửa hàng rào cho **{res['target_name']}**! 😂"
        if res["penalty_gold"] > 0
        else f"**{attacker_name}** chạy thoát thân tay trắng (ví không còn đồng Vàng nào để phạt)! 😂"
    )
    emb = discord.Embed(
        title="🚨 BẮT QUẢ TANG TẠI TRẬN!",
        description=(
            f"Rồng Gác Vườn **{res['guard_dragon_name']}** của **{res['target_name']}** đã phát hiện và khè lửa đuổi "
            f"**{attacker_name}** chạy bán sống bán chết khỏi hàng rào!\n\n💸 {fine_txt}"
        ),
        color=discord.Color.red(),
    )
    emb.add_field(name="🐉 Công Thần Gác Vườn", value=f"**{res['guard_dragon_name']}**", inline=True)
    emb.add_field(name="💸 Tiền Phạt", value=f"**{res['penalty_gold']:,} 🪙**", inline=True)
    emb.add_field(name="🥷 Lượt Còn Hôm Nay", value=f"**{res['attacks_left_today']}/{RAID_DAILY_ATTACK_LIMIT}**", inline=True)
    emb.set_footer(text=f"Tỷ lệ thành công pha này: {res['success_prob']}% • Nâng cấp Rồng Slot 1 sẽ tăng sức phòng thủ Gác Vườn!")
    return emb


class _RaidTargetSelect(discord.ui.Select):
    def __init__(self, open_targets: list[dict[str, Any]]) -> None:
        options: list[discord.SelectOption] = []
        for t in open_targets[:25]:
            rev = "🔥 [BÁO THÙ x1.5] " if t["is_revenge"] else ""
            emoji = "🔥" if t["is_revenge"] else ("🌾" if t["ready_farm_food"] > 0 else "🍖")
            options.append(
                discord.SelectOption(
                    label=f"{rev}{t['username']}"[:100],
                    value=str(t["user_id"]),
                    emoji=emoji,
                    description=t["status_note"][:100],
                )
            )
        super().__init__(placeholder="Chọn nhà mục tiêu để lẻn vào trộm Trái Cây...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: RaidHubView = self.view
        await interaction.response.defer()
        target_id = int(self.values[0])
        await view.execute_raid(interaction, target_id)


class RaidHubView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        state: dict[str, Any],
    ) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        self._build_items(state)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Bảng này của người chơi khác — hãy dùng `/trom` riêng của bạn nhé!",
                ephemeral=True,
            )
            return False
        return True

    def _build_items(self, state: dict[str, Any]) -> None:
        self.clear_items()
        open_targets = [t for t in state["targets"] if t["can_raid"]]
        if open_targets and state["attacks_left"] > 0 and state["attack_cooldown_left_sec"] == 0:
            self.add_item(_RaidTargetSelect(open_targets))

        s8 = SHIELD_PACKAGES["shield_8h"]
        has_purchased_shield = state.get("purchased_shield_remaining_sec", 0) > 0
        b8 = discord.ui.Button(
            label=f"Đang Bật Khiên" if has_purchased_shield else f"Khiên 8g ({s8['cost']}💎)",
            emoji="🛡️",
            style=discord.ButtonStyle.primary,
            disabled=has_purchased_shield,
            row=1,
        )
        b8.callback = self._on_buy_8h
        self.add_item(b8)

        revenge_open = next((t for t in open_targets if t["is_revenge"]), None)
        b_rev = discord.ui.Button(
            label=f"Báo Thù {revenge_open['username'][:12]}" if revenge_open else "Báo Thù",
            emoji="🔥",
            style=discord.ButtonStyle.danger,
            disabled=(revenge_open is None or state["attacks_left"] <= 0 or state["attack_cooldown_left_sec"] > 0),
            row=1,
        )
        b_rev.callback = self._make_revenge_cb(revenge_open["user_id"] if revenge_open else 0)
        self.add_item(b_rev)

        b_ref = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
        b_ref.callback = self._on_refresh
        self.add_item(b_ref)

    async def refresh(self, interaction: discord.Interaction, note: str | None = None) -> None:
        state = await get_raid_hub_state(self.bot.db, self.bot.catalog, self.owner_id)
        self._build_items(state)
        emb = build_raid_hub_embed(self.username, state)
        await interaction.edit_original_response(content=note, embed=emb, view=self)

    async def execute_raid(self, interaction: discord.Interaction, target_id: int) -> None:
        try:
            res = await attempt_farm_raid(self.bot.db, self.bot.catalog, self.owner_id, target_id)
            out_emb = build_raid_outcome_embed(self.username, res)
            await self.refresh(interaction)
            await interaction.followup.send(content=f"<@{target_id}>", embed=out_emb)
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    def _make_revenge_cb(self, target_id: int):
        async def _cb(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            if target_id:
                await self.execute_raid(interaction, target_id)
        return _cb

    async def _buy_shield(self, interaction: discord.Interaction, pkg_id: str) -> None:
        await interaction.response.defer()
        try:
            res = await buy_farm_shield(self.bot.db, self.owner_id, pkg_id)
            cur_sym = "🪙" if res["currency"] == "gold" else "💎"
            await self.refresh(
                interaction,
                note=(
                    f"🛡️ Đã kích hoạt **{res['name_vi']}** (-{res['cost']:,} {cur_sym} | "
                    f"Còn: {res['new_balance']:,} {cur_sym}) — bảo vệ vườn trong ~{_fmt_rem(res['remaining_sec'])} (không cộng dồn)!"
                ),
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_buy_8h(self, interaction: discord.Interaction) -> None:
        await self._buy_shield(interaction, "shield_8h")

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await self.refresh(interaction)
