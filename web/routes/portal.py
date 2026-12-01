from __future__ import annotations

import random
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.arena_rules import get_current_week_info
from bot.engine.catalog import RARITY_META, calc_stats, load_catalog
from bot.engine.dragon_engine import get_dragon_leaderboards
from bot.engine.empower_engine import list_open_trades
from bot.engine.race_engine import enroll_all_players_in_race, get_active_race, get_race_leaderboard
from bot.engine.world_boss_engine import _vn_day_key
from web.counter_guide import build_counter_guide_context
from web.wiki_builder import build_wiki_context

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))


def _db_path(request: Request) -> Path:
    return Path(getattr(request.app.state, "db_path", settings.database_path))


@router.get("/", response_class=HTMLResponse)
@router.get("/portal", response_class=HTMLResponse)
async def portal_home(request: Request) -> HTMLResponse:
    # Load full 4-phase Dragon Book (120 dragons) so players can preview upcoming Seasons too!
    catalog = load_catalog(settings.data_dir, active_phase=4)
    week_id, rule = get_current_week_info()
    today_boss = None
    db = await open_db(_db_path(request))
    try:
        wb_cur = await db.execute(
            "SELECT * FROM world_bosses WHERE day_key = ? LIMIT 1",
            (_vn_day_key(int(time.time())),),
        )
        wb_row = await wb_cur.fetchone()
        today_boss = dict(wb_row) if wb_row is not None else None
    finally:
        await db.close()
    counter_ctx = build_counter_guide_context(catalog, today_boss=today_boss)
    return templates.TemplateResponse(
        request,
        "portal.html",
        {
            "total_dragons": len(catalog.dragons),
            "active_phase": settings.active_phase,
            "week_id": week_id,
            "rule_name": rule.name_vi,
            "rule_desc": rule.description_vi,
            "counter": counter_ctx,
        },
    )


@router.get("/wiki", response_class=HTMLResponse)
async def wiki_page(request: Request) -> HTMLResponse:
    catalog = load_catalog(settings.data_dir, active_phase=4)
    wiki_ctx = build_wiki_context(catalog)
    return templates.TemplateResponse(request, "wiki.html", {"wiki": wiki_ctx})


@router.get("/api/portal/dragons")
async def api_dragons() -> dict[str, Any]:
    catalog = load_catalog(settings.data_dir, active_phase=4)
    dragons_out = []
    for did in sorted(catalog.dragons.keys()):
        d = catalog.dragons[did]
        rmeta = RARITY_META[d.rarity]
        skills = []
        for sk_id in d.skills:
            sk = catalog.skills[sk_id]
            el = catalog.elements[sk.element]
            skills.append(
                {
                    "id": sk.id,
                    "name_vi": sk.name_vi,
                    "power": sk.power,
                    "cooldown": sk.cooldown,
                    "element_emoji": el.emoji,
                    "element_color": el.color,
                    "description_vi": sk.description_vi,
                    "is_signature": sk.id.startswith("SIG_"),
                }
            )
        passive = catalog.passives[d.passive_id].model_dump() if d.passive_id else None
        stats_5s = calc_stats(d, 40, 5)
        dragons_out.append(
            {
                "id": d.id,
                "slug": d.slug,
                "name_vi": d.name_vi,
                "name_en": d.name_en,
                "phase": d.phase,
                "rarity": d.rarity,
                "rarity_name": rmeta["name_vi"],
                "rarity_color": rmeta["color"],
                "rarity_border": rmeta["border"],
                "elements": [
                    {
                        "code": e,
                        "name_vi": catalog.elements[e].name_vi,
                        "emoji": catalog.elements[e].emoji,
                        "color": catalog.elements[e].color,
                    }
                    for e in d.elements
                ],
                "stats_lv40": d.stats_lv40.model_dump(),
                "stats_lv40_5s": stats_5s,
                "gold_per_min": d.gold_per_min_lv40,
                "hatch_hours": round(d.hatch_seconds / 3600, 2),
                "skills": skills,
                "passive": passive,
                "palette": d.palette,
                "sprites": {
                    "baby": f"/assets/dragons/{d.id}_{d.slug}/baby.webp",
                    "warrior": f"/assets/dragons/{d.id}_{d.slug}/warrior.webp",
                    "lord": f"/assets/dragons/{d.id}_{d.slug}/lord.webp",
                },
            }
        )
    return {
        "count": len(dragons_out),
        "active_phase": settings.active_phase,
        "elements": [el.model_dump() for el in catalog.elements.values()],
        "dragons": dragons_out,
    }


