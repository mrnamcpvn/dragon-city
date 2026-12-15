from __future__ import annotations

import random
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeTimedSerializer

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.alliance_engine import get_alliance_hub_snapshot, record_alliance_action
from bot.engine.arena_rules import get_current_week_info
from bot.engine.breeding_engine import (
    claim_breeding_to_hatchery,
    get_breeding_and_hatchery_state,
    hatch_egg,
    speedup_breeding,
    speedup_hatch,
    start_breeding,
)
from bot.engine.catalog import RARITY_META, calc_stats, load_catalog
from bot.engine.dragon_engine import calc_dragon_power, get_dragon_leaderboards, list_player_dragons
from bot.engine.economy import InsufficientFundsError
from bot.engine.empower_engine import (
    TRADE_FEE_GOLD,
    accept_trade_offer,
    cancel_trade_offer,
    create_trade_offer,
    get_player_orbs,
    list_open_trades,
)
from bot.engine.market_engine import (
    buy_market_listing,
    cancel_market_listing,
    list_dragon_for_sale,
    list_equipment_for_sale,
    list_food_for_sale,
)
from bot.engine.quest_engine import get_quest_hub_state, record_quest_action
from bot.engine.race_engine import (
    enroll_all_players_in_race,
    get_active_race,
    get_race_leaderboard,
    get_race_max_lap,
    get_race_qualify_lap,
    record_race_action,
)
from bot.engine.shop_engine import buy_gem_shop_item
from bot.engine.team_engine import clear_team_slot, get_player_team, set_team_slot
from bot.engine.trade_hub_engine import get_unified_trades_snapshot
from bot.engine.vip_engine import get_monthly_donate_leaderboard, get_player_vip_level, vip_badge
from bot.engine.web_companion_engine import compute_smart_breeding_plan, consume_web_login_code
from bot.engine.world_boss_engine import _vn_day_key
from web.counter_guide import build_counter_guide_context
from web.security import (
    PLAYER_COOKIE,
    PLAYER_CSRF_COOKIE,
    PLAYER_SESSION_TTL_SEC,
    dumps_player_session,
    make_player_csrf_token,
    parse_player_session,
)
from web.wiki_builder import build_wiki_context

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))


def _get_player_user_id(request: Request) -> int | None:
    session = parse_player_session(request)
    return session[0] if session is not None else None


def _set_player_cookie(resp: JSONResponse | RedirectResponse, user_id: int) -> str:
    session_val, csrf_val, _ = dumps_player_session(user_id)
    resp.set_cookie(
        PLAYER_COOKIE,
        session_val,
        httponly=True,
        samesite="lax",
        max_age=PLAYER_SESSION_TTL_SEC,
    )
    resp.set_cookie(
        PLAYER_CSRF_COOKIE,
        csrf_val,
        httponly=False,
        samesite="lax",
        max_age=PLAYER_SESSION_TTL_SEC,
    )
    return csrf_val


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


def _discover_3d_models() -> dict[str, str]:
    """Scan web/static/models/*.glb and map 3-digit species IDs to public static URLs."""
    models_dir = Path(__file__).resolve().parent.parent / "static" / "models"
    found: dict[str, str] = {}
    if not models_dir.is_dir():
        return found
    for glb in sorted(models_dir.glob("*.glb")):
        prefix = glb.stem[:3]
        if prefix.isdigit():
            found.setdefault(prefix, f"/static/models/{glb.name}")
    return found


@router.get("/api/portal/models_3d")
async def api_portal_models_3d() -> dict[str, Any]:
    return {"ok": True, "models": _discover_3d_models()}


