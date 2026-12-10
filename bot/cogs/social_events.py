from __future__ import annotations

import io
import time
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.engine.auction_engine import create_server_auction, get_active_auctions
from bot.engine.catalog import RARITY_META
from bot.engine.dragon_engine import get_dragon_leaderboards, list_player_dragons, resolve_player_dragon
from bot.engine.economy import InsufficientFundsError, ensure_player, player_exists
from bot.engine.empower_engine import (
    SUMMON_ORB_COSTS,
    TRADE_FEE_GOLD,
    accept_trade_offer,
    cancel_trade_offer,
    create_trade_offer,
    empower_dragon,
    get_player_orbs,
    list_open_trades,
    recall_dragon,
    summon_dragon_from_orbs,
)
from bot.engine.joker_engine import get_player_joker_orbs, is_happy_hour
from bot.engine.market_engine import (
    MARKET_LISTING_FEE_GOLD,
    buy_market_listing,
    cancel_market_listing,
    list_dragon_for_sale,
    list_food_for_sale,
    list_open_market_listings,
)
from bot.engine.race_engine import (
    MAX_RACE_LAP,
    enroll_all_players_in_race,
    get_active_race,
    get_race_leaderboard,
    get_race_max_lap,
    get_race_qualify_lap,
    skip_race_node_with_gems,
)
from bot.engine.raid_engine import attempt_farm_raid, get_raid_hub_state
from bot.engine.shop_engine import SHOP_ITEMS, buy_gem_shop_item
from bot.engine.vip_engine import VIP_TIERS, get_monthly_donate_leaderboard, get_player_vip_info
from bot.views.auction_views import AuctionHouseView, build_auction_embed
from bot.views.market_views import MarketHubView, build_market_embed
from bot.views.raid_views import RaidHubView, build_raid_hub_embed, build_raid_outcome_embed

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _format_my_race_line(lb: list[dict], user_id: int, max_lap: int = MAX_RACE_LAP) -> tuple[str, dict | None]:
    me = next((r for r in lb if int(r["user_id"]) == user_id), None)
    if me is None:
        return "", None
    if me["finished_at"] is not None:
        return f"\n🏁 Bạn đã hoàn thành đường đua **Vòng {max_lap}**!", me
    if int(me.get("pool_available", 1)) <= 0:
        mins = max(1, (int(me.get("pool_regen_in_sec", 0)) + 59) // 60)
        pool_txt = f"⏳ Kho điểm đang hồi (**~{mins}p** mở tiếp)"
    else:
        pool_txt = f"✅ Sẵn sàng nhận thêm **{me['pool_available']}** điểm ngay"
    line = (
        f"\n🎯 Nhiệm vụ của bạn (**Vòng {me['lap']} • C{me['node']}**): "
        f"**{me['task_label']}** (`{me['progress_count']}/{me['target_count']}`) • {pool_txt} • Nhảy nhanh: **`{me['skip_gems']} 💎`**"
    )
    return line, me


class HeroicRaceView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        owner_name: str,
        skip_gems: int,
        finished: bool,
        max_lap: int = MAX_RACE_LAP,
    ) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.owner_name = owner_name
        self.max_lap = max_lap
        self.skip_btn = discord.ui.Button(
            label=f"Nhảy Nhanh Chặng ({skip_gems} 💎)" if not finished else f"Đã Về Đích Vòng {max_lap}",
            emoji="💎",
            style=discord.ButtonStyle.danger,
            disabled=finished,
        )
        self.skip_btn.callback = self._on_skip
        self.add_item(self.skip_btn)

        refresh_btn = discord.ui.Button(label="Làm Mới", emoji="🔄", style=discord.ButtonStyle.secondary)
        refresh_btn.callback = self._on_refresh
        self.add_item(refresh_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Hãy gõ `/duarong` riêng của bạn để bấm Nhảy Nhanh nhé!",
                ephemeral=True,
            )
            return False
        return True

    async def _render_update(self, interaction: discord.Interaction, prefix: str = "") -> None:
        race = await get_active_race(self.bot.db)
        if race is None:
            await interaction.edit_original_response(content="🏁 Mùa Heroic Race đã kết thúc!", view=None)
            return
        await enroll_all_players_in_race(self.bot.db, int(race["race_id"]))
        max_lap = get_race_max_lap(race)
        qualify_lap = get_race_qualify_lap(max_lap)
        self.max_lap = max_lap
        lb = await get_race_leaderboard(self.bot.db, int(race["race_id"]))
        rem = max(0, int(race["ends_at"]) - int(time.time()))
        png = await self.bot.renderer.render_heroic_race(
            season_no=int(race["season_no"]),
            heroic_species_id=str(race["heroic_species_id"]),
            remaining_sec=rem,
            leaderboard=lb,
            max_lap=max_lap,
        )
        my_task, me = _format_my_race_line(lb, self.owner_id, max_lap=max_lap)
        if me is not None:
            done = me["finished_at"] is not None
            self.skip_btn.disabled = done
            self.skip_btn.label = f"Đã Về Đích Vòng {max_lap}" if done else f"Nhảy Nhanh Chặng ({me['skip_gems']} 💎)"
        await interaction.edit_original_response(
            content=(
                f"{prefix}🏆 **Heroic Race Mùa #{race['season_no']} ({max_lap} Vòng — Mốc thưởng Vòng {qualify_lap})**\n"
                f"🥇 Top 1: **Rồng Thần (H)** • 🥈 Top 2: **1 Rồng L ngẫu nhiên** • 🥉 Top 3: **1 Rồng E ngẫu nhiên**{my_task}"
            ),
            attachments=[self.bot.renderer.discord_file(png, "heroic_race")],
            view=self,
        )

    async def _on_skip(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            sk = await skip_race_node_with_gems(self.bot.db, self.owner_id)
            note = f"💎 **{self.owner_name}** vừa dùng **{sk['gems_spent']} Gems** nhảy sang **Vòng {sk['lap']} • C{sk['node']}**!\n"
            await self._render_update(interaction, prefix=note)
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    async def _on_refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await self._render_update(interaction)


def _fmt_month_countdown(sec: int) -> str:
    s = max(0, int(sec))
    days, rem = divmod(s, 86400)
    hours = rem // 3600
    if days > 0:
        return f"Còn {days} ngày {hours} giờ"
    mins = (rem % 3600) // 60
    return f"Còn {hours} giờ {mins} phút"


def _build_donate_bxh_embed(donate_data: dict) -> discord.Embed:
    rows = donate_data.get("leaderboard") or []
    mlabel = donate_data.get("month_label") or donate_data.get("month_key") or ""
    ends_txt = _fmt_month_countdown(int(donate_data.get("ends_in_sec") or 0))
    total_gems = int(donate_data.get("total_gems") or 0)
    medals = {1: "👑", 2: "🥈", 3: "🥉"}
    lines: list[str] = []
    for r in rows[:15]:
        rk = int(r["rank"])
        tag = medals.get(rk, f"`#{rk:02d}`")
        vbadge = f" • {r['vip_badge']}" if r.get("vip_badge") else ""
        lines.append(f"{tag} **{r['username']}** — 💎 **{int(r['donated_gems']):,} Gems**{vbadge}")

    desc_head = f"📅 **Tháng {mlabel}** • ⏳ *{ends_txt}* • 💎 Tổng nạp server: **{total_gems:,} Gems**\n\n"
    body = "\n".join(lines) if lines else "*Chưa có lượt donate nào trong tháng này — hãy là người mở hàng!*"
    emb = discord.Embed(
        title=f"💎 BXH Donate Tháng {mlabel} (Reset 00:00 Ngày 1)",
        description=desc_head + body,
        color=discord.Color.from_rgb(245, 158, 11),
    )
    rewards = donate_data.get("rewards_preview") or []
    if rewards:
        rw_lines = [
            f"{rw['medal']} **Top {rw['rank']} ({rw['title_vi']}):** {rw['summary_vi']}"
            for rw in rewards
        ]
        emb.add_field(name="🎁 Quà Vinh Danh Cuối Tháng (Top 1 – 2 – 3)", value="\n".join(rw_lines), inline=False)

    prev = donate_data.get("prev_month")
    if prev and prev.get("top3"):
        p_lines = [
            f"{medals.get(int(p['rank']), '#' + str(p['rank']))} **{p['username']}** (`{int(p['donated_gems']):,} 💎`)"
            for p in prev["top3"]
        ]
        emb.add_field(
            name=f"🏆 Vinh Danh Tháng Trước ({prev['month_label']})",
            value=" • ".join(p_lines),
            inline=False,
        )
    emb.set_footer(text="Chỉ tính Gems Donate thật (không tính Gems khuyến mãi). Tự động reset 00:00 ngày 1 hằng tháng (UTC+7)!")
    return emb


def _build_bxh_embed(data: dict, tab: str, donate_data: dict | None = None) -> discord.Embed:
    if tab == "donate" and donate_data is not None:
        return _build_donate_bxh_embed(donate_data)

    if tab == "teams":
        rows = data["top_teams"]
        lines = [
            f"`#{r['rank']:02d}` **{r['username']}** — ⚔️ **{r['top3_power']:,} LC** "
            f"*(Chủ lực: `#{r['best_dragon_species_id']}` {r['best_dragon_name']} Lv.{r['best_dragon_level']})*"
            for r in rows[:13]
        ] or ["Chưa có dữ liệu đội hình."]
        emb = discord.Embed(
            title="⚔️ BXH Đội Hình 3v3 Mạnh Nhất Server",
            description="\n".join(lines),
            color=discord.Color.orange(),
        )
        emb.set_footer(text="Tính theo tổng Lực Chiến (LC) của 3 con rồng mạnh nhất mỗi người chơi.")
        return emb

    if tab == "collectors":
        rows = data["top_collectors"]
        cap = data["catalog_size"]
        lines = [
            f"`#{r['rank']:02d}` **{r['username']}** — 📚 **{r['unique_species']}/{cap} loài** "
            f"*(Tổng: {r['total_dragons']} 🐉" + (f" • ✨ {r['shiny_count']} Shiny" if r["shiny_count"] else "") + ")*"
            for r in rows[:13]
        ] or ["Chưa có dữ liệu sưu tập."]
        emb = discord.Embed(
            title="📚 BXH Vua Sưu Tập Rồng (Dragon Master)",
            description="\n".join(lines),
            color=discord.Color.teal(),
        )
        emb.set_footer(text=f"Đếm số loài rồng khác nhau đã sở hữu trên tổng {cap} loài Giai đoạn hiện tại.")
        return emb

    rows = data["top_dragons"]
    lines = []
    for r in rows[:12]:
        star_txt = f" {r['stars']}★" if r["stars"] else ""
        shiny_txt = " ✨" if r["is_shiny"] else ""
        lines.append(
            f"`#{r['rank']:02d}` **`#{r['species_id']}` {r['name_vi']}** ({r['rarity']}{shiny_txt} • Lv.{r['level']}{star_txt}) "
            f"— 💥 **{r['power']:,} LC** • 👤 *{r['owner_name']}*"
        )
    emb = discord.Embed(
        title="🐉 BXH Top Rồng Mạnh Nhất Server",
        description="\n".join(lines) if lines else "Chưa có con rồng nào trên server.",
        color=discord.Color.gold(),
    )
    emb.set_footer(text="Bấm các nút bên dưới để chuyển giữa Top Rồng, Top Đội Hình 3v3, Vua Sưu Tập và Top Donate Tháng!")
    return emb


class LeaderboardView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot") -> None:
        super().__init__(timeout=240.0)
        self.bot = bot

    async def _switch(self, interaction: discord.Interaction, tab: str) -> None:
        await interaction.response.defer()
        if tab == "donate":
            donate_data = await get_monthly_donate_leaderboard(self.bot.db, limit=15)
            emb = _build_donate_bxh_embed(donate_data)
        else:
            data = await get_dragon_leaderboards(self.bot.db, self.bot.catalog, limit=15)
            emb = _build_bxh_embed(data, tab)
        await interaction.edit_original_response(embed=emb, view=self)

    @discord.ui.button(label="Top Rồng Mạnh Nhất", emoji="🐉", style=discord.ButtonStyle.primary)
    async def btn_dragons(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._switch(interaction, "dragons")

    @discord.ui.button(label="Top Đội Hình 3v3", emoji="⚔️", style=discord.ButtonStyle.danger)
    async def btn_teams(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._switch(interaction, "teams")

    @discord.ui.button(label="Vua Sưu Tập", emoji="📚", style=discord.ButtonStyle.success)
    async def btn_collectors(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._switch(interaction, "collectors")

    @discord.ui.button(label="Top Donate Tháng", emoji="💎", style=discord.ButtonStyle.secondary)
    async def btn_donate(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._switch(interaction, "donate")


class SocialEventsCog(commands.Cog):
    def __init__(self, bot: "DragonRealmBot") -> None:
        self.bot = bot

    @app_commands.command(name="manh", description="Xem kho Mảnh Rồng (Orbs) & Mảnh Vạn Năng (Joker Orbs) để Nâng Sao, Triệu Hồi hoặc Trade.")
    async def cmd_orbs(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        orbs = await get_player_orbs(self.bot.db, interaction.user.id)
        jokers = await get_player_joker_orbs(self.bot.db, interaction.user.id)
        happy = is_happy_hour()

        hh_banner = (
            "🎉 **HAPPY HOUR CUỐI TUẦN ĐANG MỞ!** Dùng tối đa **99 🃏 Mảnh Vạn Năng** khi `/nangsao` & `/trieuhoi` (chỉ cần ≥1 mảnh thật)!"
            if happy
            else "📅 *Ngày thường: dùng tối đa 20% 🃏 Mảnh Vạn Năng. Thứ 7 & Chủ Nhật (Happy Hour) mở khóa dùng tới **99 Mảnh Vạn Năng**!*"
        )
        joker_line = (
            " • ".join(f"**{rar}:** `{amt}`" for rar, amt in jokers.items())
            if jokers
            else "*Chưa có (nhận từ `/bosuutap` và Rương Bang Hội `/banghoi`)*"
        )
        lines = []
        for sid, amt in list(orbs.items())[:25]:
            sp = self.bot.catalog.dragons.get(sid)
            if sp:
                need = SUMMON_ORB_COSTS[sp.rarity]
                lines.append(f"`#{sid}` **{sp.name_vi}** ({sp.rarity}): **{amt}** mảnh *(Triệu hồi: {need})*")
        body = "\n".join(lines) if lines else "*Chưa có Mảnh Rồng riêng loài — hãy `/phanra`, đi `/phoban` hoặc đánh `/boss`!*"
        emb = discord.Embed(
            title=f"🔮 Kho Mảnh Rồng của {interaction.user.display_name}",
            description=f"{hh_banner}\n\n**🃏 Mảnh Vạn Năng (Joker Orbs):** {joker_line}\n\n**🔮 Mảnh Theo Loài:**\n{body}",
            color=discord.Color.gold() if happy else discord.Color.purple(),
        )
        await interaction.followup.send(embed=emb, ephemeral=True)

    async def _dragon_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        dragons.sort(
            key=lambda d: (
                int(RARITY_META.get(d["rarity"], {}).get("order", 0)),
                int(d["level"]),
                int(d["stars"]),
                int(d["species_id"]),
            ),
            reverse=True,
        )
        q = (current or "").strip().lower().lstrip("#")
        choices: list[app_commands.Choice[str]] = []
        for d in dragons:
            loc = "Kho" if d["habitat_id"] is None else "Đảo"
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            lock_txt = " 🔒" if d.get("trade_locked") else ""
            label = f"#{d['species_id']} {d['name_vi']} ({d['rarity']} • Lv.{d['level']}{star_txt} • {loc}{lock_txt})"
            if not q or q in label.lower() or q in d["species_id"]:
                choices.append(app_commands.Choice(name=label[:100], value=d["dragon_uid"]))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(name="phanra", description="Phân rã (Recall) 1 con rồng trùng lặp để lấy 40–100 Mảnh Rồng (Orbs).")
    @app_commands.describe(rong="Chọn con rồng muốn phân rã từ danh sách (hoặc nhập ID vd: 001)")
    @app_commands.autocomplete(rong=_dragon_autocomplete)
    async def cmd_recall(self, interaction: discord.Interaction, rong: str) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        d = resolve_player_dragon(dragons, rong)
        if d is None:
            await interaction.followup.send("⚠️ Không tìm thấy rồng này — hãy chọn trực tiếp từ danh sách gợi ý!", ephemeral=True)
            return
        try:
            res = await recall_dragon(self.bot.db, self.bot.catalog, interaction.user.id, d["dragon_uid"])
            await interaction.followup.send(
                f"🔮 Đã phân rã **`#{d['species_id']}` {res['name_vi']}** (-{res['cost_gold']:,} 🪙) → thu về **+{res['orbs_gained']} Mảnh** (Tổng hiện có: **{res['total_orbs']}** mảnh)!",
                ephemeral=True,
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="nangsao", description="Nâng Sao (Empower 0★ → 5★) cho rồng bằng Mảnh Rồng cùng loài.")
    @app_commands.describe(rong="Chọn con rồng muốn nâng sao từ danh sách (hoặc nhập ID vd: 001)")
    @app_commands.autocomplete(rong=_dragon_autocomplete)
    async def cmd_empower(self, interaction: discord.Interaction, rong: str) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        d = resolve_player_dragon(dragons, rong)
        if d is None:
            await interaction.followup.send("⚠️ Không tìm thấy rồng này — hãy chọn trực tiếp từ danh sách gợi ý!", ephemeral=True)
            return
        try:
            res = await empower_dragon(self.bot.db, self.bot.catalog, interaction.user.id, d["dragon_uid"])
            png = await self.bot.renderer.render_dragon_card(
                res["species_id"],
                level=d["level"],
                stars=res["new_stars"],
                is_shiny=d["is_shiny"],
                kills=d.get("kills", 0),
                perks=d.get("perks"),
            )
            jk_note = (
                f" *(gồm {res['real_orbs_spent']} mảnh thật + {res['joker_orbs_used']} 🃏 Vạn Năng)*"
                if res.get("joker_orbs_used", 0) > 0
                else ""
            )
            await interaction.followup.send(
                content=f"⭐ **{interaction.user.display_name}** vừa nâng sao **`#{d['species_id']}` {res['name_vi']}** lên **{res['new_stars']}★** (-{res['orbs_spent']} mảnh{jk_note} • -{res['cost_gold']:,} 🪙)!",
                file=self.bot.renderer.discord_file(png, "empowered"),
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="trieuhoi", description="Triệu hồi trứng rồng từ Mảnh Rồng (Orbs) vào Nhà Ấp.")
    @app_commands.describe(ma_rong="Mã rồng 3 chữ số (vd: 049, 056)")
    async def cmd_summon(self, interaction: discord.Interaction, ma_rong: str) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        try:
            res = await summon_dragon_from_orbs(self.bot.db, self.bot.catalog, interaction.user.id, ma_rong.zfill(3))
            jk_note = (
                f" *(gồm {res['real_orbs_spent']} mảnh thật + {res['joker_orbs_used']} 🃏 Vạn Năng)*"
                if res.get("joker_orbs_used", 0) > 0
                else ""
            )
            await interaction.followup.send(
                f"🥚 **{interaction.user.display_name}** vừa triệu hồi trứng **{res['name_vi']} ({res['rarity']})** "
                f"(-{res['orbs_spent']} mảnh{jk_note} • -{res['cost_gold']:,} 🪙) vào **Ô Ấp #{res['slot_index']}**!"
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(
        name="trade",
        description="Chợ Giao Dịch 13 người: Mua/Bán Rồng & Trái Cây bằng Vàng (Coin)/Gem, hoặc đổi Mảnh Rồng!",
    )
    @app_commands.choices(
        hanh_dong=[
            app_commands.Choice(name="🏪 Xem Chợ Tổng Hợp (Rồng / Trái Cây / Mảnh)", value="xem"),
            app_commands.Choice(name="🐉 Đăng Bán Rồng (lấy Vàng / Gem)", value="ban_rong"),
            app_commands.Choice(name="🍖 Đăng Bán Trái Cây (lấy Vàng / Gem)", value="ban_food"),
            app_commands.Choice(name="🤝 Mua Tin Rồng / Trái Cây (#M)", value="mua"),
            app_commands.Choice(name="❌ Hủy Tin Bán Rồng / Trái Cây (#M)", value="huy_tin"),
            app_commands.Choice(name="🔮 Tạo Lệnh Đổi Mảnh Rồng", value="tao"),
            app_commands.Choice(name="🤝 Khớp Lệnh Đổi Mảnh (#O)", value="nhan"),
            app_commands.Choice(name="❌ Hủy Lệnh Đổi Mảnh (#O)", value="huy"),
        ],
        don_vi=[
            app_commands.Choice(name="🪙 Vàng (Coin)", value="gold"),
            app_commands.Choice(name="💎 Gems", value="gems"),
        ],
    )
    @app_commands.describe(
        hanh_dong="Chọn thao tác trên Chợ (mặc định: Xem Chợ có nút bấm Mua Ngay)",
        rong="Chọn con rồng bạn muốn đăng bán (khi chọn Đăng Bán Rồng)",
        gia="Giá bán bằng Vàng hoặc Gem (khi Đăng Bán Rồng / Trái Cây)",
        don_vi="Đơn vị tiền muốn nhận: Vàng (Coin) hoặc Gems",
        so_luong="Lượng Trái Cây bán (ban_food) hoặc số Mảnh đổi (tao)",
        ma_cho="Mã rồng bạn đưa (khi Tạo Lệnh Đổi Mảnh)",
        ma_muon="Mã rồng bạn muốn nhận (khi Tạo Lệnh Đổi Mảnh)",
        id_lenh="ID tin/lệnh muốn mua hoặc hủy",
    )
    @app_commands.autocomplete(rong=_dragon_autocomplete)
    async def cmd_trade(
        self,
        interaction: discord.Interaction,
        hanh_dong: str = "xem",
        rong: str | None = None,
        gia: int | None = None,
        don_vi: str = "gold",
        so_luong: int = 20,
        ma_cho: str | None = None,
        ma_muon: str | None = None,
        id_lenh: int | None = None,
    ) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        act = hanh_dong.lower().strip()
        try:
            if act == "xem":
                d_list = await list_open_market_listings(self.bot.db, self.bot.catalog, "DRAGON")
                f_list = await list_open_market_listings(self.bot.db, self.bot.catalog, "FOOD")
                o_list = await list_open_trades(self.bot.db)
                init_tab = "dragons" if d_list else ("food" if f_list else ("orbs" if o_list else "dragons"))
                emb = build_market_embed(self.bot.catalog, init_tab, d_list, f_list, o_list)
                view = MarketHubView(self.bot, init_tab, d_list, f_list, o_list)
                await interaction.followup.send(embed=emb, view=view)
            elif act == "ban_rong":
                if not rong or gia is None:
                    raise ValueError("Cần chọn `rong` muốn bán và nhập `gia` (chọn `don_vi` là Vàng 🪙 hoặc Gems 💎).")
                dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
                d = resolve_player_dragon(dragons, rong)
                if d is None:
                    raise ValueError("Không tìm thấy con rồng này — hãy chọn trực tiếp từ danh sách gợi ý!")
                res = await list_dragon_for_sale(
                    self.bot.db, self.bot.catalog, interaction.user.id, d["dragon_uid"], don_vi, gia
                )
                curr_ico = "💎" if res["price_currency"] == "gems" else "🪙"
                star_txt = f" {res['stars']}★" if res["stars"] else ""
                shiny_txt = " ✨" if res["is_shiny"] else ""
                await interaction.followup.send(
                    f"📢 **Tin Bán Rồng `#M{res['listing_id']}`:** **{interaction.user.display_name}** đăng bán "
                    f"**`#{res['species_id']}` {res['name_vi']}** ({res['rarity']}{shiny_txt} • Lv.{res['level']}{star_txt}) "
                    f"giá **{res['price_amount']:,} {curr_ico}** *(phí đăng tin: `{MARKET_LISTING_FEE_GOLD:,} 🪙` • thuế sàn 10%, VIP 3+: 5%)*!\n"
                    f"*(Gõ `/trade` để mở Chợ bấm Mua Ngay hoặc `/trade hanh_dong:mua id_lenh:{res['listing_id']}`)*"
                )
            elif act == "ban_food":
                if gia is None:
                    raise ValueError("Cần nhập `so_luong` Trái Cây (>= 500) và `gia` (chọn `don_vi` Vàng 🪙 hoặc Gems 💎).")
                res = await list_food_for_sale(self.bot.db, interaction.user.id, so_luong, don_vi, gia)
                curr_ico = "💎" if res["price_currency"] == "gems" else "🪙"
                await interaction.followup.send(
                    f"📢 **Tin Bán Trái Cây `#M{res['listing_id']}`:** **{interaction.user.display_name}** đăng bán "
                    f"**🍖 {res['food_amount']:,} Trái Cây** giá **{res['price_amount']:,} {curr_ico}** *(phí đăng tin: `{MARKET_LISTING_FEE_GOLD:,} 🪙` • thuế sàn 10%, VIP 3+: 5%)*!\n"
                    f"*(Gõ `/trade` để mở Chợ bấm Mua Ngay hoặc `/trade hanh_dong:mua id_lenh:{res['listing_id']}`)*"
                )
            elif act == "mua":
                if id_lenh is None:
                    raise ValueError("Cần nhập `id_lenh` của tin rao bán muốn mua.")
                res = await buy_market_listing(self.bot.db, self.bot.catalog, id_lenh, interaction.user.id)
                curr_ico = "💎" if res["price_currency"] == "gems" else "🪙"
                if res["item_type"] == "DRAGON":
                    await interaction.followup.send(
                        f"🤝 **{interaction.user.display_name}** vừa mua **`#{res['species_id']}` {res['name_vi']}** "
                        f"(Lv.{res['level']}) từ **{res['seller_name']}** với giá **{res['price_amount']:,} {curr_ico}** (`#M{res['listing_id']}`)!\n"
                        f"*(🔒 Rồng đã chuyển sang trạng thái **Khóa Trade — Soulbound**, không thể bán lại lần 2.)*"
                    )
                else:
                    await interaction.followup.send(
                        f"🤝 **{interaction.user.display_name}** vừa mua **🍖 {res['food_amount']:,} Trái Cây** "
                        f"từ **{res['seller_name']}** với giá **{res['price_amount']:,} {curr_ico}** (`#M{res['listing_id']}`)!"
                    )
            elif act == "huy_tin":
                if id_lenh is None:
                    raise ValueError("Cần nhập `id_lenh` của tin bán bạn muốn hủy.")
                res = await cancel_market_listing(self.bot.db, id_lenh, interaction.user.id)
                extra = f" và hoàn lại **{res['refunded_food']:,} 🍖**" if res["refunded_food"] else " và mở khóa Rồng"
                await interaction.followup.send(
                    f"♻️ Đã hủy tin bán **`#M{res['listing_id']}`**{extra}.", ephemeral=True
                )
            elif act == "tao":
                if not ma_cho or not ma_muon:
                    raise ValueError("Cần nhập `ma_cho` và `ma_muon` (vd: `049`, `050`).")
                res = await create_trade_offer(
                    self.bot.db, self.bot.catalog, interaction.user.id, ma_cho.zfill(3), ma_muon.zfill(3), so_luong
                )
                await interaction.followup.send(
                    f"📢 Lệnh Đổi Mảnh **`#O{res['trade_id']}`**: **{interaction.user.display_name}** đổi "
                    f"**{res['amount']}x #{res['give_species_id']}** lấy **{res['amount']}x #{res['want_species_id']}** "
                    f"*(phí đăng tin: `{TRADE_FEE_GOLD:,} 🪙` • thuế sàn 10%, VIP 3+: 5%)*!"
                )
            elif act == "nhan":
                if id_lenh is None:
                    raise ValueError("Cần nhập `id_lenh` để nhận lệnh đổi mảnh.")
                res = await accept_trade_offer(self.bot.db, id_lenh, interaction.user.id)
                await interaction.followup.send(
                    f"🤝 Khớp lệnh Đổi Mảnh **`#O{res['trade_id']}`** giữa **{res['proposer_name']}** ⇄ **{res['acceptor_name']}**! "
                    f"Nhận **{res['acceptor_net']}/{res['amount']}** mảnh (thuế sàn: {res['acceptor_tax']} mảnh)."
                )
            elif act == "huy":
                if id_lenh is None:
                    raise ValueError("Cần nhập `id_lenh` để hủy lệnh đổi mảnh.")
                res = await cancel_trade_offer(self.bot.db, id_lenh, interaction.user.id)
                await interaction.followup.send(
                    f"♻️ Đã hủy lệnh **`#O{res['trade_id']}`** và hoàn lại **{res['refunded_amount']}** mảnh `#{res['refunded_species_id']}`.",
                    ephemeral=True,
                )
            else:
                raise ValueError("Hành động hợp lệ: `xem`, `ban_rong`, `ban_food`, `mua`, `huy_tin`, `tao`, `nhan`, `huy`.")
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="duarong", description="Xem Bản Đồ Đường Đua Heroic Race (số vòng theo thời lượng mùa, hoặc nhảy nhanh chặng bằng Gems).")
    @app_commands.describe(nhay_chang_gems="Đặt True để dùng Gems hoàn thành ngay chặng hiện tại")
    async def cmd_race(self, interaction: discord.Interaction, nhay_chang_gems: bool = False) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        race = await get_active_race(self.bot.db)
        if race is None:
            await interaction.followup.send("🏁 Hiện chưa có mùa Heroic Race nào đang mở. Chờ Admin khởi động mùa mới nhé!")
            return
        note = ""
        if nhay_chang_gems:
            try:
                sk = await skip_race_node_with_gems(self.bot.db, interaction.user.id)
                note = f"💎 **{interaction.user.display_name}** vừa dùng **{sk['gems_spent']} Gems** nhảy sang **Vòng {sk['lap']} • Chặng {sk['node']}**!\n"
            except (ValueError, InsufficientFundsError) as exc:
                await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
                return

        await enroll_all_players_in_race(self.bot.db, int(race["race_id"]))
        max_lap = get_race_max_lap(race)
        qualify_lap = get_race_qualify_lap(max_lap)
        lb = await get_race_leaderboard(self.bot.db, int(race["race_id"]))
        rem = max(0, int(race["ends_at"]) - int(time.time()))
        png = await self.bot.renderer.render_heroic_race(
            season_no=int(race["season_no"]),
            heroic_species_id=str(race["heroic_species_id"]),
            remaining_sec=rem,
            leaderboard=lb,
            max_lap=max_lap,
        )
        my_task, me = _format_my_race_line(lb, interaction.user.id, max_lap=max_lap)
        view = HeroicRaceView(
            self.bot,
            interaction.user.id,
            interaction.user.display_name,
            skip_gems=int(me["skip_gems"]) if me else 15,
            finished=bool(me and me["finished_at"] is not None),
            max_lap=max_lap,
        )
        await interaction.followup.send(
            content=(
                f"{note}🏆 **Heroic Race Mùa #{race['season_no']} ({max_lap} Vòng — Mốc thưởng Vòng {qualify_lap})**\n"
                f"🥇 Top 1: **Rồng Thần (H)** • 🥈 Top 2: **1 Rồng L ngẫu nhiên** • 🥉 Top 3: **1 Rồng E ngẫu nhiên**{my_task}"
            ),
            file=self.bot.renderer.discord_file(png, "heroic_race"),
            view=view,
        )

    @app_commands.command(name="bxh", description="Xem BXH Top Rồng, Đội Hình 3v3, Vua Sưu Tập & Top Donate Tháng toàn server.")
    @app_commands.describe(loai="Chọn tab: rong (Top Rồng), doihinh (Top 3v3), suutap (Vua Sưu Tập), donate (Top Donate Tháng)")
    async def cmd_leaderboard(self, interaction: discord.Interaction, loai: str = "rong") -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        tab_map = {
            "rong": "dragons",
            "doihinh": "teams",
            "suutap": "collectors",
            "donate": "donate",
            "nap": "donate",
            "topdonate": "donate",
        }
        tab = tab_map.get(loai.strip().lower(), "dragons")
        if tab == "donate":
            donate_data = await get_monthly_donate_leaderboard(self.bot.db, limit=15)
            emb = _build_donate_bxh_embed(donate_data)
        else:
            data = await get_dragon_leaderboards(self.bot.db, self.bot.catalog, limit=15)
            emb = _build_bxh_embed(data, tab)
        await interaction.followup.send(embed=emb, view=LeaderboardView(self.bot))

    @app_commands.command(name="topdonate", description="Xem Bảng Xếp Hạng Donate Tháng & Quà Top 1–2–3 cuối tháng!")
    @app_commands.describe(thang="Xem tháng cụ thể dạng YYYY-MM (vd: 2026-11). Bỏ trống = tháng hiện tại.")
    async def cmd_top_donate(self, interaction: discord.Interaction, thang: str | None = None) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        mkey = None
        if thang and thang.strip():
            raw = thang.strip()
            parts = raw.split("-")
            if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit() and 1 <= int(parts[1]) <= 12):
                await interaction.followup.send("⚠️ Định dạng tháng phải là `YYYY-MM` (ví dụ: `2026-12`).", ephemeral=True)
                return
            mkey = f"{int(parts[0]):04d}-{int(parts[1]):02d}"
        donate_data = await get_monthly_donate_leaderboard(self.bot.db, month_key=mkey, limit=15)
        emb = _build_donate_bxh_embed(donate_data)
        await interaction.followup.send(embed=emb, view=LeaderboardView(self.bot))

    async def _shop_item_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        q = (current or "").strip().lower()
        choices: list[app_commands.Choice[str]] = []
        for k, v in SHOP_ITEMS.items():
            label = f"{v['name_vi']} ({v['cost_gems']} 💎) [{k}]"
            if not q or q in k.lower() or q in v["name_vi"].lower():
                choices.append(app_commands.Choice(name=label[:100], value=k))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(name="shop", description="Cửa hàng Gems (Hạ tầng VIP, Lưới Vàng, Rương Mythic, Ngọc Rồng & Mảnh Vạn Năng).")
    @app_commands.describe(mua_ma="Chọn vật phẩm muốn mua từ danh sách (bỏ trống để xem toàn bộ cửa hàng)")
    @app_commands.autocomplete(mua_ma=_shop_item_autocomplete)
    async def cmd_shop(self, interaction: discord.Interaction, mua_ma: str | None = None) -> None:
        await interaction.response.defer()
        p = await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        if not mua_ma:
            lines = [
                f"`{k}` — **{v['name_vi']}** (`💎 {v['cost_gems']} Gems`)\n> {v['desc']}"
                for k, v in SHOP_ITEMS.items()
            ]
            emb = discord.Embed(
                title=f"💎 Cửa Hàng Gems Dragon Realm (Bạn đang có: {int(p['gems']):,} 💎)",
                description="\n".join(lines),
                color=discord.Color.magenta(),
            )
            emb.set_footer(text="Dùng /shop mua_ma:<mã> để mua ngay!")
            await interaction.followup.send(embed=emb)
            return

        try:
            res = await buy_gem_shop_item(self.bot.db, self.bot.catalog, interaction.user.id, mua_ma.strip())
            if res["item_id"] == "party_fireworks":
                combat_cog = self.bot.get_cog("CombatWildCog")
                if combat_cog is not None:
                    combat_cog.party_buff_until = res["party_buff_until"]
            await interaction.followup.send(
                f"💎 **{interaction.user.display_name}** (-{res['cost_gems']} Gems | Còn: {res['new_gems_balance']:,} 💎)\n{res['summary']}"
            )
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(
        name="trom",
        description="Lẻn trộm Trái Cây vườn đồng đội, xem Radar quả chín, Báo Thù hoặc mua Khiên Bảo Vệ vườn!",
    )
    @app_commands.describe(muc_tieu="Tag người chơi muốn lẻn vào trộm (bỏ trống để mở Radar & mua Khiên Bảo Vệ)")
    async def cmd_raid_farm(
        self, interaction: discord.Interaction, muc_tieu: discord.Member | None = None
    ) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)

        if muc_tieu is not None:
            if muc_tieu.bot:
                await interaction.followup.send("⚠️ Không thể trộm trái cây của Bot!", ephemeral=True)
                return
            if muc_tieu.id != interaction.user.id and not await player_exists(self.bot.db, muc_tieu.id):
                await interaction.followup.send(
                    f"⚠️ Người chơi **{muc_tieu.display_name}** chưa tham gia Dragon Realm — không có vườn để trộm!",
                    ephemeral=True,
                )
                return
            try:
                res = await attempt_farm_raid(
                    self.bot.db, self.bot.catalog, interaction.user.id, muc_tieu.id
                )
                emb = build_raid_outcome_embed(interaction.user.display_name, res)
                await interaction.followup.send(content=f"<@{muc_tieu.id}>", embed=emb)
            except (ValueError, InsufficientFundsError) as exc:
                await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return

        state = await get_raid_hub_state(self.bot.db, self.bot.catalog, interaction.user.id)
        emb = build_raid_hub_embed(interaction.user.display_name, state)
        view = RaidHubView(self.bot, interaction.user.id, interaction.user.display_name, state)
        await interaction.followup.send(embed=emb, view=view)

    @app_commands.command(
        name="vip",
        description="Xem cấp độ VIP tích lũy Donate, tiến độ lên cấp và toàn bộ ưu đãi giảm thời gian / tăng tài nguyên!",
    )
    async def cmd_vip(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        info = await get_player_vip_info(self.bot.db, interaction.user.id)
        spec = info["spec"]
        nxt = info["next_spec"]
        lv = info["vip_level"]

        filled = int(round(info["progress_pct"] / 10))
        bar = "█" * filled + "░" * (10 - filled)
        if nxt is not None:
            prog_line = (
                f"`[{bar}]` **{info['donated_gems']:,} / {nxt.min_donated_gems:,} 💎** "
                f"*(còn thiếu **{info['gems_to_next']:,} 💎** để lên **{nxt.emoji} VIP {nxt.level} — {nxt.title_vi}**)*"
            )
        else:
            prog_line = f"`[██████████]` **{info['donated_gems']:,} 💎** — 🏆 **ĐÃ ĐẠT CẤP VIP TỐI ĐA (VIP 6 CHÍ TÔN)!**"

        active_perks = [
            f"⏱️ Giảm thời gian chờ *(Lai, Ấp, Trồng trọt, Rèn skill, Thám hiểm)*: **-{int(round(spec.time_reduction * 100))}%**",
            f"🪙 Tăng Vàng & 🍖 Trái Cây thu hoạch *(Đảo, Nông trại, Arena, Phó bản, Boss, Thám hiểm)*: **+{int(round(spec.resource_bonus * 100))}%**",
        ]
        if spec.extra_market_slots:
            active_perks.append(f"🏪 Tin treo Chợ `/trade`: **+{spec.extra_market_slots} tin** *(tối đa {5 + spec.extra_market_slots} tin)*")
        if spec.market_gold_tax_free:
            active_perks.append("💸 Thuế sàn Vàng `/trade`: **Miễn phí 0%** *(giảm từ 5%)*")
        if spec.extra_expedition_slots:
            active_perks.append(f"🧭 Chuyến Thám Hiểm song song: **+{spec.extra_expedition_slots}** *(tối đa {2 + spec.extra_expedition_slots} chuyến)*")
        if spec.extra_arena_energy:
            active_perks.append(f"⚡ Thể Lực Đấu Trường tối đa: **+{spec.extra_arena_energy}** *(7/7 lượt)*")
        if spec.extra_boss_attempts:
            active_perks.append(f"🐉 Lượt đánh Boss Thế Giới mỗi ngày: **+{spec.extra_boss_attempts}** *(4/4 lượt)*")

        tier_lines = []
        for t in VIP_TIERS[1:]:
            mark = "👉 " if t.level == lv else ("✅ " if t.level < lv else "▫️ ")
            tier_lines.append(
                f"{mark}{t.emoji} **VIP {t.level}** (`{t.min_donated_gems:,} 💎`): "
                f"**-{int(round(t.time_reduction * 100))}%** chờ • **+{int(round(t.resource_bonus * 100))}%** 🪙🍖 • {t.perk_summary_vi}"
            )

        emb = discord.Embed(
            title=f"{spec.emoji} HỆ THỐNG VIP — {interaction.user.display_name} ({spec.title_vi} • VIP {lv})",
            description=(
                f"**Tổng Gems Donate tích lũy (vĩnh viễn):**\n{prog_line}\n\n"
                f"**✨ Quyền Lợi Đang Kích Hoạt:**\n" + "\n".join(active_perks)
            ),
            color=discord.Color.gold() if lv > 0 else discord.Color.blurple(),
        )
        emb.add_field(name="📋 Bảng 6 Cấp VIP Tích Lũy", value="\n".join(tier_lines), inline=False)
        emb.set_footer(text="VIP tự động tăng khi Admin duyệt nạp Gems • Xem BXH Donate Tháng bằng /bxh donate hoặc /topdonate!")
        await interaction.followup.send(embed=emb)

    @app_commands.command(
        name="daugia",
        description="Sàn Đấu Giá Server Trực Tiếp (trả giá Vàng, tự hoàn tiền khi bị vượt, chống cướp +30s)!",
    )
    @app_commands.describe(
        tao_phien="[Admin] Bật True để mở phiên đấu giá mới trên server",
        loai_qua="[Admin] Loại vật phẩm đấu giá",
        ma_qua="[Admin] Mã rồng (vd 056), bậc Vạn Năng (L/M/H), hoặc loại Ngọc (phoenix/damage/health/breeding)",
        so_luong="[Admin] Số lượng vật phẩm (mặc định 1)",
        gia_khoi_diem="[Admin] Giá khởi điểm bằng Vàng (mặc định 5,000 🪙)",
        buoc_gia="[Admin] Bước giá tối thiểu (mặc định 1,000 🪙)",
        thoi_luong_phut="[Admin] Thời lượng phiên tính bằng phút (mặc định 30 phút)",
    )
    @app_commands.choices(
        loai_qua=[
            app_commands.Choice(name="🐉 Rồng Thường", value="dragon"),
            app_commands.Choice(name="✨ Rồng SHINY Độc Bản", value="dragon_shiny"),
            app_commands.Choice(name="🃏 Gói Mảnh Vạn Năng", value="joker"),
            app_commands.Choice(name="🔥 Ngọc Rồng (Perk)", value="perk"),
            app_commands.Choice(name="🕸️ Lưới Hoàng Kim", value="golden_net"),
            app_commands.Choice(name="🪨 Đá Bảo Toàn Lai", value="breed_stone"),
        ]
    )
    async def cmd_auction(
        self,
        interaction: discord.Interaction,
        tao_phien: bool = False,
        loai_qua: str | None = None,
        ma_qua: str = "",
        so_luong: int = 1,
        gia_khoi_diem: int = 5_000,
        buoc_gia: int = 1_000,
        thoi_luong_phut: int = 30,
    ) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        header_note = None
        selected_id = None
        if tao_phien:
            perms = getattr(interaction.user, "guild_permissions", None)
            if not interaction.guild or not perms or not perms.administrator:
                await interaction.followup.send("🚫 Chỉ **Admin** mới có quyền mở phiên Đấu Giá Server!", ephemeral=True)
                return
            if not loai_qua:
                await interaction.followup.send("⚠️ Hãy chọn `loai_qua` khi mở phiên đấu giá!", ephemeral=True)
                return
            try:
                created = await create_server_auction(
                    self.bot.db,
                    self.bot.catalog,
                    created_by=interaction.user.id,
                    reward_type=loai_qua,
                    reward_code=ma_qua,
                    reward_amount=so_luong,
                    start_price=gia_khoi_diem,
                    min_increment=buoc_gia,
                    duration_sec=max(60, int(thoi_luong_phut) * 60),
                )
                selected_id = int(created["auction_id"])
                header_note = f"📣🔥 **SÀN ĐẤU GIÁ SERVER VỪA MỞ PHIÊN #{selected_id}: {created['title_vi']}!** Cả server vào tranh giá ngay!"
            except ValueError as exc:
                await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
                return

        auctions = await get_active_auctions(self.bot.db)
        view = AuctionHouseView(self.bot, auctions, selected_id=selected_id)
        await interaction.followup.send(
            content=header_note,
            embed=build_auction_embed(auctions, selected_id=selected_id),
            view=view,
        )


async def setup(bot: "DragonRealmBot") -> None:
    await bot.add_cog(SocialEventsCog(bot))
