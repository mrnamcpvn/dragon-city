from __future__ import annotations

import io
import time
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.engine.dragon_engine import get_dragon_leaderboards, list_player_dragons, resolve_player_dragon
from bot.engine.economy import InsufficientFundsError, ensure_player
from bot.engine.empower_engine import (
    SUMMON_ORB_COSTS,
    accept_trade_offer,
    cancel_trade_offer,
    create_trade_offer,
    empower_dragon,
    get_player_orbs,
    list_open_trades,
    recall_dragon,
    summon_dragon_from_orbs,
)
from bot.engine.race_engine import (
    enroll_all_players_in_race,
    get_active_race,
    get_race_leaderboard,
    skip_race_node_with_gems,
)
from bot.engine.raid_engine import attempt_farm_raid, get_raid_hub_state
from bot.engine.shop_engine import SHOP_ITEMS, buy_gem_shop_item
from bot.views.raid_views import RaidHubView, build_raid_hub_embed, build_raid_outcome_embed

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


def _format_my_race_line(lb: list[dict], user_id: int) -> tuple[str, dict | None]:
    me = next((r for r in lb if int(r["user_id"]) == user_id), None)
    if me is None:
        return "", None
    if me["finished_at"] is not None:
        return "\n🏁 Bạn đã hoàn thành đường đua **Vòng 5**!", me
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
    def __init__(self, bot: "DragonRealmBot", owner_id: int, owner_name: str, skip_gems: int, finished: bool) -> None:
        super().__init__(timeout=240.0)
        self.bot = bot
        self.owner_id = owner_id
        self.owner_name = owner_name
        self.skip_btn = discord.ui.Button(
            label=f"Nhảy Nhanh Chặng ({skip_gems} 💎)" if not finished else "Đã Về Đích Vòng 5",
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
        lb = await get_race_leaderboard(self.bot.db, int(race["race_id"]))
        rem = max(0, int(race["ends_at"]) - int(time.time()))
        png = await self.bot.renderer.render_heroic_race(
            season_no=int(race["season_no"]),
            heroic_species_id=str(race["heroic_species_id"]),
            remaining_sec=rem,
            leaderboard=lb,
        )
        my_task, me = _format_my_race_line(lb, self.owner_id)
        if me is not None:
            done = me["finished_at"] is not None
            self.skip_btn.disabled = done
            self.skip_btn.label = "Đã Về Đích Vòng 5" if done else f"Nhảy Nhanh Chặng ({me['skip_gems']} 💎)"
        await interaction.edit_original_response(
            content=f"{prefix}🏆 **Heroic Race Mùa #{race['season_no']}** — Cả team tăng tốc về đích Vòng 5!{my_task}",
            attachments=[discord.File(io.BytesIO(png), filename="heroic_race.png")],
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


def _build_bxh_embed(data: dict, tab: str) -> discord.Embed:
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
    emb.set_footer(text="Bấm các nút bên dưới để chuyển giữa Top Rồng, Top Đội Hình 3v3 và Top Sưu Tập!")
    return emb


class LeaderboardView(discord.ui.View):
    def __init__(self, bot: "DragonRealmBot") -> None:
        super().__init__(timeout=240.0)
        self.bot = bot

    async def _switch(self, interaction: discord.Interaction, tab: str) -> None:
        await interaction.response.defer()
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


class SocialEventsCog(commands.Cog):
    def __init__(self, bot: "DragonRealmBot") -> None:
        self.bot = bot

    @app_commands.command(name="manh", description="Xem kho Mảnh Rồng (Orbs) hiện có để Nâng Sao, Triệu Hồi hoặc Trade.")
    async def cmd_orbs(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        orbs = await get_player_orbs(self.bot.db, interaction.user.id)
        if not orbs:
            await interaction.followup.send(
                "🔮 Kho Mảnh Rồng của bạn đang trống! Dùng `/phanra` trên rồng trùng hoặc đua Heroic Race để nhận mảnh.",
                ephemeral=True,
            )
            return
        lines = []
        for sid, amt in list(orbs.items())[:25]:
            sp = self.bot.catalog.dragons.get(sid)
            if sp:
                need = SUMMON_ORB_COSTS[sp.rarity]
                lines.append(f"`#{sid}` **{sp.name_vi}** ({sp.rarity}): **{amt}** mảnh *(Triệu hồi: {need})*")
        emb = discord.Embed(title=f"🔮 Kho Mảnh Rồng của {interaction.user.display_name}", description="\n".join(lines), color=discord.Color.purple())
        await interaction.followup.send(embed=emb, ephemeral=True)

    async def _dragon_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        q = (current or "").strip().lower().lstrip("#")
        choices: list[app_commands.Choice[str]] = []
        for d in dragons:
            loc = "Kho" if d["habitat_id"] is None else "Đảo"
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            label = f"#{d['species_id']} {d['name_vi']} (Lv.{d['level']}{star_txt} • {loc})"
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
                f"🔮 Đã phân rã **`#{d['species_id']}` {res['name_vi']}** → thu về **+{res['orbs_gained']} Mảnh** (Tổng hiện có: **{res['total_orbs']}** mảnh)!",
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
                res["species_id"], level=d["level"], stars=res["new_stars"], is_shiny=d["is_shiny"]
            )
            await interaction.followup.send(
                content=f"⭐ **{interaction.user.display_name}** vừa nâng sao **`#{d['species_id']}` {res['name_vi']}** lên **{res['new_stars']}★** (-{res['orbs_spent']} mảnh)!",
                file=discord.File(io.BytesIO(png), filename="empowered.png"),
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
            await interaction.followup.send(
                f"🥚 **{interaction.user.display_name}** vừa triệu hồi trứng **{res['name_vi']} ({res['rarity']})** "
                f"(-{res['orbs_spent']} mảnh) vào **Ô Ấp #{res['slot_index']}**!"
            )
        except ValueError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="trade", description="Chợ Trao Đổi Mảnh Rồng 13 người (xem / tạo / nhận / hủy lệnh).")
    @app_commands.describe(
        hanh_dong="xem | tao | nhan | huy",
        ma_cho="Mã rồng bạn đưa (khi tạo)",
        ma_muon="Mã rồng bạn muốn nhận (khi tạo)",
        so_luong="Số lượng mảnh (khi tạo)",
        id_lenh="ID lệnh trade (khi nhận/hủy)",
    )
    async def cmd_trade(
        self,
        interaction: discord.Interaction,
        hanh_dong: str = "xem",
        ma_cho: str | None = None,
        ma_muon: str | None = None,
        so_luong: int = 20,
        id_lenh: int | None = None,
    ) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        act = hanh_dong.lower().strip()
        try:
            if act == "xem":
                trades = await list_open_trades(self.bot.db)
                if not trades:
                    await interaction.followup.send("🏪 Chợ Trade đang trống! Dùng `/trade tao ma_cho:049 ma_muon:050 so_luong:20` để đăng lệnh.")
                    return
                lines = [
                    f"`#{t['trade_id']}` **{t['proposer_name']}** đưa **{t['amount']}x {self.bot.catalog.dragons[t['give_species_id']].name_vi}** "
                    f"⇄ muốn **{t['amount']}x {self.bot.catalog.dragons[t['want_species_id']].name_vi}**"
                    for t in trades
                ]
                emb = discord.Embed(title="🏪 Chợ Trao Đổi Mảnh Rồng (13 Người)", description="\n".join(lines), color=discord.Color.teal())
                emb.set_footer(text="Dùng /trade nhan id_lenh:<ID> để khớp lệnh ngay!")
                await interaction.followup.send(embed=emb)
            elif act == "tao":
                if not ma_cho or not ma_muon:
                    raise ValueError("Cần nhập `ma_cho` và `ma_muon` (vd: `049`, `050`).")
                res = await create_trade_offer(
                    self.bot.db, self.bot.catalog, interaction.user.id, ma_cho.zfill(3), ma_muon.zfill(3), so_luong
                )
                await interaction.followup.send(
                    f"📢 Lệnh Trade **#{res['trade_id']}**: **{interaction.user.display_name}** đổi "
                    f"**{res['amount']}x #{res['give_species_id']}** lấy **{res['amount']}x #{res['want_species_id']}**!"
                )
            elif act == "nhan":
                if id_lenh is None:
                    raise ValueError("Cần nhập `id_lenh` để nhận lệnh.")
                res = await accept_trade_offer(self.bot.db, id_lenh, interaction.user.id)
                await interaction.followup.send(
                    f"🤝 Khớp lệnh Trade **#{res['trade_id']}** thành công! Đã trao đổi **{res['amount']}** mảnh giữa 2 bên."
                )
            elif act == "huy":
                if id_lenh is None:
                    raise ValueError("Cần nhập `id_lenh` để hủy lệnh.")
                res = await cancel_trade_offer(self.bot.db, id_lenh, interaction.user.id)
                await interaction.followup.send(
                    f"♻️ Đã hủy Trade **#{res['trade_id']}** và hoàn lại **{res['refunded_amount']}** mảnh `#{res['refunded_species_id']}`.",
                    ephemeral=True,
                )
            else:
                raise ValueError("Hành động hợp lệ: `xem`, `tao`, `nhan`, `huy`.")
        except (ValueError, InsufficientFundsError) as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)

    @app_commands.command(name="duarong", description="Xem Bản Đồ Đường Đua Heroic Race 13 người (hoặc nhảy nhanh chặng bằng Gems).")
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
        lb = await get_race_leaderboard(self.bot.db, int(race["race_id"]))
        rem = max(0, int(race["ends_at"]) - int(time.time()))
        png = await self.bot.renderer.render_heroic_race(
            season_no=int(race["season_no"]),
            heroic_species_id=str(race["heroic_species_id"]),
            remaining_sec=rem,
            leaderboard=lb,
        )
        my_task, me = _format_my_race_line(lb, interaction.user.id)
        view = HeroicRaceView(
            self.bot,
            interaction.user.id,
            interaction.user.display_name,
            skip_gems=int(me["skip_gems"]) if me else 15,
            finished=bool(me and me["finished_at"] is not None),
        )
        await interaction.followup.send(
            content=f"{note}🏆 **Heroic Race Mùa #{race['season_no']}** — Cả team tăng tốc về đích Vòng 5!{my_task}",
            file=discord.File(io.BytesIO(png), filename="heroic_race.png"),
            view=view,
        )

    @app_commands.command(name="bxh", description="Xem Bảng Xếp Hạng Rồng Mạnh Nhất, Đội Hình 3v3 và Vua Sưu Tập toàn server.")
    @app_commands.describe(loai="Chọn tab mở đầu: rong (Top Rồng), doihinh (Top 3v3), suutap (Vua Sưu Tập)")
    async def cmd_leaderboard(self, interaction: discord.Interaction, loai: str = "rong") -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        data = await get_dragon_leaderboards(self.bot.db, self.bot.catalog, limit=15)
        tab_map = {"rong": "dragons", "doihinh": "teams", "suutap": "collectors"}
        tab = tab_map.get(loai.strip().lower(), "dragons")
        emb = _build_bxh_embed(data, tab)
        await interaction.followup.send(embed=emb, view=LeaderboardView(self.bot))

    @app_commands.command(name="shop", description="Cửa hàng Gems (Hạ tầng VIP, Lưới Hoàng Kim, Rương Mythic Pity 10, Pháo Hoa Đảo).")
    @app_commands.describe(mua_ma="Mã vật phẩm muốn mua (bỏ trống để xem danh sách)")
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
            await ensure_player(self.bot.db, muc_tieu.id, muc_tieu.display_name)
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


async def setup(bot: "DragonRealmBot") -> None:
    await bot.add_cog(SocialEventsCog(bot))