@router.get("/api/portal/dragons")
async def api_dragons() -> dict[str, Any]:
    catalog = load_catalog(settings.data_dir, active_phase=4)
    models_3d = _discover_3d_models()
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
                "model_3d": models_3d.get(d.id),
            }
        )
    return {
        "count": len(dragons_out),
        "active_phase": settings.active_phase,
        "models_3d": models_3d,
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
                    "rarity": sp_t.rarity,
                    "rarity_color": RARITY_META[sp_t.rarity]["color"],
                    "sprite": f"/assets/dragons/{sp_t.id}_{sp_t.slug}/lord.webp",
                }
            )
        al_cur = await db.execute("SELECT user_id, alliance_id FROM alliance_members")
        al_map = {int(r["user_id"]): str(r["alliance_id"]) for r in await al_cur.fetchall()}
        for pl in players:
            pl["user_id_str"] = str(pl["user_id"])
            pl["custom_team"] = teams_by_user.get(int(pl["user_id"]), [])
            pl["alliance_id"] = al_map.get(int(pl["user_id"]), "")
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
            max_lap = get_race_max_lap(race)
            race_data = {
                "season_no": int(race["season_no"]),
                "heroic_id": sp.id,
                "heroic_name": sp.name_vi,
                "heroic_sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
                "remaining_sec": max(0, int(race["ends_at"]) - int(time.time())),
                "max_lap": max_lap,
                "qualify_lap": get_race_qualify_lap(max_lap),
                "leaderboard": lb,
            }
        dragon_bxh = await get_dragon_leaderboards(db, catalog, limit=15)
        monthly_donate = await get_monthly_donate_leaderboard(db, limit=15)
        alliance_snap = await get_alliance_hub_snapshot(db, 0)
        acyc = alliance_snap["cycle"]
        atheme = acyc["theme"]
        alliance_out = {
            "cycle_id": str(acyc["cycle_id"]),
            "theme_name": atheme.name_vi if atheme else "Đua Điểm Bang Hội",
            "theme_emoji": atheme.emoji if atheme else "🛡️",
            "ends_in_sec": max(0, int(acyc["ends_at"]) - int(time.time())),
            "factions": [
                {
                    "alliance_id": aid,
                    "name_vi": f["spec"].name_vi,
                    "emoji": f["spec"].emoji,
                    "wins": int(f["wins"]),
                    "member_count": int(f["member_count"]),
                    "total_points": int(f["total_points"]),
                    "tier": int(f["current_tier"].tier) if f["current_tier"] else 0,
                }
                for aid, f in alliance_snap["factions"].items()
            ],
        }
        for lb_item in dragon_bxh.get("top_collectors", []) + dragon_bxh.get("top_teams", []):
            if lb_item.get("user_id") is not None:
                lb_item["user_id_str"] = str(lb_item["user_id"])
        for lb_dr in dragon_bxh.get("top_dragons", []):
            if lb_dr.get("owner_id") is not None:
                lb_dr["owner_id_str"] = str(lb_dr["owner_id"])
            elif lb_dr.get("user_id") is not None:
                lb_dr["owner_id_str"] = str(lb_dr["user_id"])
        if race_data:
            for r_item in race_data.get("leaderboard", []):
                if r_item.get("user_id") is not None:
                    r_item["user_id_str"] = str(r_item["user_id"])
    finally:
        await db.close()

    return {
        "players": players,
        "trades": trades,
        "race": race_data,
        "top_dragons": dragon_bxh["top_dragons"],
        "top_teams": dragon_bxh["top_teams"],
        "top_collectors": dragon_bxh["top_collectors"],
        "monthly_donate": monthly_donate,
        "alliance": alliance_out,
    }


@router.get("/api/portal/player/{target_uid}/profile")
async def api_portal_player_profile(request: Request, target_uid: int) -> JSONResponse:
    """Public read-only player profile card for clickable names across Leaderboards, Alliance, Market & PvP."""
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute(
            "SELECT user_id, username, arena_elo, created_at FROM players WHERE user_id = ?",
            (target_uid,),
        )
        prow = await pcur.fetchone()
        if prow is None:
            return JSONResponse({"ok": False, "error": "Không tìm thấy người chơi này."}, status_code=404)

        dragons = await list_player_dragons(db, catalog, target_uid)
        ranked_dragons = sorted(
            dragons,
            key=lambda d: calc_dragon_power(d["stats"], crit_pct=d.get("crit_pct", 0.0)),
            reverse=True,
        )
        unique_species = len({d["species_id"] for d in dragons})
        shiny_count = sum(1 for d in dragons if d.get("is_shiny"))
        top3_power = sum(calc_dragon_power(d["stats"], crit_pct=d.get("crit_pct", 0.0)) for d in ranked_dragons[:3])

        top_dragons_out = []
        for d in ranked_dragons[:6]:
            sp = catalog.dragons[d["species_id"]]
            top_dragons_out.append(
                {
                    "species_id": sp.id,
                    "name_vi": d.get("nickname") or sp.name_vi,
                    "rarity": sp.rarity,
                    "rarity_color": RARITY_META[sp.rarity]["color"],
                    "level": int(d["level"]),
                    "stars": int(d["stars"]),
                    "is_shiny": bool(d["is_shiny"]),
                    "power": calc_dragon_power(d["stats"], crit_pct=d.get("crit_pct", 0.0)),
                    "atk": int(d["stats"]["atk"]),
                    "hp": int(d["stats"]["hp"]),
                    "spd": int(d["stats"]["spd"]),
                    "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
                    "elements": [
                        {"code": e, "emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi, "color": catalog.elements[e].color}
                        for e in sp.elements
                    ],
                }
            )

        al_cur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (target_uid,))
        al_row = await al_cur.fetchone()
        al_id = str(al_row["alliance_id"]) if al_row else ""
        al_meta = {
            "solar_vanguard": {"name_vi": "Hỏa Diệm Hội", "emoji": "🔥", "color": "#f97316"},
            "frost_legion": {"name_vi": "Băng Nguyệt Hội", "emoji": "❄️", "color": "#38bdf8"},
        }.get(al_id)

        st_cur = await db.execute(
            """
            SELECT
                COUNT(*) AS total_m,
                SUM(CASE WHEN winner_id = ? THEN 1 ELSE 0 END) AS wins_m
            FROM arena_matches
            WHERE (p1_id = ? AND p2_id IS NOT NULL) OR p2_id = ?
            """,
            (target_uid, target_uid, target_uid),
        )
        st_row = await st_cur.fetchone()
        pvp_total = int((st_row["total_m"] if st_row else 0) or 0)
        pvp_wins = int((st_row["wins_m"] if st_row else 0) or 0)
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            "profile": {
                "user_id": int(prow["user_id"]),
                "user_id_str": str(prow["user_id"]),
                "username": prow["username"] or f"Player {target_uid}",
                "arena_elo": int(prow["arena_elo"]),
                "dragon_count": len(dragons),
                "unique_species": unique_species,
                "total_species": len(catalog.dragons),
                "shiny_count": shiny_count,
                "top3_power": int(top3_power),
                "pvp_total": pvp_total,
                "pvp_wins": pvp_wins,
                "pvp_winrate": round((pvp_wins / pvp_total) * 100, 1) if pvp_total > 0 else 0.0,
                "alliance": al_meta,
                "top_dragons": top_dragons_out,
            },
        }
    )


