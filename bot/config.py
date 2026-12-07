from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    discord_token: str = os.getenv("DISCORD_TOKEN", "")
    discord_guild_id: int | None = (
        int(os.getenv("DISCORD_GUILD_ID")) if os.getenv("DISCORD_GUILD_ID") else None
    )
    wild_spawn_channel_id: int | None = (
        int(os.getenv("WILD_SPAWN_CHANNEL_ID")) if os.getenv("WILD_SPAWN_CHANNEL_ID") else None
    )
    database_path: Path = Path(os.getenv("DATABASE_PATH", str(ROOT_DIR / "data" / "dragon_realm.db")))
    render_cache_dir: Path = Path(os.getenv("RENDER_CACHE_DIR", str(ROOT_DIR / "cache" / "renders")))
    data_dir: Path = ROOT_DIR / "data"
    assets_dir: Path = ROOT_DIR / "assets"
    active_phase: int = int(os.getenv("ACTIVE_PHASE", "2"))
    render_format: str = os.getenv("RENDER_FORMAT", "webp")
    render_quality: int = int(os.getenv("RENDER_QUALITY", "86"))
    render_max_pages: int = int(os.getenv("RENDER_MAX_PAGES", "4"))
    render_scale: float = float(os.getenv("RENDER_SCALE", "1.0"))
    web_admin_host: str = os.getenv("WEB_ADMIN_HOST", "127.0.0.1")
    web_admin_port: int = int(os.getenv("WEB_ADMIN_PORT", "8088"))
    web_portal_url: str = os.getenv(
        "WEB_PORTAL_URL",
        f"http://{os.getenv('WEB_ADMIN_HOST', '127.0.0.1')}:{os.getenv('WEB_ADMIN_PORT', '8088')}",
    )
    web_admin_secret: str = os.getenv("WEB_ADMIN_SECRET", "dev-secret-change-me")
    web_admin_password: str = os.getenv("WEB_ADMIN_PASSWORD", "admin123")


settings = Settings()
