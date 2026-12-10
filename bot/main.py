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
        self.pve_catalog = load_catalog(settings.data_dir, active_phase=4)
        self.render_pool = RenderPool(
            max_pages=settings.render_max_pages,
            default_format=settings.render_format,
            quality=settings.render_quality,
            device_scale_factor=settings.render_scale,
        )
        self.renderer: CardRenderer | None = None
        self.db = None
        self._guilds_synced = False

    async def setup_hook(self) -> None:
        self.db = await open_db(settings.database_path)
        await self.render_pool.start()
        await self.render_pool.warmup()
        self.renderer = CardRenderer(
            pool=self.render_pool,
            catalog=self.pve_catalog,
            assets_dir=settings.assets_dir,
            cache_dir=settings.render_cache_dir,
        )
        await self.load_extension("bot.cogs.core_loop")
        await self.load_extension("bot.cogs.combat_wild")
        await self.load_extension("bot.cogs.social_events")
        await self.load_extension("bot.cogs.exploration")
        await self.load_extension("bot.cogs.progression")
        self.tree.on_error = self._on_app_command_error
        if settings.discord_guild_id:
            guild = discord.Object(id=settings.discord_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("Synced %d slash commands to guild %s", len(synced), settings.discord_guild_id)
            self._guilds_synced = True
        log.info(
            "Dragon Realm initialized: %d dragons (Phase %d), DB=%s",
            len(self.catalog.dragons),
            settings.active_phase,
            settings.database_path,
        )

    async def _sync_guild_commands(self, guild: discord.Guild) -> None:
        self.tree.copy_global_to(guild=guild)
        synced = await self.tree.sync(guild=guild)
        names = ", ".join(f"/{c.name}" for c in synced)
        log.info("[SLASH] %s (%s): synced %d commands (%s)", guild.name, guild.id, len(synced), names)

    async def on_ready(self) -> None:
        guilds_info = ", ".join(f"{g.name}({g.id})" for g in self.guilds)
        log.info(
            "Logged in as %s (id=%s) | Guilds (%d): %s",
            self.user,
            getattr(self.user, "id", 0),
            len(self.guilds),
            guilds_info,
        )
        if not self._guilds_synced:
            self._guilds_synced = True
            # Clear global commands to prevent duplicates, then overwrite each guild's slash commands immediately
            if self.application_id:
                try:
                    await self.http.bulk_upsert_global_commands(self.application_id, [])
                    log.info("[SLASH] Cleared global commands to avoid duplicates")
                except Exception as exc:
                    log.warning("[SLASH] Failed to clear global commands: %s", exc)
            for guild in self.guilds:
                try:
                    await self._sync_guild_commands(guild)
                except Exception as exc:
                    log.error("[SLASH] Failed to sync guild %s (%s): %s", guild.name, guild.id, exc)

    async def _on_app_command_error(
        self,
        interaction: discord.Interaction,
        error: discord.app_commands.AppCommandError,
    ) -> None:
        orig = getattr(error, "original", error)
        cmd_name = interaction.command.name if interaction.command else "unknown"
        log.error("[CMD ERROR] /%s by %s: %r", cmd_name, getattr(interaction.user, "id", 0), orig, exc_info=orig)
        msg = (
            "⚠️ Discord API vừa bị chập chờn tạm thời — bạn thử gõ lại lệnh sau vài giây nhé!"
            if isinstance(orig, discord.DiscordServerError)
            else "⚠️ Lệnh vừa gặp trục trặc tạm thời — bạn thử lại sau 2 giây nhé!"
        )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except Exception:
            pass

    async def on_guild_join(self, guild: discord.Guild) -> None:
        try:
            await self._sync_guild_commands(guild)
        except Exception as exc:
            log.error("[SLASH] Failed to sync joined guild %s (%s): %s", guild.name, guild.id, exc)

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