def _dragon_elements_payload(catalog, sp) -> list[dict[str, str]]:
    out = []
    for ec in sp.elements:
        el = catalog.elements.get(ec)
        if el is not None:
            out.append({"code": el.code, "emoji": el.emoji, "name_vi": el.name_vi, "color": el.color})
    return out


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
        "elements": _dragon_elements_payload(catalog, d),
        "is_shiny": random.random() < 0.15,
        "sprite": f"/assets/dragons/{d.id}_{d.slug}/lord.webp",
        "passive_name": catalog.passives[d.passive_id].name_vi if d.passive_id else "",
        "passive_desc": catalog.passives[d.passive_id].description_vi if d.passive_id else "",
    }


@router.get("/portal/auth")
async def portal_magic_auth(request: Request, code: str = ""):
    db = await open_db(_db_path(request))
    try:
        uid = await consume_web_login_code(db, code)
    finally:
        await db.close()
    if uid is None:
        return RedirectResponse(url="/portal?auth_err=expired", status_code=303)
    resp = RedirectResponse(url="/portal?tab=my", status_code=303)
    _set_player_cookie(resp, uid)
    return resp


@router.post("/api/portal/auth/otp")
async def api_portal_otp_login(request: Request) -> JSONResponse:
    body = await request.json()
    code = str(body.get("code", "")).strip()
    db = await open_db(_db_path(request))
    try:
        uid = await consume_web_login_code(db, code)
    finally:
        await db.close()
    if uid is None:
        return JSONResponse({"ok": False, "error": "Mã đăng nhập không hợp lệ hoặc đã hết hạn (hãy gõ /web trong Discord để lấy mã mới)!"}, status_code=401)
    session_val, csrf_val, _ = dumps_player_session(uid)
    resp = JSONResponse({"ok": True, "user_id": uid, "csrf_token": csrf_val})
    resp.set_cookie(
        PLAYER_COOKIE,
        session_val,
        httponly=True,
        samesite="lax",
        max_age=PLAYER_SESSION_TTL_SEC,
    )
    resp.set_cookie(
        PLAYER_CSRF_COOKIE,
        csrf_val,
        httponly=False,
        samesite="lax",
        max_age=PLAYER_SESSION_TTL_SEC,
    )
    return resp


@router.post("/api/portal/auth/logout")
async def api_portal_logout() -> JSONResponse:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(PLAYER_COOKIE)
    resp.delete_cookie(PLAYER_CSRF_COOKIE)
    return resp


