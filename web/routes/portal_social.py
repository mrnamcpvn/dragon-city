from __future__ import annotations

from dataclasses import asdict
import json
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.alliance_engine import (
    MIN_PERSONAL_POINTS_FOR_CHEST,
    claim_alliance_chest,
    format_chest_tier_summary,
    get_alliance_hub_snapshot,
    join_or_switch_alliance,
)
from bot.engine.economy import InsufficientFundsError
from bot.engine.expedition_engine import (
    DURATION_META,
    EXPEDITION_ZONES,
    ZONE_ORDER,
    claim_expedition,
    get_expedition_hub,
    pick_best_expedition_dragons,
    start_expedition,
)
from bot.engine.catalog import load_catalog
from bot.engine.quest_engine import (
    claim_all_quests_and_pass,
    claim_daily_checkin,
    format_reward_summary,
    get_quest_hub_state,
    record_quest_action,
)
from bot.engine.race_engine import (
    NODES_PER_LAP,
    calc_node_skip_gems,
    compute_pool_status,
    enroll_all_players_in_race,
    get_active_race,
    get_node_spec,
    get_race_leaderboard,
    get_race_max_lap,
    get_race_milestone_lap,
    get_race_qualify_lap,
    skip_race_node_with_gems,
)
from bot.engine.raid_engine import (
    SHIELD_PACKAGES,
    attempt_farm_raid,
    buy_farm_shield,
    get_raid_hub_state,
)
from web.routes.portal import _db_path, _get_player_user_id

router = APIRouter()


def _unauth_json() -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": "Bạn chưa đăng nhập! Hãy gõ /web trong Discord để lấy mã đăng nhập."},
        status_code=401,
    )


def _sprite_url(species_id: str, slug: str, stage: str = "lord") -> str:
    return f"/assets/dragons/{species_id}_{slug}/{stage}.webp"


# ==================== 1. UNIFIED SOCIAL & EVENTS SNAPSHOT ====================


