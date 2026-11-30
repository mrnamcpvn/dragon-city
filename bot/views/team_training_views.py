from __future__ import annotations

import io
from typing import TYPE_CHECKING, Any

import discord

from bot.engine.arena_rules import ArenaRule, get_current_week_info, validate_team_for_rule
from bot.engine.catalog import GameCatalog
from bot.engine.dragon_engine import calc_dragon_power, list_player_dragons
from bot.engine.economy import InsufficientFundsError
from bot.engine.skill_engine import (
    MAX_SKILL_LEVEL,
    SKILL_SWAP_COST_GOLD,
    claim_skill_training,
    get_active_training,
    get_dragon_effective_skills,
    list_available_swap_skills,
    speedup_skill_training,
    start_skill_training,
    swap_dragon_skill,
)
from bot.engine.team_engine import (
    auto_fill_team_for_rule,
    clear_player_team,
    get_player_team,
    set_team_slot,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _png_file(data: bytes, filename: str) -> discord.File:
    return discord.File(io.BytesIO(data), filename=filename)


def _fmt_duration_vi(seconds: int) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m = rem // 60
    if h > 0 and m > 0:
        return f"{h}g {m:02d}p"
    if h > 0:
        return f"{h} giờ"
    return f"{max(1, m)} phút"


class _OwnerGuardView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", owner_id: int, timeout: float = 240.0) -> None:
        super().__init__(timeout=timeout)
        self.bot = bot
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Bảng điều khiển này thuộc về người chơi khác — hãy mở lệnh riêng của bạn nhé!",
                ephemeral=True,
            )
            return False
        return True


# ==================== CUSTOM ARENA TEAM BUILDER (/doihinh) ====================


def build_team_embed(
    catalog: GameCatalog,
    username: str,
    team_info: dict[str, Any],
    week_id: str,
    rule: ArenaRule,
) -> discord.Embed:
    slots = team_info["slots"]
    has_custom = team_info["has_custom_team"]
    role_names = {1: "⚔️ Slot 1 (Tiên Phong)", 2: "🛡️ Slot 2 (Trung Quân)", 3: "🔥 Slot 3 (Hậu Vệ)"}

    if has_custom:
        ok, err = validate_team_for_rule(catalog, rule, [d["species_id"] for d in team_info["dragons"]])
        status_line = (
            f"✅ **Hợp lệ** cho Luật Tuần `{week_id}` (*{rule.name_vi}*)"
            if ok
            else f"⚠️ **Chưa hợp lệ Luật Tuần `{week_id}`:** {err}"
        )
        color = discord.Color.green() if ok else discord.Color.orange()
        mode_line = f"🎯 Chế độ: **Đội Hình Tự Chọn** (dùng cho cả Công `/dau` & Thủ PvP) • Tổng Lực Chiến: **`{team_info['total_power']:,} CP`**"
    else:
        status_line = f"🤖 Chưa gán thủ công — `/dau` sẽ tạm lấy **Top 3 rồng mạnh nhất hợp Luật Tuần** (*{rule.name_vi}*)."
        color = discord.Color.blurple()
        mode_line = "💡 Hãy chọn rồng vào **Slot 1 → Slot 3** bên dưới hoặc bấm **⚡ Auto Xếp Hợp Luật**!"

    emb = discord.Embed(
        title=f"🛡️ Đội Hình Đấu Trường 3v3 của {username}",
        description=f"{mode_line}\n{status_line}\n*Luật tuần:* {rule.description_vi}",
        color=color,
    )

    for idx in (1, 2, 3):
        d = slots.get(idx)
        if d is None:
            emb.add_field(name=role_names[idx], value="⬜ *Trống — chọn rồng ở menu bên dưới*", inline=False)
            continue
        sp = catalog.dragons[d["species_id"]]
        els = "".join(catalog.elements[e].emoji for e in sp.elements)
        cp = calc_dragon_power(d["stats"])
        star_txt = f" {d['stars']}★" if d["stars"] else ""
        shiny_txt = " ✨" if d["is_shiny"] else ""
        sk_parts = []
        for sk_id, sk_lv in zip(d.get("skills", sp.skills), d.get("skill_levels", [1, 1, 1, 1])):
            sk = catalog.skills[sk_id]
            lv_badge = f" Lv.{sk_lv}" if sk_lv > 1 else ""
            sk_parts.append(f"{catalog.elements[sk.element].emoji}{sk.name_vi}{lv_badge}")
        emb.add_field(
            name=f"{role_names[idx]} — `#{d['species_id']}` {d['name_vi']}{shiny_txt} ({d['rarity']})",
            value=(
                f"{els} **Lv.{d['level']}{star_txt}** • 💪 `{cp:,} CP` "
                f"(❤️{d['stats']['hp']:,} ⚔️{d['stats']['atk']:,} ⚡{d['stats']['spd']})\n"
                f"Skill: {' • '.join(sk_parts)}"
            ),
            inline=False,
        )

    emb.set_footer(text="Mẹo: Chọn con rồng đang nằm ở slot khác sẽ tự động hoán đổi vị trí 2 slot! Dùng /renluyen để đổi & nâng cấp skill.")
    return emb


