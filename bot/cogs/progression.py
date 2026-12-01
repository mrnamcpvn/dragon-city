from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.engine.alliance_engine import get_alliance_hub_snapshot
from bot.engine.alliance_roles import ensure_alliance_leaders, get_alliance_room_snapshot
from bot.engine.catalog import RARITY_META
from bot.engine.collection_engine import get_player_collections_status
from bot.engine.dragon_engine import list_player_dragons, resolve_player_dragon
from bot.engine.economy import ensure_player
from bot.engine.inventory_engine import get_player_inventory_snapshot
from bot.engine.perk_rank_engine import get_player_perks
from bot.views.alliance_views import (
    AllianceHubView,
    build_alliance_hub_embed,
    build_alliance_room_embed,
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
        description="Đại Bản Doanh Bang Hội (Bang Chủ, Bang Phó, Trưởng Lão) & Đại Chiến 2 Bang đua Rương 3 Ngày!",
    )
    async def cmd_alliance(self, interaction: discord.Interaction) -> None:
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
        description="Mở Túi Đồ & Hành Trang 4 tab: Tài nguyên, Lưới Vàng/Đá Lai, toàn bộ Kho Mảnh, Ngọc Rồng, Mảnh Vạn Năng & VIP!",
    )
    @app_commands.describe(nguoi_choi="Xem hành trang công khai của đồng đội (bỏ trống để xem túi của bạn)")
    async def cmd_inventory(self, interaction: discord.Interaction, nguoi_choi: discord.Member | None = None) -> None:
        await interaction.response.defer()
        target = nguoi_choi if (nguoi_choi is not None and not nguoi_choi.bot) else interaction.user
        await ensure_player(self.bot.db, target.id, target.display_name)
        await ensure_alliance_leaders(self.bot.db)
        snap = await get_player_inventory_snapshot(self.bot.db, self.bot.catalog, target.id)
        view = InventoryHubView(self.bot, interaction.user.id, target.id, snap, tab="overview")
        await interaction.followup.send(embed=view._last_embed, view=view)


async def setup(bot: "DragonRealmBot") -> None:
    await bot.add_cog(ProgressionCog(bot))