@router.get("/api/portal/me/social")
async def api_portal_social_hub(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()

    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute(
            "SELECT user_id, username, gold, food, gems FROM players WHERE user_id = ?",
            (uid,),
        )
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        p = dict(prow)

        # 1. Alliance snapshot (serialized cleanly from dataclasses)
        al = await get_alliance_hub_snapshot(db, uid, now=ts)
        cyc = al["cycle"]
        factions_out = []
        for aid, fdata in al["factions"].items():
            spec = fdata["spec"]
            ct = fdata["current_tier"]
            nt = fdata["next_tier"]
            factions_out.append(
                {
                    "alliance_id": aid,
                    "name_vi": spec.name_vi,
                    "emoji": spec.emoji,
                    "motto_vi": spec.motto_vi,
                    "wins": fdata["wins"],
                    "member_count": fdata["member_count"],
                    "total_points": fdata["total_points"],
                    "members": fdata["members"],
                    "current_tier": asdict(ct) if ct else None,
                    "current_tier_summary": format_chest_tier_summary(ct) if ct else "Chưa mở rương",
                    "next_tier": asdict(nt) if nt else None,
                    "is_mine": aid == al["my_alliance_id"],
                }
            )
        cl_cyc = al["claimable_cycle"]
        claimable_out = None
        if cl_cyc:
            claimable_out = {
                "cycle_id": cl_cyc["cycle_id"],
                "alliance_id": cl_cyc["alliance_id"],
                "personal_points": cl_cyc["personal_points"],
                "alliance_total": cl_cyc["alliance_total"],
                "won_rivalry": cl_cyc["won_rivalry"],
                "is_mvp": cl_cyc["is_mvp"],
                "tier_summary": format_chest_tier_summary(cl_cyc["tier"], include_victory=cl_cyc["won_rivalry"]) if cl_cyc["tier"] else "",
            }

        # 2. Heroic Race snapshot
        race = await get_active_race(db)
        race_out = None
        if race is not None:
            rid = int(race["race_id"])
            max_lap = get_race_max_lap(race)
            qualify_lap = get_race_qualify_lap(max_lap)
            milestone_lap = get_race_milestone_lap(max_lap)
            await enroll_all_players_in_race(db, rid, now=ts)
            lb = await get_race_leaderboard(db, rid)
            me_cur = await db.execute(
                "SELECT * FROM race_progress WHERE race_id = ? AND user_id = ?",
                (rid, uid),
            )
            me_r = await me_cur.fetchone()
            sp = catalog.dragons[str(race["heroic_species_id"])]
            my_prog = None
            if me_r:
                lap = int(me_r["lap"])
                node = int(me_r["node"])
                finished = me_r["finished_at"] is not None
                spec = get_node_spec(min(lap, max_lap), min(node, NODES_PER_LAP), max_lap=max_lap)
                prog_data = json.loads(me_r["task_progress_json"] or "{}")
                cur_cnt = int(prog_data.get("count", 0))
                avail, _, next_regen_in = compute_pool_status(spec, str(me_r["pool_json"]), ts)
                my_prog = {
                    "lap": lap,
                    "node": node,
                    "finished": finished,
                    "current_count": cur_cnt,
                    "target_count": int(spec["target"]),
                    "task_title": spec["label_vi"],
                    "pool_avail": int(avail),
                    "pool_cap": int(spec["pool_max"]),
                    "next_regen_sec": int(next_regen_in),
                    "skip_gems": calc_node_skip_gems(spec, cur_cnt) if not finished else 0,
                }
            race_out = {
                "season_no": int(race["season_no"]),
                "heroic_id": sp.id,
                "heroic_name": sp.name_vi,
                "heroic_sprite": _sprite_url(sp.id, sp.slug, "lord"),
                "remaining_sec": max(0, int(race["ends_at"]) - ts),
                "max_lap": max_lap,
                "qualify_lap": qualify_lap,
                "milestone_lap": milestone_lap,
                "nodes_per_lap": NODES_PER_LAP,
                "my_progress": my_prog,
                "leaderboard": lb,
            }

        # 3. Quests & Dragon Pass
        qst = await get_quest_hub_state(db, uid, now=ts)

        # 4. Expeditions
        exp = await get_expedition_hub(db, catalog, uid, now=ts)
        zones_out = [
            {
                "zone_id": zid,
                "name_vi": EXPEDITION_ZONES[zid].name_vi,
                "emoji": EXPEDITION_ZONES[zid].emoji,
                "description_vi": EXPEDITION_ZONES[zid].description_vi,
                "favored_elements": [
                    {"emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi}
                    for e in EXPEDITION_ZONES[zid].favored_elements
                ],
                "base_gold": EXPEDITION_ZONES[zid].base_gold,
                "base_food": EXPEDITION_ZONES[zid].base_food,
            }
            for zid in ZONE_ORDER
        ]

        # 5. Farm Raid Radar
        raid = await get_raid_hub_state(db, catalog, uid, now=ts)
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            "player": {
                "user_id": int(p["user_id"]),
                "user_id_str": str(p["user_id"]),
                "username": p["username"] or f"Player {uid}",
                "gold": int(p["gold"]),
                "food": int(p["food"]),
                "gems": int(p["gems"]),
            },
            "alliance": {
                "cycle_id": cyc["cycle_id"],
                "theme_name": cyc["theme"].name_vi,
                "theme_emoji": cyc["theme"].emoji,
                "theme_desc": str(cyc["theme"].rule_vi).replace("**", "").replace("`", ""),
                "remaining_sec": max(0, int(cyc["ends_at"]) - ts),
                "min_personal_points": MIN_PERSONAL_POINTS_FOR_CHEST,
                "my_alliance_id": al["my_alliance_id"],
                "factions": factions_out,
                "claimable_cycle": claimable_out,
            },
            "race": race_out,
            "quests": qst,
            "expeditions": {
                **exp,
                "zones": zones_out,
                "durations": [{"hours": h, **meta} for h, meta in DURATION_META.items()],
            },
            "raid": {
                **raid,
                "shield_packages": [{"package_id": k, **v} for k, v in SHIELD_PACKAGES.items()],
            },
        }
    )


# ==================== 2. ALLIANCE ACTIONS ====================


