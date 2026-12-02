from __future__ import annotations

import io
from typing import TYPE_CHECKING, Any

import discord

from bot.engine.catalog import GameCatalog
from bot.engine.expedition_engine import (
    DURATION_META,
    EXPEDITION_ZONES,
    ZONE_ORDER,
    claim_expedition,
    get_expedition_hub,
    pick_best_expedition_dragons,
    start_expedition,
)
from bot.engine.lookup_engine import get_dragon_lookup_info
from bot.engine.quest_engine import record_quest_action

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _fmt_rem(sec: int) -> str:
    if sec <= 0:
        return "✅ **Sẵn sàng thu hoạch!**"
    h, rem = divmod(sec, 3600)
    m = rem // 60
    return f"⏳ Còn `{h}h {m:02d}p`" if h else f"⏳ Còn `{max(1, m)}p`"


def build_expedition_embed(
    catalog: GameCatalog,
    username: str,
    hub: dict[str, Any],
    selected_zone_id: str,
    selected_duration_h: int,
) -> discord.Embed:
    zone = EXPEDITION_ZONES.get(selected_zone_id) or EXPEDITION_ZONES[ZONE_ORDER[0]]
    dur_meta = DURATION_META.get(selected_duration_h, DURATION_META[8])
    fav_str = " • ".join(f"{catalog.elements[e].emoji} **{catalog.elements[e].name_vi}**" for e in zone.favored_elements)
    orb_preview = ", ".join(
        f"`#{sid}` {catalog.dragons[sid].name_vi}"
        for sid in zone.orb_pool
        if sid in catalog.dragons
    )
    special_lbl = "🔮 Đá Bảo Toàn Lai" if zone.special_item == "breed_stones" else "🕸️ Lưới Hoàng Kim"

    mission_lines: list[str] = []
    for m in hub["missions"]:
        d_txt = ", ".join(m["dragon_names"])
        mission_lines.append(
            f"{m['zone_emoji']} **{m['zone_name']}** (`{m['duration_h']}h` • Bonus `+{m['bonus_pct']}%`) — {_fmt_rem(m['remaining_sec'])}\n"
            f"> 🐉 Đội hình: {d_txt}"
        )

    emb = discord.Embed(
        title=f"🧭 TRẠM THÁM HIỂM KHO RỒNG — {username}",
        description=(
            f"Cử tối đa **3 rồng rảnh rỗi** (ưu tiên rồng trong Kho) đi săn Vàng, Trái Cây & Mảnh Rồng!\n"
            f"📊 Chuyến đang chạy: **{len(hub['missions'])}/{hub['max_missions']}** • "
            f"Rồng sẵn sàng: **{hub['idle_available']}** *(trong Kho: {hub['idle_storage']})*"
        ),
        color=discord.Color.green() if hub["ready_count"] > 0 else discord.Color.blue(),
    )
    emb.add_field(
        name="🗺️ Các Chuyến Thám Hiểm Hiện Tại",
        value="\n".join(mission_lines) if mission_lines else "*Chưa có chuyến nào đang chạy — chọn Vùng Đất & Thời Gian bên dưới rồi bấm **🧭 Xuất Phát Nhanh**!*",
        inline=False,
    )
    emb.add_field(
        name=f"{zone.emoji} Đang Chọn: {zone.name_vi} • ⏱️ {dur_meta['label']}",
        value=(
            f"*{zone.description_vi}*\n"
            f"✨ **Hệ Ưu Thế (+15%/rồng khớp):** {fav_str}\n"
            f"🔮 **Mảnh Rồng có thể nhặt ({int(dur_meta['orb_chance']*100)}%+):** {orb_preview}"
        ),
        inline=False,
    )
    emb.set_footer(text="Mẹo: Đi chuyến 12 giờ chắc chắn 100% nhặt được Mảnh Rồng! Rồng đang đi thám hiểm sẽ tạm khóa Lai & Phân Rã.")
    return emb


