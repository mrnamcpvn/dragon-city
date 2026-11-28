from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("dragon_realm")


class DragonRealmBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        self.catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
        self.render_pool = RenderPool(max_pages=2)
        self.renderer: CardRenderer | None = None
        self.db = None

    async def setup_hook(self) -> None:
        self.db = await open_db(settings.database_path)
        await self.render_pool.start()
        self.renderer = CardRenderer(
            pool=self.render_pool,
            catalog=self.catalog,
            assets_dir=settings.assets_dir,
            cache_dir=settings.render_cache_dir,
        )
        await self.load_extension("bot.cogs.core_loop")
        await self.load_extension("bot.cogs.combat_wild")
        await self.load_extension("bot.cogs.social_events")
        if settings.discord_guild_id:
            guild = discord.Object(id=settings.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("Synced %d slash commands to guild %s", len(synced), settings.discord_guild_id)
        else:
            synced = await self.tree.sync()
            log.info("Synced %d global slash commands", len(synced))
        log.info(
            "Dragon Realm initialized: %d dragons (Phase %d), DB=%s",
            len(self.catalog.dragons),
            settings.active_phase,
            settings.database_path,
        )

    async def on_ready(self) -> None:
        guilds_info = ", ".join(f"{g.name}({g.id})" for g in self.guilds)
        log.info("Logged in as %s (id=%s) | Guilds (%d): %s", self.user, getattr(self.user, "id", 0), len(self.guilds), guilds_info)

    async def close(self) -> None:
        await self.render_pool.close()
        if self.db is not None:
            await self.db.close()
        await super().close()


def main() -> None:
    if not settings.discord_token:
        raise RuntimeError("DISCORD_TOKEN is not set. Copy .env.example to .env and configure it.")
    bot = DragonRealmBot()
    asyncio.run(bot.start(settings.discord_token))


if __name__ == "__main__":
    main()