@router.get("/api/portal/me")
async def api_portal_me(request: Request) -> JSONResponse:
    session = parse_player_session(request)
    if session is None:
        return JSONResponse({"logged_in": False})
    uid, session_ts = session
    csrf_val = make_player_csrf_token(uid, session_ts)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT * FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return JSONResponse({"logged_in": False})
        p = dict(prow)
        dragons = await list_player_dragons(db, catalog, uid)
        dragons_out = []
        for d in dragons:
            sp = catalog.dragons[str(d["species_id"])]
            rmeta = RARITY_META[sp.rarity]
            dragons_out.append(
                {
                    "dragon_uid": d["dragon_uid"],
                    "species_id": sp.id,
                    "name_vi": d["nickname"] or sp.name_vi,
                    "rarity": sp.rarity,
                    "rarity_color": rmeta["color"],
                    "level": int(d["level"]),
                    "stars": int(d["stars"]),
                    "is_shiny": bool(d["is_shiny"]),
                    "trade_count": int(d.get("trade_count", 0)),
                    "trade_locked": bool(d.get("trade_locked", False)),
                    "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
                    "on_island": d["habitat_id"] is not None,
                }
            )
        team_info = await get_player_team(db, catalog, uid)
        team_slots = {
            str(idx): (team_info["slots"][idx]["dragon_uid"] if team_info["slots"].get(idx) else "")
            for idx in (1, 2, 3)
        }
        plan_catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
        plan = await compute_smart_breeding_plan(db, plan_catalog, uid, limit=30, dragons=dragons)
        bstate = await get_breeding_and_hatchery_state(db, catalog, uid)
        for bs in bstate["breeding_slots"]:
            sp1 = catalog.dragons.get(bs["parent1_species_id"])
            sp2 = catalog.dragons.get(bs["parent2_species_id"])
            el = catalog.elements.get(bs["egg_element"])
            bs["parent1_name"] = sp1.name_vi if sp1 else f"#{bs['parent1_species_id']}"
            bs["parent1_sprite"] = f"/assets/dragons/{sp1.id}_{sp1.slug}/lord.webp" if sp1 else ""
            bs["parent2_name"] = sp2.name_vi if sp2 else f"#{bs['parent2_species_id']}"
            bs["parent2_sprite"] = f"/assets/dragons/{sp2.id}_{sp2.slug}/lord.webp" if sp2 else ""
            bs["egg_sprite"] = f"/assets/eggs/{bs['egg_element'].lower()}.webp"
            bs["egg_element_emoji"] = el.emoji if el else "🥚"
            bs["egg_element_name"] = el.name_vi if el else bs["egg_element"]
            bs["egg_element_color"] = el.color if el else "#f59e0b"
            bs["egg_element_accent"] = el.accent if el else "#fde047"
            bs["is_legendary_hype"] = int(bs["total_sec"]) >= 50_400
        for hs in bstate["hatchery_slots"]:
            el = catalog.elements.get(hs["egg_element"])
            hs["egg_sprite"] = f"/assets/eggs/{hs['egg_element'].lower()}.webp"
            hs["egg_element_emoji"] = el.emoji if el else "🥚"
            hs["egg_element_name"] = el.name_vi if el else hs["egg_element"]
            hs["egg_element_color"] = el.color if el else "#38bdf8"
            hs["egg_element_accent"] = el.accent if el else "#7dd3fc"
        qst = await get_quest_hub_state(db, uid)
        vip_lv = await get_player_vip_level(db, uid)
    finally:
        await db.close()

    resp = JSONResponse(
        {
            "logged_in": True,
            "csrf_token": csrf_val,
            "player": {
                "user_id": int(p["user_id"]),
                "user_id_str": str(p["user_id"]),
                "username": str(p["username"] or f"Player {uid}"),
                "gold": int(p["gold"]),
                "food": int(p["food"]),
                "gems": int(p["gems"]),
                "breed_stones": int(p.get("breed_stones", 0)),
                "arena_elo": int(p["arena_elo"]),
                "pity_breed": int(bstate["pity_breed"]),
                "pity_gacha": int(p["pity_gacha"]),
                "vip_level": vip_lv,
                "vip_badge": vip_badge(vip_lv) if vip_lv > 0 else "",
            },
            "owned_species_ids": sorted({d["species_id"] for d in dragons_out}),
            "dragons": dragons_out,
            "team_slots": team_slots,
            "breeding_plan": plan,
            "breeding_state": bstate,
            "quest_summary": {
                "checked_in_today": qst["checked_in_today"],
                "current_streak": qst["current_streak"],
                "pass_points": qst["pass_points"],
                "pass_max_points": qst["pass_max_points"],
                "total_claimable": qst["total_claimable"],
            },
        }
    )
    if request.cookies.get(PLAYER_CSRF_COOKIE) != csrf_val:
        resp.set_cookie(
            PLAYER_CSRF_COOKIE,
            csrf_val,
            httponly=False,
            samesite="lax",
            max_age=PLAYER_SESSION_TTL_SEC,
        )
    return resp


