from __future__ import annotations

import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.abyss_engine import (
    build_abyss_battle_state,
    claim_abyss_weekly_reward,
    consume_abyss_attempt,
    fight_abyss_floor_auto,
    get_abyss_snapshot,
    refill_abyss_attempts_with_gems,
    settle_abyss_floor_victory,
)
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import BattleState, choose_ai_action, execute_battle_turn
from bot.engine.catalog import load_catalog
from bot.engine.economy import InsufficientFundsError
from bot.engine.elo_war_engine import (
    buy_arena_shop_item,
    claim_daily_elo_tribute,
    get_elo_war_snapshot,
    get_guild_elo_dominance_bonus,
)
from bot.engine.guild_tech_engine import get_player_guild_bonuses
from bot.engine.quest_engine import record_quest_action
from bot.engine.race_engine import record_race_action
from bot.engine.resonance_engine import (
    assign_resonance_slot,
    clear_resonance_slot_cooldown,
    get_resonance_crystal_snapshot,
    remove_resonance_slot,
    unlock_resonance_slot,
)
from bot.engine.tavern_engine import (
    claim_tavern_bounty,
    get_tavern_snapshot,
    refresh_tavern_bounties,
    start_tavern_bounty,
)
from bot.engine.team_engine import resolve_battle_team
from bot.engine.world_boss_engine import (
    WORLD_BOSS_COOLDOWN_SEC,
    WORLD_BOSS_DAILY_ATTEMPTS,
    WORLD_BOSS_ULTIMATE_TURNS,
    buy_world_boss_attempt,
    claim_world_boss_milestone,
    commit_world_boss_damage,
    create_boss_raid_context,
    ensure_daily_world_boss,
    step_boss_raid_turn,
)
from bot.engine.vip_engine import get_player_vip_level, get_vip_spec
from web.card_battle_sessions import (
    build_enemy_intent,
    run_battle_with_rich_replay,
    serialize_unit_meta_rich,
    serialize_unit_skills,
    snapshot_side_rich,
)
from web.routes.portal import _db_path, _get_player_user_id

router = APIRouter()


def _unauth_json() -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": "Bạn chưa đăng nhập! Hãy gõ /web trong Discord để lấy mã đăng nhập."},
        status_code=401,
    )


# ==================== 1. ELO WAR & ARENA SHOP ====================