class _ZoneSelect(discord.ui.Select):
    def __init__(self, selected_zone_id: str) -> None:
        options = [
            discord.SelectOption(
                label=EXPEDITION_ZONES[zid].name_vi,
                value=zid,
                emoji=EXPEDITION_ZONES[zid].emoji,
                description=EXPEDITION_ZONES[zid].description_vi[:100],
                default=(zid == selected_zone_id),
            )
            for zid in ZONE_ORDER
        ]
        super().__init__(placeholder="Chọn Vùng Đất Thám Hiểm...", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ExpeditionHubView = self.view
        view.selected_zone_id = self.values[0]
        await view.refresh_message(interaction)


class _DurationSelect(discord.ui.Select):
    def __init__(self, selected_duration_h: int) -> None:
        options = [
            discord.SelectOption(
                label=DURATION_META[h]["label"],
                value=str(h),
                emoji="⏱️",
                description=f"Hệ số {DURATION_META[h]['mult']}x • Tỉ lệ rớt Mảnh {int(DURATION_META[h]['orb_chance']*100)}%+",
                default=(h == selected_duration_h),
            )
            for h in (4, 8, 12)
        ]
        super().__init__(placeholder="Chọn Thời Gian Chuyến Đi...", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        view: ExpeditionHubView = self.view
        view.selected_duration_h = int(self.values[0])
        await view.refresh_message(interaction)


class ExpeditionHubView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        username: str,
        hub: dict[str, Any],
        selected_zone_id: str = ZONE_ORDER[0],
        selected_duration_h: int = 8,
    ) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.username = username
        self.hub = hub
        self.selected_zone_id = selected_zone_id
        self.selected_duration_h = selected_duration_h
        self._rebuild()

    def _rebuild(self) -> None:
        self.clear_items()
        self.add_item(_ZoneSelect(self.selected_zone_id))
        self.add_item(_DurationSelect(self.selected_duration_h))

        full_slots = len(self.hub["missions"]) >= self.hub["max_missions"]
        no_dragons = self.hub["idle_available"] <= 0
        btn_go = discord.ui.Button(
            label="Xuất Phát Nhanh (Auto 3 Rồng)",
            emoji="🧭",
            style=discord.ButtonStyle.primary,
            disabled=(full_slots or no_dragons),
            row=2,
        )
        btn_go.callback = self._on_launch
        self.add_item(btn_go)

        btn_claim = discord.ui.Button(
            label=f"Thu Hoạch ({self.hub['ready_count']})",
            emoji="🎁",
            style=discord.ButtonStyle.success,
            disabled=(self.hub["ready_count"] <= 0),
            row=2,
        )
        btn_claim.callback = self._on_claim
        self.add_item(btn_claim)

        btn_ref = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=2)
        btn_ref.callback = self._on_refresh
        self.add_item(btn_ref)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Trạm Thám Hiểm này của người chơi khác — hãy gõ `/thamhiem` riêng của bạn!",
                ephemeral=True,
            )
            return False
        return True

    async def refresh_message(self, interaction: discord.Interaction) -> None:
        self.hub = await get_expedition_hub(self.bot.db, self.bot.catalog, self.owner_id)
        self._rebuild()
        emb = build_expedition_embed(
            self.bot.catalog, self.username, self.hub, self.selected_zone_id, self.selected_duration_h
        )
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=emb, view=self)
        else:
            await interaction.response.edit_message(embed=emb, view=self)

    async def _on_launch(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            picks = await pick_best_expedition_dragons(
                self.bot.db, self.bot.catalog, self.owner_id, self.selected_zone_id, limit=3
            )
            if not picks:
                raise ValueError("Không còn rồng rảnh rỗi nào để cử đi Thám Hiểm!")
            res = await start_expedition(
                self.bot.db,
                self.bot.catalog,
                self.owner_id,
                self.selected_zone_id,
                self.selected_duration_h,
                [d["dragon_uid"] for d in picks],
            )
            await self.refresh_message(interaction)
            await interaction.followup.send(
                f"🧭 **{self.username}** vừa cử **{', '.join(res['dragon_names'])}** đi thám hiểm "
                f"{res['zone_emoji']} **{res['zone_name']}** ({res['duration_h']} giờ • Bonus **+{res['bonus_pct']}%**)!",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_claim(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            claimed_list = await claim_expedition(self.bot.db, self.bot.catalog, self.owner_id)
            if claimed_list:
                await record_quest_action(self.bot.db, self.owner_id, "claim_expedition", amount=len(claimed_list))
            await self.refresh_message(interaction)
            lines: list[str] = []
            for r in claimed_list:
                parts = [f"**+{r['gold_gained']:,} 🪙**", f"**+{r['food_gained']:,} 🍖**"]
                if r["orb_amount"]:
                    parts.append(f"**+{r['orb_amount']} Mảnh {r['orb_name']}**")
                if r["golden_nets_gained"]:
                    parts.append(f"**+{r['golden_nets_gained']} 🕸️ Lưới Hoàng Kim**")
                if r["breed_stones_gained"]:
                    parts.append(f"**+{r['breed_stones_gained']} 🔮 Đá Bảo Toàn**")
                lines.append(f"{r['zone_emoji']} **{r['zone_name']} ({r['duration_h']}h)**: {' • '.join(parts)}")
            await interaction.followup.send(
                f"🎁 **THU HOẠCH THÁM HIỂM THÀNH CÔNG!**\n" + "\n".join(lines)
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await self.refresh_message(interaction)


# ---------------------------------------------------------------------------
# DRAGON LOOKUP & BREEDING GUIDE (/tracuu)
# ---------------------------------------------------------------------------


def build_lookup_embed(
    catalog: GameCatalog,
    species_id: str,
    preview_level: int = 40,
    preview_shiny: bool = False,
) -> discord.Embed:
    info = get_dragon_lookup_info(catalog, species_id)
    sp = info["species"]
    rmeta = info["rarity_meta"]
    color_int = int(str(rmeta["color"]).lstrip("#"), 16)
    el_str = " ".join(f"{e.emoji} {e.name_vi}" for e in info["elements"])
    strong_str = " • ".join(f"{e.emoji} {e.name_vi}" for e in info["strong_against"])
    weak_str = " • ".join(f"{e.emoji} {e.name_vi}" for e in info["weak_against"])
    s40 = info["stats_lv40_0s"]
    s5 = info["stats_lv40_5s"]

    stage_lbl = "🐣 Ấu Long (Lv.1)" if preview_level < 10 else ("⚔️ Chiến Binh (Lv.10)" if preview_level < 25 else "👑 Chúa Tể (Lv.40)")
    shiny_tag = " ✨ SHINY" if preview_shiny else ""

    emb = discord.Embed(
        title=f"📖 BÁCH KHOA RỒNG: `#{sp.id}` {sp.name_vi} ({sp.rarity} — {rmeta['name_vi']})",
        description=(
            f"**Tên tiếng Anh:** *{sp.name_en}* • **Đang xem:** `{stage_lbl}{shiny_tag}`\n"
            f"**Nguyên tố:** {el_str}\n"
            f"**Khắc hệ x2.0:** {strong_str} | **Yếu trước:** {weak_str}\n"
            f"**Chỉ số Lv.40 (0★ → 5★):** ❤️ `{s40['hp']:,} → {s5['hp']:,}` • ⚔️ `{s40['atk']:,} → {s5['atk']:,}` • ⚡ `{s40['spd']}`\n"
            f"**Sản lượng Vàng (Lv.40):** `🪙 {info['gold_per_min_lv40']:,}/phút` • **Thời gian ấp:** `⏳ {info['hatch_time_str']}`"
        ),
        color=discord.Color(color_int),
    )

    if info["passive"]:
        p = info["passive"]
        emb.add_field(name=f"🌟 Nội Tại Độc Quyền: {p.name_vi}", value=p.description_vi, inline=False)

    # Breeding recipes block
    breed_lines: list[str] = []
    if info["signature_recipes"]:
        breed_lines.append("**✨ Công Thức Lai Đặc Biệt (Signature):**")
        for r in info["signature_recipes"][:4]:
            breed_lines.append(f"• `#{r['p1_id']}` **{r['p1_name']}** + `#{r['p2_id']}` **{r['p2_name']}** *(tỉ lệ nền ~{r['pct']}%)*")
    if sp.rarity in ("M", "H"):
        breed_lines.append("🚫 **Không thể lai trực tiếp trong Hang Lai** (loài Thần Thoại / Rồng Thần).")
    else:
        el_need = " + ".join(f"{e.emoji} {e.name_vi}" for e in info["elements"])
        breed_lines.append(f"**🧬 Lai Tự Do Theo Hệ:** Dùng 2 rồng (Lv.4+) có tổng nguyên tố chứa đủ **{el_need}**.")
        if info["free_breed_pairs"]:
            breed_lines.append("**Gợi ý cặp bố mẹ dễ kiếm:**\n" + "\n".join(f"• {pair}" for pair in info["free_breed_pairs"]))
    emb.add_field(name="❤️ Công Thức Lai Tạo", value="\n".join(breed_lines), inline=False)

    src_lines = list(info["obtain_lines"])
    if info["drop_sources"]:
        src_lines.append("**🎯 Nơi Săn Mảnh Rồng Này:**")
        src_lines.extend(f"• {s}" for s in info["drop_sources"][:4])
    emb.add_field(name="🗺️ Cách Sở Hữu & Săn Mảnh", value="\n".join(src_lines), inline=False)
    emb.set_image(url="attachment://lookup_card.png")
    emb.set_footer(text="Bấm các nút bên dưới để xem trước 3 giai đoạn tiến hóa & biến thể Shiny!")
    return emb


class DragonLookupView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", species_id: str) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.species_id = species_id
        self.preview_level = 40
        self.preview_shiny = False

    async def _render(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        png = await self.bot.renderer.render_dragon_card(
            self.species_id, level=self.preview_level, stars=0, is_shiny=self.preview_shiny
        )
        emb = build_lookup_embed(
            self.bot.catalog, self.species_id, preview_level=self.preview_level, preview_shiny=self.preview_shiny
        )
        emb.set_image(url=self.bot.renderer.attachment_url("lookup_card"))
        await interaction.edit_original_response(
            embed=emb,
            attachments=[self.bot.renderer.discord_file(png, "lookup_card")],
            view=self,
        )

    @discord.ui.button(label="Ấu Long (Lv.1)", emoji="🐣", style=discord.ButtonStyle.secondary)
    async def btn_baby(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.preview_level = 1
        await self._render(interaction)

    @discord.ui.button(label="Chiến Binh (Lv.10)", emoji="⚔️", style=discord.ButtonStyle.secondary)
    async def btn_warrior(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.preview_level = 10
        await self._render(interaction)

    @discord.ui.button(label="Chúa Tể (Lv.40)", emoji="👑", style=discord.ButtonStyle.primary)
    async def btn_lord(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.preview_level = 40
        await self._render(interaction)

    @discord.ui.button(label="Bật/Tắt Shiny", emoji="✨", style=discord.ButtonStyle.success)
    async def btn_shiny(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.preview_shiny = not self.preview_shiny
        await self._render(interaction)
