from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.catalog import GameCatalog, RARITY_META
from bot.engine.collection_engine import (
    claim_collection_reward,
    format_collection_rewards,
    get_player_collections_status,
)
from bot.engine.dragon_engine import calc_dragon_power, list_player_dragons
from bot.engine.perk_rank_engine import (
    MAX_PERK_LEVEL,
    MAX_PERK_SLOTS,
    PERK_ORDER,
    PERK_SPECS,
    PERK_UPGRADE_COST,
    equip_or_upgrade_perk,
    format_perk_tag,
    get_player_perks,
    get_rank_spec,
    unequip_dragon_perk,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _bar(cur: int, total: int, width: int = 8) -> str:
    ratio = max(0.0, min(1.0, cur / max(1, total)))
    filled = int(round(ratio * width))
    return "█" * filled + "░" * (width - filled)


# ---------------------------------------------------------------------------
# DRAGON PERKS & COMBAT RANK UI (/ngoc)
# ---------------------------------------------------------------------------


def build_perk_hub_embed(
    catalog: GameCatalog,
    username: str,
    perk_bag: dict[str, int],
    selected_dragon: dict[str, Any] | None,
) -> discord.Embed:
    bag_lines = []
    for pt in PERK_ORDER:
        sp = PERK_SPECS[pt]
        cnt = int(perk_bag.get(pt, 0))
        vals = "/".join(f"{int(round(v * 100))}%" for v in sp.values_by_level)
        bag_lines.append(f"{sp.emoji} **{sp.name_vi}**: **`{cnt}`** viên *({sp.value_label}: {vals})*")

    emb = discord.Embed(
        title=f"💎 NGỌC RỒNG (PERKS) & HẠNG CHIẾN ĐẤU — {username}",
        description=(
            "Mỗi con rồng có **2 ô Ngọc** (nâng tối đa **Lv.3**). Săn Ngọc miễn phí từ `/bosuutap` và Rương Bang Hội `/banghoi`!\n\n"
            "**🎒 Kho Ngọc Hiện Có:**\n" + "\n".join(bag_lines)
        ),
        color=discord.Color.from_rgb(168, 85, 247),
    )

    if selected_dragon is None:
        emb.add_field(
            name="🐉 Chọn Rồng",
            value="Bạn chưa có con rồng nào để khảm Ngọc.",
            inline=False,
        )
        return emb

    d = selected_dragon
    kills = int(d.get("kills", 0))
    rank = get_rank_spec(kills)
    bonus_pct = int(round(rank.stat_bonus_pct * 100))
    next_txt = f"cần {rank.next_kills - kills} hạ gục nữa lên hạng tiếp" if rank.next_kills else "ĐẠT ĐỈNH!"
    rank_line = (
        f"{rank.emoji} **{rank.name_vi}** (`+{bonus_pct}% HP & ATK`) • `{kills}` trận thắng/hạ gục *({next_txt})*"
        if rank.short_label
        else f"▫️ **{rank.name_vi}** (`+0%`) • `{kills}/3` trận thắng/hạ gục để lên 🥉 Đồng (+5%)"
    )

    perks = d.get("perks") or []
    by_slot = {int(p["slot_index"]): p for p in perks}
    slot_lines = []
    for sidx in range(1, MAX_PERK_SLOTS + 1):
        pk = by_slot.get(sidx)
        if pk is None:
            slot_lines.append(f"• **Ô Ngọc #{sidx}:** ⬜ *Trống*")
        else:
            plv = int(pk["perk_level"])
            up_hint = (
                f" *(nâng Lv.{plv + 1}: cần {PERK_UPGRADE_COST[plv + 1]} viên)*"
                if plv < MAX_PERK_LEVEL
                else " *(MAX Lv.3)*"
            )
            slot_lines.append(f"• **Ô Ngọc #{sidx}:** {format_perk_tag(pk['perk_type'], plv)}{up_hint}")

    cp = calc_dragon_power(d["stats"])
    name = d.get("nickname") or d["name_vi"]
    emb.add_field(
        name=f"🐉 Đang Chọn: #{d['species_id']} {name} (Lv.{d['level']} • {d['rarity']} • {cp:,} CP)",
        value=(
            f"**🏅 Hạng Chiến Đấu:** {rank_line}\n"
            f"**❤️ HP:** `{d['stats']['hp']:,}` | **⚔️ ATK:** `{d['stats']['atk']:,}` | **⚡ SPD:** `{d['stats']['spd']}`\n\n"
            "**💎 Ngọc Đang Khảm:**\n" + "\n".join(slot_lines)
        ),
        inline=False,
    )
    emb.set_footer(text="Đánh thắng Arena (/dau), Phó Bản (/phoban) & đánh Boss (/boss) tự động tăng Hạng Chiến Đấu cho rồng trong team!")
    return emb


class _PerkDragonSelect(discord.ui.Select):
    def __init__(self, dragons: list[dict[str, Any]], selected_uid: str | None) -> None:
        options = []
        for d in dragons[:25]:
            pk_cnt = len(d.get("perks") or [])
            kills = int(d.get("kills", 0))
            rank = get_rank_spec(kills)
            rk_txt = f" {rank.emoji}{rank.short_label}" if rank.short_label else ""
            options.append(
                discord.SelectOption(
                    label=f"#{d['species_id']} {d['name_vi']} (Lv.{d['level']}{rk_txt})"[:100],
                    value=d["dragon_uid"],
                    description=f"{d['rarity']} • Ngọc: {pk_cnt}/2 • {kills} hạ gục"[:100],
                    default=(d["dragon_uid"] == selected_uid),
                )
            )
        super().__init__(placeholder="Chọn rồng cần khảm / nâng cấp Ngọc...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: PerkHubView = self.view
        view.selected_uid = self.values[0]
        await view.refresh(interaction)


class PerkHubView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        dragons: list[dict[str, Any]],
        perk_bag: dict[str, int],
        selected_uid: str | None = None,
    ) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        self.dragons = self._sort_dragons(dragons)
        self.perk_bag = perk_bag
        self.selected_uid = selected_uid or (self.dragons[0]["dragon_uid"] if self.dragons else None)
        self._rebuild()

    @staticmethod
    def _sort_dragons(dragons: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            dragons,
            key=lambda d: (
                int(RARITY_META.get(d["rarity"], {}).get("order", 0)),
                int(d["level"]),
                int(d["stars"]),
                int(d.get("kills", 0)),
            ),
            reverse=True,
        )

    def _selected_dragon(self) -> dict[str, Any] | None:
        for d in self.dragons:
            if d["dragon_uid"] == self.selected_uid:
                return d
        return self.dragons[0] if self.dragons else None

    def _rebuild(self) -> None:
        self.clear_items()
        if not self.dragons:
            return
        d = self._selected_dragon()
        self.selected_uid = d["dragon_uid"] if d else None
        self.add_item(_PerkDragonSelect(self.dragons, self.selected_uid))

        # Row 1: Equip / Upgrade buttons for all 4 perks
        for pt in PERK_ORDER:
            sp = PERK_SPECS[pt]
            have = int(self.perk_bag.get(pt, 0))
            btn = discord.ui.Button(
                label=f"Khảm {sp.name_vi.replace('Ngọc ', '')} ({have})",
                emoji=sp.emoji,
                style=discord.ButtonStyle.primary if have > 0 else discord.ButtonStyle.secondary,
                disabled=(have <= 0),
                row=1,
            )

            async def _make_cb(interaction: discord.Interaction, perk_type: str = pt) -> None:
                await self._on_equip(interaction, perk_type)

            btn.callback = _make_cb
            self.add_item(btn)

        # Row 2: Unequip slot 1 / slot 2 (if occupied) + Refresh
        perks = {int(p["slot_index"]): p for p in (d.get("perks") or [])} if d else {}
        for sidx in (1, 2):
            if sidx in perks:
                pk = perks[sidx]
                sp = PERK_SPECS[pk["perk_type"]]
                ubtn = discord.ui.Button(
                    label=f"Tháo Ô #{sidx} ({sp.name_vi.replace('Ngọc ', '')})",
                    emoji="🔓",
                    style=discord.ButtonStyle.danger,
                    row=2,
                )

                async def _make_ucb(interaction: discord.Interaction, slot: int = sidx) -> None:
                    await self._on_unequip(interaction, slot)

                ubtn.callback = _make_ucb
                self.add_item(ubtn)

        rbtn = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=2)
        rbtn.callback = self._on_refresh
        self.add_item(rbtn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Bảng Ngọc này thuộc về người chơi khác — hãy gõ `/ngoc` riêng của bạn nhé!",
                ephemeral=True,
            )
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, note: str | None = None) -> None:
        self.dragons = self._sort_dragons(await list_player_dragons(self.bot.db, self.bot.catalog, self.owner_id))
        self.perk_bag = await get_player_perks(self.bot.db, self.owner_id)
        self._rebuild()
        emb = build_perk_hub_embed(self.bot.catalog, self.username, self.perk_bag, self._selected_dragon())
        if interaction.response.is_done():
            await interaction.edit_original_response(content=note, embed=emb, view=self)
        else:
            await interaction.response.edit_message(content=note, embed=emb, view=self)

    async def _on_equip(self, interaction: discord.Interaction, perk_type: str) -> None:
        await interaction.response.defer()
        if not self.selected_uid:
            return
        try:
            res = await equip_or_upgrade_perk(
                self.bot.db, self.bot.catalog, self.owner_id, self.selected_uid, perk_type
            )
            verb = "nâng cấp" if res["action"] == "UPGRADE" else "khảm"
            note = (
                f"✅ Đã {verb} {res['perk_emoji']} **{res['perk_name']} Lv.{res['new_level']}** "
                f"vào **Ô #{res['slot_index']}** của **{res['dragon_name']}** (-{res['stones_spent']} viên • -{res['cost_gold']:,} 🪙)!"
            )
            await self.refresh(interaction, note=note)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_unequip(self, interaction: discord.Interaction, slot_index: int) -> None:
        await interaction.response.defer()
        if not self.selected_uid:
            return
        try:
            res = await unequip_dragon_perk(
                self.bot.db, self.bot.catalog, self.owner_id, self.selected_uid, slot_index
            )
            note = (
                f"🔓 Đã tháo {res['perk_emoji']} **{res['perk_name']}** khỏi **Ô #{slot_index}** của **{res['dragon_name']}** "
                f"(-{res['cost_gold']:,} 🪙, hoàn lại +{res['refunded_stones']} viên vào túi)!"
            )
            await self.refresh(interaction, note=note)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await self.refresh(interaction)