@router.get("/api/portal/me/elo_war")
async def api_portal_elo_war(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        snap = await get_elo_war_snapshot(db, uid, now=int(time.time()))
        return JSONResponse({"ok": True, "elo_war": snap})
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/elo_war/claim_tribute")
async def api_portal_elo_claim_tribute(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await claim_daily_elo_tribute(db, uid, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": (
                    f"🏆 Đã nhận Cống Phẩm {res['tier_name']} (Hạng #{res['elo_rank']}): "
                    f"+{res['coins_gained']:,} 🏅 Xu Vinh Quang & +{res['gold_gained']:,} 🪙!"
                ),
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/elo_war/shop/buy")
async def api_portal_elo_shop_buy(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    item_id = str(body.get("item_id") or "").strip()
    db = await open_db(_db_path(request))
    try:
        res = await buy_arena_shop_item(db, uid, item_id, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🛒 Đổi thành công **{res['name_vi']}** (-{res['cost_coins']} 🏅 Xu Vinh Quang)!",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


# ==================== 2. RESONANCE CRYSTAL (9-ANCHOR, 3 FREE, 20 GEM/SLOT) ====================


@router.get("/api/portal/me/resonance")
async def api_portal_resonance_get(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        snap = await get_resonance_crystal_snapshot(db, catalog, uid, now=int(time.time()))
        return JSONResponse({"ok": True, "resonance": snap})
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/resonance/unlock")
async def api_portal_resonance_unlock(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await unlock_resonance_slot(db, uid, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🔮 Mở khóa Ô Đài Cộng Hưởng #{res['unlocked_slots']} thành công (-{res['gems_spent']} 💎)!",
            }
        )
    except (ValueError, InsufficientFundsError) as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/resonance/assign")
async def api_portal_resonance_assign(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    slot_index = int(body.get("slot_index", 0))
    dragon_uid = str(body.get("dragon_uid") or "").strip()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await assign_resonance_slot(db, catalog, uid, slot_index, dragon_uid, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"✨ Đã cộng hưởng rồng tại Ô #{res['slot_index']} lên **Lv.{res['crystal_level']}**!",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/resonance/remove")
async def api_portal_resonance_remove(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    slot_index = int(body.get("slot_index", 0))
    db = await open_db(_db_path(request))
    try:
        res = await remove_resonance_slot(db, uid, slot_index, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🔄 Đã gỡ rồng khỏi Ô #{res['slot_index']} (ô sẽ hồi năng lượng sau 6 giờ).",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/resonance/clear_cooldown")
async def api_portal_resonance_clear_cooldown(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    slot_index = int(body.get("slot_index", 0))
    db = await open_db(_db_path(request))
    try:
        res = await clear_resonance_slot_cooldown(db, uid, slot_index, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"⚡ Đã xóa hồi chiêu Ô #{res['slot_index']} (-{res['gems_spent']} 💎)! Có thể gắn rồng mới ngay.",
            }
        )
    except (ValueError, InsufficientFundsError) as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@dataclass
class _BossCardSession:
    session_id: str
    user_id: int
    boss_id: int
    boss_name: str
    ctx: dict[str, Any]
    rng: random.Random
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    committed: bool = False


_BOSS_SESSIONS: dict[str, _BossCardSession] = {}


def _serialize_boss_board(catalog, sess: _BossCardSession) -> dict[str, Any]:
    ctx = sess.ctx
    st: BattleState = ctx["state"]
    u1 = st.active_unit(1)
    boss_u = st.active_unit(2)
    p1_team = [serialize_unit_meta_rich(catalog, u, boss_u) for u in st.p1_team]
    p2_team = [serialize_unit_meta_rich(catalog, boss_u, u1)]
    hand_skills = serialize_unit_skills(catalog, u1, boss_u) if (not ctx["finished"] and u1.alive) else []
    swap_targets = [
        {"slot_index": i, "name_vi": u.name_vi, "hp": int(u.hp), "max_hp": int(u.max_hp), "rarity_color": p1_team[i]["rarity_color"]}
        for i, u in enumerate(st.p1_team)
        if i != st.p1_active and u.alive
    ]
    next_turn = ctx["turns_played"] + 1
    next_ult = (next_turn in WORLD_BOSS_ULTIMATE_TURNS) and (ctx["stagger_turns"] <= 0)
    intent = build_enemy_intent(catalog, st)
    if ctx["stagger_turns"] > 0 and intent is not None:
        intent = {
            "type": "cc",
            "label": "💥 BỊ PHÁ GIÁP (CHOÁNG — NHẬN x2.2 SÁT THƯƠNG)",
            "skill_name": "Bị Choáng",
            "element_emoji": "💥",
            "element_color": "#facc15",
            "elem_mult": 2.2,
            "power": 0,
        }
    elif next_ult and intent is not None:
        intent["skill_name"] = f"🌋 [TUYỆT CHIÊU 165%] {intent['skill_name']}"

    return {
        "mode": "world_boss",
        "session_id": sess.session_id,
        "finished": bool(ctx["finished"]),
        "turn": int(ctx["turns_played"] + 1),
        "max_turns": int(ctx["max_turns"]),
        "p1_name": st.p1_name,
        "p2_name": st.p2_name,
        "p1_active": int(st.p1_active),
        "p2_active": 0,
        "p1_team": p1_team,
        "p2_team": p2_team,
        "p1_synergies": list(st.p1_synergies),
        "p2_synergies": [],
        "hand_skills": hand_skills,
        "swap_targets": swap_targets,
        "enemy_intent": intent,
        "break_gauge": int(ctx["break_gauge"]),
        "break_max": int(ctx["break_max"]),
        "stagger_turns": int(ctx["stagger_turns"]),
        "breaks_triggered": int(ctx["breaks_triggered"]),
        "total_damage_dealt": int(ctx["total_damage_dealt"]),
        "next_turn_ultimate": bool(next_ult),
        "logs": [ln.replace("**", "") for ln in st.logs[-12:]],
    }


@router.post("/api/portal/me/boss/claim_milestone")
async def api_portal_boss_claim_milestone(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    ms_key = str(body.get("milestone_key") or "").strip()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await claim_world_boss_milestone(db, catalog, uid, ms_key, now=int(time.time()))
        parts = [f"+{res['gold']:,} 🪙", f"+{res['food']:,} 🍖", f"+{res['arena_coins']} 🏅"]
        if res["boss_orbs"] > 0:
            parts.append(f"+{res['boss_orbs']} 🔮 Mảnh Boss")
        if res["joker_qty"] > 0:
            parts.append(f"+{res['joker_qty']} 🃏 Joker ({res['joker_rarity']})")
        return JSONResponse({"ok": True, "result": res, "message": f"🎁 Nhận mốc **{res['label']}**: {' • '.join(parts)}"})
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/boss/buy_attempt")
async def api_portal_boss_buy_attempt(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await buy_world_boss_attempt(db, catalog, uid, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"⚔️ Đã mua thêm +1 lượt đánh Boss Thế Giới (-{res['gems_spent']} 💎 • Còn {res['attacks_left']}/{res['attacks_max']} lượt)!",
            }
        )
    except (ValueError, InsufficientFundsError) as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/boss/card_battle/start")
async def api_portal_boss_card_start(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        uname = prow["username"] or f"Player {uid}"

        boss = await ensure_daily_world_boss(db, catalog, now=ts)
        if boss["status"] != "ACTIVE":
            return JSONResponse({"ok": False, "error": "Boss Thế Giới hôm nay đã kết thúc!"}, status_code=400)

        # Pre-check daily attempts & cooldown before opening interactive tabletop
        a_cur = await db.execute(
            "SELECT attacks_used, extra_attempts_bought, last_hit_at FROM world_boss_attacks WHERE boss_id = ? AND user_id = ?",
            (int(boss["boss_id"]), uid),
        )
        arow = await a_cur.fetchone()
        used = int(arow["attacks_used"]) if arow else 0
        extra_bought = int(arow["extra_attempts_bought"] or 0) if arow else 0
        last_hit = int(arow["last_hit_at"]) if arow else 0
        vip_lv = await get_player_vip_level(db, uid)
        max_att = WORLD_BOSS_DAILY_ATTEMPTS + get_vip_spec(vip_lv).extra_boss_attempts + extra_bought
        if used >= max_att:
            return JSONResponse({"ok": False, "error": f"Bạn đã dùng hết {max_att}/{max_att} lượt đánh Boss hôm nay!"}, status_code=400)
        if last_hit > 0 and (ts - last_hit) < WORLD_BOSS_COOLDOWN_SEC:
            wait_s = WORLD_BOSS_COOLDOWN_SEC - (ts - last_hit)
            return JSONResponse({"ok": False, "error": f"⏳ Chờ {wait_s} giây nữa để hồi sức trước lượt đánh kế tiếp!"}, status_code=400)

        t_res = await resolve_battle_team(db, catalog, uid, RULES_BY_ID["open_masters"])
        team = t_res.get("team") or []
        if not team:
            return JSONResponse({"ok": False, "error": "Bạn chưa có rồng nào trong đội hình!"}, status_code=400)

        guild_dom = await get_guild_elo_dominance_bonus(db, uid)
        guild_bon = await get_player_guild_bonuses(db, uid)
        boss_mult = float(guild_dom.get("boss_dmg_mult", 1.0)) + float(guild_bon.get("boss_dmg_pct", 0.0) or 0.0)
        ctx = create_boss_raid_context(
            catalog,
            uname,
            team,
            boss,
            boss_dmg_mult=boss_mult,
        )
        sid = f"wbs_{uuid.uuid4().hex[:14]}"
        sess = _BossCardSession(
            session_id=sid,
            user_id=uid,
            boss_id=int(boss["boss_id"]),
            boss_name=str(boss["boss_name"]),
            ctx=ctx,
            rng=random.Random(),
        )
        _BOSS_SESSIONS[sid] = sess
        return JSONResponse({"ok": True, "board": _serialize_boss_board(catalog, sess)})
    finally:
        await db.close()


@router.post("/api/portal/me/boss/card_battle/act")
async def api_portal_boss_card_act(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    sid = str(body.get("session_id") or "").strip()
    sess = _BOSS_SESSIONS.get(sid)
    if sess is None or sess.user_id != uid:
        return JSONResponse({"ok": False, "error": "Phiên đánh Boss đã hết hạn hoặc không hợp lệ."}, status_code=404)

    catalog = load_catalog(settings.data_dir, active_phase=4)
    ctx = sess.ctx
    st: BattleState = ctx["state"]
    act_type = str(body.get("type") or "skill").strip().lower()
    prev_len = len(st.logs)
    turn_events: list[dict[str, Any]] = []

    try:
        if act_type == "auto_finish":
            while not ctx["finished"]:
                step_boss_raid_turn(catalog, ctx, choose_ai_action(catalog, st, 1), rng=sess.rng)
                turn_events = list(st.turn_events)
        else:
            if act_type == "swap":
                slot_idx = int(body.get("slot_index", -1))
                if not (0 <= slot_idx < len(st.p1_team)) or slot_idx == st.p1_active or not st.p1_team[slot_idx].alive:
                    raise ValueError("Không thể đổi sang ô rồng này!")
                p1_act = {"type": "swap", "slot_index": slot_idx}
            elif act_type == "auto_turn":
                p1_act = choose_ai_action(catalog, st, 1)
            else:
                sk_id = str(body.get("skill_id") or "").strip()
                u1 = st.active_unit(1)
                if sk_id not in u1.unlocked_skills():
                    raise ValueError("Kỹ năng chưa mở khóa!")
                p1_act = {"type": "skill", "skill_id": sk_id}
            step_boss_raid_turn(catalog, ctx, p1_act, rng=sess.rng)
            turn_events = list(st.turn_events)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    turn_logs = [ln.replace("**", "") for ln in st.logs[prev_len:]]
    sess.updated_at = time.time()

    settlement: dict[str, Any] | None = None
    message = ""
    if ctx["finished"] and not sess.committed:
        sess.committed = True
        _BOSS_SESSIONS.pop(sid, None)
        ts = int(time.time())
        db = await open_db(_db_path(request))
        try:
            res = await commit_world_boss_damage(
                db,
                catalog,
                uid,
                max(1, int(ctx["total_damage_dealt"])),
                state=st,
                breaks_triggered=int(ctx["breaks_triggered"]),
                now=ts,
            )
            await record_quest_action(db, uid, "attack_boss", 1, now=ts)
            await record_race_action(db, uid, "boss_attack", 1, now=ts)
            res_clean = {k: v for k, v in res.items() if k != "battle_state"}
            settlement = res_clean
            bar_msg = f" 💥 PHÁ VỠ {res['bars_broken_this_hit']} THANH MÁU!" if res["bars_broken_this_hit"] > 0 else ""
            message = (
                f"🐉 Gây **{res['damage_dealt']:,}** sát thương (Phá Giáp {res['breaks_triggered']} lần){bar_msg} • "
                f"+{res['hit_gold']:,} 🪙 +{res['hit_food']:,} 🍖!"
            )
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
        finally:
            await db.close()

    return JSONResponse(
        {
            "ok": True,
            "turn_events": turn_events,
            "turn_logs": turn_logs,
            "board": _serialize_boss_board(catalog, sess),
            "settlement": settlement,
            "message": message,
        }
    )


# ==================== 4. TAVERN BOUNTY QUESTS (3★–7★) ====================


@router.get("/api/portal/me/tavern")
async def api_portal_tavern_get(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        snap = await get_tavern_snapshot(db, catalog, uid, now=int(time.time()))
        return JSONResponse({"ok": True, "tavern": snap})
    finally:
        await db.close()


@router.post("/api/portal/me/tavern/refresh")
async def api_portal_tavern_refresh(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await refresh_tavern_bounties(db, uid, now=int(time.time()))
        cost_txt = f" (-{res['gems_spent']} 💎)" if res["gems_spent"] > 0 else " (Miễn phí)"
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🎲 Đã làm mới {res['refreshed_count']} hợp đồng Quán Rượu{cost_txt}!",
            }
        )
    except (ValueError, InsufficientFundsError) as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/tavern/start")
async def api_portal_tavern_start(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    bounty_id = str(body.get("bounty_id") or "").strip()
    dragon_uids = body.get("dragon_uids") or []
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await start_tavern_bounty(db, catalog, uid, bounty_id, list(dragon_uids), now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"📜 Đã cử rồng đi ủy thác **{res['stars']}★ {res['title_vi']}**!",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/tavern/claim")
async def api_portal_tavern_claim(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    bounty_id = str(body.get("bounty_id") or "").strip()
    db = await open_db(_db_path(request))
    try:
        res = await claim_tavern_bounty(db, uid, bounty_id, now=int(time.time()))
        rw = res["reward"]
        parts = [f"+{rw['gold']:,} 🪙", f"+{rw['food']:,} 🍖"]
        if rw["arena_coins"] > 0:
            parts.append(f"+{rw['arena_coins']} 🏅")
        if rw["gems"] > 0:
            parts.append(f"+{rw['gems']} 💎")
        if rw["joker_qty"] > 0:
            parts.append(f"+{rw['joker_qty']} 🃏 Joker ({rw['joker_rarity']})")
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🎁 Hoàn thành ủy thác **{res['stars']}★ {res['title_vi']}**: {' • '.join(parts)}",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


# ==================== 5. ETERNAL ABYSS TOWER (ANTI-EXPLOIT + TCG) ====================


@dataclass
class _AbyssCardSession:
    session_id: str
    user_id: int
    floor_no: int
    title_vi: str
    is_boss: bool
    state: BattleState
    rng: random.Random
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    settled: bool = False


_ABYSS_SESSIONS: dict[str, _AbyssCardSession] = {}


def _serialize_abyss_board(catalog, sess: _AbyssCardSession) -> dict[str, Any]:
    st = sess.state
    u1 = st.active_unit(1)
    u2 = st.active_unit(2)
    p1_team = [serialize_unit_meta_rich(catalog, u, u2) for u in st.p1_team]
    p2_team = [serialize_unit_meta_rich(catalog, u, u1) for u in st.p2_team]
    hand_skills = serialize_unit_skills(catalog, u1, u2) if (st.winner_side is None and u1.alive) else []
    swap_targets = [
        {"slot_index": i, "name_vi": u.name_vi, "hp": int(u.hp), "max_hp": int(u.max_hp), "rarity_color": p1_team[i]["rarity_color"]}
        for i, u in enumerate(st.p1_team)
        if i != st.p1_active and u.alive
    ]
    return {
        "mode": "abyss",
        "session_id": sess.session_id,
        "floor_no": sess.floor_no,
        "is_boss": sess.is_boss,
        "title_vi": sess.title_vi,
        "finished": st.winner_side is not None,
        "winner_side": st.winner_side,
        "turn": int(st.turn),
        "p1_name": st.p1_name,
        "p2_name": st.p2_name,
        "p1_active": int(st.p1_active),
        "p2_active": int(st.p2_active),
        "p1_team": p1_team,
        "p2_team": p2_team,
        "p1_synergies": list(st.p1_synergies),
        "p2_synergies": list(st.p2_synergies),
        "hand_skills": hand_skills,
        "swap_targets": swap_targets,
        "enemy_intent": build_enemy_intent(catalog, st),
        "logs": [ln.replace("**", "") for ln in st.logs[-12:]],
    }


@router.get("/api/portal/me/abyss")
async def api_portal_abyss_get(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        snap = await get_abyss_snapshot(db, catalog, uid, now=int(time.time()))
        return JSONResponse({"ok": True, "abyss": snap})
    finally:
        await db.close()


@router.post("/api/portal/me/abyss/fight")
async def api_portal_abyss_fight_auto(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json() if (await request.body()) else {}
    expected_floor = body.get("floor_no")
    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        uname = prow["username"] or f"Player {uid}"
        t_res = await resolve_battle_team(db, catalog, uid, RULES_BY_ID["open_masters"])
        team = t_res.get("team") or []
        if not team:
            return JSONResponse({"ok": False, "error": "Bạn chưa có rồng nào trong đội hình!"}, status_code=400)

        att = await consume_abyss_attempt(db, uid, expected_floor=int(expected_floor) if expected_floor else None, now=ts)
        floor_no = int(att["target_floor"])
        state, spec = build_abyss_battle_state(catalog, uname, team, floor_no)
        replay = run_battle_with_rich_replay(catalog, state, rng=random.Random())
        won = state.winner_side == 1
        settled = None
        if won:
            settled = await settle_abyss_floor_victory(db, uid, floor_no, now=ts)
            rw = (settled or {}).get("reward") or {}
            parts = [f"+{rw.get('gold', 0):,} 🪙", f"+{rw.get('food', 0):,} 🍖", f"+{rw.get('arena_coins', 0)} 🏅"]
            if rw.get("gems", 0) > 0:
                parts.append(f"+{rw['gems']} 💎")
            if rw.get("joker_qty", 0) > 0:
                parts.append(f"+{rw['joker_qty']} 🃏 Joker ({rw['joker_rarity']})")
            msg = f"🏆 Vượt qua **{spec['title_vi']}**! Thưởng lần đầu: {' • '.join(parts)}"
        else:
            msg = f"💀 Thất bại tại **{spec['title_vi']}** — hãy nâng cấp rồng, chỉnh Cộng Hưởng hoặc Đài Cộng Hưởng rồi thử lại!"

        return JSONResponse(
            {
                "ok": True,
                "won": won,
                "floor_no": floor_no,
                "attempts_left": att["attempts_left"],
                "settled": settled,
                "replay": replay,
                "message": msg,
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/abyss/card_battle/start")
async def api_portal_abyss_card_start(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json() if (await request.body()) else {}
    expected_floor = body.get("floor_no")
    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        uname = prow["username"] or f"Player {uid}"
        t_res = await resolve_battle_team(db, catalog, uid, RULES_BY_ID["open_masters"])
        team = t_res.get("team") or []
        if not team:
            return JSONResponse({"ok": False, "error": "Bạn chưa có rồng nào trong đội hình!"}, status_code=400)

        # Deduct attempt atomically upfront (prevents refresh-scumming!)
        att = await consume_abyss_attempt(db, uid, expected_floor=int(expected_floor) if expected_floor else None, now=ts)
        floor_no = int(att["target_floor"])
        state, spec = build_abyss_battle_state(catalog, uname, team, floor_no)
        sid = f"aby_{uuid.uuid4().hex[:14]}"
        sess = _AbyssCardSession(
            session_id=sid,
            user_id=uid,
            floor_no=floor_no,
            title_vi=spec["title_vi"],
            is_boss=bool(spec["is_boss"]),
            state=state,
            rng=random.Random(),
        )
        _ABYSS_SESSIONS[sid] = sess
        return JSONResponse({"ok": True, "attempts_left": att["attempts_left"], "board": _serialize_abyss_board(catalog, sess)})
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/abyss/card_battle/act")
async def api_portal_abyss_card_act(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    sid = str(body.get("session_id") or "").strip()
    sess = _ABYSS_SESSIONS.get(sid)
    if sess is None or sess.user_id != uid:
        return JSONResponse({"ok": False, "error": "Phiên leo Vực Thẳm đã hết hạn."}, status_code=404)

    catalog = load_catalog(settings.data_dir, active_phase=4)
    st = sess.state
    act_type = str(body.get("type") or "skill").strip().lower()
    prev_len = len(st.logs)
    turn_events: list[dict[str, Any]] = []

    try:
        if act_type == "auto_finish":
            guard = 0
            while st.winner_side is None and guard < 60:
                guard += 1
                execute_battle_turn(catalog, st, choose_ai_action(catalog, st, 1), choose_ai_action(catalog, st, 2), rng=sess.rng)
                turn_events = list(st.turn_events)
        else:
            if act_type == "swap":
                slot_idx = int(body.get("slot_index", -1))
                if not (0 <= slot_idx < len(st.p1_team)) or slot_idx == st.p1_active or not st.p1_team[slot_idx].alive:
                    raise ValueError("Không thể đổi sang ô rồng này!")
                p1_act = {"type": "swap", "slot_index": slot_idx}
            elif act_type == "auto_turn":
                p1_act = choose_ai_action(catalog, st, 1)
            else:
                sk_id = str(body.get("skill_id") or "").strip()
                u1 = st.active_unit(1)
                if sk_id not in u1.unlocked_skills():
                    raise ValueError("Kỹ năng chưa mở khóa!")
                p1_act = {"type": "skill", "skill_id": sk_id}
            execute_battle_turn(catalog, st, p1_act, choose_ai_action(catalog, st, 2), rng=sess.rng)
            turn_events = list(st.turn_events)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    turn_logs = [ln.replace("**", "") for ln in st.logs[prev_len:]]
    sess.updated_at = time.time()

    settled = None
    message = ""
    if st.winner_side is not None and not sess.settled:
        sess.settled = True
        _ABYSS_SESSIONS.pop(sid, None)
        if st.winner_side == 1:
            db = await open_db(_db_path(request))
            try:
                settled = await settle_abyss_floor_victory(db, uid, sess.floor_no, now=int(time.time()))
                rw = (settled or {}).get("reward") or {}
                parts = [f"+{rw.get('gold', 0):,} 🪙", f"+{rw.get('food', 0):,} 🍖", f"+{rw.get('arena_coins', 0)} 🏅"]
                if rw.get("gems", 0) > 0:
                    parts.append(f"+{rw['gems']} 💎")
                if rw.get("joker_qty", 0) > 0:
                    parts.append(f"+{rw['joker_qty']} 🃏 Joker ({rw['joker_rarity']})")
                message = f"🏆 Vượt qua **{sess.title_vi}**! Thưởng lần đầu: {' • '.join(parts)}"
            finally:
                await db.close()
        else:
            message = f"💀 Thất bại tại **{sess.title_vi}**!"

    return JSONResponse(
        {
            "ok": True,
            "turn_events": turn_events,
            "turn_logs": turn_logs,
            "board": _serialize_abyss_board(catalog, sess),
            "settled": settled,
            "message": message,
        }
    )


@router.post("/api/portal/me/abyss/refill")
async def api_portal_abyss_refill(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await refill_abyss_attempts_with_gems(db, uid, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"⚡ Đã hồi đầy **{res['attempts_left']}/{res['attempts_max']} lượt** Vực Thẳm Vô Tận (-{res['gems_spent']} 💎)!",
            }
        )
    except (ValueError, InsufficientFundsError) as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/abyss/claim_weekly")
async def api_portal_abyss_claim_weekly(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await claim_abyss_weekly_reward(db, uid, now=int(time.time()))
        rw = res["reward"]
        parts = [f"+{rw['gold']:,} 🪙", f"+{rw['food']:,} 🍖", f"+{rw['arena_coins']} 🏅"]
        if rw["joker_qty"] > 0:
            parts.append(f"+{rw['joker_qty']} 🃏 Joker ({rw['joker_rarity']})")
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🎁 Nhận Rương Tuần Vực Thẳm (Mốc Tầng #{res['floor_snapshot']}): {' • '.join(parts)}",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()
