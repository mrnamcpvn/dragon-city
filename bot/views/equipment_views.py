from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.equipment_engine import (
    EQUIP_RARITY_INDEX,
    buy_equipment_material,
    dismantle_equipment,
    enhance_equipment,
    equip_item,
    forge_equipment,
    get_equipment_inventory,
    merge_equipment,
    unequip_item,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def build_equipment_hub_embed(
    username: str,
    inv: dict[str, Any],
    dragon: dict[str, Any] | None = None,
    selected_uid: str | None = None,
    notice: str | None = None,
) -> discord.Embed:
    mats = inv.get("materials") or {}
    forge = inv.get("forge") or {}
    items = inv.get("items") or []

    emb = discord.Embed(
        title=f"⚔️ Xưởng Trang Bị Rồng — {username}",
        color=discord.Color.gold(),
    )
    if notice:
        emb.description = notice

    emb.add_field(
        name="🎒 Nguyên Liệu & Lò Đúc",
        value=(
            f"🪨 Đá Cường Hóa: **`{int(mats.get('enhance_stones', 0)):,}`** | "
            f"🛡️ Đá Bảo Hộ: **`{int(mats.get('protection_stones', 0)):,}`**\n"
            f"🔒 Đá Khóa Dòng: **`{int(mats.get('lock_stones', 0)):,}`** | "
            f"🌈 Lõi 7 Màu: **`{int(mats.get('prismatic_core', 0)):,}`**\n"
            f"🔥 Lò Đúc: {'🎁 **MIỄN PHÍ 1x hôm nay!**' if forge.get('free_available') else 'Đã dùng lượt Free'} • "
            f"Pity Tím: **`{forge.get('pity_purple', 0)}/10`** • Pity Cam/Vàng: **`{forge.get('pity_high', 0)}/40`**"
        ),
        inline=False,
    )

    if dragon:
        eq_list = dragon.get("equipment") or []
        eq_lines = [
            f"{e.get('slot_emoji', '⚔️')} **{e['title_vi']}** — {e.get('main_stat_label', '')}"
            + (" 🔒" if e.get("trade_locked") else "")
            for e in eq_list
        ] or ["*(Chưa mặc trang bị nào)*"]
        emb.add_field(
            name=f"🐉 Đang chọn: #{dragon['species_id']} {dragon['name_vi']} (Lv.{dragon['level']})",
            value="\n".join(eq_lines)[:1024],
            inline=False,
        )

    if items:
        top_lines = []
        for it in items[:12]:
            mark = "👉 " if selected_uid and it["equip_uid"] == selected_uid else ""
            lock_txt = " 🔒" if it.get("trade_locked") else ""
            eq_txt = " [Đang mặc]" if it.get("equipped_dragon_uid") else (" [Đang rao]" if it.get("is_listed") else "")
            subs = f" ({it['substats_text']})" if it.get("substats_text") else ""
            top_lines.append(
                f"{mark}{it.get('slot_emoji', '⚔️')} `{it['equip_uid'][:8]}` **{it['title_vi']}** — {it.get('main_stat_label', '')}{subs}{lock_txt}{eq_txt}"
            )
        if len(items) > 12:
            top_lines.append(f"*...và {len(items) - 12} món nữa (xem đầy đủ trên Web Portal `/web`)*")
        emb.add_field(name=f"📦 Túi Trang Bị ({len(items)} món)", value="\n".join(top_lines)[:1024], inline=False)
    else:
        emb.add_field(
            name="📦 Túi Trang Bị (0 món)",
            value="Chưa có trang bị nào. Hãy bấm **🔨 Đúc 1x** (Miễn phí mỗi ngày!) hoặc săn Boss/Vực/Hầm Ngục.",
            inline=False,
        )

    emb.set_footer(text="💡 Mẹo: Trang bị được Trade 1 lần trên Chợ, sau khi mua sẽ khóa vĩnh viễn. Ghép 3 món có món khóa → món mới cũng khóa!")
    return emb


class _EquipSelect(discord.ui.Select):
    def __init__(self, items: list[dict[str, Any]], selected_uid: str | None) -> None:
        opts = [
            discord.SelectOption(
                label=f"{it['title_vi']} ({it['equip_uid'][:8]})"[:100],
                value=it["equip_uid"],
                description=(f"{it.get('main_stat_label', '')}" + (" • 🔒 Khóa" if it.get("trade_locked") else ""))[:100],
                default=(it["equip_uid"] == selected_uid),
            )
            for it in items[:25]
        ]
        super().__init__(placeholder="Chọn 1 trang bị để Cường Hóa / Ghép / Mặc...", min_values=1, max_values=1, options=opts)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: EquipmentHubView = self.view  # type: ignore[assignment]
        if interaction.user.id != view.user_id:
            await interaction.response.send_message("Bảng này không phải của bạn.", ephemeral=True)
            return
        view.selected_uid = self.values[0]
        await view.refresh_message(interaction)


class EquipmentHubView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        user_id: int,
        username: str,
        inv: dict[str, Any],
        dragon: dict[str, Any] | None = None,
        selected_uid: str | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.bot = bot
        self.user_id = user_id
        self.username = username
        self.inv = inv
        self.dragon = dragon
        self.selected_uid = selected_uid or (inv["items"][0]["equip_uid"] if inv.get("items") else None)
        self._rebuild_components()

    def _get_selected_item(self) -> dict[str, Any] | None:
        for it in self.inv.get("items") or []:
            if it["equip_uid"] == self.selected_uid:
                return it
        return None

    def _rebuild_components(self) -> None:
        self.clear_items()
        items = self.inv.get("items") or []
        if items:
            self.add_item(_EquipSelect(items, self.selected_uid))

        forge = self.inv.get("forge") or {}
        b1 = discord.ui.Button(
            label="🎁 Đúc 1x (Free)" if forge.get("free_available") else "🔨 Đúc 1x (50💎)",
            style=discord.ButtonStyle.success if forge.get("free_available") else discord.ButtonStyle.primary,
            row=1,
        )
        b1.callback = self._on_forge_1
        self.add_item(b1)

        b10 = discord.ui.Button(label="⚡ Đúc 10x (450💎)", style=discord.ButtonStyle.primary, row=1)
        b10.callback = self._on_forge_10
        self.add_item(b10)

        sel = self._get_selected_item()
        if sel:
            enh = discord.ui.Button(label=f"⬆️ Cường Hóa (+{sel['enhance_level']})", style=discord.ButtonStyle.secondary, row=1)
            enh.callback = self._on_enhance
            self.add_item(enh)

            merge_btn = discord.ui.Button(label="🔀 Ghép 3→1", style=discord.ButtonStyle.secondary, row=1)
            merge_btn.callback = self._on_merge
            self.add_item(merge_btn)

            if self.dragon:
                is_on_this = sel.get("equipped_dragon_uid") == self.dragon["dragon_uid"]
                eq_btn = discord.ui.Button(
                    label="🔓 Tháo Khỏi Rồng" if is_on_this else f"⚔️ Mặc Cho {self.dragon['name_vi'][:12]}",
                    style=discord.ButtonStyle.danger if is_on_this else discord.ButtonStyle.success,
                    row=2,
                )
                eq_btn.callback = self._on_toggle_equip
                self.add_item(eq_btn)

        buy_prot = discord.ui.Button(label="🛡️ Mua Đá Bảo Hộ (20💎)", style=discord.ButtonStyle.secondary, row=2)
        buy_prot.callback = self._on_buy_prot
        self.add_item(buy_prot)

    async def refresh_message(self, interaction: discord.Interaction, notice: str | None = None) -> None:
        self.inv = await get_equipment_inventory(self.bot.db, self.user_id)
        if self.dragon:
            from bot.engine.dragon_engine import resolve_player_dragon
            self.dragon = await resolve_player_dragon(
                self.bot.db, self.bot.catalog, self.user_id, self.dragon["dragon_uid"]
            )
        if self.selected_uid and not self._get_selected_item():
            self.selected_uid = self.inv["items"][0]["equip_uid"] if self.inv.get("items") else None
        self._rebuild_components()
        emb = build_equipment_hub_embed(self.username, self.inv, self.dragon, self.selected_uid, notice=notice)
        await interaction.response.edit_message(embed=emb, view=self)

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Bảng này không phải của bạn.", ephemeral=True)
            return False
        return True

    async def _on_forge_1(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        try:
            use_free = bool((self.inv.get("forge") or {}).get("free_available"))
            res = await forge_equipment(self.bot.db, self.user_id, count=1, use_free=use_free)
            got = res["items"][0]
            self.selected_uid = got["equip_uid"]
            await self.refresh_message(interaction, f"✅ Đúc thành công **{got['title_vi']}** ({got.get('main_stat_label', '')})!")
        except Exception as exc:
            await interaction.response.send_message(f"❌ {exc}", ephemeral=True)

    async def _on_forge_10(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        try:
            res = await forge_equipment(self.bot.db, self.user_id, count=10)
            best = max(res["items"], key=lambda x: EQUIP_RARITY_INDEX.get(x["rarity"], 0))
            self.selected_uid = best["equip_uid"]
            await self.refresh_message(interaction, f"✅ Đúc 10x thành công! Cao nhất: **{best['title_vi']}**!")
        except Exception as exc:
            await interaction.response.send_message(f"❌ {exc}", ephemeral=True)

    async def _on_enhance(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction) or not self.selected_uid:
            return
        try:
            res = await enhance_equipment(self.bot.db, self.user_id, self.selected_uid, use_protect=False)
            eq = res["equipment"]
            msg = (
                f"✨ Cường hóa thành công **{eq['title_vi']}** (+{res['old_level']} → +{res['new_level']})!"
                if res["success"]
                else f"💥 Cường hóa thất bại! **{eq['title_vi']}** hiện tại **+{res['new_level']}**."
            )
            await self.refresh_message(interaction, msg)
        except Exception as exc:
            await interaction.response.send_message(f"❌ {exc}", ephemeral=True)

    async def _on_merge(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction) or not self.selected_uid:
            return
        sel = self._get_selected_item()
        if not sel:
            await interaction.response.send_message("❌ Hãy chọn 1 trang bị trước.", ephemeral=True)
            return
        cands = [
            it for it in (self.inv.get("items") or [])
            if it["slot_type"] == sel["slot_type"]
            and it["rarity"] == sel["rarity"]
            and not it.get("equipped_dragon_uid")
            and not it.get("is_listed")
        ]
        # Prioritize selected item + unlocked items first so user doesn't accidentally lock unless needed
        others = [it for it in cands if it["equip_uid"] != sel["equip_uid"]]
        others.sort(key=lambda x: (1 if x.get("trade_locked") else 0, x["enhance_level"]))
        if sel.get("equipped_dragon_uid") or sel.get("is_listed") or len(others) < 2:
            await interaction.response.send_message(
                "❌ Cần đủ 3 trang bị **cùng loại & cùng phẩm chất** (chưa mặc & chưa rao bán) để ghép!",
                ephemeral=True,
            )
            return
        try:
            res = await merge_equipment(
                self.bot.db,
                self.user_id,
                [sel["equip_uid"], others[0]["equip_uid"], others[1]["equip_uid"]],
            )
            eq = res["equipment"]
            self.selected_uid = eq["equip_uid"]
            lock_note = " 🔒 *(Đã kế thừa khóa giao dịch)*" if res.get("inherited_lock") else ""
            await self.refresh_message(interaction, f"🔀 Ghép thành công **{eq['title_vi']}**{lock_note}!")
        except Exception as exc:
            await interaction.response.send_message(f"❌ {exc}", ephemeral=True)

    async def _on_toggle_equip(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction) or not self.selected_uid or not self.dragon:
            return
        sel = self._get_selected_item()
        if not sel:
            return
        try:
            if sel.get("equipped_dragon_uid") == self.dragon["dragon_uid"]:
                res = await unequip_item(self.bot.db, self.user_id, self.selected_uid)
                msg = f"🔓 Đã tháo **{res['equipment']['title_vi']}** khỏi rồng!"
            else:
                res = await equip_item(self.bot.db, self.user_id, self.selected_uid, self.dragon["dragon_uid"])
                msg = f"⚔️ Đã mặc **{res['equipment']['title_vi']}** cho **{self.dragon['name_vi']}**!"
            await self.refresh_message(interaction, msg)
        except Exception as exc:
            await interaction.response.send_message(f"❌ {exc}", ephemeral=True)

    async def _on_buy_prot(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        try:
            res = await buy_equipment_material(self.bot.db, self.user_id, "protect_stone", qty=1)
            await self.refresh_message(interaction, f"🛡️ Đã mua {res['qty']}x **{res['name_vi']}** (-{res['gems_spent']}💎)!")
        except Exception as exc:
            await interaction.response.send_message(f"❌ {exc}", ephemeral=True)
