from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.auction_engine import (
    ANTI_SNIPE_EXTEND_SEC,
    get_active_auctions,
    get_auction_by_id,
    place_auction_bid,
    settle_auction,
)
from bot.engine.economy import InsufficientFundsError, ensure_player

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def build_auction_embed(auctions: list[dict[str, Any]], selected_id: int | None = None) -> discord.Embed:
    if not auctions:
        return discord.Embed(
            title="🔨 Sàn Đấu Giá Server — Hiện Chưa Có Phiên Mở",
            description=(
                "Hiện chưa có vật phẩm nào đang lên sàn đấu giá!\n"
                "👉 **Admin** có thể mở phiên mới bất kỳ lúc nào bằng lệnh:\n"
                "`/daugia tao_phien:True loai_qua:... ma_qua:... gia_khoi_diem:...`"
            ),
            color=discord.Color.dark_gold(),
        )

    auc = next((a for a in auctions if int(a["auction_id"]) == selected_id), auctions[0])
    leader = (
        f"👑 **{auc['highest_bidder_name']}** — 🪙 **`{int(auc['current_bid']):,}`**"
        if int(auc["current_bid"]) > 0
        else f"⚪ Chưa có ai trả giá *(Khởi điểm: `{int(auc['start_price']):,} 🪙`)*"
    )
    time_txt = (
        "⏰ **ĐÃ HẾT GIỜ — Bấm 🏆 Chốt Sổ để trao quà!**"
        if auc["ended"]
        else f"⏳ Kết thúc: <t:{int(auc['ends_at'])}:R> *(Chống cướp giây cuối: +{ANTI_SNIPE_EXTEND_SEC}s)*"
    )

    emb = discord.Embed(
        title=f"🔨 ĐẤU GIÁ #{auc['auction_id']} — {auc['title_vi']}",
        description=(
            f"**Người dẫn đầu:** {leader}\n"
            f"**Giá tối thiểu lượt sau:** 🪙 **`{int(auc['next_min_bid']):,}`** *(Bước giá: `+{int(auc['min_increment']):,} 🪙`)*\n"
            f"**Tổng lượt trả giá:** `{int(auc['bid_count'])}` lượt\n"
            f"{time_txt}"
        ),
        color=discord.Color.gold() if not auc["ended"] else discord.Color.green(),
    )

    if len(auctions) > 1:
        others = [
            f"`#{a['auction_id']}` **{a['title_vi']}** — "
            + (f"`{int(a['current_bid']):,} 🪙`" if int(a["current_bid"]) > 0 else f"Khởi `{int(a['start_price']):,} 🪙`")
            for a in auctions[:5]
        ]
        emb.add_field(name=f"📋 Các Phiên Đang Mở ({len(auctions)})", value="\n".join(others), inline=False)

    emb.set_footer(text="Tiền đặt giá được giữ an toàn — bị trả cao hơn sẽ tự động hoàn lại 100% Vàng ngay lập tức!")
    return emb


class _CustomBidModal(discord.ui.Modal, title="💰 Nhập Mức Giá Đấu (Vàng)"):
    bid_input = discord.ui.TextInput(
        label="Nhập số Vàng muốn trả",
        placeholder="Ví dụ: 15000",
        required=True,
        max_length=12,
    )

    def __init__(self, parent: "AuctionHouseView", auction_id: int) -> None:
        super().__init__()
        self.parent = parent
        self.auction_id = auction_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        raw = self.bid_input.value.replace(",", "").replace(".", "").strip()
        if not raw.isdigit():
            await interaction.response.send_message("⚠️ Vui lòng nhập một số nguyên dương hợp lệ!", ephemeral=True)
            return
        await self.parent._handle_bid(interaction, self.auction_id, int(raw))


