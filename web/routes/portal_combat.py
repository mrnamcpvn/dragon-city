from __future__ import annotations

import random
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.alliance_engine import record_alliance_action
from bot.engine.arena_rules import RULES_BY_ID, get_current_week_info
from bot.engine.battle_engine import (
    ARENA_REFILL_GEMS,
    BattleState,
    CombatUnit,
    choose_ai_action,
    consume_arena_energy,
    create_battle,
    execute_battle_turn,
    get_arena_energy,
    refill_arena_energy_with_gems,
    settle_arena_match,
)
from bot.engine.catalog import RARITY_META, load_catalog
from bot.engine.dungeon_engine import (
    build_dungeon_battle,
    claim_dungeon_stage_victory,
    get_dungeon_overview,
)
from bot.engine.economy import InsufficientFundsError
from bot.engine.perk_rank_engine import record_dragon_kills
from bot.engine.quest_engine import record_quest_action
from bot.engine.race_engine import record_race_action
from bot.engine.roguelike_engine import (
    RELIC_SPECS,
    fight_roguelike_floor_auto,
    get_roguelike_leaderboard,
    get_roguelike_state,
    pick_roguelike_relic,
    start_roguelike_run,
)
from bot.engine.team_engine import auto_fill_team_for_rule, resolve_battle_team
from bot.engine.world_boss_engine import (
    attack_world_boss,
    claim_world_boss_clear_reward,
    get_world_boss_snapshot,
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


def _serialize_unit_meta(catalog, u: CombatUnit) -> dict[str, Any]:
    sp = catalog.dragons[u.species_id]
    return {
        "uid": u.uid,
        "species_id": u.species_id,
        "name_vi": u.name_vi,
        "rarity": u.rarity,
        "rarity_color": RARITY_META[u.rarity]["color"],
        "level": u.level,
        "stars": u.stars,
        "is_shiny": u.is_shiny,
        "max_hp": u.max_hp,
        "hp": max(0, u.hp),
        "atk": u.atk,
        "spd": u.spd,
        "titan_shield": bool(u.titan_shield_active),
        "sprite": _sprite_url(sp.id, sp.slug, "lord"),
        "elements": [
            {"emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi, "color": catalog.elements[e].color}
            for e in u.elements
        ],
    }


def _snapshot_side(team: list[CombatUnit]) -> list[dict[str, Any]]:
    return [
        {
            "hp": max(0, int(u.hp)),
            "max_hp": int(u.max_hp),
            "alive": u.alive,
            "titan_shield": bool(u.titan_shield_active),
        }
        for u in team
    ]


def _run_battle_with_replay(catalog, state: BattleState, rng: random.Random | None = None) -> dict[str, Any]:
    """Run turn-by-turn auto battle while recording per-turn HP/shield/log frames for Web Replay."""
    rand = rng or random.Random()
    initial_p1 = [_serialize_unit_meta(catalog, u) for u in state.p1_team]
    initial_p2 = [_serialize_unit_meta(catalog, u) for u in state.p2_team]
    frames: list[dict[str, Any]] = []
    prev_log_len = len(state.logs)

    while state.winner_side is None:
        execute_battle_turn(
            catalog, state, choose_ai_action(catalog, state, 1), choose_ai_action(catalog, state, 2), rng=rand
        )
        new_logs = [ln.replace("**", "") for ln in state.logs[prev_log_len:]]
        prev_log_len = len(state.logs)
        frames.append(
            {
                "turn": len(frames) + 1,
                "p1_active": int(state.p1_active),
                "p2_active": int(state.p2_active),
                "p1": _snapshot_side(state.p1_team),
                "p2": _snapshot_side(state.p2_team),
                "logs": new_logs,
            }
        )

    return {
        "match_id": state.match_id,
        "p1_name": state.p1_name,
        "p2_name": state.p2_name,
        "winner_side": state.winner_side,
        "turns": len(frames),
        "p1_team": initial_p1,
        "p2_team": initial_p2,
        "frames": frames,
        "logs": [ln.replace("**", "") for ln in state.logs],
    }


def _serialize_existing_battle_replay(catalog, state: BattleState, init_hp_override: list[int] | None = None) -> dict[str, Any]:
    """Build replay payload from an already-completed BattleState (e.g., Roguelike / World Boss)."""
    p1_meta = [_serialize_unit_meta(catalog, u) for u in state.p1_team]
    p2_meta = [_serialize_unit_meta(catalog, u) for u in state.p2_team]
    # Note initial HP = max_hp (or remaining hp override) so animation runs cleanly from start -> finish state
    for i, m in enumerate(p1_meta):
        if init_hp_override and i < len(init_hp_override):
            m["hp"] = int(init_hp_override[i])
        else:
            m["hp"] = m["max_hp"]

    p2_final = _snapshot_side(state.p2_team)
    p1_final = _snapshot_side(state.p1_team)
    clean_logs = [ln.replace("**", "") for ln in state.logs]
    frames = [
        {
            "turn": 1,
            "p1_active": int(state.p1_active),
            "p2_active": int(state.p2_active),
            "p1": p1_final,
            "p2": p2_final,
            "logs": clean_logs,
        }
    ]
    return {
        "match_id": state.match_id,
        "p1_name": state.p1_name,
        "p2_name": state.p2_name,
        "winner_side": state.winner_side,
        "turns": int(state.turn),
        "p1_team": p1_meta,
        "p2_team": p2_meta,
        "frames": frames,
        "logs": clean_logs,
    }


def _generate_bot_opponent(catalog, avg_level: int, rule) -> list[dict[str, Any]]:
    pool = [
        sp
        for sp in catalog.dragons.values()
        if sp.rarity not in rule.banned_rarities
        and not any(el in rule.banned_elements for el in sp.elements)
        and sp.rarity in ("C", "R", "VR", "E")
    ]
    picks = random.sample(pool, k=min(3, len(pool)))
    return [
        {"species_id": sp.id, "level": max(1, min(40, avg_level + random.randint(-2, 2))), "stars": 0}
        for sp in picks
    ]


# ==================== 1. UNIFIED COMBAT HUB SNAPSHOT ====================


@router.get("/api/portal/me/combat")
async def api_portal_combat_hub(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()

    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    week_id, rule = get_current_week_info(ts)

    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute(
            "SELECT user_id, username, arena_elo, gold, food, gems FROM players WHERE user_id = ?",
            (uid,),
        )
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        p = dict(prow)

        # Arena energy + team validity + opponents list
        energy = await get_arena_energy(db, uid, now=ts)
        team_res = await resolve_battle_team(db, catalog, uid, rule, for_defense=False)
        opp_cur = await db.execute(
            "SELECT user_id, username, arena_elo FROM players WHERE user_id != ? ORDER BY arena_elo DESC LIMIT 13",
            (uid,),
        )
        opponents = [
            {
                "user_id": int(r["user_id"]),
                "user_id_str": str(r["user_id"]),
                "username": r["username"] or f"Player {r['user_id']}",
                "arena_elo": int(r["arena_elo"]),
            }
            for r in await opp_cur.fetchall()
        ]

        # Dungeons overview (serialized cleanly)
        dg = await get_dungeon_overview(db, uid, now=ts)
        wings_out = []
        for w in dg["wings"]:
            nxt = w["next_stage"]
            nxt_out = None
            if nxt is not None:
                enemies_out = []
                for sid, lv, st in nxt.enemies:
                    sp = catalog.dragons[sid]
                    enemies_out.append(
                        {
                            "species_id": sid,
                            "name_vi": sp.name_vi,
                            "rarity": sp.rarity,
                            "rarity_color": RARITY_META[sp.rarity]["color"],
                            "level": int(lv),
                            "stars": int(st),
                            "sprite": _sprite_url(sp.id, sp.slug, "lord"),
                        }
                    )
                orb_sp = catalog.dragons.get(nxt.orb_species_id) if nxt.orb_species_id else None
                nxt_out = {
                    "stage_no": nxt.stage_no,
                    "title_vi": nxt.title_vi,
                    "gold_reward": nxt.gold_reward,
                    "food_reward": nxt.food_reward,
                    "gems_reward": nxt.gems_reward,
                    "orb_species_id": nxt.orb_species_id,
                    "orb_species_name": orb_sp.name_vi if orb_sp else (nxt.orb_species_id or ""),
                    "orb_amount": nxt.orb_amount,
                    "breed_stones_reward": nxt.breed_stones_reward,
                    "golden_nets_reward": nxt.golden_nets_reward,
                    "enemies": enemies_out,
                }
            wings_out.append(
                {
                    "dungeon_id": w["dungeon_id"],
                    "name_vi": w["name_vi"],
                    "emoji": w["emoji"],
                    "description_vi": w["description_vi"],
                    "cleared_stage": w["cleared_stage"],
                    "total_stages": w["total_stages"],
                    "completed": w["completed"],
                    "next_stage": nxt_out,
                }
            )

        # Roguelike tower
        rog = await get_roguelike_state(db, catalog, uid, now=ts)
        rog_lb = await get_roguelike_leaderboard(db, now=ts, limit=10)
        rog_team_out = []
        for idx, d in enumerate(rog.get("team", [])):
            sp = catalog.dragons[str(d["species_id"])]
            hp_cur = rog["team_hp"][idx] if idx < len(rog["team_hp"]) else 0
            hp_max = rog["team_max_hp"][idx] if idx < len(rog["team_max_hp"]) else 1
            rog_team_out.append(
                {
                    "name_vi": d.get("nickname") or sp.name_vi,
                    "rarity": sp.rarity,
                    "level": int(d["level"]),
                    "sprite": _sprite_url(sp.id, sp.slug, "lord"),
                    "hp": int(hp_cur),
                    "max_hp": int(hp_max),
                }
            )
        relics_out = [
            {
                "relic_id": rid,
                "emoji": RELIC_SPECS[rid].emoji,
                "name_vi": RELIC_SPECS[rid].name_vi,
                "description_vi": RELIC_SPECS[rid].description_vi,
            }
            for rid in rog.get("relics", [])
            if rid in RELIC_SPECS
        ]
        pending_relics_out = [
            {
                "relic_id": rid,
                "emoji": RELIC_SPECS[rid].emoji,
                "name_vi": RELIC_SPECS[rid].name_vi,
                "description_vi": RELIC_SPECS[rid].description_vi,
            }
            for rid in rog.get("pending_relics", [])
            if rid in RELIC_SPECS
        ]

        # World Boss
        wb = await get_world_boss_snapshot(db, catalog, uid, now=ts)
        wb_sp = wb["species"]
        boss_row = wb["boss"]
        boss_out = {
            "boss_id": int(boss_row["boss_id"]),
            "boss_name": str(boss_row["boss_name"]),
            "species_id": wb_sp.id,
            "species_name": wb_sp.name_vi,
            "rarity": wb_sp.rarity,
            "rarity_color": RARITY_META[wb_sp.rarity]["color"],
            "sprite": _sprite_url(wb_sp.id, wb_sp.slug, "lord"),
            "current_hp": int(boss_row["current_hp"]),
            "max_hp": int(boss_row["max_hp"]),
            "hp_pct": int(wb["hp_pct"]),
            "status": str(boss_row["status"]),
            "weak_elements": [{"emoji": e.emoji, "name_vi": e.name_vi, "color": e.color} for e in wb["weak_elements"]],
            "my_damage": int(wb["my_damage"]),
            "attacks_left": int(wb["attacks_left"]),
            "attacks_max": int(wb["attacks_max"]),
            "cooldown_left": int(wb["cooldown_left_sec"]),
            "can_claim_clear": bool(wb["can_claim_clear"]),
            "already_claimed": bool(wb["claimed_clear"]),
            "leaderboard": [dict(r) for r in wb["leaderboard"]],
        }
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            "player": {
                "user_id": int(p["user_id"]),
                "user_id_str": str(p["user_id"]),
                "username": p["username"] or f"Player {uid}",
                "arena_elo": int(p["arena_elo"]),
                "gold": int(p["gold"]),
                "food": int(p["food"]),
                "gems": int(p["gems"]),
            },
            "arena": {
                "week_id": week_id,
                "rule_id": rule.rule_id,
                "rule_name": rule.name_vi,
                "rule_desc": rule.description_vi,
                "energy": energy,
                "refill_gems": ARENA_REFILL_GEMS,
                "team_ok": bool(team_res["ok"]),
                "team_error": str(team_res.get("error", "")),
                "team_preview": [
                    {
                        "name_vi": d.get("nickname") or catalog.dragons[d["species_id"]].name_vi,
                        "level": int(d["level"]),
                        "stars": int(d["stars"]),
                        "sprite": _sprite_url(d["species_id"], catalog.dragons[d["species_id"]].slug, "lord"),
                    }
                    for d in team_res.get("team", [])
                ],
                "opponents": opponents,
            },
            "dungeons": {"week_id": dg["week_id"], "wings": wings_out},
            "roguelike": {
                "has_run": rog["has_run"],
                "week_id": rog["week_id"],
                "current_floor": rog["current_floor"],
                "status": rog["status"],
                "team": rog_team_out,
                "relics": relics_out,
                "pending_relics": pending_relics_out,
                "total_gold_earned": rog["total_gold_earned"],
                "total_food_earned": rog["total_food_earned"],
                "best_floor_this_week": rog["best_floor_this_week"],
                "leaderboard": rog_lb,
            },
            "world_boss": boss_out,
        }
    )


# ==================== 2. ARENA 3v3 FIGHT / REFILL / AUTO-FIX ====================


@router.post("/api/portal/me/arena/fight")
async def api_portal_arena_fight(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    raw_tid = str(body.get("target_user_id") or "").strip()
    target_uid = int(raw_tid) if raw_tid.isdigit() and int(raw_tid) > 0 else None
    if target_uid == uid:
        target_uid = None

    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    week_id, rule = get_current_week_info(ts)
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        p1_name = str(prow["username"] or f"Player {uid}")

        p1_res = await resolve_battle_team(db, catalog, uid, rule, for_defense=False)
        if not p1_res["ok"]:
            return JSONResponse({"ok": False, "error": p1_res["error"], "need_autofix": True}, status_code=400)
        p1_team = p1_res["team"]

        en_res = await consume_arena_energy(db, uid, target_user_id=target_uid, now=ts)
        if not en_res["ok"]:
            return JSONResponse({"ok": False, "error": en_res["message"]}, status_code=400)

        p2_id: int | None = None
        if target_uid is not None:
            tcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (target_uid,))
            trow = await tcur.fetchone()
            p2_res = await resolve_battle_team(db, catalog, target_uid, rule, for_defense=True) if trow else {"ok": False}
            if trow and p2_res["ok"]:
                p2_team = p2_res["team"]
                p2_name = str(trow["username"] or f"Player {target_uid}")
                p2_id = target_uid
            else:
                avg_lv = int(sum(d["level"] for d in p1_team) / max(1, len(p1_team)))
                p2_team = _generate_bot_opponent(catalog, avg_lv, rule)
                p2_name = "Đội Hộ Vệ Arena"
        else:
            avg_lv = int(sum(d["level"] for d in p1_team) / max(1, len(p1_team)))
            p2_team = _generate_bot_opponent(catalog, avg_lv, rule)
            p2_name = "Đội Hộ Vệ Arena"

        state = create_battle(catalog, rule, p1_name, p1_team, p2_name, p2_team)
        replay = _run_battle_with_replay(catalog, state)
        settled = await settle_arena_match(
            db,
            match_id=state.match_id,
            week_id=week_id,
            rule_id=rule.rule_id,
            p1_id=uid,
            p2_id=p2_id,
            winner_side=int(state.winner_side or 2),
            state_summary={"turns": state.turn, "winner_side": state.winner_side},
            now=ts,
        )
        if state.winner_side == 1 and not settled.get("already_settled"):
            await record_race_action(db, uid, "win_arena", amount=1, now=ts)
            await record_alliance_action(db, uid, "arena_win", amount=1, opponent_user_id=p2_id, now=ts)
            await record_dragon_kills(db, [u.uid for u in state.p1_team], kills_delta=1, now=ts)
            await record_quest_action(db, uid, "win_arena", amount=1, now=ts)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    won = state.winner_side == 1
    elo_delta = int(settled.get("p1_elo_after", 1000)) - int(settled.get("p1_elo_before", 1000))
    sign = "+" if elo_delta >= 0 else ""
    msg = (
        f"{'🏆 CHIẾN THẮNG' if won else '💀 THẤT BẠI'} ({sign}{elo_delta} ELO) • "
        f"+{settled.get('gold_reward', 0):,} 🪙 • +{settled.get('food_reward', 0):,} 🍖"
    )
    return JSONResponse({"ok": True, "won": won, "settled": settled, "replay": replay, "message": msg})


@router.post("/api/portal/me/arena/refill")
async def api_portal_arena_refill(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await refill_arena_energy_with_gems(db, uid)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse({"ok": True, **res, "message": f"⚡ Đã nạp đầy {res['energy']}/{res['max_energy']} Thể Lực (-{res['gems_spent']} 💎)!"})


@router.post("/api/portal/me/arena/auto_fix_team")
async def api_portal_arena_autofix(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    _, rule = get_current_week_info()
    db = await open_db(_db_path(request))
    try:
        team = await auto_fill_team_for_rule(db, catalog, uid, rule)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse({"ok": True, "count": len(team["dragons"]), "message": f"🛡️ Đã tự động xếp {len(team['dragons'])} rồng hợp luật tuần {rule.name_vi}!"})


# ==================== 3. WEEKLY DUNGEON FIGHT ====================


@router.post("/api/portal/me/dungeon/fight")
async def api_portal_dungeon_fight(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    dungeon_id = str(body.get("dungeon_id", "")).strip()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        ov = await get_dungeon_overview(db, uid)
        wing = next((w for w in ov["wings"] if w["dungeon_id"] == dungeon_id), None)
        if wing is None:
            return JSONResponse({"ok": False, "error": "Nhánh Phó Bản không tồn tại."}, status_code=404)
        stage = wing["next_stage"]
        if stage is None:
            return JSONResponse({"ok": False, "error": "Bạn đã vượt xong 6/6 ải nhánh này tuần này!"}, status_code=400)

        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        uname = str(prow["username"] or f"Player {uid}") if prow else f"Player {uid}"

        open_rule = RULES_BY_ID["open_masters"]
        team_res = await resolve_battle_team(db, catalog, uid, open_rule, for_defense=False)
        if not team_res["ok"] or not team_res["team"]:
            return JSONResponse({"ok": False, "error": "Bạn chưa có đội hình để khiêu chiến Phó Bản!"}, status_code=400)

        state, _ = build_dungeon_battle(catalog, uname, team_res["team"], dungeon_id, stage.stage_no)
        replay = _run_battle_with_replay(catalog, state)
        claimed = None
        if state.winner_side == 1:
            claimed = await claim_dungeon_stage_victory(db, catalog, uid, dungeon_id, stage.stage_no)
            await record_dragon_kills(db, [u.uid for u in state.p1_team], kills_delta=1)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    won = state.winner_side == 1
    msg = (
        f"🏰 Vượt {stage.title_vi} thành công! +{claimed['gold_reward']:,} 🪙 • +{claimed['food_reward']:,} 🍖"
        + (f" • +{claimed['orb_amount']} Mảnh" if claimed.get("orb_amount") else "")
        + "!"
        if won and claimed
        else f"💀 Thất bại tại {stage.title_vi} — Hãy nâng cấp hoặc đổi hệ khắc chế rồi thử lại miễn phí!"
    )
    return JSONResponse({"ok": True, "won": won, "claimed": claimed, "replay": replay, "message": msg})


# ==================== 4. ROGUELIKE TOWER ====================


@router.post("/api/portal/me/roguelike/start")
async def api_portal_roguelike_start(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await start_roguelike_run(db, catalog, uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse({"ok": True, "floor": res["current_floor"], "message": "🌀 Đã tiến vào Tháp Mê Cung Tầng 1! Hãy chiến đấu & chọn Cổ Vật!"})


@router.post("/api/portal/me/roguelike/fight")
async def api_portal_roguelike_fight(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        before_st = await get_roguelike_state(db, catalog, uid)
        init_hp = list(before_st.get("team_hp", []))
        res = await fight_roguelike_floor_auto(db, catalog, uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    replay = _serialize_existing_battle_replay(catalog, res["battle_state"], init_hp_override=init_hp)
    won = bool(res["won"])
    msg = (
        f"🌀 Vượt Tầng {res['floor_attempted']} thành công! Hãy chọn 1 trong 3 Thẻ Cổ Vật!"
        if won
        else f"💀 Đội hình đã gục ngã tại Tầng {res['floor_attempted']} — Bấm Leo Lại Từ Tầng 1 để phá kỷ lục!"
    )
    return JSONResponse(
        {
            "ok": True,
            "won": won,
            "floor_attempted": res["floor_attempted"],
            "gold_reward": res["gold_reward"],
            "food_reward": res["food_reward"],
            "replay": replay,
            "message": msg,
        }
    )


@router.post("/api/portal/me/roguelike/pick_relic")
async def api_portal_roguelike_pick_relic(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    relic_id = str(body.get("relic_id", "")).strip()
    db = await open_db(_db_path(request))
    try:
        res = await pick_roguelike_relic(db, uid, relic_id)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    sp = RELIC_SPECS.get(relic_id)
    rname = f"{sp.emoji} {sp.name_vi}" if sp else relic_id
    nf = int(res["current_floor"])
    return JSONResponse({"ok": True, "next_floor": nf, "message": f"🃏 Đã nhận Cổ Vật {rname} — Tiến lên Tầng {nf}!"})


# ==================== 5. WORLD BOSS CO-OP ====================


@router.post("/api/portal/me/boss/attack")
async def api_portal_boss_attack(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    open_rule = RULES_BY_ID["open_masters"]
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        uname = str(prow["username"] or f"Player {uid}")
        team_res = await resolve_battle_team(db, catalog, uid, open_rule, for_defense=False)
        if not team_res["ok"] or not team_res["team"]:
            return JSONResponse({"ok": False, "error": "Bạn chưa có rồng nào trong đội hình để đánh Boss!"}, status_code=400)

        res = await attack_world_boss(db, catalog, uid, uname, team_res["team"])
        await record_dragon_kills(db, [u.uid for u in res["battle_state"].p1_team], kills_delta=2)
        await record_quest_action(db, uid, "attack_boss", amount=1)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    replay = _serialize_existing_battle_replay(catalog, res["battle_state"])
    msg = (
        f"🐉 KẾT LIỄU BOSS {res['boss_name']}! Gây {res['damage_dealt']:,} sát thương (+{res['hit_gold']:,} 🪙 • +{res['hit_food']:,} 🍖)!"
        if res["killed"]
        else f"⚔️ Gây {res['damage_dealt']:,} sát thương lên {res['boss_name']} (+{res['hit_gold']:,} 🪙 • +{res['hit_food']:,} 🍖)!"
    )
    return JSONResponse(
        {
            "ok": True,
            "damage_dealt": res["damage_dealt"],
            "killed": res["killed"],
            "hit_gold": res["hit_gold"],
            "hit_food": res["hit_food"],
            "replay": replay,
            "message": msg,
        }
    )


@router.post("/api/portal/me/boss/claim_clear")
async def api_portal_boss_claim_clear(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await claim_world_boss_clear_reward(db, catalog, uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🎁 Nhận quà hạ Boss: +{res['gold_gained']:,} 🪙 • +{res['food_gained']:,} 🍖 • +{res['orbs_gained']} Mảnh!",
        }
    )
