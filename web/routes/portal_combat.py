from __future__ import annotations

import random
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.alliance_engine import record_alliance_action
from bot.engine.arena_rules import CAMPAIGN_RESONANCE_RULE, RULES_BY_ID, get_current_week_info, validate_team_for_rule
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
    run_bo3_arena_battle,
    settle_arena_match,
)
from bot.engine.campaign_engine import (
    fight_campaign_node,
    get_campaign_overview,
    refill_campaign_energy_with_gems,
)
from bot.engine.catalog import RARITY_META, load_catalog
from bot.engine.dragon_engine import calc_dragon_power, list_player_dragons
from bot.engine.dungeon_engine import (
    build_dungeon_battle,
    claim_dungeon_stage_victory,
    get_dungeon_overview,
)
from bot.engine.economy import InsufficientFundsError
from bot.engine.elo_war_engine import (
    BOUNTY_ELO_DIFF,
    get_elo_production_modifier,
    get_elo_war_snapshot,
    get_revenge_attacker_ids,
)
from bot.engine.perk_rank_engine import record_dragon_kills
from bot.engine.quest_engine import record_quest_action
from bot.engine.race_engine import record_race_action
from bot.engine.synergy_engine import evaluate_team_synergies, serialize_synergies
from bot.engine.roguelike_engine import (
    RELIC_SPECS,
    ROGUELIKE_MAZE_ENABLED,
    ROGUELIKE_MAZE_LOCKED_MSG,
    fight_roguelike_floor_auto,
    get_roguelike_leaderboard,
    get_roguelike_state,
    pick_roguelike_relic,
    start_roguelike_run,
)
from bot.engine.team_engine import (
    SQUAD_NAMES_VI,
    auto_fill_all_squads_for_rule,
    auto_fill_team_for_rule,
    copy_arena_squads_to_campaign,
    get_player_squads,
    resolve_arena_bo3_squads,
    resolve_battle_team,
    save_player_squads_bulk,
    swap_player_squads,
)
from bot.engine.world_boss_engine import (
    attack_world_boss,
    claim_world_boss_clear_reward,
    get_world_boss_snapshot,
)
from web.card_battle_sessions import (
    auto_finish_interactive_session,
    create_interactive_session,
    get_active_session_for_user,
    get_session_by_id,
    run_battle_with_rich_replay,
    serialize_interactive_board,
    serialize_unit_meta_rich,
    snapshot_side_rich,
    step_interactive_turn,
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


def _serialize_unit_meta(catalog, u: CombatUnit, *, include_build: bool = True) -> dict[str, Any]:
    return serialize_unit_meta_rich(catalog, u, include_build=include_build)


def _snapshot_side(team: list[CombatUnit]) -> list[dict[str, Any]]:
    return snapshot_side_rich(team)


def _run_battle_with_replay(catalog, state: BattleState, rng: random.Random | None = None) -> dict[str, Any]:
    """Run turn-by-turn auto battle while recording per-turn HP/shield/statuses/structured events for Web Card Tabletop."""
    return run_battle_with_rich_replay(catalog, state, rng=rng)


def _serialize_existing_battle_replay(catalog, state: BattleState, init_hp_override: list[int] | None = None) -> dict[str, Any]:
    """Build replay payload from an already-completed BattleState (e.g., Roguelike / World Boss)."""
    p1_meta = [_serialize_unit_meta(catalog, u, include_build=True) for u in state.p1_team]
    p2_meta = [_serialize_unit_meta(catalog, u, include_build=False) for u in state.p2_team]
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


def _generate_bot_opponent(catalog, avg_level: int, rule, count: int = 3) -> list[dict[str, Any]]:
    k = max(1, min(3, int(count)))
    pool = [
        sp
        for sp in catalog.dragons.values()
        if sp.rarity not in rule.banned_rarities
        and not any(el in rule.banned_elements for el in sp.elements)
        and sp.rarity in ("C", "R", "VR", "E")
    ]
    if not pool:
        return []
    picks = random.sample(pool, k=min(k, len(pool)))
    if k == 3 and rule.require_min_common_or_rare > 0:
        low_pool = [sp for sp in pool if sp.rarity in ("C", "R")]
        lows = sum(1 for sp in picks if sp.rarity in ("C", "R"))
        if lows < rule.require_min_common_or_rare and low_pool:
            picks[-1] = random.choice(low_pool)
    return [
        {"species_id": sp.id, "level": max(1, min(40, avg_level + random.randint(-2, 2))), "stars": 0}
        for sp in picks
    ]


def _generate_bot_bo3_squads(catalog, p1_squads: list[list[dict[str, Any]]], rule) -> list[list[dict[str, Any]]]:
    all_p1 = [d for sq in p1_squads for d in sq]
    fallback_lv = int(sum(d["level"] for d in all_p1) / max(1, len(all_p1))) if all_p1 else 10
    out: list[list[dict[str, Any]]] = []
    for sq in p1_squads:
        if not sq:
            out.append(_generate_bot_opponent(catalog, fallback_lv, rule, count=1))
        else:
            sq_lv = int(sum(d["level"] for d in sq) / max(1, len(sq)))
            out.append(_generate_bot_opponent(catalog, sq_lv, rule, count=len(sq)))
    return out


def _serialize_squads_out(catalog, rule, squads_info: dict[str, Any]) -> tuple[list[dict[str, Any]], bool, str]:
    squads_out: list[dict[str, Any]] = []
    bad_errs: list[str] = []
    for sq_idx in (1, 2, 3):
        sq_obj = squads_info["squads"][sq_idx]
        slots_out: list[dict[str, Any] | None] = []
        for sl_idx in (1, 2, 3):
            d = sq_obj["slots"].get(sl_idx)
            if d is None:
                slots_out.append(None)
                continue
            sp = catalog.dragons[d["species_id"]]
            slots_out.append(
                {
                    "slot_index": sl_idx,
                    "dragon_uid": d["dragon_uid"],
                    "species_id": d["species_id"],
                    "name_vi": d.get("nickname") or sp.name_vi,
                    "rarity": d["rarity"],
                    "rarity_color": RARITY_META[d["rarity"]]["color"],
                    "level": int(d["level"]),
                    "own_level": int(d.get("own_level", d["level"])),
                    "is_resonant": bool(d.get("is_resonant", False)),
                    "stars": int(d["stars"]),
                    "is_shiny": bool(d["is_shiny"]),
                    "cp": calc_dragon_power(d["stats"], crit_pct=d.get("crit_pct", 0.0)),
                    "spd": int(d["stats"]["spd"]),
                    "atk": int(d["stats"]["atk"]),
                    "hp": int(d["stats"]["hp"]),
                    "sprite": _sprite_url(sp.id, sp.slug, "lord"),
                    "elements": [
                        {"emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi, "color": catalog.elements[e].color}
                        for e in sp.elements
                    ],
                }
            )
        valid_sq = True
        err_sq = ""
        if sq_obj["dragons"]:
            valid_sq, err_sq = validate_team_for_rule(catalog, rule, [d["species_id"] for d in sq_obj["dragons"]])
            if not valid_sq:
                bad_errs.append(f"{SQUAD_NAMES_VI[sq_idx]}: {err_sq}")
        sq_syns = serialize_synergies(evaluate_team_synergies(catalog, sq_obj["dragons"]))
        squads_out.append(
            {
                "squad_index": sq_idx,
                "name_vi": SQUAD_NAMES_VI[sq_idx],
                "total_power": int(sq_obj["total_power"]),
                "count": len(sq_obj["dragons"]),
                "valid": valid_sq,
                "error": "" if valid_sq else err_sq,
                "synergies": sq_syns,
                "slots": slots_out,
            }
        )
    has_any = any(sq["count"] > 0 for sq in squads_out)
    return squads_out, (has_any and not bad_errs), (" | ".join(bad_errs) if bad_errs else ("" if has_any else "Chưa có rồng trong đội hình."))


def _serialize_squad_dragon_options(catalog, rule, all_dragons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "dragon_uid": d["dragon_uid"],
            "species_id": d["species_id"],
            "name_vi": d.get("nickname") or catalog.dragons[d["species_id"]].name_vi,
            "rarity": d["rarity"],
            "rarity_color": RARITY_META[d["rarity"]]["color"],
            "level": int(d["level"]),
            "stars": int(d["stars"]),
            "is_shiny": bool(d["is_shiny"]),
            "cp": calc_dragon_power(d["stats"], crit_pct=d.get("crit_pct", 0.0)),
            "hp": int(d["stats"]["hp"]),
            "atk": int(d["stats"]["atk"]),
            "spd": int(d["stats"]["spd"]),
            "banned": (
                catalog.dragons[d["species_id"]].rarity in rule.banned_rarities
                or any(el in rule.banned_elements for el in catalog.dragons[d["species_id"]].elements)
            ),
            "sprite": _sprite_url(d["species_id"], catalog.dragons[d["species_id"]].slug, "lord"),
            "elements": [
                {
                    "code": e,
                    "emoji": catalog.elements[e].emoji,
                    "name_vi": catalog.elements[e].name_vi,
                    "color": catalog.elements[e].color,
                }
                for e in catalog.dragons[d["species_id"]].elements
            ],
        }
        for d in sorted(all_dragons, key=lambda x: calc_dragon_power(x["stats"], crit_pct=x.get("crit_pct", 0.0)), reverse=True)
    ]


def _parse_squads_payload(raw_sq: dict[str, Any]) -> dict[int, dict[int, str]]:
    payload: dict[int, dict[int, str]] = {}
    for sq_idx in (1, 2, 3):
        val = raw_sq.get(str(sq_idx)) if str(sq_idx) in raw_sq else raw_sq.get(sq_idx)
        sl_map: dict[int, str] = {}
        if isinstance(val, list):
            for i, x in enumerate(val[:3], start=1):
                sl_map[i] = str(x or "").strip()
        elif isinstance(val, dict):
            for sl_idx in (1, 2, 3):
                sl_map[sl_idx] = str(val.get(str(sl_idx)) or val.get(sl_idx) or "").strip()
        payload[sq_idx] = sl_map
    return payload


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
            "SELECT user_id, username, arena_elo, arena_coins, gold, food, gems FROM players WHERE user_id = ?",
            (uid,),
        )
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        p = dict(prow)

        # Arena energy + 3-squad validity + opponents list
        energy = await get_arena_energy(db, uid, now=ts)
        bo3_res = await resolve_arena_bo3_squads(db, catalog, uid, rule, for_defense=False)
        squads_info = await get_player_squads(db, catalog, uid)
        squads_out, squads_ok, squads_err = _serialize_squads_out(catalog, rule, squads_info)
        all_dragons = await list_player_dragons(db, catalog, uid)
        squad_dragons = _serialize_squad_dragon_options(catalog, rule, all_dragons)
        team_preview_src = bo3_res["squads"][0] if bo3_res["squads"] and bo3_res["squads"][0] else (next((s for s in bo3_res["squads"] if s), []))
        elo_war = await get_elo_war_snapshot(db, uid, now=ts)
        my_aid = elo_war.get("my_alliance_id")
        revenge_ids = set(elo_war.get("revenge_user_ids") or [])
        al_cur = await db.execute("SELECT user_id, alliance_id FROM alliance_members")
        al_by_uid = {int(r["user_id"]): str(r["alliance_id"]) for r in await al_cur.fetchall()}
        my_elo_now = int(p["arena_elo"])
        opp_cur = await db.execute(
            "SELECT user_id, username, arena_elo FROM players WHERE user_id != ? ORDER BY arena_elo DESC LIMIT 13",
            (uid,),
        )
        opponents = []
        for r in await opp_cur.fetchall():
            ouid = int(r["user_id"])
            oelo = int(r["arena_elo"])
            oaid = al_by_uid.get(ouid)
            is_enemy_guild = bool(my_aid and oaid and oaid != my_aid)
            is_bounty = is_enemy_guild and (oelo - my_elo_now >= BOUNTY_ELO_DIFF)
            is_revenge = ouid in revenge_ids
            opponents.append(
                {
                    "user_id": ouid,
                    "user_id_str": str(ouid),
                    "username": r["username"] or f"Player {ouid}",
                    "arena_elo": oelo,
                    "alliance_id": oaid or "",
                    "is_enemy_guild": is_enemy_guild,
                    "is_bounty": is_bounty,
                    "is_revenge": is_revenge,
                }
            )

        # Recent 10 Arena Matches History for Player (both Offense & Defense)
        hist_cur = await db.execute(
            """
            SELECT m.match_id, m.week_id, m.rule_id, m.p1_id, m.p2_id, m.winner_id, m.state_json, m.created_at,
                   p1.username AS p1_name, p2.username AS p2_name
            FROM arena_matches m
            LEFT JOIN players p1 ON p1.user_id = m.p1_id
            LEFT JOIN players p2 ON p2.user_id = m.p2_id
            WHERE m.p1_id = ? OR m.p2_id = ?
            ORDER BY m.created_at DESC
            LIMIT 10
            """,
            (uid, uid),
        )
        import json as _json
        from datetime import datetime as _dt
        match_history: list[dict[str, Any]] = []
        for hr in await hist_cur.fetchall():
            is_att = int(hr["p1_id"]) == uid
            opp_uid = hr["p2_id"] if is_att else hr["p1_id"]
            opp_name = (hr["p2_name"] if is_att else hr["p1_name"]) or ("Vệ Binh Arena (Bot)" if opp_uid is None else f"Player {opp_uid}")
            won_m = hr["winner_id"] is not None and int(hr["winner_id"]) == uid
            score_txt = ""
            try:
                stj = _json.loads(hr["state_json"] or "{}")
                score_txt = str(stj.get("score") or "")
            except Exception:
                score_txt = ""
            c_ts = int(hr["created_at"] or 0)
            match_history.append(
                {
                    "match_id": str(hr["match_id"]),
                    "role": "ATK" if is_att else "DEF",
                    "is_pvp": opp_uid is not None,
                    "opponent_uid_str": str(opp_uid) if opp_uid is not None else "",
                    "opponent_name": str(opp_name),
                    "won": bool(won_m),
                    "score": score_txt or ("Thắng" if won_m else "Thua"),
                    "created_at": c_ts,
                    "created_at_str": _dt.fromtimestamp(c_ts).strftime("%d/%m %H:%M") if c_ts > 0 else "",
                }
            )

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
            "bar_max_hp": int(wb["bar_max_hp"]),
            "current_bar": int(wb["current_bar"]),
            "bars_broken": int(wb["bars_broken"]),
            "total_damage_dealt": int(wb["total_damage_dealt"]),
            "hp_pct": int(wb["hp_pct"]),
            "status": str(boss_row["status"]),
            "weak_elements": [{"emoji": e.emoji, "name_vi": e.name_vi, "color": e.color} for e in wb["weak_elements"]],
            "my_damage": int(wb["my_damage"]),
            "attacks_left": int(wb["attacks_left"]),
            "attacks_max": int(wb["attacks_max"]),
            "extra_attempts_bought": int(wb.get("extra_attempts_bought", 0)),
            "extra_attempts_max": int(wb.get("extra_attempts_max", 2)),
            "extra_attempt_gems": int(wb.get("extra_attempt_gems", 40)),
            "can_buy_attempt": bool(wb.get("can_buy_attempt", False)),
            "cooldown_left": int(wb["cooldown_left_sec"]),
            "can_claim_clear": bool(wb["can_claim_clear"]),
            "already_claimed": bool(wb["claimed_clear"]),
            "guild_boss_bonus_pct": int(wb["guild_boss_bonus_pct"]),
            "personal_milestones": wb["personal_milestones"],
            "server_milestones": wb["server_milestones"],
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
                "elo_prod": get_elo_production_modifier(int(p["arena_elo"])),
                "arena_coins": int(p.get("arena_coins") or 0),
                "gold": int(p["gold"]),
                "food": int(p["food"]),
                "gems": int(p["gems"]),
            },
            "arena": {
                "week_id": week_id,
                "rule_id": rule.rule_id,
                "rule_name": rule.name_vi,
                "rule_desc": rule.description_vi,
                "elo_war": elo_war,
                "energy": energy,
                "refill_gems": ARENA_REFILL_GEMS,
                "team_ok": bool(bo3_res["ok"]),
                "team_error": str(bo3_res.get("error", "")),
                "squads_saved": not squads_info.get("from_legacy_team", True),
                "squads": squads_out,
                "squad_dragons": squad_dragons,
                "team_preview": [
                    {
                        "name_vi": d.get("nickname") or catalog.dragons[d["species_id"]].name_vi,
                        "level": int(d["level"]),
                        "stars": int(d["stars"]),
                        "rarity": d["rarity"],
                        "rarity_color": RARITY_META[d["rarity"]]["color"],
                        "is_shiny": bool(d["is_shiny"]),
                        "atk": int(d["stats"]["atk"]),
                        "hp": int(d["stats"]["hp"]),
                        "spd": int(d["stats"]["spd"]),
                        "elements": [
                            {"emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi, "color": catalog.elements[e].color}
                            for e in catalog.dragons[d["species_id"]].elements
                        ],
                        "sprite": _sprite_url(d["species_id"], catalog.dragons[d["species_id"]].slug, "lord"),
                    }
                    for d in team_preview_src
                ],
                "opponents": opponents,
                "match_history": match_history,
                "active_card_session": (
                    {
                        "session_id": active_sess.session_id,
                        "p2_name": active_sess.p2_name,
                        "p1_wins": active_sess.p1_wins,
                        "p2_wins": active_sess.p2_wins,
                        "round_no": min(3, active_sess.round_idx + 1),
                    }
                    if (active_sess := get_active_session_for_user(uid)) is not None
                    else None
                ),
            },
            "dungeons": {"week_id": dg["week_id"], "wings": wings_out},
            "roguelike": {
                "enabled": ROGUELIKE_MAZE_ENABLED,
                "locked_message": ROGUELIKE_MAZE_LOCKED_MSG.replace("**", ""),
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


@router.post("/api/portal/me/arena/squads")
async def api_portal_arena_squads(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    _, rule = get_current_week_info()
    action = str(body.get("action") or "save").strip().lower()
    db = await open_db(_db_path(request))
    try:
        if action == "swap":
            sq_a = int(body.get("squad_a", 0))
            sq_b = int(body.get("squad_b", 0))
            cur_info = await get_player_squads(db, catalog, uid)
            if cur_info.get("from_legacy_team") and not any(cur_info["squads"][i]["dragons"] for i in (2, 3)):
                await auto_fill_all_squads_for_rule(db, catalog, uid, rule)
            info = await swap_player_squads(db, catalog, uid, sq_a, sq_b)
            msg = f"⇄ Đã đổi vị trí **{SQUAD_NAMES_VI[sq_a]}** ↔ **{SQUAD_NAMES_VI[sq_b]}**!"
        elif action == "auto_fill":
            info = await auto_fill_all_squads_for_rule(db, catalog, uid, rule)
            msg = f"⚡ Đã tự động xếp 3 đội hình (Trước/Giữa/Sau) hợp luật {rule.name_vi}!"
        else:
            payload = _parse_squads_payload(body.get("squads") or {})
            info = await save_player_squads_bulk(db, catalog, uid, payload)
            msg = "✅ Đã lưu đội hình 3 Trận Bo3 (Trước / Giữa / Sau)!"
        squads_out, ok_flag, err_str = _serialize_squads_out(catalog, rule, info)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse({"ok": True, "squads": squads_out, "team_ok": ok_flag, "team_error": err_str, "message": msg})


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

    raw_order = body.get("squad_order")
    squad_order: list[int] | None = None
    if isinstance(raw_order, list) and len(raw_order) == 3:
        try:
            cand = [int(x) for x in raw_order]
            if sorted(cand) == [1, 2, 3]:
                squad_order = cand
        except (TypeError, ValueError):
            squad_order = None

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

        p1_res = await resolve_arena_bo3_squads(db, catalog, uid, rule, for_defense=False, squad_order=squad_order)
        if not p1_res["ok"]:
            return JSONResponse({"ok": False, "error": p1_res["error"], "need_autofix": True}, status_code=400)
        p1_squads = p1_res["squads"]

        en_res = await consume_arena_energy(db, uid, target_user_id=target_uid, now=ts)
        if not en_res["ok"]:
            return JSONResponse({"ok": False, "error": en_res["message"]}, status_code=400)

        p2_id: int | None = None
        if target_uid is not None:
            tcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (target_uid,))
            trow = await tcur.fetchone()
            p2_res = await resolve_arena_bo3_squads(db, catalog, target_uid, rule, for_defense=True) if trow else {"ok": False}
            if trow and p2_res["ok"]:
                p2_squads = p2_res["squads"]
                p2_name = str(trow["username"] or f"Player {target_uid}")
                p2_id = target_uid
            else:
                p2_squads = _generate_bot_bo3_squads(catalog, p1_squads, rule)
                p2_name = "Đội Hộ Vệ Arena"
        else:
            p2_squads = _generate_bot_bo3_squads(catalog, p1_squads, rule)
            p2_name = "Đội Hộ Vệ Arena"

        bo3 = run_bo3_arena_battle(
            catalog,
            rule,
            p1_name,
            p1_squads,
            p2_name,
            p2_squads,
            round_runner=lambda c, st, r: _run_battle_with_replay(c, st, rng=r),
        )
        rounds_out: list[dict[str, Any]] = []
        first_played: dict[str, Any] | None = None
        played_uids: list[str] = []
        for rnd in bo3["rounds"]:
            rnd_replay = rnd.get("extra")
            if rnd_replay and first_played is None:
                first_played = rnd_replay
            if rnd.get("state") is not None:
                played_uids.extend(u.uid for u in rnd["state"].p1_team)
            rounds_out.append(
                {
                    "round_no": rnd["round_no"],
                    "label": rnd["label"],
                    "winner_side": rnd["winner_side"],
                    "forfeit": rnd["forfeit"],
                    "turns": rnd["turns"],
                    "note": rnd["note"].replace("**", ""),
                    "replay": rnd_replay,
                }
            )

        replay = {
            "match_id": bo3["match_id"],
            "bo3": True,
            "p1_name": p1_name,
            "p2_name": p2_name,
            "winner_side": bo3["winner_side"],
            "p1_wins": bo3["p1_wins"],
            "p2_wins": bo3["p2_wins"],
            "is_sweep": bo3["is_sweep"],
            "rounds": rounds_out,
            # Top-level mirror of round 1 for seamless compatibility
            "turns": int(first_played["turns"]) if first_played else 1,
            "p1_team": first_played["p1_team"] if first_played else [],
            "p2_team": first_played["p2_team"] if first_played else [],
            "frames": first_played["frames"] if first_played else [],
            "logs": first_played["logs"] if first_played else [],
        }

        sweep_win = bool(bo3["winner_side"] == 1 and bo3["is_sweep"])
        settled, msg = await _settle_bo3_match_rewards(
            db,
            match_id=bo3["match_id"],
            week_id=week_id,
            rule_id=rule.rule_id,
            uid=uid,
            p2_id=p2_id,
            winner_side=int(bo3["winner_side"]),
            p1_wins=int(bo3["p1_wins"]),
            p2_wins=int(bo3["p2_wins"]),
            sweep_win=sweep_win,
            played_uids=played_uids,
            now=ts,
        )
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    won = bo3["winner_side"] == 1
    return JSONResponse({"ok": True, "won": won, "settled": settled, "replay": replay, "message": msg})


async def _settle_bo3_match_rewards(
    db,
    *,
    match_id: str,
    week_id: str,
    rule_id: str,
    uid: int,
    p2_id: int | None,
    winner_side: int,
    p1_wins: int,
    p2_wins: int,
    sweep_win: bool,
    played_uids: list[str],
    now: int,
) -> tuple[dict[str, Any], str]:
    settled = await settle_arena_match(
        db,
        match_id=match_id,
        week_id=week_id,
        rule_id=rule_id,
        p1_id=uid,
        p2_id=p2_id,
        winner_side=winner_side,
        state_summary={
            "bo3": True,
            "score": f"{p1_wins}-{p2_wins}",
            "winner_side": winner_side,
        },
        now=now,
        sweep_bonus=sweep_win,
    )
    a_res: dict[str, Any] = {}
    if winner_side == 1 and not settled.get("already_settled"):
        if p2_id is not None:
            await record_race_action(db, uid, "win_arena", amount=1, now=now)
        a_res = await record_alliance_action(db, uid, "arena_win", amount=1, opponent_user_id=p2_id, now=now)
        if settled.get("is_pvp") and played_uids:
            await record_dragon_kills(db, list(dict.fromkeys(played_uids)), kills_delta=1, now=now)
        await record_quest_action(db, uid, "win_arena", amount=1, now=now)

    won = winner_side == 1
    elo_delta = int(settled.get("p1_elo_after", 1000)) - int(settled.get("p1_elo_before", 1000))
    sign = "+" if elo_delta >= 0 else ""
    elo_tag = f"({sign}{elo_delta} ELO)" if settled.get("is_pvp") else "(Bot Arena: không tính ELO/Đua Rồng/Đua Bang/Rank Rồng)"
    sweep_tag = " • 🔥 +20% Vàng Quét Sạch 2-0!" if sweep_win else ""
    ally_tag = ""
    if a_res.get("credited") and int(a_res.get("points_added", 0)) > 0:
        ally_tag = f" • {a_res['alliance_emoji']} +{a_res['points_added']}đ {a_res['alliance_name']} (Thắng Bang Đối Thủ!)"
    elif a_res.get("same_alliance_spar"):
        ally_tag = " • 🤝 Giao hữu cùng Bang (không cộng điểm Bang)"
    elif a_res.get("non_rival_arena"):
        ally_tag = " • ⚔️ Chỉ thắng Bang đối thủ mới cộng điểm Bang"
    msg = (
        f"{'🏆 CHIẾN THẮNG' if won else '💀 THẤT BẠI'} Bo3 ({p1_wins}-{p2_wins}) • "
        f"{elo_tag} • +{settled.get('gold_reward', 0):,} 🪙 • +{settled.get('food_reward', 0):,} 🍖{sweep_tag}{ally_tag}"
    )
    return settled, msg


# ==================== 2B. INTERACTIVE TACTICAL CARD BATTLE Bo3 ====================


@router.get("/api/portal/me/arena/card_battle/active")
async def api_portal_arena_card_battle_active(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    sess = get_active_session_for_user(uid)
    if sess is None:
        return JSONResponse({"ok": True, "active": False, "board": None})
    catalog = load_catalog(settings.data_dir, active_phase=4)
    return JSONResponse({"ok": True, "active": True, "board": serialize_interactive_board(catalog, sess)})


@router.post("/api/portal/me/arena/card_battle/start")
async def api_portal_arena_card_battle_start(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()

    # If user already has an unfinished card duel, return it seamlessly instead of charging energy twice!
    existing = get_active_session_for_user(uid)
    if existing is not None:
        catalog = load_catalog(settings.data_dir, active_phase=4)
        return JSONResponse(
            {
                "ok": True,
                "resumed": True,
                "finished": existing.finished,
                "board": serialize_interactive_board(catalog, existing),
                "forfeits": [],
            }
        )

    body = await request.json()
    raw_tid = str(body.get("target_user_id") or "").strip()
    target_uid = int(raw_tid) if raw_tid.isdigit() and int(raw_tid) > 0 else None
    if target_uid == uid:
        target_uid = None

    raw_order = body.get("squad_order")
    squad_order: list[int] | None = None
    if isinstance(raw_order, list) and len(raw_order) == 3:
        try:
            cand = [int(x) for x in raw_order]
            if sorted(cand) == [1, 2, 3]:
                squad_order = cand
        except (TypeError, ValueError):
            squad_order = None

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

        p1_res = await resolve_arena_bo3_squads(db, catalog, uid, rule, for_defense=False, squad_order=squad_order)
        if not p1_res["ok"]:
            return JSONResponse({"ok": False, "error": p1_res["error"], "need_autofix": True}, status_code=400)
        p1_squads = p1_res["squads"]

        en_res = await consume_arena_energy(db, uid, target_user_id=target_uid, now=ts)
        if not en_res["ok"]:
            return JSONResponse({"ok": False, "error": en_res["message"]}, status_code=400)

        p2_id: int | None = None
        if target_uid is not None:
            tcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (target_uid,))
            trow = await tcur.fetchone()
            p2_res = await resolve_arena_bo3_squads(db, catalog, target_uid, rule, for_defense=True) if trow else {"ok": False}
            if trow and p2_res["ok"]:
                p2_squads = p2_res["squads"]
                p2_name = str(trow["username"] or f"Player {target_uid}")
                p2_id = target_uid
            else:
                p2_squads = _generate_bot_bo3_squads(catalog, p1_squads, rule)
                p2_name = "Đội Hộ Vệ Arena"
        else:
            p2_squads = _generate_bot_bo3_squads(catalog, p1_squads, rule)
            p2_name = "Đội Hộ Vệ Arena"

        sess, forfeits = create_interactive_session(
            catalog,
            user_id=uid,
            p2_id=p2_id,
            p1_name=p1_name,
            p2_name=p2_name,
            week_id=week_id,
            rule=rule,
            p1_squads=p1_squads,
            p2_squads=p2_squads,
        )

        settled = None
        msg = ""
        if sess.finished:
            sweep_win = bool(sess.winner_side == 1 and sess.is_sweep)
            settled, msg = await _settle_bo3_match_rewards(
                db,
                match_id=sess.match_id,
                week_id=sess.week_id,
                rule_id=sess.rule.rule_id,
                uid=uid,
                p2_id=sess.p2_id,
                winner_side=int(sess.winner_side or 1),
                p1_wins=sess.p1_wins,
                p2_wins=sess.p2_wins,
                sweep_win=sweep_win,
                played_uids=sess.played_uids,
                now=ts,
            )
            sess.settled_payload = settled
            sess.settlement_message = msg
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            "resumed": False,
            "finished": sess.finished,
            "won": sess.winner_side == 1 if sess.finished else None,
            "settled": settled,
            "message": msg,
            "forfeits": forfeits,
            "board": serialize_interactive_board(catalog, sess),
        }
    )


@router.post("/api/portal/me/arena/card_battle/act")
async def api_portal_arena_card_battle_act(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    session_id = str(body.get("session_id") or "").strip()
    action = body.get("action") or {}
    if not isinstance(action, dict):
        return JSONResponse({"ok": False, "error": "Hành động không hợp lệ."}, status_code=400)

    sess = get_session_by_id(session_id, uid)
    if sess is None:
        return JSONResponse({"ok": False, "error": "Phiên đấu thẻ bài đã kết thúc hoặc hết hạn."}, status_code=404)

    catalog = load_catalog(settings.data_dir, active_phase=4)
    act_type = str(action.get("type") or "skill").strip().lower()
    try:
        if act_type == "auto_match":
            step_res = auto_finish_interactive_session(catalog, sess)
            turn_events: list[dict[str, Any]] = []
            turn_logs = step_res["logs"]
            post_turn = None
            round_ended = step_res["rounds_ended"][-1] if step_res["rounds_ended"] else None
            forfeits: list[dict[str, Any]] = []
            board = step_res["board"]
        else:
            step_res = step_interactive_turn(catalog, sess, action)
            turn_events = step_res["turn_events"]
            turn_logs = step_res["turn_logs"]
            post_turn = step_res.get("post_turn")
            round_ended = step_res["round_ended"]
            forfeits = step_res["forfeits"]
            board = step_res["board"]
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    settled = None
    msg = ""
    if sess.finished and sess.settled_payload is None:
        ts = int(time.time())
        db = await open_db(_db_path(request))
        try:
            sweep_win = bool(sess.winner_side == 1 and sess.is_sweep)
            settled, msg = await _settle_bo3_match_rewards(
                db,
                match_id=sess.match_id,
                week_id=sess.week_id,
                rule_id=sess.rule.rule_id,
                uid=uid,
                p2_id=sess.p2_id,
                winner_side=int(sess.winner_side or 1),
                p1_wins=sess.p1_wins,
                p2_wins=sess.p2_wins,
                sweep_win=sweep_win,
                played_uids=sess.played_uids,
                now=ts,
            )
            sess.settled_payload = settled
            sess.settlement_message = msg
        finally:
            await db.close()
    elif sess.settled_payload is not None:
        settled = sess.settled_payload
        msg = sess.settlement_message

    return JSONResponse(
        {
            "ok": True,
            "finished": sess.finished,
            "won": sess.winner_side == 1 if sess.finished else None,
            "turn_events": turn_events,
            "turn_logs": turn_logs,
            "post_turn": post_turn,
            "round_ended": round_ended,
            "forfeits": forfeits,
            "settled": settled,
            "message": msg,
            "board": board,
        }
    )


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
        sq_info = await auto_fill_all_squads_for_rule(db, catalog, uid, rule)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    total_cnt = sum(len(sq_info["squads"][i]["dragons"]) for i in (1, 2, 3))
    return JSONResponse({"ok": True, "count": total_cnt, "message": f"🛡️ Đã tự động xếp {total_cnt} rồng vào 3 đội Bo3 hợp luật tuần {rule.name_vi}!"})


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


def _roguelike_locked_response() -> JSONResponse:
    return JSONResponse(
        {"ok": False, "locked": True, "error": ROGUELIKE_MAZE_LOCKED_MSG.replace("**", "")},
        status_code=423,
    )


@router.post("/api/portal/me/roguelike/start")
async def api_portal_roguelike_start(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    if not ROGUELIKE_MAZE_ENABLED:
        return _roguelike_locked_response()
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
    if not ROGUELIKE_MAZE_ENABLED:
        return _roguelike_locked_response()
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
    if not ROGUELIKE_MAZE_ENABLED:
        return _roguelike_locked_response()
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
    # World Boss raid is an 8-turn damage run (never a PvP defeat); mark winner_side=1 so replay shows victory banner.
    replay["winner_side"] = 1
    bars_broken_now = int(res.get("bars_broken_this_hit") or 0)
    cur_bar = int(res.get("current_bar") or 1)
    msg = (
        f"💥 PHÁ VỠ {max(1, bars_broken_now)} THANH MÁU {res['boss_name']} (→ Thanh #{cur_bar})! "
        f"Gây {res['damage_dealt']:,} sát thương (+{res['hit_gold']:,} 🪙 • +{res['hit_food']:,} 🍖) — "
        f"Hãy bấm 🎁 Nhận Quà Hạ Thanh #1!"
        if res["killed"]
        else f"⚔️ Gây {res['damage_dealt']:,} sát thương lên {res['boss_name']} (Thanh #{cur_bar}) • +{res['hit_gold']:,} 🪙 • +{res['hit_food']:,} 🍖!"
    )
    return JSONResponse(
        {
            "ok": True,
            "damage_dealt": res["damage_dealt"],
            "killed": res["killed"],
            "bars_broken_this_hit": bars_broken_now,
            "bars_broken_total": int(res.get("bars_broken_total") or 0),
            "current_bar": cur_bar,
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
    reward_parts = []
    if int(res.get("gems_reward", 0)) > 0:
        reward_parts.append(f"+{int(res.get('gems_reward', 0)):,} 💎")
    reward_parts.append(f"+{int(res.get('gold_reward', 0)):,} 🪙")
    reward_parts.append(f"+{int(res.get('food_reward', 0)):,} 🍖")
    reward_parts.append(f"+{int(res.get('orbs_reward', 0))} Mảnh")
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🎁 Nhận quà hạ Boss: {' • '.join(reward_parts)}!",
        }
    )


# ==================== 6. MAIN STORY CAMPAIGN (CHÍNH TUYẾN 12 CHƯƠNG) ====================


@router.get("/api/portal/me/campaign")
async def api_portal_campaign_get(request: Request, map_id: int | None = None) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        ov = await get_campaign_overview(db, catalog, uid, map_id=map_id)
        all_dragons = await list_player_dragons(db, catalog, uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    raw_squads = ov.pop("squads")
    squads_out, squads_ok, squads_err = _serialize_squads_out(catalog, CAMPAIGN_RESONANCE_RULE, raw_squads)
    squad_dragons = _serialize_squad_dragon_options(catalog, CAMPAIGN_RESONANCE_RULE, all_dragons)
    ov["squads_out"] = squads_out
    ov["squad_dragons"] = squad_dragons
    ov["team_ok"] = squads_ok
    ov["team_error"] = squads_err
    return JSONResponse(ov)


@router.post("/api/portal/me/campaign/squads")
async def api_portal_campaign_squads(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    action = str(body.get("action") or "save").strip().lower()
    db = await open_db(_db_path(request))
    try:
        if action == "copy_arena":
            info = await copy_arena_squads_to_campaign(db, catalog, uid)
            msg = "📋 Đã sao chép đội hình từ Đấu Trường sang Chính Tuyến!"
        elif action == "auto_fill":
            info = await auto_fill_all_squads_for_rule(
                db, catalog, uid, CAMPAIGN_RESONANCE_RULE, table_name="campaign_squads"
            )
            msg = "⚡ Đã tự động xếp đội hình Chính Tuyến mạnh nhất!"
        elif action == "swap":
            sq_a = int(body.get("squad_a", 0))
            sq_b = int(body.get("squad_b", 0))
            info = await swap_player_squads(db, catalog, uid, sq_a, sq_b, table_name="campaign_squads")
            msg = f"⇄ Đã đổi Đội {sq_a} ↔ Đội {sq_b} trong Chính Tuyến!"
        else:
            payload = _parse_squads_payload(body.get("squads") or {})
            info = await save_player_squads_bulk(db, catalog, uid, payload, table_name="campaign_squads")
            msg = "✅ Đã lưu đội hình Chính Tuyến!"
        squads_out, ok_flag, err_str = _serialize_squads_out(catalog, CAMPAIGN_RESONANCE_RULE, info)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse({"ok": True, "squads": squads_out, "team_ok": ok_flag, "team_error": err_str, "message": msg})


@router.post("/api/portal/me/campaign/refill")
async def api_portal_campaign_refill(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await refill_campaign_energy_with_gems(db, uid)
    finally:
        await db.close()
    if not res.get("ok"):
        return JSONResponse({"ok": False, "error": res.get("message", "Không thể hồi Thể lực."), **res}, status_code=400)
    return JSONResponse(res)


@router.post("/api/portal/me/campaign/fight")
async def api_portal_campaign_fight(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    try:
        map_id = int(body.get("map_id", 1))
        node_no = int(body.get("node_no", 1))
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "Tham số map_id / node_no không hợp lệ."}, status_code=400)
    quick_clear = bool(body.get("quick_clear", False))

    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await fight_campaign_node(
            db,
            catalog,
            uid,
            map_id,
            node_no,
            quick_clear=quick_clear,
            lane_runner=lambda c, st: _run_battle_with_replay(c, st),
        )
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    if not res.get("ok"):
        status = 403 if res.get("reason") == "VIP_REQUIRED" else 400
        return JSONResponse({"ok": False, "error": res.get("message", "Không thể khiêu chiến."), **res}, status_code=status)

    lane_wins = res.get("lane_wins", [])
    lane_replays = res.get("lane_replays", [])
    lane_states = res.get("lane_states", [])
    rounds_out: list[dict[str, Any]] = []
    first_played: dict[str, Any] | None = None
    for i, st in enumerate(lane_states):
        rplay = lane_replays[i] if i < len(lane_replays) else None
        if rplay and first_played is None:
            first_played = rplay
        rw = 1 if (i < len(lane_wins) and lane_wins[i] == 1) else 2
        rounds_out.append(
            {
                "round_no": i + 1,
                "label": f"Đội {i + 1}",
                "winner_side": rw,
                "forfeit": False,
                "turns": int(rplay["turns"]) if rplay else int(st.turn),
                "note": f"Làn {i + 1}: {'Thắng' if rw == 1 else 'Thua'} ({int(st.turn)} hiệp)",
                "replay": rplay,
            }
        )

    p1_wins = sum(1 for w in lane_wins if w == 1)
    p2_wins = len(lane_wins) - p1_wins
    replay_payload = {
        "match_id": first_played["match_id"] if first_played else f"camp_m{map_id}_n{node_no}",
        "campaign": True,
        "map_id": map_id,
        "node_no": node_no,
        "next_map_id": res.get("next_map_id"),
        "next_node_no": res.get("next_node_no"),
        "has_next_node": bool(res.get("has_next_node", False)),
        "quick_clear_unlocked": bool(res.get("quick_clear_unlocked", False)),
        "quick_clear": quick_clear,
        "lock_skip": not quick_clear,
        "bo3": len(rounds_out) > 1,
        "p1_name": f"Đội Hình Của Bạn ({p1_wins}/{len(rounds_out)})",
        "p2_name": f"Thủ Vệ {map_id}-{node_no}",
        "winner_side": 1 if res["won"] else 2,
        "p1_wins": p1_wins,
        "p2_wins": p2_wins,
        "rounds": rounds_out,
        "turns": int(first_played["turns"]) if first_played else 1,
        "p1_team": first_played["p1_team"] if first_played else [],
        "p2_team": first_played["p2_team"] if first_played else [],
        "frames": first_played["frames"] if first_played else [],
        "logs": first_played["logs"] if first_played else [],
    }

    return JSONResponse(
        {
            "ok": True,
            "won": res["won"],
            "first_clear": res["first_clear"],
            "energy_spent": res["energy_spent"],
            "lane_wins": lane_wins,
            "squad_count": res["squad_count"],
            "quick_clear": quick_clear,
            "quick_clear_unlocked": bool(res.get("quick_clear_unlocked", False)),
            "map_completed": res.get("map_completed", False),
            "next_map_id": res.get("next_map_id"),
            "next_node_no": res.get("next_node_no"),
            "has_next_node": bool(res.get("has_next_node", False)),
            "energy": res["energy"],
            "rewards_granted": res.get("rewards_granted"),
            "replay": replay_payload,
            "message": str(res["message"]).replace("**", ""),
        }
    )