@router.post("/api/portal/me/team")
async def api_portal_save_team(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Bạn chưa đăng nhập bằng mã /web!"}, status_code=401)
    body = await request.json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        for idx in (1, 2, 3):
            duid = str(body.get(f"slot_{idx}", "")).strip()
            if duid:
                await set_team_slot(db, catalog, uid, idx, duid)
            else:
                await clear_team_slot(db, catalog, uid, idx)
        team_info = await get_player_team(db, catalog, uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            "team_slots": {
                str(idx): (team_info["slots"][idx]["dragon_uid"] if team_info["slots"].get(idx) else "")
                for idx in (1, 2, 3)
            },
        }
    )


@router.post("/api/portal/me/breed")
async def api_portal_start_breed(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Bạn chưa đăng nhập bằng mã `/web`!"}, status_code=401)
    body = await request.json()
    p1_uid = str(body.get("parent1_uid", "")).strip()
    p2_uid = str(body.get("parent2_uid", "")).strip()
    use_stone = bool(body.get("use_breed_stone", False))
    if not p1_uid or not p2_uid:
        return JSONResponse({"ok": False, "error": "Thiếu thông tin cặp rồng bố/mẹ để lai tạo!"}, status_code=400)

    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_db_path(request))
    try:
        res = await start_breeding(db, catalog, uid, p1_uid, p2_uid, use_breed_stone=use_stone)
        await record_race_action(db, uid, "breed_or_hatch", amount=1)
        await record_alliance_action(db, uid, "breed", amount=1)
        await record_quest_action(db, uid, "breed_or_hatch", amount=1)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    dur = int(res["duration_sec"])
    hrs, rem = divmod(dur, 3600)
    mins = rem // 60
    time_txt = f"{hrs} giờ {mins:02d} phút" if hrs else f"{max(1, mins)} phút"
    sp1 = catalog.dragons.get(str(res["parent1_species"]))
    sp2 = catalog.dragons.get(str(res["parent2_species"]))
    p1_name = sp1.name_vi if sp1 else res["parent1_species"]
    p2_name = sp2.name_vi if sp2 else res["parent2_species"]
    msg = (
        f"🔥 BÁO ĐỘNG HUYỀN THOẠI! Đã đưa {p1_name} ❤️ {p2_name} vào Hang Lai #{res['slot_index']} ({time_txt}, -{res['cost_gold']:,} 🪙)!"
        if res["is_legendary_hype"]
        else f"❤️ Đã đưa {p1_name} ❤️ {p2_name} vào Hang Lai #{res['slot_index']} (-{res['cost_gold']:,} 🪙)! Thời gian bí ẩn: {time_txt} (Pity: {res['pity_after']}/10). Vào Discord /aptrung để theo dõi & thu trứng!"
    )
    return JSONResponse(
        {
            "ok": True,
            "slot_id": res["slot_id"],
            "slot_index": res["slot_index"],
            "duration_sec": dur,
            "finish_at": res["finish_at"],
            "is_legendary_hype": bool(res["is_legendary_hype"]),
            "pity_after": int(res["pity_after"]),
            "message": msg,
        }
    )


