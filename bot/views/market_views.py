from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from bot.engine.catalog import GameCatalog
from bot.engine.economy import InsufficientFundsError, ensure_player
from bot.engine.empower_engine import TRADE_FEE_GOLD, accept_trade_offer, cancel_trade_offer, list_open_trades
from bot.engine.market_engine import (
    MARKET_LISTING_FEE_GOLD,
    buy_market_listing,
    cancel_market_listing,
    list_open_market_listings,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _fmt_price(currency: str, amount: int) -> str:
    return f"**{amount:,} 💎**" if currency == "gems" else f"**{amount:,} 🪙**"


def build_market_embed(
    catalog: GameCatalog,
    tab: str,
    dragon_listings: list[dict[str, Any]],
    food_listings: list[dict[str, Any]],
    orb_trades: list[dict[str, Any]],
) -> discord.Embed:
    if tab == "dragons":
        lines = []
        for m in dragon_listings[:15]:
            star_txt = f" {m['stars']}★" if m.get("stars") else ""
            shiny_txt = " ✨" if m.get("is_shiny") else ""
            lines.append(
                f"`#M{m['listing_id']}` **`#{m['species_id']}` {m['name_vi']}** "
                f"({m['rarity']}{shiny_txt} • Lv.{m['level']}{star_txt}) — "
                f"Giá: {_fmt_price(m['price_currency'], int(m['price_amount']))} • 👤 *{m['seller_name']}*"
            )
        emb = discord.Embed(
            title=f"🐉 CHỢ GIAO DỊCH RỒNG ({len(dragon_listings)} tin đang mở)",
            description="\n".join(lines) if lines else "*Chưa có ai rao bán Rồng! Dùng `/trade hanh_dong:ban_rong` để đăng bán bằng Vàng 🪙 hoặc Gem 💎.*",
            color=discord.Color.gold(),
        )
        emb.set_footer(text=f"Phí đăng tin: {MARKET_LISTING_FEE_GOLD:,} 🪙 • Thuế sàn: 10% Vàng & Gems (VIP 3+: 5%) • Rồng sau 1 lần trade sẽ Khóa Trade (🔒).")
        return emb

    if tab == "food":
        lines = []
        for m in food_listings[:15]:
            lines.append(
                f"`#M{m['listing_id']}` **🍖 {int(m['food_amount']):,} Trái Cây** — "
                f"Giá: {_fmt_price(m['price_currency'], int(m['price_amount']))} • 👤 *{m['seller_name']}*"
            )
        emb = discord.Embed(
            title=f"🍖 CHỢ TRÁI CÂY ({len(food_listings)} tin đang mở)",
            description="\n".join(lines) if lines else "*Chưa có ai rao bán Trái Cây! Dùng `/trade hanh_dong:ban_food` để bán Trái Cây lấy Vàng 🪙 hoặc Gem 💎.*",
            color=discord.Color.green(),
        )
        emb.set_footer(text=f"Phí đăng tin: {MARKET_LISTING_FEE_GOLD:,} 🪙 • Thuế sàn: 10% Vàng & Gems (VIP 3+: 5%) • Hủy tin hoàn 100% Trái Cây!")
        return emb

    lines = []
    for t in orb_trades[:15]:
        g_sp = catalog.dragons.get(str(t["give_species_id"]))
        w_sp = catalog.dragons.get(str(t["want_species_id"]))
        g_name = g_sp.name_vi if g_sp else f"#{t['give_species_id']}"
        w_name = w_sp.name_vi if w_sp else f"#{t['want_species_id']}"
        lines.append(
            f"`#O{t['trade_id']}` **{t['proposer_name']}** đưa **{t['amount']}x {g_name}** ⇄ muốn **{t['amount']}x {w_name}**"
        )
    emb = discord.Embed(
        title=f"🔮 CHỢ TRAO ĐỔI MẢNH RỒNG ({len(orb_trades)} lệnh đang mở)",
        description="\n".join(lines) if lines else "*Chưa có lệnh đổi Mảnh Rồng nào! Dùng `/trade hanh_dong:tao` để đăng đổi Mảnh.*",
        color=discord.Color.teal(),
    )
    emb.set_footer(text=f"Phí đăng tin: {TRADE_FEE_GOLD:,} 🪙 • Thuế sàn đổi mảnh: 10% (VIP 3+: 5%, miễn với 1 mảnh)!")
    return emb


class _ListingActionSelect(discord.ui.Select):
    def __init__(
        self,
        tab: str,
        dragon_listings: list[dict[str, Any]],
        food_listings: list[dict[str, Any]],
        orb_trades: list[dict[str, Any]],
        selected_key: str | None = None,
    ) -> None:
        options: list[discord.SelectOption] = []
        if tab == "dragons":
            for m in dragon_listings[:25]:
                key = f"M:{m['listing_id']}"
                curr_ico = "💎" if m["price_currency"] == "gems" else "🪙"
                star_txt = f" {m['stars']}★" if m.get("stars") else ""
                options.append(
                    discord.SelectOption(
                        label=f"#M{m['listing_id']} {m['name_vi']} (Lv.{m['level']}{star_txt}) — {int(m['price_amount']):,} {curr_ico}"[:100],
                        value=key,
                        description=f"Người bán: {m['seller_name']} • Rarity {m['rarity']}"[:100],
                        default=(key == selected_key),
                    )
                )
        elif tab == "food":
            for m in food_listings[:25]:
                key = f"M:{m['listing_id']}"
                curr_ico = "💎" if m["price_currency"] == "gems" else "🪙"
                options.append(
                    discord.SelectOption(
                        label=f"#M{m['listing_id']} {int(m['food_amount']):,} Food — {int(m['price_amount']):,} {curr_ico}"[:100],
                        value=key,
                        description=f"Người bán: {m['seller_name']}"[:100],
                        default=(key == selected_key),
                    )
                )
        else:
            for t in orb_trades[:25]:
                key = f"O:{t['trade_id']}"
                options.append(
                    discord.SelectOption(
                        label=f"#O{t['trade_id']} {t['amount']}x #{t['give_species_id']} ⇄ #{t['want_species_id']}"[:100],
                        value=key,
                        description=f"Người đăng: {t['proposer_name']}"[:100],
                        default=(key == selected_key),
                    )
                )
        if not options:
            options = [discord.SelectOption(label="(Chưa có tin nào trong mục này)", value="NONE", default=True)]
        super().__init__(
            placeholder="Chọn 1 tin để Mua / Khớp hoặc Hủy...",
            options=options,
            disabled=(options[0].value == "NONE"),
            row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view: MarketHubView = self.view
        view.selected_key = None if self.values[0] == "NONE" else self.values[0]
        await view.refresh_board(interaction)


class MarketHubView(discord.ui.View):
    """Shared 3-tab Market Board — anyone in channel can browse, buy/accept, or cancel their own listings!"""

    def __init__(
        self,
        bot: "DragonRealmBot",
        tab: str,
        dragon_listings: list[dict[str, Any]],
        food_listings: list[dict[str, Any]],
        orb_trades: list[dict[str, Any]],
    ) -> None:
        super().__init__(timeout=300.0)
        self.bot = bot
        self.tab = tab
        self.dragon_listings = dragon_listings
        self.food_listings = food_listings
        self.orb_trades = orb_trades
        self.selected_key: str | None = self._default_key()
        self._rebuild()

    def _default_key(self) -> str | None:
        if self.tab == "dragons" and self.dragon_listings:
            return f"M:{self.dragon_listings[0]['listing_id']}"
        if self.tab == "food" and self.food_listings:
            return f"M:{self.food_listings[0]['listing_id']}"
        if self.tab == "orbs" and self.orb_trades:
            return f"O:{self.orb_trades[0]['trade_id']}"
        return None

    def _rebuild(self) -> None:
        self.clear_items()
        # Row 0: Tab buttons
        for tid, label, emoji in (
            ("dragons", f"Chợ Rồng ({len(self.dragon_listings)})", "🐉"),
            ("food", f"Chợ Trái Cây ({len(self.food_listings)})", "🍖"),
            ("orbs", f"Chợ Mảnh ({len(self.orb_trades)})", "🔮"),
        ):
            btn = discord.ui.Button(
                label=label,
                emoji=emoji,
                style=discord.ButtonStyle.primary if self.tab == tid else discord.ButtonStyle.secondary,
                row=0,
            )

            async def _switch(interaction: discord.Interaction, _t: str = tid) -> None:
                self.tab = _t
                self.selected_key = None
                await self.refresh_board(interaction, reload_data=True)

            btn.callback = _switch
            self.add_item(btn)

        # Row 1: Select listing
        self.add_item(
            _ListingActionSelect(
                self.tab, self.dragon_listings, self.food_listings, self.orb_trades, self.selected_key
            )
        )

        # Row 2: Buy / Cancel / Refresh
        has_sel = self.selected_key is not None
        btn_buy = discord.ui.Button(
            label="Mua / Khớp Lệnh Đã Chọn",
            emoji="🤝",
            style=discord.ButtonStyle.success,
            disabled=not has_sel,
            row=2,
        )
        btn_buy.callback = self._on_buy
        self.add_item(btn_buy)

        btn_cancel = discord.ui.Button(
            label="Hủy Tin Của Tôi",
            emoji="❌",
            style=discord.ButtonStyle.danger,
            disabled=not has_sel,
            row=2,
        )
        btn_cancel.callback = self._on_cancel
        self.add_item(btn_cancel)

        btn_ref = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary, row=2)
        btn_ref.callback = self._on_refresh
        self.add_item(btn_ref)

    async def _reload(self) -> None:
        self.dragon_listings = await list_open_market_listings(self.bot.db, self.bot.catalog, "DRAGON")
        self.food_listings = await list_open_market_listings(self.bot.db, self.bot.catalog, "FOOD")
        self.orb_trades = await list_open_trades(self.bot.db)
        valid_keys = (
            {f"M:{m['listing_id']}" for m in self.dragon_listings}
            if self.tab == "dragons"
            else (
                {f"M:{m['listing_id']}" for m in self.food_listings}
                if self.tab == "food"
                else {f"O:{t['trade_id']}" for t in self.orb_trades}
            )
        )
        if self.selected_key not in valid_keys:
            self.selected_key = self._default_key()

    async def refresh_board(self, interaction: discord.Interaction, reload_data: bool = False) -> None:
        if reload_data:
            await self._reload()
        self._rebuild()
        emb = build_market_embed(
            self.bot.catalog, self.tab, self.dragon_listings, self.food_listings, self.orb_trades
        )
        if interaction.response.is_done():
            await interaction.edit_original_response(embed=emb, view=self)
        else:
            await interaction.response.edit_message(embed=emb, view=self)

    async def _on_buy(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        uid = interaction.user.id
        uname = interaction.user.display_name
        await ensure_player(self.bot.db, uid, uname)
        if not self.selected_key:
            await interaction.followup.send("⚠️ Hãy chọn 1 tin giao dịch trước!", ephemeral=True)
            return

        kind, raw_id = self.selected_key.split(":", 1)
        item_id = int(raw_id)
        try:
            if kind == "M":
                res = await buy_market_listing(self.bot.db, self.bot.catalog, item_id, uid)
                await self.refresh_board(interaction, reload_data=True)
                price_txt = _fmt_price(res["price_currency"], res["price_amount"])
                if res["item_type"] == "DRAGON":
                    star_txt = f" {res['stars']}★" if res["stars"] else ""
                    shiny_txt = " ✨" if res["is_shiny"] else ""
                    await interaction.followup.send(
                        f"🤝 **GIAO DỊCH THÀNH CÔNG (`#M{res['listing_id']}`)!**\n"
                        f"**{uname}** đã mua **`#{res['species_id']}` {res['name_vi']}** "
                        f"({res['rarity']}{shiny_txt} • Lv.{res['level']}{star_txt}) từ **{res['seller_name']}** với giá {price_txt}!\n"
                        f"*(Rồng đã chuyển vào Kho Rồng & bật **🔒 Khóa Trade — Soulbound** không thể bán lại • dùng `/rong` để xếp lên Đảo!)*"
                    )
                else:
                    await interaction.followup.send(
                        f"🤝 **GIAO DỊCH THÀNH CÔNG (`#M{res['listing_id']}`)!**\n"
                        f"**{uname}** đã mua **🍖 {res['food_amount']:,} Trái Cây** từ **{res['seller_name']}** với giá {price_txt}!"
                    )
            else:
                res = await accept_trade_offer(self.bot.db, item_id, uid)
                await self.refresh_board(interaction, reload_data=True)
                await interaction.followup.send(
                    f"🤝 **{uname}** vừa khớp lệnh đổi Mảnh **`#O{res['trade_id']}`** với **{res['proposer_name']}**: "
                    f"nhận **{res['acceptor_net']}/{res['amount']}** mảnh (thuế sàn: {res['acceptor_tax']} mảnh)!"
                )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        uid = interaction.user.id
        if not self.selected_key:
            await interaction.followup.send("⚠️ Hãy chọn tin bạn muốn hủy trước!", ephemeral=True)
            return
        kind, raw_id = self.selected_key.split(":", 1)
        item_id = int(raw_id)
        try:
            if kind == "M":
                res = await cancel_market_listing(self.bot.db, item_id, uid)
                await self._reload()
                self._rebuild()
                emb = build_market_embed(
                    self.bot.catalog, self.tab, self.dragon_listings, self.food_listings, self.orb_trades
                )
                try:
                    await interaction.message.edit(embed=emb, view=self)
                except Exception:
                    pass
                extra = f" và hoàn lại **{res['refunded_food']:,} 🍖**" if res["refunded_food"] else " và mở khóa Rồng"
                await interaction.followup.send(f"♻️ Đã hủy tin **`#M{res['listing_id']}`**{extra}.", ephemeral=True)
            else:
                res = await cancel_trade_offer(self.bot.db, item_id, uid)
                await self._reload()
                self._rebuild()
                emb = build_market_embed(
                    self.bot.catalog, self.tab, self.dragon_listings, self.food_listings, self.orb_trades
                )
                try:
                    await interaction.message.edit(embed=emb, view=self)
                except Exception:
                    pass
                await interaction.followup.send(
                    f"♻️ Đã hủy lệnh **`#O{res['trade_id']}`** và hoàn lại **{res['refunded_amount']}** mảnh `#{res['refunded_species_id']}`.",
                    ephemeral=True,
                )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await self.refresh_board(interaction, reload_data=True)