@router.post("/api/portal/me/alliance/join")
async def api_portal_alliance_join(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    aid = str(body.get("alliance_id", "")).strip()
    db = await open_db(_db_path(request))
    try:
        res = await join_or_switch_alliance(db, uid, aid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse({"ok": True, **res, "message": f"🛡️ Đã gia nhập {res['name_vi']}!"})


@router.post("/api/portal/me/alliance/claim")
async def api_portal_alliance_claim(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    cid = str(body.get("cycle_id", "")).strip()
    db = await open_db(_db_path(request))
    try:
        res = await claim_alliance_chest(db, uid, cid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🏆 Đã mở Rương Bang {res['alliance_name']}: +{res['gold_reward']:,} 🪙 • +{res['food_reward']:,} 🍖!",
        }
    )


# ==================== 3. HEROIC RACE SKIP ====================


@router.post("/api/portal/me/race/skip")
async def api_portal_race_skip(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await skip_race_node_with_gems(db, uid)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"⚡ Đã nhảy chặng thành công (-{res['gems_spent']} 💎)! Tiến độ mới: Vòng {res['lap']} Chặng {res['node']}.",
        }
    )


# ==================== 4. QUESTS & DAILY CHECK-IN ====================


@router.post("/api/portal/me/quests/checkin")
async def api_portal_quests_checkin(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await claim_daily_checkin(db, uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    summary = format_reward_summary(
        gold=res["gold"],
        food=res["food"],
        breed_stones=res["breed_stones"],
        golden_nets=res["golden_nets"],
        joker_orbs={res["joker_rarity"]: res["joker_amount"]} if res.get("joker_rarity") and res.get("joker_amount") else None,
        perks={res["perk_type"]: res["perk_amount"]} if res.get("perk_type") and res.get("perk_amount") else None,
        pass_xp=res["pass_xp"],
    )
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"📅 Điểm danh Ngày {res['streak_day']}/7 thành công! {summary}",
        }
    )


@router.post("/api/portal/me/quests/claim_all")
async def api_portal_quests_claim_all(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await claim_all_quests_and_pass(db, uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🎁 Nhận {res['quests_claimed']} Nhiệm Vụ + {res['pass_tiers_claimed']} mốc Pass: {res['summary']}!",
        }
    )


# ==================== 5. EXPEDITIONS ====================


@router.post("/api/portal/me/expeditions/start")
async def api_portal_expedition_start(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    zone_id = str(body.get("zone_id", "")).strip()
    duration_h = int(body.get("duration_h", 4))
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        picks = await pick_best_expedition_dragons(db, catalog, uid, zone_id, limit=3)
        if not picks:
            return JSONResponse({"ok": False, "error": "Không có rồng rảnh để cử đi Thám Hiểm!"}, status_code=400)
        res = await start_expedition(db, catalog, uid, zone_id, duration_h, [d["dragon_uid"] for d in picks])
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🧭 Đã cử {len(picks)} rồng đi {res['zone_name']} ({duration_h}h • Bonus +{res['bonus_pct']}%)!",
        }
    )


@router.post("/api/portal/me/expeditions/claim")
async def api_portal_expedition_claim(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
    mid_raw = body.get("mission_id") if isinstance(body, dict) else None
    mid = int(mid_raw) if mid_raw not in (None, "", 0) else None
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        results = await claim_expedition(db, catalog, uid, mission_id=mid)
        if results:
            await record_quest_action(db, uid, "claim_expedition", amount=len(results))
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    tot_g = sum(r["gold_gained"] for r in results)
    tot_f = sum(r["food_gained"] for r in results)
    tot_o = sum(r["orb_amount"] for r in results)
    return JSONResponse(
        {
            "ok": True,
            "results": results,
            "message": f"🎒 Thu hoạch {len(results)} chuyến Thám Hiểm: +{tot_g:,} 🪙 • +{tot_f:,} 🍖" + (f" • +{tot_o} Mảnh" if tot_o else "") + "!",
        }
    )


# ==================== 6. FARM RAID RADAR ====================


@router.post("/api/portal/me/raid/attack")
async def api_portal_raid_attack(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    raw_tid = str(body.get("target_id") or "").strip()
    if not raw_tid.isdigit():
        return JSONResponse({"ok": False, "error": "ID mục tiêu không hợp lệ!"}, status_code=400)
    target_id = int(raw_tid)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await attempt_farm_raid(db, catalog, uid, target_id)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    if res["outcome"] == "SUCCESS":
        msg = f"🥷 Trộm thành công vườn {res['target_name']}: +{res['food_stolen']:,} 🍖!"
    else:
        msg = f"🚨 Bị {res['guard_dragon_name']} bắt quả tang! Mất {res['penalty_gold']:,} 🪙 bồi thường!"
    return JSONResponse({"ok": True, **res, "message": msg})


@router.post("/api/portal/me/raid/shield")
async def api_portal_raid_shield(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await buy_farm_shield(db, uid, package_id="shield_8h")
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse({"ok": True, **res, "message": f"🛡️ Đã kích hoạt {res['name_vi']} (-{res['cost']} 💎)!"})