class AuctionHouseView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot", auctions: list[dict[str, Any]], selected_id: int | None = None) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.auctions = auctions
        self.selected_id = selected_id or (int(auctions[0]["auction_id"]) if auctions else None)
        self._sync_buttons()

    def _current(self) -> dict[str, Any] | None:
        if not self.auctions:
            return None
        return next((a for a in self.auctions if int(a["auction_id"]) == self.selected_id), self.auctions[0])

    def _sync_buttons(self) -> None:
        self.clear_items()
        auc = self._current()
        if auc is None:
            b_ref = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
            b_ref.callback = self._on_refresh
            self.add_item(b_ref)
            return

        aid = int(auc["auction_id"])
        min_bid = int(auc["next_min_bid"])
        inc = int(auc["min_increment"])

        if not auc["ended"]:
            b1 = discord.ui.Button(
                label=f"Trả {min_bid:,} 🪙",
                emoji="🔨",
                style=discord.ButtonStyle.success,
                row=0,
            )
            b1.callback = self._make_bid_cb(aid, min_bid)
            self.add_item(b1)

            b3_amt = min_bid + inc * 2
            b3 = discord.ui.Button(
                label=f"Đẩy {b3_amt:,} 🪙",
                emoji="🔥",
                style=discord.ButtonStyle.primary,
                row=0,
            )
            b3.callback = self._make_bid_cb(aid, b3_amt)
            self.add_item(b3)

            b_custom = discord.ui.Button(label="Nhập Giá Tự Chọn", emoji="💰", style=discord.ButtonStyle.secondary, row=0)
            b_custom.callback = self._on_custom_bid
            self.add_item(b_custom)
        else:
            b_settle = discord.ui.Button(label="Chốt Sổ & Trao Quà", emoji="🏆", style=discord.ButtonStyle.success, row=0)
            b_settle.callback = self._on_settle
            self.add_item(b_settle)

        b_ref = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
        b_ref.callback = self._on_refresh
        self.add_item(b_ref)

    def _make_bid_cb(self, aid: int, amt: int):
        async def _cb(interaction: discord.Interaction) -> None:
            await self._handle_bid(interaction, aid, amt)
        return _cb

    async def _handle_bid(self, interaction: discord.Interaction, aid: int, amount: int) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            res = await place_auction_bid(
                self.bot.db, aid, interaction.user.id, interaction.user.display_name, amount
            )
            snipe_txt = f" *(⏱️ Anti-Snipe: gia hạn thêm +{ANTI_SNIPE_EXTEND_SEC}s!)*" if res["anti_snipe_extended"] else ""
            outbid_txt = (
                f" • Đã hoàn **{res['refunded_gold']:,} 🪙** về cho **{res['outbid_user_name']}**!"
                if res["outbid_user_id"]
                else ""
            )
            note = f"🔨 **{interaction.user.display_name}** vừa trả giá **`{res['current_bid']:,} 🪙`** cho **{res['title_vi']}**!{outbid_txt}{snipe_txt}"
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            note = None
        self.auctions = await get_active_auctions(self.bot.db)
        self._sync_buttons()
        await interaction.edit_original_response(
            content=note, embed=build_auction_embed(self.auctions, self.selected_id), view=self
        )

    async def _on_custom_bid(self, interaction: discord.Interaction) -> None:
        auc = self._current()
        if auc is None:
            await interaction.response.send_message("Không có phiên đấu giá nào đang mở!", ephemeral=True)
            return
        await interaction.response.send_modal(_CustomBidModal(self, int(auc["auction_id"])))

    async def _on_settle(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        auc = self._current()
        if auc is None:
            return
        try:
            res = await settle_auction(self.bot.db, self.bot.catalog, int(auc["auction_id"]))
            if res.get("already_settled"):
                note = "ℹ️ Phiên đấu giá này đã được chốt sổ trước đó!"
            elif res["status"] == "EXPIRED":
                note = f"⏰ Phiên **#{res['auction_id']} ({res['title_vi']})** kết thúc không có ai trả giá."
            else:
                note = (
                    f"🏆🎉 **CHỐT SỔ ĐẤU GIÁ #{res['auction_id']}!**\n"
                    f"👑 Người thắng: **{res['winner_name']}** với giá **`{res['winning_bid']:,} 🪙`**!\n"
                    f"🎁 Đã tự động trao **{res['title_vi']}** vào tài khoản người thắng!"
                )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return
        self.auctions = await get_active_auctions(self.bot.db)
        self.selected_id = int(self.auctions[0]["auction_id"]) if self.auctions else None
        self._sync_buttons()
        await interaction.edit_original_response(
            content=note, embed=build_auction_embed(self.auctions, self.selected_id), view=self
        )

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.auctions = await get_active_auctions(self.bot.db)
        self._sync_buttons()
        await interaction.edit_original_response(
            content=None, embed=build_auction_embed(self.auctions, self.selected_id), view=self
        )