class _TeamSlotSelect(discord.ui.Select):
    def __init__(
        self,
        catalog: GameCatalog,
        slot_index: int,
        dragons: list[dict[str, Any]],
        current_uid: str | None,
        rule: ArenaRule,
    ) -> None:
        self.slot_index = slot_index
        ranked = sorted(
            dragons,
            key=lambda d: (
                1 if d["dragon_uid"] == current_uid else 0,
                calc_dragon_power(d["stats"]),
                int(d["level"]),
                int(d["stars"]),
            ),
            reverse=True,
        )
        options: list[discord.SelectOption] = []
        for d in ranked[:25]:
            sp = catalog.dragons[d["species_id"]]
            banned = (sp.rarity in rule.banned_rarities) or any(el in rule.banned_elements for el in sp.elements)
            cp = calc_dragon_power(d["stats"])
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            prefix = "🚫" if banned else "✅"
            els = "/".join(catalog.elements[e].name_vi for e in sp.elements)
            options.append(
                discord.SelectOption(
                    label=f"#{d['species_id']} {d['name_vi']} (Lv.{d['level']}{star_txt} • {d['rarity']})"[:100],
                    value=d["dragon_uid"],
                    emoji=prefix,
                    description=f"{cp:,} CP • {els}"[:100],
                    default=(d["dragon_uid"] == current_uid),
                )
            )
        super().__init__(
            placeholder=f"Gán Rồng vào Slot {slot_index}...",
            options=options,
            row=slot_index - 1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: TeamBuilderView = self.view
        await interaction.response.defer()
        try:
            res = await set_team_slot(
                view.bot.db, view.bot.catalog, view.owner_id, self.slot_index, self.values[0]
            )
            swap_note = f" (tự hoán đổi với Slot {res['swapped_with_slot']})" if res["swapped_with_slot"] else ""
            await view.refresh(
                interaction,
                note=f"✅ Đã xếp **{res['dragon_name']}** vào **Slot {self.slot_index}**{swap_note}!",
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class TeamBuilderView(_OwnerGuardView):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        dragons: list[dict[str, Any]],
        team_info: dict[str, Any],
        rule: ArenaRule,
    ) -> None:
        super().__init__(bot, owner_id)
        self.username = username
        self._selects: list[_TeamSlotSelect] = []
        self._rebuild_selects(dragons, team_info, rule)

    def _rebuild_selects(
        self,
        dragons: list[dict[str, Any]],
        team_info: dict[str, Any],
        rule: ArenaRule,
    ) -> None:
        for sel in self._selects:
            self.remove_item(sel)
        self._selects.clear()
        if not dragons:
            return
        for idx in (1, 2, 3):
            cur_d = team_info["slots"].get(idx)
            sel = _TeamSlotSelect(
                self.bot.catalog,
                slot_index=idx,
                dragons=dragons,
                current_uid=cur_d["dragon_uid"] if cur_d else None,
                rule=rule,
            )
            self._selects.append(sel)
            self.add_item(sel)

    async def refresh(self, interaction: discord.Interaction, note: str = "") -> None:
        week_id, rule = get_current_week_info()
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        team_info = await get_player_team(self.bot.db, self.bot.catalog, self.owner_id)
        self._rebuild_selects(dragons, team_info, rule)
        emb = build_team_embed(self.bot.catalog, self.username, team_info, week_id, rule)
        await interaction.edit_original_response(content=note or None, embed=emb, view=self)

    @discord.ui.button(label="Auto Xếp Hợp Luật Tuần", emoji="⚡", style=discord.ButtonStyle.success, row=3)
    async def btn_auto_fill(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        _, rule = get_current_week_info()
        try:
            await auto_fill_team_for_rule(self.bot.db, self.bot.catalog, self.owner_id, rule)
            await self.refresh(interaction, note=f"⚡ Đã tự động xếp Top 3 rồng hợp Luật Tuần **{rule.name_vi}**!")
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Xóa Đội Hình (Về Auto)", emoji="🗑️", style=discord.ButtonStyle.danger, row=3)
    async def btn_clear(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await clear_player_team(self.bot.db, self.bot.catalog, self.owner_id)
        await self.refresh(interaction, note="🗑️ Đã xóa đội hình thủ công — `/dau` sẽ tự chọn Top 3 mạnh nhất.")

    @discord.ui.button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=3)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self.refresh(interaction)


class TeamQuickFixView(_OwnerGuardView):
    """Inline 1-click recovery buttons shown when /dau rejects a custom team violating the Weekly Rule."""

    def __init__(self, bot: "DragonRealmBot", owner_id: int, username: str) -> None:
        super().__init__(bot, owner_id, timeout=180.0)
        self.username = username

    @discord.ui.button(label="Auto Xếp Hợp Luật Tuần (1 Click)", emoji="⚡", style=discord.ButtonStyle.success)
    async def btn_auto_fix(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        week_id, rule = get_current_week_info()
        try:
            team_info = await auto_fill_team_for_rule(self.bot.db, self.bot.catalog, self.owner_id, rule)
            names = " → ".join(f"**{d['name_vi']}**" for d in team_info["dragons"])
            await interaction.followup.send(
                f"✅ Đã tự động cập nhật đội hình hợp Luật Tuần `{week_id}` ({rule.name_vi}): {names}!\n"
                "👉 Gõ `/dau` ngay để chiến!",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Mở Bảng Chỉnh Đội Hình", emoji="🛡️", style=discord.ButtonStyle.primary)
    async def btn_open_builder(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        week_id, rule = get_current_week_info()
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        team_info = await get_player_team(self.bot.db, self.bot.catalog, self.owner_id)
        emb = build_team_embed(self.bot.catalog, self.username, team_info, week_id, rule)
        view = TeamBuilderView(self.bot, self.owner_id, self.username, dragons, team_info, rule)
        await interaction.followup.send(embed=emb, view=view, ephemeral=True)


# ==================== SKILL SWAP & TRAINING CENTER (/renluyen) ====================


def build_training_embed(
    catalog: GameCatalog,
    username: str,
    dragon: dict[str, Any],
    skills_detail: list[dict[str, Any]],
    active_training: dict[str, Any] | None,
    gold: int,
    gems: int,
) -> discord.Embed:
    sp = catalog.dragons[dragon["species_id"]]
    els = " ".join(f"{catalog.elements[e].emoji} {catalog.elements[e].name_vi}" for e in sp.elements)

    if active_training is None:
        train_box = "🏋️ **Trung Tâm Rèn Luyện:** ⬜ Đang rảnh (1/1 ô trống — sẵn sàng rèn kỹ năng!)"
        color = discord.Color.blue()
    elif active_training["ready"]:
        train_box = (
            f"🎉 **RÈN LUYỆN HOÀN TẤT!** `{active_training['dragon_name']}` — "
            f"{active_training['element_emoji']} **{active_training['skill_name']}** "
            f"(`Lv.{active_training['from_level']} → Lv.{active_training['target_level']}`, "
            f"Power `{active_training['from_power']} → {active_training['target_power']}`)\n"
            "👉 Bấm **✅ Nhận Kết Quả Rèn** ngay!"
        )
        color = discord.Color.green()
    else:
        rem_txt = _fmt_duration_vi(active_training["remaining_sec"])
        train_box = (
            f"⏳ **Đang Rèn Luyện ({active_training['progress_pct']}%):** `{active_training['dragon_name']}` — "
            f"{active_training['element_emoji']} **{active_training['skill_name']}** "
            f"(`Lv.{active_training['from_level']} → Lv.{active_training['target_level']}`)\n"
            f"⏱️ Còn lại: **~{rem_txt}** • Tăng tốc ngay: **`{active_training['speedup_gems']} 💎`**"
        )
        color = discord.Color.gold()

    emb = discord.Embed(
        title=f"🏋️ Trung Tâm Rèn Luyện Kỹ Năng — {username}",
        description=(
            f"🪙 Vàng: **{gold:,}** | 💎 Gems: **{gems:,}**\n"
            f"🐉 Đang chọn: **`#{dragon['species_id']}` {dragon['name_vi']}** (Lv.{dragon['level']} • {els})\n\n"
            f"{train_box}"
        ),
        color=color,
    )

    for s in skills_detail:
        slot_no = s["slot_index"] + 1
        sig_tag = " ⭐ĐỘC QUYỀN" if s["is_signature"] else (" 🔀Đã đổi" if s["is_custom"] else "")
        if not s["unlocked"]:
            val = f"🔒 Mở khóa ở **Lv.{s['unlock_lv']}** *(Power {s['base_power']} • CD {s['cooldown']})*\n{s['description_vi']}"
        elif s["skill_level"] >= MAX_SKILL_LEVEL:
            val = (
                f"👑 **Lv.{s['skill_level']}/{MAX_SKILL_LEVEL} (MAX)** • Sức mạnh: **`{s['effective_power']}`** "
                f"(+40% • CD {s['cooldown']})\n{s['description_vi']}"
            )
        else:
            dur = _fmt_duration_vi(s["next_duration_sec"])
            val = (
                f"⭐ **Lv.{s['skill_level']}/{MAX_SKILL_LEVEL}** • Sức mạnh: **`{s['effective_power']}`** "
                f"(Lên Lv.{s['skill_level']+1}: `{s['next_power']}` • **{s['next_cost_gold']:,} 🪙** • {dur})\n"
                f"{s['description_vi']}"
            )
        emb.add_field(
            name=f"Ô #{slot_no}: {s['element_emoji']} {s['name_vi']}{sig_tag}",
            value=val,
            inline=False,
        )

    emb.set_footer(
        text=(
            f"Đổi Skill: {SKILL_SWAP_COST_GOLD:,} Vàng (theo hệ rồng, reset ô về Lv.1) • "
            "Rèn cấp: 6g → 12g → 24g → 48g (+10% Power/cấp, max +40%) • Tăng tốc: 1 Gem/giờ."
        )
    )
    return emb


class _SwapSkillPickSelect(discord.ui.Select):
    def __init__(
        self,
        parent_view: "SkillTrainingView",
        dragon_uid: str,
        slot_index: int,
        candidates: list[dict[str, Any]],
    ) -> None:
        self.parent_view = parent_view
        self.dragon_uid = dragon_uid
        self.slot_index = slot_index
        options = []
        for c in candidates[:25]:
            tag = " [Mặc định]" if c["is_default"] else ""
            options.append(
                discord.SelectOption(
                    label=f"{c['name_vi']}{tag} (P{c['power']} • CD{c['cooldown']})"[:100],
                    value=c["skill_id"],
                    emoji=c["element_emoji"],
                    description=c["description_vi"][:100],
                )
            )
        super().__init__(placeholder=f"Chọn chiêu mới cho Ô #{slot_index + 1} ({SKILL_SWAP_COST_GOLD:,} Vàng)...", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            res = await swap_dragon_skill(
                self.parent_view.bot.db,
                self.parent_view.bot.catalog,
                self.parent_view.owner_id,
                self.dragon_uid,
                self.slot_index,
                self.values[0],
            )
            await interaction.followup.send(
                f"🔀 Đã đổi **Ô #{self.slot_index + 1}** của **{res['dragon_name']}**: "
                f"`{res['old_skill_name']}` → **`{res['new_skill_name']}` (Lv.1)** "
                f"(-{res['cost_gold']:,} 🪙 | Còn: {res['new_gold_balance']:,} 🪙)!\n"
                "👉 Bấm **🔄 Làm Mới** trên bảng Trung Tâm Rèn Luyện (hoặc `/rong`) để xem thẻ rồng mới.",
                ephemeral=True,
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class _SwapSlotSelect(discord.ui.Select):
    def __init__(
        self,
        parent_view: "SkillTrainingView",
        dragon: dict[str, Any],
        skills_detail: list[dict[str, Any]],
    ) -> None:
        self.parent_view = parent_view
        self.dragon = dragon
        self.skills_detail = skills_detail
        options = []
        for s in skills_detail:
            if not s["unlocked"]:
                continue
            warn = f" (⚠️ đang Lv.{s['skill_level']} sẽ reset về Lv.1)" if s["skill_level"] > 1 else ""
            options.append(
                discord.SelectOption(
                    label=f"Ô #{s['slot_index'] + 1}: {s['name_vi']} (Lv.{s['skill_level']} • P{s['effective_power']})"[:100],
                    value=str(s["slot_index"]),
                    emoji=s["element_emoji"],
                    description=f"Đổi chiêu ở Ô #{s['slot_index'] + 1}{warn}"[:100],
                )
            )
        super().__init__(placeholder="Bước 1: Chọn Ô kỹ năng muốn đổi...", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        slot_idx = int(self.values[0])
        cur_skills = [s["skill_id"] for s in self.skills_detail]
        cands = list_available_swap_skills(
            self.parent_view.bot.catalog, self.dragon["species_id"], cur_skills, slot_idx
        )
        if not cands:
            await interaction.response.send_message(
                "⚠️ Rồng này đã trang bị hết tất cả chiêu thức thuộc Nguyên Tố của nó (không còn chiêu khác để đổi)!",
                ephemeral=True,
            )
            return
        v = discord.ui.View(timeout=60)
        v.add_item(_SwapSkillPickSelect(self.parent_view, self.dragon["dragon_uid"], slot_idx, cands))
        cur_s = self.skills_detail[slot_idx]
        warn = (
            f"\n⚠️ *Lưu ý:* Ô #{slot_idx + 1} đang ở **Lv.{cur_s['skill_level']}**, đổi sang chiêu mới sẽ bắt đầu lại từ **Lv.1**."
            if cur_s["skill_level"] > 1
            else ""
        )
        await interaction.response.send_message(
            f"Bước 2: Chọn chiêu mới thay cho **{cur_s['name_vi']}** ở **Ô #{slot_idx + 1}** (Phí: **{SKILL_SWAP_COST_GOLD:,} 🪙**):{warn}",
            view=v,
            ephemeral=True,
        )


class _TrainSlotSelect(discord.ui.Select):
    def __init__(
        self,
        parent_view: "SkillTrainingView",
        dragon: dict[str, Any],
        skills_detail: list[dict[str, Any]],
    ) -> None:
        self.parent_view = parent_view
        self.dragon = dragon
        options = []
        for s in skills_detail:
            if not s["unlocked"] or s["skill_level"] >= MAX_SKILL_LEVEL:
                continue
            dur = _fmt_duration_vi(s["next_duration_sec"])
            options.append(
                discord.SelectOption(
                    label=f"Ô #{s['slot_index'] + 1}: {s['name_vi']} (Lv.{s['skill_level']} → Lv.{s['skill_level']+1})"[:100],
                    value=str(s["slot_index"]),
                    emoji=s["element_emoji"],
                    description=f"Power {s['effective_power']}→{s['next_power']} • {s['next_cost_gold']:,} Vàng • {dur}"[:100],
                )
            )
        super().__init__(placeholder="Chọn kỹ năng để bắt đầu Rèn Luyện (+1 Cấp)...", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        slot_idx = int(self.values[0])
        try:
            res = await start_skill_training(
                self.parent_view.bot.db,
                self.parent_view.bot.catalog,
                self.parent_view.owner_id,
                self.dragon["dragon_uid"],
                slot_idx,
            )
            dur = _fmt_duration_vi(res["duration_sec"])
            await interaction.followup.send(
                f"🏋️ Đã đưa **{res['dragon_name']}** vào Trung Tâm Rèn Luyện!\n"
                f"• Kỹ năng: **{res['skill_name']}** (`Lv.{res['from_level']} → Lv.{res['target_level']}`, "
                f"Power `{res['from_power']} → {res['target_power']}`)\n"
                f"• Chi phí: **-{res['cost_gold']:,} 🪙** (Còn: {res['new_gold_balance']:,} 🪙) • Thời gian: **{dur}** (`⚡ {res['speedup_gems']} 💎`)\n"
                "👉 Bấm **🔄 Làm Mới** trên bảng `/renluyen` để theo dõi!",
                ephemeral=True,
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)


class _TrainingDragonSelect(discord.ui.Select):
    def __init__(self, dragons: list[dict[str, Any]], current_uid: str) -> None:
        options = []
        for d in dragons[:25]:
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            max_sk = max(d.get("skill_levels", [1]))
            sk_tag = f" • MaxSkill Lv.{max_sk}" if max_sk > 1 else ""
            options.append(
                discord.SelectOption(
                    label=f"#{d['species_id']} {d['name_vi']} (Lv.{d['level']}{star_txt})"[:100],
                    value=d["dragon_uid"],
                    emoji="🐉",
                    description=f"Bậc {d['rarity']}{sk_tag}"[:100],
                    default=(d["dragon_uid"] == current_uid),
                )
            )
        super().__init__(placeholder="Chọn rồng để Đổi / Rèn Luyện Kỹ Năng...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: SkillTrainingView = self.view
        await interaction.response.defer()
        view.dragon_uid = self.values[0]
        await view.refresh(interaction)


class SkillTrainingView(_OwnerGuardView):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        dragon_uid: str,
        dragons: list[dict[str, Any]],
    ) -> None:
        super().__init__(bot, owner_id)
        self.username = username
        self.dragon_uid = dragon_uid
        self._selector: _TrainingDragonSelect | None = None
        self._rebuild_selector(dragons)

    def _rebuild_selector(self, dragons: list[dict[str, Any]]) -> None:
        if self._selector is not None:
            self.remove_item(self._selector)
            self._selector = None
        if dragons:
            self._selector = _TrainingDragonSelect(dragons, self.dragon_uid)
            self.add_item(self._selector)

    async def refresh(self, interaction: discord.Interaction, note: str = "") -> None:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        d = next((x for x in dragons if x["dragon_uid"] == self.dragon_uid), dragons[0])
        self.dragon_uid = d["dragon_uid"]
        self._rebuild_selector(dragons)

        skills_detail = await get_dragon_effective_skills(
            self.bot.db, self.bot.catalog, d["dragon_uid"], d["species_id"], d["level"]
        )
        active = await get_active_training(self.bot.db, self.bot.catalog, self.owner_id)
        pcur = await self.bot.db.execute("SELECT gold, gems FROM players WHERE user_id = ?", (self.owner_id,))
        prow = await pcur.fetchone()
        emb = build_training_embed(
            self.bot.catalog, self.username, d, skills_detail, active, int(prow["gold"]), int(prow["gems"])
        )
        card = await self.bot.renderer.render_dragon_card(
            d["species_id"],
            level=d["level"],
            stars=d["stars"],
            is_shiny=d["is_shiny"],
            nickname=d["nickname"],
            custom_skills=d["skills"],
            skill_levels=d["skill_levels"],
        )
        emb.set_image(url="attachment://dragon_training.png")
        await interaction.edit_original_response(
            content=note or None,
            embed=emb,
            attachments=[_png_file(card, "dragon_training.png")],
            view=self,
        )

    @discord.ui.button(label=f"Đổi Skill ({SKILL_SWAP_COST_GOLD}🪙)", emoji="🔀", style=discord.ButtonStyle.primary, row=1)
    async def btn_swap_skill(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        d = next((x for x in dragons if x["dragon_uid"] == self.dragon_uid), None)
        if d is None:
            await interaction.response.send_message("⚠️ Không tìm thấy rồng!", ephemeral=True)
            return
        skills_detail = await get_dragon_effective_skills(
            self.bot.db, self.bot.catalog, d["dragon_uid"], d["species_id"], d["level"]
        )
        v = discord.ui.View(timeout=60)
        v.add_item(_SwapSlotSelect(self, d, skills_detail))
        await interaction.response.send_message(
            f"🔀 **Đổi Kỹ Năng cho {d['name_vi']}** (chọn trong các chiêu thuộc hệ của rồng, phí **{SKILL_SWAP_COST_GOLD:,} 🪙**):",
            view=v,
            ephemeral=True,
        )

    @discord.ui.button(label="Rèn Luyện (+1 Cấp)", emoji="🏋️", style=discord.ButtonStyle.success, row=1)
    async def btn_train_skill(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        active = await get_active_training(self.bot.db, self.bot.catalog, self.owner_id)
        if active is not None:
            if active["ready"]:
                await interaction.response.send_message(
                    "🎉 Phiên rèn luyện trước đã xong! Hãy bấm **✅ Nhận Kết Quả Rèn** trước khi rèn chiêu mới.",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    f"⏳ Trung Tâm Rèn Luyện đang bận rèn **{active['skill_name']}** cho **{active['dragon_name']}** "
                    f"(còn ~{_fmt_duration_vi(active['remaining_sec'])}). Bấm **⚡ Tăng Tốc (Gems)** nếu muốn xong ngay!",
                    ephemeral=True,
                )
            return

        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id)
        d = next((x for x in dragons if x["dragon_uid"] == self.dragon_uid), None)
        if d is None:
            await interaction.response.send_message("⚠️ Không tìm thấy rồng!", ephemeral=True)
            return
        skills_detail = await get_dragon_effective_skills(
            self.bot.db, self.bot.catalog, d["dragon_uid"], d["species_id"], d["level"]
        )
        trainable = [s for s in skills_detail if s["unlocked"] and s["skill_level"] < MAX_SKILL_LEVEL]
        if not trainable:
            await interaction.response.send_message(
                "👑 Tất cả kỹ năng đã mở khóa của rồng này đều đã đạt cấp tối đa Lv.5! Hãy tăng cấp rồng lên Lv.10/Lv.25 để mở thêm ô skill.",
                ephemeral=True,
            )
            return
        v = discord.ui.View(timeout=60)
        v.add_item(_TrainSlotSelect(self, d, skills_detail))
        await interaction.response.send_message(
            f"🏋️ Chọn kỹ năng của **{d['name_vi']}** để đưa vào Trung Tâm Rèn Luyện:",
            view=v,
            ephemeral=True,
        )

    @discord.ui.button(label="Nhận Kết Quả Rèn", emoji="✅", style=discord.ButtonStyle.success, row=2)
    async def btn_claim(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await claim_skill_training(self.bot.db, self.bot.catalog, self.owner_id)
            self.dragon_uid = res["dragon_uid"]
            await self.refresh(
                interaction,
                note=(
                    f"🎉 **{res['dragon_name']}** đã hoàn tất rèn luyện **{res['skill_name']}**: "
                    f"**Lv.{res['old_level']} → Lv.{res['new_level']}** "
                    f"(Power `{res['old_power']} → {res['new_power']}`)!"
                ),
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Tăng Tốc (Gems)", emoji="⚡", style=discord.ButtonStyle.danger, row=2)
    async def btn_speedup(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        try:
            res = await speedup_skill_training(self.bot.db, self.owner_id)
            await self.refresh(
                interaction,
                note=f"⚡ Đã tăng tốc hoàn thành rèn luyện (-{res['gems_spent']} 💎 | Còn: {res['new_gems_balance']:,} 💎)! Bấm **✅ Nhận Kết Quả Rèn** ngay.",
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @discord.ui.button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=2)
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self.refresh(interaction)