@router.post("/api/portal/me/breeding/{slot_id}/speedup")
async def api_portal_speedup_breeding(request: Request, slot_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Bạn chưa đăng nhập bằng mã `/web`!"}, status_code=401)
    db = await open_db(_db_path(request))
    try:
        res = await speedup_breeding(db, uid, slot_id)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    spent = int(res.get("gems_spent", 0))
    return JSONResponse(
        {
            "ok": True,
            "gems_spent": spent,
            "message": f"⚡ Đã tăng tốc Hang Lai (-{spent} 💎)! Bấm Thu Trứng Vào Nhà Ấp ngay nhé." if spent else "✨ Trứng đã hoàn tất sẵn rồi!",
        }
    )


@router.post("/api/portal/me/breeding/{slot_id}/claim")
async def api_portal_claim_breeding(request: Request, slot_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Bạn chưa đăng nhập bằng mã `/web`!"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_db_path(request))
    try:
        res = await claim_breeding_to_hatchery(db, catalog, uid, slot_id)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    mins = max(1, int(res["hatch_seconds"]) // 60)
    return JSONResponse(
        {
            "ok": True,
            "hatch_slot_id": res["hatch_slot_id"],
            "hatch_slot_index": res["hatch_slot_index"],
            "hatch_seconds": res["hatch_seconds"],
            "message": f"🥚 Đã chuyển trứng vào Ô Ấp #{res['hatch_slot_index']} (~{mins} phút) & giải phóng 2 rồng bố mẹ!",
        }
    )


@router.post("/api/portal/me/hatchery/{slot_id}/speedup")
async def api_portal_speedup_hatch(request: Request, slot_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Bạn chưa đăng nhập bằng mã `/web`!"}, status_code=401)
    db = await open_db(_db_path(request))
    try:
        res = await speedup_hatch(db, uid, slot_id)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    spent = int(res.get("gems_spent", 0))
    return JSONResponse(
        {
            "ok": True,
            "gems_spent": spent,
            "message": f"⚡ Đã tăng tốc Nhà Ấp (-{spent} 💎)! Bấm Nở Trứng Lấy Rồng ngay!" if spent else "✨ Trứng đã sẵn sàng nở!",
        }
    )


@router.post("/api/portal/me/hatchery/{slot_id}/hatch")
async def api_portal_hatch_egg(request: Request, slot_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Bạn chưa đăng nhập bằng mã `/web`!"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_db_path(request))
    try:
        res = await hatch_egg(db, catalog, uid, slot_id)
        await record_race_action(db, uid, "breed_or_hatch", amount=1)
        await record_alliance_action(db, uid, "hatch", amount=1, rarity=res["rarity"])
        await record_quest_action(db, uid, "breed_or_hatch", amount=1)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    sp = catalog.dragons[res["species_id"]]
    rmeta = RARITY_META[sp.rarity]
    loc_txt = "📦 Đã chuyển vào Kho Rồng (chưa có chuồng trống hợp hệ)" if res["placed_in_storage"] else "🏝️ Đã tự động xếp lên Chuồng trên Đảo!"
    return JSONResponse(
        {
            "ok": True,
            "dragon_uid": res["dragon_uid"],
            "species_id": sp.id,
            "name_vi": sp.name_vi,
            "name_en": sp.name_en,
            "rarity": sp.rarity,
            "rarity_name": rmeta["name_vi"],
            "rarity_color": rmeta["color"],
            "is_shiny": bool(res["is_shiny"]),
            "placed_in_storage": bool(res["placed_in_storage"]),
            "cost_gold": int(res["cost_gold"]),
            "location_text": loc_txt,
            "elements": [
                {"emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi, "color": catalog.elements[e].color}
                for e in sp.elements
            ],
            "sprite_baby": f"/assets/dragons/{sp.id}_{sp.slug}/baby.webp",
            "sprite_lord": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
            "message": f"🐣 Chúc mừng nở ra #{sp.id} {sp.name_vi} ({sp.rarity}){' ✨ SHINY!' if res['is_shiny'] else ''} (-{res['cost_gold']:,} 🪙) — {loc_txt}",
        }
    )


@router.post("/api/portal/me/real_gacha")
async def api_portal_real_gacha(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Hãy đăng nhập bằng mã `/web` để mở Rương Thật!"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_db_path(request))
    try:
        res = await buy_gem_shop_item(db, catalog, uid, "mythic_chest")
        sp = catalog.dragons[str(res["species_id"])]
        rmeta = RARITY_META[sp.rarity]
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            "tier": res.get("gacha_tier", "MYTHIC_ORBS"),
            "id": sp.id,
            "name_vi": sp.name_vi,
            "name_en": sp.name_en,
            "rarity": sp.rarity,
            "rarity_name": rmeta["name_vi"],
            "rarity_color": rmeta["color"],
            "elements": _dragon_elements_payload(catalog, sp),
            "sprite": f"/assets/dragons/{sp.id}_{sp.slug}/lord.webp",
            "summary": res["summary"],
            "gems_after": int(res["new_gems_balance"]),
            "pity_after": int(res.get("pity_after", 0)),
        }
    )


# ==================== PORTAL INTERACTIVE TRADE MARKET (NO REALTIME NOTIF) ====================


@router.get("/api/portal/trades")
async def api_portal_trades(request: Request, include_history: bool = False) -> JSONResponse:
    uid = _get_player_user_id(request)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    active_cat = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_db_path(request))
    my_orbs_list: list[dict[str, Any]] = []
    other_players: list[dict[str, Any]] = []
    try:
        snap = await get_unified_trades_snapshot(db, catalog, include_history=include_history, limit=60)
        if uid is not None:
            raw_orbs = await get_player_orbs(db, uid)
            for sid, amt in raw_orbs.items():
                sp = catalog.dragons.get(str(sid))
                if sp is None or amt <= 0:
                    continue
                rmeta = RARITY_META[sp.rarity]
                my_orbs_list.append(
                    {
                        "species_id": sp.id,
                        "name_vi": sp.name_vi,
                        "rarity": sp.rarity,
                        "rarity_color": rmeta["color"],
                        "amount": int(amt),
                    }
                )
            p_cur = await db.execute(
                "SELECT user_id, username FROM players WHERE user_id != ? ORDER BY arena_elo DESC, user_id ASC LIMIT 40",
                (uid,),
            )
            other_players = [
                {"user_id_str": str(r["user_id"]), "username": str(r["username"] or f"Player {r['user_id']}")}
                for r in await p_cur.fetchall()
            ]
    finally:
        await db.close()
    species_choices = [
        {"species_id": d.id, "name_vi": d.name_vi, "rarity": d.rarity}
        for d in sorted(active_cat.dragons.values(), key=lambda x: x.id)
    ]
    return JSONResponse(
        {
            "ok": True,
            "viewer_user_id": uid,
            "viewer_user_id_str": str(uid) if uid is not None else "",
            "trade_fee_gold": TRADE_FEE_GOLD,
            "my_orbs": my_orbs_list,
            "other_players": other_players,
            "species_choices": species_choices,
            "include_history": bool(include_history),
            **snap,
        }
    )


@router.post("/api/portal/trades/orb/create")
async def api_portal_create_orb_trade(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Hãy đăng nhập bằng mã `/web` để tạo lệnh đổi mảnh!"}, status_code=401)
    body = await request.json()
    give_sid = str(body.get("give_species_id") or "").strip().zfill(3) if body.get("give_species_id") else ""
    want_sid = str(body.get("want_species_id") or "").strip().zfill(3) if body.get("want_species_id") else ""
    raw_target = str(body.get("target_id") or "").strip()
    include_history = bool(body.get("include_history", False))
    try:
        amount = int(body.get("amount") or 0)
        target_id = int(raw_target) if raw_target else None
    except (ValueError, TypeError):
        return JSONResponse({"ok": False, "error": "Số lượng mảnh hoặc ID người nhận không hợp lệ!"}, status_code=400)

    if target_id is not None and target_id == uid:
        return JSONResponse({"ok": False, "error": "Không thể tạo lệnh đổi riêng cho chính mình!"}, status_code=400)

    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await create_trade_offer(db, catalog, uid, give_sid, want_sid, amount, target_id=target_id)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=include_history, limit=60)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    g_sp = catalog.dragons.get(give_sid)
    w_sp = catalog.dragons.get(want_sid)
    return JSONResponse(
        {
            "ok": True,
            "message": f"Đã tạo lệnh đổi #{res['trade_id']}: đưa {amount}x {g_sp.name_vi if g_sp else give_sid} ⇄ nhận {amount}x {w_sp.name_vi if w_sp else want_sid} (phí {TRADE_FEE_GOLD:,} 🪙)!",
            "result": res,
            "snapshot": snap,
        }
    )


@router.post("/api/portal/trades/market/{listing_id}/buy")
async def api_portal_buy_market(request: Request, listing_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Hãy đăng nhập bằng mã `/web` để mua hàng trên Chợ!"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await buy_market_listing(db, catalog, listing_id, uid)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=False, limit=50)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    icon = "💎" if res["price_currency"] == "gems" else "🪙"
    item_desc = (
        f"Rồng #{res['species_id']} {res['name_vi']} Lv.{res['level']} (🔒 Đã Khóa Trade)"
        if res["item_type"] == "DRAGON"
        else f"{res['food_amount']:,} 🍖 Trái Cây"
    )
    return JSONResponse(
        {
            "ok": True,
            "message": f"Mua thành công #{listing_id} ({item_desc}) với giá {res['price_amount']:,} {icon}!",
            "result": res,
            "snapshot": snap,
        }
    )


@router.post("/api/portal/trades/market/{listing_id}/cancel")
async def api_portal_cancel_market(request: Request, listing_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Bạn chưa đăng nhập bằng mã `/web`!"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await cancel_market_listing(db, listing_id, uid)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=False, limit=50)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    refund = f" (đã hoàn {res['refunded_food']:,} 🍖)" if res["refunded_food"] > 0 else ""
    return JSONResponse(
        {
            "ok": True,
            "message": f"Đã hủy tin rao #{listing_id}{refund}.",
            "result": res,
            "snapshot": snap,
        }
    )


@router.post("/api/portal/trades/market/sell_dragon")
async def api_portal_sell_dragon(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Hãy đăng nhập bằng mã `/web` để đăng bán rồng!"}, status_code=401)
    body = await request.json()
    duid = str(body.get("dragon_uid") or "").strip()
    curr = str(body.get("currency") or "gold").strip()
    try:
        price = int(body.get("price") or 0)
    except (ValueError, TypeError):
        return JSONResponse({"ok": False, "error": "Giá bán không hợp lệ!"}, status_code=400)
    if not duid:
        return JSONResponse({"ok": False, "error": "Vui lòng chọn con rồng cần đăng bán!"}, status_code=400)

    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await list_dragon_for_sale(db, catalog, uid, duid, curr, price)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=False, limit=50)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    icon = "💎" if res["price_currency"] == "gems" else "🪙"
    return JSONResponse(
        {
            "ok": True,
            "message": f"Đã treo bán Rồng #{res['species_id']} {res['name_vi']} Lv.{res['level']} giá {res['price_amount']:,} {icon} (phí đăng {res['listing_fee_gold']:,} 🪙 • Mã #{res['listing_id']})!",
            "result": res,
            "snapshot": snap,
        }
    )


@router.post("/api/portal/trades/market/sell_equipment")
async def api_portal_sell_equipment(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Hãy đăng nhập bằng mã `/web` để đăng bán trang bị!"}, status_code=401)
    body = await request.json()
    eq_uid = str(body.get("equip_uid") or "").strip()
    curr = str(body.get("currency") or "gold").strip()
    try:
        price = int(body.get("price") or 0)
    except (ValueError, TypeError):
        return JSONResponse({"ok": False, "error": "Giá bán không hợp lệ!"}, status_code=400)
    if not eq_uid:
        return JSONResponse({"ok": False, "error": "Vui lòng chọn trang bị cần đăng bán!"}, status_code=400)

    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await list_equipment_for_sale(db, uid, eq_uid, curr, price)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=False, limit=50)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    icon = "💎" if res["price_currency"] == "gems" else "🪙"
    return JSONResponse(
        {
            "ok": True,
            "message": f"Đã treo bán {res['equipment']['title_vi']} giá {res['price_amount']:,} {icon} (phí đăng {res['listing_fee_gold']:,} 🪙 • Mã #{res['listing_id']})!",
            "result": res,
            "snapshot": snap,
        }
    )


@router.post("/api/portal/trades/market/sell_food")
async def api_portal_sell_food(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Hãy đăng nhập bằng mã `/web` để đăng bán Trái Cây!"}, status_code=401)
    body = await request.json()
    curr = str(body.get("currency") or "gold").strip()
    try:
        food_amt = int(body.get("food_amount") or 0)
        price = int(body.get("price") or 0)
    except (ValueError, TypeError):
        return JSONResponse({"ok": False, "error": "Số lượng hoặc giá bán không hợp lệ!"}, status_code=400)

    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await list_food_for_sale(db, uid, food_amt, curr, price)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=False, limit=50)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    icon = "💎" if res["price_currency"] == "gems" else "🪙"
    return JSONResponse(
        {
            "ok": True,
            "message": f"Đã treo bán {res['food_amount']:,} 🍖 giá {res['price_amount']:,} {icon} (phí đăng {res['listing_fee_gold']:,} 🪙 • Mã #{res['listing_id']})!",
            "result": res,
            "snapshot": snap,
        }
    )


@router.post("/api/portal/trades/orb/{trade_id}/accept")
async def api_portal_accept_orb(request: Request, trade_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Hãy đăng nhập bằng mã `/web` để khớp lệnh đổi mảnh!"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await accept_trade_offer(db, trade_id, uid)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=False, limit=50)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    g_sp = catalog.dragons.get(res["give_species_id"])
    w_sp = catalog.dragons.get(res["want_species_id"])
    tax_note = f" (thuế sàn {res['acceptor_tax']} mảnh)" if res.get("acceptor_tax", 0) > 0 else ""
    return JSONResponse(
        {
            "ok": True,
            "message": f"Khớp lệnh #{trade_id} với {res['proposer_name']} thành công: nhận {res['acceptor_net']}/{res['amount']}x {g_sp.name_vi if g_sp else res['give_species_id']}{tax_note} (đưa {res['amount']}x {w_sp.name_vi if w_sp else res['want_species_id']})!",
            "result": res,
            "snapshot": snap,
        }
    )


@router.post("/api/portal/trades/orb/{trade_id}/cancel")
async def api_portal_cancel_orb(request: Request, trade_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return JSONResponse({"ok": False, "error": "Bạn chưa đăng nhập bằng mã `/web`!"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await cancel_trade_offer(db, trade_id, uid)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=False, limit=50)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    sp = catalog.dragons.get(res["refunded_species_id"])
    return JSONResponse(
        {
            "ok": True,
            "message": f"Đã hủy lệnh đổi mảnh #{trade_id} (hoàn {res['refunded_amount']}x {sp.name_vi if sp else res['refunded_species_id']}).",
            "result": res,
            "snapshot": snap,
        }
    )