# ---------------------------------------------------------------------------
# DRAGON BOOK COLLECTIONS UI (/bosuutap)
# ---------------------------------------------------------------------------


def build_collections_embed(
    catalog: GameCatalog,
    username: str,
    status: dict[str, Any],
    selected_id: str | None = None,
) -> discord.Embed:
    cols = status["collections"]
    sel = next((c for c in cols if c["collection_id"] == selected_id), cols[0] if cols else None)

    overview_lines = []
    for item in cols:
        c = item["spec"]
        mark = "👉 " if (sel and item["collection_id"] == sel["collection_id"]) else "▫️ "
        if item["claimed"]:
            st_tag = "✅ Đã nhận"
        elif item["can_claim"]:
            st_tag = "🎁 **SẴN SÀNG NHẬN!**"
        else:
            st_tag = f"`{item['progress']}/{item['total']}`"
        overview_lines.append(f"{mark}{c.emoji} **{c.name_vi}** — {st_tag}")

    emb = discord.Embed(
        title=f"📚 SỔ BỘ SƯU TẬP RỒNG (COLLECTIONS) — {username}",
        description=(
            f"Tiến độ Dragon Book: **`{status['owned_unique_count']}/{status['catalog_size']}` loài** • "
            f"✨ Shiny: **`{status.get('owned_shiny_count', 0)}` loài** • "
            f"Hoàn thành: **`{status['completed_count']}/{len(cols)}` bộ** "
            f"(🎁 Sẵn sàng nhận: **{status['claimable_count']}**)\n\n"
            + "\n".join(overview_lines)
        ),
        color=discord.Color.gold() if status["claimable_count"] > 0 else discord.Color.teal(),
    )

    if sel is not None:
        c = sel["spec"]
        bar = _bar(sel["progress"], sel["total"], width=8)
        if sel.get("is_shiny_set"):
            shiny_sids = sel["owned_species"]
            if shiny_sids:
                roster_lines = [
                    f"✨ `#{sid}` **{catalog.dragons[sid].name_vi}** ({catalog.dragons[sid].rarity})"
                    for sid in shiny_sids[:10]
                ]
                if len(shiny_sids) > 10:
                    roster_lines.append(f"*...và {len(shiny_sids) - 10} loài Shiny khác*")
            else:
                roster_lines = ["⬜ *Chưa sở hữu loài Rồng Shiny nào — hãy lai tạo hoặc bật Pháo Hoa săn Rồng Lạc!*"]
        else:
            roster_lines = []
            for sid in c.required_species:
                sp = catalog.dragons[sid]
                have = sid in sel["owned_species"]
                icon = "✅" if have else "⬜"
                roster_lines.append(f"{icon} `#{sp.id}` **{sp.name_vi}** ({sp.rarity})")
        emb.add_field(
            name=f"{c.emoji} Chi Tiết: {c.name_vi} `{bar}` ({sel['progress']}/{sel['total']})",
            value=(
                f"*{c.description_vi}*\n"
                + "\n".join(roster_lines)
                + f"\n\n**🎁 Phần Thưởng Bộ:** {format_collection_rewards(c)}"
            ),
            inline=False,
        )
    emb.set_footer(text="Chọn bộ ở menu bên dưới rồi bấm 🎁 Nhận Thưởng khi đã đủ rồng (tặng Ngọc Rồng & Mảnh Vạn Năng)!")
    return emb


