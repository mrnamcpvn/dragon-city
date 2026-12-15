from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.config import settings
from bot.engine.alliance_engine import get_alliance_hub_snapshot
from bot.engine.alliance_roles import (
    ROLE_SPECS,
    admin_assign_alliance_member,
    ensure_alliance_leaders,
    get_alliance_room_snapshot,
    get_member_role,
    kick_alliance_member,
)
from bot.engine.catalog import RARITY_META
from bot.engine.collection_engine import get_player_collections_status
from bot.engine.dragon_engine import list_player_dragons, resolve_player_dragon
from bot.engine.economy import ensure_player, player_exists
from bot.engine.equipment_engine import get_equipment_inventory
from bot.engine.hub_engine import get_player_hub_snapshot
from bot.engine.inventory_engine import get_player_inventory_snapshot
from bot.engine.perk_rank_engine import get_player_perks
from bot.engine.quest_engine import get_quest_hub_state
from bot.engine.web_companion_engine import issue_web_login_code
from bot.views.alliance_views import (
    AllianceHubView,
    build_alliance_hub_embed,
    build_alliance_room_embed,
)
from bot.views.equipment_views import EquipmentHubView, build_equipment_hub_embed
from bot.views.hub_quest_views import (
    PlayerHubView,
    QuestHubView,
    build_hub_embed,
    build_quest_embed,
)
from bot.views.inventory_views import InventoryHubView
from bot.views.progression_views import (
    CollectionHubView,
    PerkHubView,
    build_collections_embed,
    build_perk_hub_embed,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


class ProgressionCog(commands.Cog):
    def __init__(self, bot: "DragonRealmBot") -> None:
        self.bot = bot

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
            star_txt = f" {d['stars']}★" if d["stars"] else ""
            label = f"#{d['species_id']} {d['name_vi']} ({d['rarity']} • Lv.{d['level']}{star_txt})"
            if not q or q in label.lower() or q in d["species_id"]:
                choices.append(app_commands.Choice(name=label[:100], value=d["dragon_uid"]))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(
        name="ngoc",
        description="Khảm & nâng cấp Ngọc Rồng (Phượng Hoàng, Công Phá, Sinh Mệnh, Lai Tạo) & xem Hạng Chiến Đấu!",
    )
    @app_commands.describe(rong="Chọn con rồng muốn xem hoặc khảm Ngọc (tùy chọn)")
    @app_commands.autocomplete(rong=_dragon_autocomplete)
    async def cmd_perks(self, interaction: discord.Interaction, rong: str | None = None) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
        perk_bag = await get_player_perks(self.bot.db, interaction.user.id)

        selected_uid = None
        if rong:
            d = resolve_player_dragon(dragons, rong)
            if d is not None:
                selected_uid = d["dragon_uid"]

        view = PerkHubView(
            self.bot,
            interaction.user.id,
            interaction.user.display_name,
            dragons=dragons,
            perk_bag=perk_bag,
            selected_uid=selected_uid,
        )
        emb = build_perk_hub_embed(self.bot.catalog, interaction.user.display_name, perk_bag, view._selected_dragon())
        await interaction.followup.send(embed=emb, view=view)

    @app_commands.command(
        name="bosuutap",
        description="Sổ Bộ Sưu Tập Rồng (Dragon Book Collections): đủ bộ nhận ngay Ngọc Rồng, Mảnh Vạn Năng, Vàng & Food!",
    )
    async def cmd_collections(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        status = await get_player_collections_status(self.bot.db, self.bot.catalog, interaction.user.id)
        view = CollectionHubView(self.bot, interaction.user.id, interaction.user.display_name, status)
        emb = build_collections_embed(self.bot.catalog, interaction.user.display_name, status, view.selected_id)
        await interaction.followup.send(embed=emb, view=view)

    @app_commands.command(
        name="banghoi",
        description="Đại Bản Doanh Bang Hội, Đại Chiến 2 Bang đua Rương 3 Ngày & quản lý / kick thành viên!",
    )
    @app_commands.describe(
        kick="Tag thành viên muốn kick khỏi Bang (dành cho Bang Chủ / Bang Phó)",
        ly_do="Lý do kick (tùy chọn, hiển thị trong thông báo Bang)",
        them_vao_bang="[Admin] Tag người chơi muốn thêm / điều chuyển vào Bang",
        bang="[Admin] Chọn Bang để thêm vào (bỏ trống sẽ thêm vào Bang hiện tại của Admin)",
    )
    @app_commands.choices(
        bang=[
            app_commands.Choice(name="🔥 Hỏa Diệm Hội", value="solar_vanguard"),
            app_commands.Choice(name="❄️ Băng Nguyệt Hội", value="frost_legion"),
        ]
    )
    async def cmd_alliance(
        self,
        interaction: discord.Interaction,
        kick: discord.Member | None = None,
        ly_do: str | None = None,
        them_vao_bang: discord.Member | None = None,
        bang: str | None = None,
    ) -> None:
        if them_vao_bang is not None:
            is_admin = bool(
                interaction.guild is not None
                and isinstance(interaction.user, discord.Member)
                and interaction.user.guild_permissions.administrator
            )
            if not is_admin:
                await interaction.response.send_message(
                    "🚫 Chỉ **Admin Server** mới có quyền thêm hoặc điều chuyển thành viên vào Bang!",
                    ephemeral=True,
                )
                return
            if them_vao_bang.bot:
                await interaction.response.send_message("⚠️ Không thể thêm Bot vào Bang Hội!", ephemeral=True)
                return

            await interaction.response.defer()
            await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
            if not await player_exists(self.bot.db, them_vao_bang.id):
                await interaction.followup.send(
                    f"⚠️ Người chơi **{them_vao_bang.display_name}** chưa tham gia Dragon Realm — cần tự tạo tài khoản trước khi thêm vào Bang!",
                    ephemeral=True,
                )
                return
            target_aid = bang
            if not target_aid:
                admin_aid, _ = await get_member_role(self.bot.db, interaction.user.id)
                if not admin_aid:
                    await interaction.followup.send(
                        "⚠️ Bạn chưa ở trong Bang nào — hãy chọn rõ tham số **`bang`** (`🔥 Hỏa Diệm Hội` hoặc `❄️ Băng Nguyệt Hội`)!",
                        ephemeral=True,
                    )
                    return
                target_aid = admin_aid
            try:
                res = await admin_assign_alliance_member(self.bot.db, them_vao_bang.id, target_aid)
                rs = ROLE_SPECS[res["role"]]
                verb = "điều chuyển" if res["action"] == "moved" else ("cập nhật" if res["action"] == "updated" else "thêm")
                emb = discord.Embed(
                    title=f"🛡️ ADMIN QUẢN LÝ BANG — {res['alliance_emoji']} {res['alliance_name']}",
                    description=(
                        f"👑 **Admin {interaction.user.display_name}** đã **{verb}** "
                        f"<@{res['target_id']}> (**{res['target_name']}**) vào {res['alliance_emoji']} **{res['alliance_name']}** "
                        f"với chức vụ {rs.emoji} **{rs.name_vi}**!\n"
                        "*(Quyền Admin tự động bỏ qua giới hạn lệch quân số & thời gian chờ.)*"
                    ),
                    color=discord.Color.gold(),
                )
                await interaction.followup.send(content=f"<@{res['target_id']}>", embed=emb)
            except ValueError as exc:
                await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return

        if kick is not None:
            await interaction.response.defer()
            await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
            try:
                res = await kick_alliance_member(self.bot.db, interaction.user.id, kick.id, reason=ly_do)
                actor_rs = ROLE_SPECS[res["actor_role"]]
                reason_line = f"\n📝 **Lý do:** *{res['reason']}*" if res["reason"] else ""
                emb = discord.Embed(
                    title=f"👢 KICK THÀNH VIÊN — {res['alliance_emoji']} {res['alliance_name']}",
                    description=(
                        f"{actor_rs.emoji} **{actor_rs.name_vi} {interaction.user.display_name}** đã kick "
                        f"<@{res['target_id']}> (**{res['target_name']}**) khỏi {res['alliance_emoji']} **{res['alliance_name']}**!{reason_line}\n\n"
                        f"⏳ Thành viên bị kick cần chờ **{res['rejoin_cooldown_hours']} giờ** mới có thể xin vào lại bang này."
                    ),
                    color=discord.Color.red(),
                )
                await interaction.followup.send(content=f"<@{res['target_id']}>", embed=emb)
            except ValueError as exc:
                await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
            return

        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        await ensure_alliance_leaders(self.bot.db)
        snap = await get_alliance_hub_snapshot(self.bot.db, interaction.user.id)
        my_aid = snap["my_alliance_id"]
        if my_aid in ("solar_vanguard", "frost_legion"):
            room = await get_alliance_room_snapshot(self.bot.db, self.bot.catalog, my_aid, interaction.user.id)
            emb = build_alliance_room_embed(interaction.user.display_name, room)
            view = AllianceHubView(self.bot, snap, initial_tab=my_aid)
        else:
            emb = build_alliance_hub_embed(interaction.user.display_name, snap)
            view = AllianceHubView(self.bot, snap, initial_tab="war")
        await interaction.followup.send(embed=emb, view=view)

    @app_commands.command(
        name="tui",
        description="Mở Túi Đồ 4 tab: Tài nguyên, Lưới Vàng, Kho Mảnh Rồng, Ngọc Rồng, Mảnh Vạn Năng & VIP!",
    )
    @app_commands.describe(nguoi_choi="Xem hành trang công khai của đồng đội (bỏ trống để xem túi của bạn)")
    async def cmd_inventory(self, interaction: discord.Interaction, nguoi_choi: discord.Member | None = None) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        target = nguoi_choi if (nguoi_choi is not None and not nguoi_choi.bot) else interaction.user
        if target.id != interaction.user.id and not await player_exists(self.bot.db, target.id):
            await interaction.followup.send(
                f"⚠️ Người chơi **{target.display_name}** chưa tham gia Dragon Realm — chưa có Túi Đồ để xem!",
                ephemeral=True,
            )
            return
        await ensure_alliance_leaders(self.bot.db)
        snap = await get_player_inventory_snapshot(self.bot.db, self.bot.catalog, target.id)
        view = InventoryHubView(self.bot, interaction.user.id, target.id, snap, tab="overview")
        await interaction.followup.send(embed=view._last_embed, view=view)

    @app_commands.command(
        name="hub",
        description="Trung Tâm 1-Click: xem trạng thái Đảo, Farm, Ấp Trứng, Boss, Arena & Thu Hoạch Tất Cả!",
    )
    async def cmd_hub(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        snap = await get_player_hub_snapshot(self.bot.db, self.bot.catalog, interaction.user.id)
        view = PlayerHubView(self.bot, interaction.user.id, interaction.user.display_name, snap)
        await interaction.followup.send(embed=build_hub_embed(snap), view=view)

    @app_commands.command(
        name="nhiemvu",
        description="Điểm Danh Chuỗi 7 Ngày, Nhiệm Vụ Ngày / Tuần & Dragon Pass Tháng (15 mốc thưởng)!",
    )
    @app_commands.describe(tab="Chọn tab mở đầu: ngay, tuan, pass, chuoi")
    @app_commands.choices(
        tab=[
            app_commands.Choice(name="📅 Nhiệm Vụ Ngày", value="daily"),
            app_commands.Choice(name="📆 Nhiệm Vụ Tuần", value="weekly"),
            app_commands.Choice(name="🎖️ Dragon Pass Tháng", value="pass"),
            app_commands.Choice(name="🎁 Chuỗi Điểm Danh 7 Ngày", value="streak"),
        ]
    )
    async def cmd_quests(self, interaction: discord.Interaction, tab: str = "daily") -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        st = await get_quest_hub_state(self.bot.db, interaction.user.id)
        safe_tab = tab if tab in ("daily", "weekly", "pass", "streak") else "daily"
        view = QuestHubView(self.bot, interaction.user.id, interaction.user.display_name, st, tab=safe_tab)
        await interaction.followup.send(embed=build_quest_embed(interaction.user.display_name, st, safe_tab), view=view)

    @app_commands.command(
        name="web",
        description="Lấy mã đăng nhập 1-Click Web Portal (Máy Tính Lai Thông Minh, Xếp Team & Mở Rương 60fps)!",
    )
    async def cmd_web_login(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        otp = await issue_web_login_code(self.bot.db, interaction.user.id)
        base_url = settings.web_portal_url.rstrip("/")
        magic_url = f"{base_url}/portal/auth?code={otp['code']}"
        emb = discord.Embed(
            title="🌐 Đăng Nhập Nhanh Web Portal Companion",
            description=(
                f"🔑 **Mã đăng nhập (dùng 1 lần, hiệu lực 10 phút):** **`{otp['code']}`**\n\n"
                f"👉 **Đăng nhập 1-Click:** {magic_url}\n"
                f"*(Hoặc mở `{base_url}/portal` và nhập mã `{otp['code']}` ở góc trên bên phải!)*\n\n"
                "**Tính năng sau khi đăng nhập trên Web:**\n"
                "• 🧬 **Máy Tính Lai Tạo Thông Minh**: tự quét rồng của bạn & chỉ ra cặp lai ra rồng còn thiếu tỉ lệ cao nhất!\n"
                "• 🛡️ **Sắp Xếp Đội Hình 3v3 Trực Tiếp**: lưu đồng bộ ngay lập tức về Discord `/dau`!\n"
                "• 🎁 **Sân Khấu Mở Rương Mythic Thật 60fps**: trừ Gems thật & nhận thưởng thật vào DB!\n"
                "• ✅ **Đánh dấu rồng đã sở hữu** ngay trên Dragon Book 126 loài!"
            ),
            color=discord.Color.teal(),
        )
        emb.set_footer(text="Tin nhắn chỉ mình bạn thấy — không chia sẻ mã này cho người khác!")
        await interaction.followup.send(embed=emb, ephemeral=True)

    @app_commands.command(
        name="trangbi",
        description="Mở Xưởng Trang Bị Rồng: Đúc đồ, Cường hóa +15, Ghép 3→1 và mặc cho rồng!",
    )
    @app_commands.describe(rong="Chọn rồng để mặc/tháo trang bị trực tiếp (tùy chọn)")
    @app_commands.autocomplete(rong=_dragon_autocomplete)
    async def cmd_equipment(self, interaction: discord.Interaction, rong: str | None = None) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        dragon = None
        if rong:
            dragons = await list_player_dragons(self.bot.db, self.bot.catalog, interaction.user.id)
            dragon = resolve_player_dragon(dragons, rong)
            if dragon is None:
                await interaction.followup.send("❌ Không tìm thấy rồng đó trong Chuồng Rồng của bạn.", ephemeral=True)
                return
        inv = await get_equipment_inventory(self.bot.db, interaction.user.id)
        view = EquipmentHubView(self.bot, interaction.user.id, interaction.user.display_name, inv, dragon=dragon)
        emb = build_equipment_hub_embed(interaction.user.display_name, inv, dragon=dragon, selected_uid=view.selected_uid)
        await interaction.followup.send(embed=emb, view=view)


async def setup(bot: "DragonRealmBot") -> None:
    await bot.add_cog(ProgressionCog(bot))
