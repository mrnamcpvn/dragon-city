from __future__ import annotations

import io
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.engine.economy import ensure_player
from bot.engine.expedition_engine import ZONE_ORDER, get_expedition_hub
from bot.engine.lookup_engine import find_dragon_species
from bot.views.expedition_views import (
    DragonLookupView,
    ExpeditionHubView,
    build_expedition_embed,
    build_lookup_embed,
)

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


class ExplorationCog(commands.Cog):
    def __init__(self, bot: "DragonRealmBot") -> None:
        self.bot = bot

    async def _species_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        q = (current or "").strip().lower().lstrip("#")
        choices: list[app_commands.Choice[str]] = []
        for sp in sorted(self.bot.catalog.dragons.values(), key=lambda s: int(s.id)):
            els = "".join(self.bot.catalog.elements[e].emoji for e in sp.elements)
            label = f"#{sp.id} {sp.name_vi} ({sp.rarity} • {els})"
            if not q or q in label.lower() or q in sp.id or q in sp.name_en.lower() or q in sp.slug:
                choices.append(app_commands.Choice(name=label[:100], value=sp.id))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(
        name="thamhiem",
        description="Thám Hiểm Kho Rồng (4h/8h/12h): cử rồng rảnh đi săn Vàng, Trái Cây & Mảnh Rồng!",
    )
    async def cmd_expedition(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await ensure_player(self.bot.db, interaction.user.id, interaction.user.display_name)
        hub = await get_expedition_hub(self.bot.db, self.bot.catalog, interaction.user.id)
        emb = build_expedition_embed(
            self.bot.catalog, interaction.user.display_name, hub, ZONE_ORDER[0], 8
        )
        view = ExpeditionHubView(self.bot, interaction.user.id, interaction.user.display_name, hub, ZONE_ORDER[0], 8)
        await interaction.followup.send(embed=emb, view=view)

    @app_commands.command(
        name="tracuu",
        description="Tra Cứu Rồng & Công Thức Lai: xem thẻ HD 3 giai đoạn, khắc hệ x2.0, công thức lai & nơi săn Mảnh!",
    )
    @app_commands.describe(rong="Nhập tên hoặc mã ID loài rồng muốn tra cứu (vd: 049, Phượng Hoàng, 056)")
    @app_commands.autocomplete(rong=_species_autocomplete)
    async def cmd_lookup(self, interaction: discord.Interaction, rong: str) -> None:
        await interaction.response.defer()
        sp = find_dragon_species(self.bot.catalog, rong)
        if sp is None:
            await interaction.followup.send(
                f"⚠️ Không tìm thấy loài rồng nào khớp `{rong}` trong giai đoạn hiện tại! Hãy chọn trực tiếp từ danh sách gợi ý.",
                ephemeral=True,
            )
            return
        png = await self.bot.renderer.render_dragon_card(sp.id, level=40, stars=0, is_shiny=False)
        emb = build_lookup_embed(self.bot.catalog, sp.id, preview_level=40, preview_shiny=False)
        emb.set_image(url=self.bot.renderer.attachment_url("lookup_card"))
        view = DragonLookupView(self.bot, sp.id)
        await interaction.followup.send(
            embed=emb,
            file=self.bot.renderer.discord_file(png, "lookup_card"),
            view=view,
        )


async def setup(bot: "DragonRealmBot") -> None:
    await bot.add_cog(ExplorationCog(bot))