class _CollectionSelect(discord.ui.Select):
    def __init__(self, cols: list[dict[str, Any]], selected_id: str | None) -> None:
        options = []
        for item in cols[:25]:
            c = item["spec"]
            st = "🎁 NHẬN NGAY!" if item["can_claim"] else ("✅ Đã nhận" if item["claimed"] else f"{item['progress']}/{item['total']}")
            options.append(
                discord.SelectOption(
                    label=f"{c.name_vi} ({st})"[:100],
                    value=c.collection_id,
                    emoji=c.emoji,
                    description=format_collection_rewards(c)[:100],
                    default=(c.collection_id == selected_id),
                )
            )
        super().__init__(placeholder="Chọn Bộ Sưu Tập muốn xem / nhận thưởng...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: CollectionHubView = self.view
        view.selected_id = self.values[0]
        await view.refresh(interaction)


class CollectionHubView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        status: dict[str, Any],
        selected_id: str | None = None,
    ) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        self.status = status
        cols = status["collections"]
        default_pick = next((c["collection_id"] for c in cols if c["can_claim"]), cols[0]["collection_id"] if cols else None)
        self.selected_id = selected_id or default_pick
        self._rebuild()

    def _selected_item(self) -> dict[str, Any] | None:
        for c in self.status["collections"]:
            if c["collection_id"] == self.selected_id:
                return c
        return self.status["collections"][0] if self.status["collections"] else None

    def _rebuild(self) -> None:
        self.clear_items()
        cols = self.status["collections"]
        if not cols:
            return
        sel = self._selected_item()
        self.selected_id = sel["collection_id"] if sel else None
        self.add_item(_CollectionSelect(cols, self.selected_id))

        can_claim = bool(sel and sel["can_claim"])
        lbl = "Nhận Thưởng Bộ Này" if can_claim else ("Đã Nhận Thưởng ✅" if (sel and sel["claimed"]) else "Chưa Đủ Rồng")
        cbtn = discord.ui.Button(
            label=lbl,
            emoji="🎁",
            style=discord.ButtonStyle.success if can_claim else discord.ButtonStyle.secondary,
            disabled=(not can_claim),
            row=1,
        )
        cbtn.callback = self._on_claim
        self.add_item(cbtn)

        rbtn = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=1)
        rbtn.callback = self._on_refresh
        self.add_item(rbtn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Sổ Bộ Sưu Tập này thuộc về người chơi khác — hãy gõ `/bosuutap` riêng của bạn nhé!",
                ephemeral=True,
            )
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, note: str | None = None) -> None:
        self.status = await get_player_collections_status(self.bot.db, self.bot.catalog, self.owner_id)
        self._rebuild()
        emb = build_collections_embed(self.bot.catalog, self.username, self.status, self.selected_id)
        if interaction.response.is_done():
            await interaction.edit_original_response(content=note, embed=emb, view=self)
        else:
            await interaction.response.edit_message(content=note, embed=emb, view=self)

    async def _on_claim(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        if not self.selected_id:
            return
        try:
            res = await claim_collection_reward(self.bot.db, self.bot.catalog, self.owner_id, self.selected_id)
            note = f"🎉 **Hoàn thành {res['emoji']} {res['name_vi']}!** Bạn nhận được: **{res['reward_summary']}**"
            await self.refresh(interaction, note=note)
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await self.refresh(interaction)