@router.get("/api/portal/live")
async def api_live_state(request: Request) -> dict[str, Any]:
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        p_cur = await db.execute(
            """
            SELECT p.user_id, p.username, p.arena_elo, p.gold, p.gems,
                   (SELECT COUNT(*) FROM player_dragons d WHERE d.user_id = p.user_id) AS dragon_count
            FROM players p ORDER BY p.arena_elo DESC LIMIT 13
            """
        )
        players = [dict(r) for r in await p_cur.fetchall()]
        team_cur = await db.execute(
            """
            SELECT t.user_id, t.slot_index, d.species_id, d.nickname, d.level
            FROM player_arena_teams t
            JOIN player_dragons d ON d.dragon_uid = t.dragon_uid
            ORDER BY t.user_id ASC, t.slot_index ASC
            """
        )
        teams_by_user: dict[int, list[dict[str, Any]]] = {}
        for tr in await team_cur.fetchall():
            sp_t = catalog.dragons.get(str(tr["species_id"]))
            if sp_t is None:
                continue
            teams_by_user.setdefault(int(tr["user_id"]), []).append(
                {
                    "slot": int(tr["slot_index"]),
                    "species_id": sp_t.id,
                    "name_vi": tr["nickname"] or sp_t.name_vi,
                    "level": int(tr["level"]),
                }
            )
        for pl in players:
            pl["custom_team"] = teams_by_user.get(int(pl["user_id"]), [])
        trades = await list_open_trades(db)
        for t in trades:
            t["give_name"] = catalog.dragons[t["give_species_id"]].name_vi
            t["want_name"] = catalog.dragons[t["want_species_id"]].name_vi

        race = await get_active_race(db)
        race_data = None
        if race is not None:
            await enroll_all_players_in_race(db, int(race["race_id"]))
            lb = await get_race_leaderboard(db, int(race["race_id"]))
            sp = catalog.dragons[str(race["heroic_species_id"])]
            race_data = {
                "season_no": int(race["season_no"]),
                "heroic_id": sp.id,
                "heroic_name": sp.name_vi,
                "heroic_sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
                "remaining_sec": max(0, int(race["ends_at"]) - int(time.time())),
                "leaderboard": lb,
            }
        dragon_bxh = await get_dragon_leaderboards(db, catalog, limit=15)
    finally:
        await db.close()

    return {
        "players": players,
        "trades": trades,
        "race": race_data,
        "top_dragons": dragon_bxh["top_dragons"],
        "top_teams": dragon_bxh["top_teams"],
        "top_collectors": dragon_bxh["top_collectors"],
    }


@router.post("/api/portal/demo_gacha")
async def api_demo_gacha() -> dict[str, Any]:
    """Read-only Mythic Chest simulator for interactive web stage animation (zero DB mutation)."""
    catalog = load_catalog(settings.data_dir, active_phase=4)
    roll = random.random()
    if roll < 0.22:
        pool = [d for d in catalog.dragons.values() if d.rarity == "H"]
        tier = "HEROIC"
    elif roll < 0.55:
        pool = [d for d in catalog.dragons.values() if d.rarity == "M"]
        tier = "MYTHIC"
    else:
        pool = [d for d in catalog.dragons.values() if d.rarity == "L"]
        tier = "LEGENDARY"
    d = random.choice(pool)
    rmeta = RARITY_META[d.rarity]
    return {
        "tier": tier,
        "id": d.id,
        "name_vi": d.name_vi,
        "name_en": d.name_en,
        "rarity": d.rarity,
        "rarity_name": rmeta["name_vi"],
        "rarity_color": rmeta["color"],
        "is_shiny": random.random() < 0.15,
        "sprite": f"/assets/dragons/{d.id}_{d.slug}/lord.webp",
        "passive_name": catalog.passives[d.passive_id].name_vi if d.passive_id else "",
        "passive_desc": catalog.passives[d.passive_id].description_vi if d.passive_id else "",
    }
