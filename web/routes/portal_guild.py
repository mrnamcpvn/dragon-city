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
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import BattleState, choose_ai_action, create_battle
from bot.engine.catalog import load_catalog
from bot.engine.economy import InsufficientFundsError
from bot.engine.guild_boss_engine import (
    GUILD_BOSS_ATTEMPTS_PER_EPOCH,
    claim_guild_boss_reward,
    commit_guild_boss_damage,
    create_guild_boss_raid_context,
    ensure_guild_boss_rows,
    fight_guild_boss_auto,
    get_guild_boss_dmg_mult,
    get_guild_boss_snapshot,
    summon_guild_boss,
)
from bot.engine.guild_mine_engine import (
    attack_guild_mine,
    claim_guild_mine_yields,
    deploy_mine_garrison,
    get_guild_mines_snapshot,
    withdraw_mine_garrison,
)
from bot.engine.guild_tech_engine import (
    buy_guild_shop_item,
    donate_to_guild,
    get_guild_tech_snapshot,
    upgrade_guild_skill,
)
from bot.engine.team_engine import resolve_battle_team
from bot.engine.world_boss_engine import (
    WORLD_BOSS_COOLDOWN_SEC,
    WORLD_BOSS_ULTIMATE_TURNS,
    step_boss_raid_turn,
)
from web.card_battle_sessions import (
    build_enemy_intent,
    run_battle_with_rich_replay,
    serialize_unit_meta_rich,
    serialize_unit_skills,
)
from web.routes.portal import _db_path, _get_player_user_id

router = APIRouter()


def _unauth_json() -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": "Bạn chưa đăng nhập! Hãy gõ /web trong Discord để lấy mã đăng nhập."},
        status_code=401,
    )


@dataclass
class _GuildBossSession:
    session_id: str
    user_id: int
    alliance_id: str
    raid_epoch: int
    boss_name: str
    ctx: dict[str, Any]
    rng: random.Random
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    committed: bool = False


_GUILD_BOSS_SESSIONS: dict[str, _GuildBossSession] = {}


def _prune_guild_boss_sessions() -> None:
    now_f = time.time()
    stale = [k for k, v in _GUILD_BOSS_SESSIONS.items() if now_f - v.updated_at > 1800]
    for k in stale:
        _GUILD_BOSS_SESSIONS.pop(k, None)


def _serialize_guild_boss_board(catalog, sess: _GuildBossSession) -> dict[str, Any]:
    ctx = sess.ctx
    st: BattleState = ctx["state"]
    u1 = st.active_unit(1)
    boss_u = st.active_unit(2)
    p1_team = [serialize_unit_meta_rich(catalog, u, boss_u) for u in st.p1_team]
    p2_team = [serialize_unit_meta_rich(catalog, boss_u, u1)]
    hand_skills = serialize_unit_skills(catalog, u1, boss_u) if (not ctx["finished"] and u1.alive) else []
    swap_targets = [
        {
            "slot_index": i,
            "name_vi": u.name_vi,
            "hp": int(u.hp),
            "max_hp": int(u.max_hp),
            "rarity_color": p1_team[i]["rarity_color"],
        }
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
        "mode": "guild_boss",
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


# ==================== 1. UNIFIED GUILD EXPANSION SNAPSHOT ====================


@router.get("/api/portal/me/guild_expansion")
async def api_portal_guild_expansion(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        tech = await get_guild_tech_snapshot(db, uid, now=ts)
        mines = await get_guild_mines_snapshot(db, catalog, uid, now=ts)
        boss = await get_guild_boss_snapshot(db, catalog, uid, now=ts)
        return JSONResponse({"ok": True, "tech": tech, "mines": mines, "boss": boss})
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


# ==================== 2. TREASURY DONATION, SKILLS & GUILD SHOP ====================


@router.post("/api/portal/me/guild/donate")
async def api_portal_guild_donate(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    currency = str(body.get("currency") or "gold").strip().lower()
    db = await open_db(_db_path(request))
    try:
        res = await donate_to_guild(db, uid, currency=currency, now=int(time.time()))
        cur_lbl = "Vàng" if res["currency"] == "gold" else "Trái Cây"
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": (
                    f"🏛️ Cống hiến {res['amount_spent']:,} {cur_lbl} thành công! "
                    f"+{res['fund_added']} Quỹ Bang • +{res['coins_gained']} Xu Bang • +{res['xp_added']} XP Bang • +{res['boss_energy_added']} NL Thần Thú!"
                ),
            }
        )
    except (ValueError, InsufficientFundsError) as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/guild/skills/upgrade")
async def api_portal_guild_skill_upgrade(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    skill_id = str(body.get("skill_id") or "").strip().lower()
    db = await open_db(_db_path(request))
    try:
        res = await upgrade_guild_skill(db, uid, skill_id, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": (
                    f"⚡ Nâng thành công {res['emoji']} **{res['skill_name']}** lên Lv.{res['new_level']}/{res['max_level']} "
                    f"(-{res['cost_fund']:,} Quỹ Bang)! Toàn Bang nhận buff ngay lập tức!"
                ),
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/guild/shop/buy")
async def api_portal_guild_shop_buy(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    item_id = str(body.get("item_id") or "").strip()
    db = await open_db(_db_path(request))
    try:
        res = await buy_guild_shop_item(db, uid, item_id, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🛒 Đổi thành công {res['emoji']} **{res['name_vi']}** (-{res['cost_coins']} Xu Bang)!",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


# ==================== 3. CONTESTED GUILD MINES ====================


@router.post("/api/portal/me/guild/mines/deploy")
async def api_portal_guild_mine_deploy(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    mine_id = str(body.get("mine_id") or "").strip()
    db = await open_db(_db_path(request))
    try:
        res = await deploy_mine_garrison(db, uid, mine_id, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🛡️ Bạn đã đóng quân Thủ Mỏ tại **{res['mine_name']}** (Ô #{res['slot_index']}, +20% sản lượng cá nhân)!",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/guild/mines/withdraw")
async def api_portal_guild_mine_withdraw(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await withdraw_mine_garrison(db, uid, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🚶 Đã rút quân khỏi **{res['mine_name']}**.",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/guild/mines/attack")
async def api_portal_guild_mine_attack(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    mine_id = str(body.get("mine_id") or "").strip()
    target_slot = body.get("target_slot")
    target_slot_int = int(target_slot) if target_slot is not None else None
    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    seed = random.randint(1, 2_000_000_000)
    db = await open_db(_db_path(request))
    try:
        res = await attack_guild_mine(
            db,
            catalog,
            uid,
            mine_id,
            target_slot=target_slot_int,
            now=ts,
            rng=random.Random(seed),
        )
        # Re-run exact seeded replay payload for Web Portal animated Card Battle viewer
        replay_state = create_battle(
            catalog,
            RULES_BY_ID["open_masters"],
            res["attacker_name"],
            res["p1_team"],
            res["defender_name"],
            res["p2_team"],
            match_id=res["battle_state"].match_id,
        )
        replay = run_battle_with_rich_replay(catalog, replay_state, rng=random.Random(seed))
        if res["captured"]:
            gar_note = " & tự động vào Ô Thủ #1" if res["auto_garrisoned"] else ""
            msg = (
                f"🚩 CHIẾM MỎ THÀNH CÔNG! Hạ {res['defender_name']} tại {res['mine_emoji']} {res['mine_name']}{gar_note}! "
                f"(+{res['coins_gained']} Xu Bang, +{res['gold_gained']:,} 🪙, Khiên 45 phút)"
            )
        elif res["won"]:
            msg = (
                f"⚔️ Đánh bại tướng thủ {res['defender_name']} tại {res['mine_name']}! "
                f"(Còn {res['remaining_defenders']} tướng thủ • +{res['coins_gained']} Xu Bang, +{res['gold_gained']:,} 🪙)"
            )
        else:
            msg = f"💀 Thất bại trước tướng thủ {res['defender_name']} tại {res['mine_name']} — hãy tăng cường đội hình rồi phục thù!"
        return JSONResponse(
            {
                "ok": True,
                "won": res["won"],
                "captured": res["captured"],
                "remaining_defenders": res["remaining_defenders"],
                "attacks_left": res["attacks_left"],
                "coins_gained": res["coins_gained"],
                "gold_gained": res["gold_gained"],
                "replay": replay,
                "message": msg,
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/guild/mines/claim")
async def api_portal_guild_mine_claim(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await claim_guild_mine_yields(db, uid, now=int(time.time()))
        parts = []
        if res["gold_gained"] > 0:
            parts.append(f"+{res['gold_gained']:,} 🪙")
        if res["food_gained"] > 0:
            parts.append(f"+{res['food_gained']:,} 🍖")
        if res["fund_added"] > 0:
            parts.append(f"+{res['fund_added']:,} Quỹ Bang")
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"⛏️ Thu hoạch Mỏ Khoáng thành công: {' • '.join(parts)}!",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


# ==================== 4. TIERED GUILD GUARDIAN BOSS (TCG + AUTO) ====================


@router.post("/api/portal/me/guild/boss/summon")
async def api_portal_guild_boss_summon(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await summon_guild_boss(db, catalog, uid, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🐉 Đã TRIỆU HỒI {res['boss_name']} ({res['max_hp']:,} HP • Lv.{res['boss_level']})! Cả Bang cùng xông trận trong 24h!",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/guild/boss/auto")
async def api_portal_guild_boss_auto(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await fight_guild_boss_auto(db, catalog, uid, now=int(time.time()))
        kill_tag = f" 🏆 KẾT LIỄU TẦNG {res['cleared_tier']}! (+{res['clear_fund_bonus']:,} Quỹ Bang & Hào Quang Mỏ 24h!)" if res["defeated_now"] else ""
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": (
                    f"🐉 Gây {res['damage_dealt']:,} sát thương ({res['breaks_triggered']} lần Phá Giáp) • "
                    f"+{res['hit_coins']} Xu Bang, +{res['hit_gold']:,} 🪙!{kill_tag}"
                ),
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/guild/boss/card_battle/start")
async def api_portal_guild_boss_card_start(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    _prune_guild_boss_sessions()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        uname = prow["username"] or f"Player {uid}"

        await ensure_guild_boss_rows(db, now=ts)
        mcur = await db.execute("SELECT alliance_id FROM alliance_members WHERE user_id = ?", (uid,))
        mrow = await mcur.fetchone()
        if mrow is None:
            return JSONResponse({"ok": False, "error": "Bạn chưa gia nhập Bang Hội nào!"}, status_code=400)
        aid = str(mrow["alliance_id"])

        bcur = await db.execute("SELECT * FROM guild_boss_state WHERE alliance_id = ?", (aid,))
        boss = dict(await bcur.fetchone())
        if boss["status"] != "ACTIVE":
            return JSONResponse({"ok": False, "error": "Thần Thú Bang chưa được triệu hồi hoặc đã bị tiêu diệt!"}, status_code=400)

        epoch = int(boss["raid_epoch"])
        acur = await db.execute(
            "SELECT attacks_used, last_hit_at FROM guild_boss_attacks WHERE alliance_id = ? AND raid_epoch = ? AND user_id = ?",
            (aid, epoch, uid),
        )
        arow = await acur.fetchone()
        used = int(arow["attacks_used"]) if arow else 0
        last_hit = int(arow["last_hit_at"]) if arow else 0
        if used >= GUILD_BOSS_ATTEMPTS_PER_EPOCH:
            return JSONResponse(
                {"ok": False, "error": f"Bạn đã dùng hết {GUILD_BOSS_ATTEMPTS_PER_EPOCH}/{GUILD_BOSS_ATTEMPTS_PER_EPOCH} lượt đánh Thần Thú đợt này!"},
                status_code=400,
            )
        if last_hit > 0 and (ts - last_hit) < WORLD_BOSS_COOLDOWN_SEC:
            wait_s = WORLD_BOSS_COOLDOWN_SEC - (ts - last_hit)
            return JSONResponse({"ok": False, "error": f"⏳ Chờ {wait_s} giây trước lượt đánh kế tiếp!"}, status_code=400)

        t_res = await resolve_battle_team(db, catalog, uid, RULES_BY_ID["open_masters"])
        team = (t_res.get("team") or t_res.get("dragons") or [])[:3]
        if not team:
            return JSONResponse({"ok": False, "error": "Bạn chưa có rồng nào trong đội hình!"}, status_code=400)

        boss_mult, _ = await get_guild_boss_dmg_mult(db, uid)
        ctx = create_guild_boss_raid_context(catalog, uname, team, boss, boss_dmg_mult=boss_mult)
        sid = f"gbs_{uuid.uuid4().hex[:14]}"
        sess = _GuildBossSession(
            session_id=sid,
            user_id=uid,
            alliance_id=aid,
            raid_epoch=epoch,
            boss_name=str(boss["boss_name"]),
            ctx=ctx,
            rng=random.Random(),
        )
        _GUILD_BOSS_SESSIONS[sid] = sess
        return JSONResponse({"ok": True, "board": _serialize_guild_boss_board(catalog, sess)})
    finally:
        await db.close()


@router.post("/api/portal/me/guild/boss/card_battle/act")
async def api_portal_guild_boss_card_act(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    sid = str(body.get("session_id") or "").strip()
    sess = _GUILD_BOSS_SESSIONS.get(sid)
    if sess is None or sess.user_id != uid:
        return JSONResponse({"ok": False, "error": "Phiên đánh Thần Thú đã hết hạn hoặc không hợp lệ."}, status_code=404)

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
        _GUILD_BOSS_SESSIONS.pop(sid, None)
        ts = int(time.time())
        db = await open_db(_db_path(request))
        try:
            res = await commit_guild_boss_damage(
                db,
                uid,
                sess.alliance_id,
                sess.raid_epoch,
                max(1, int(ctx["total_damage_dealt"])),
                now=ts,
            )
            settlement = res
            kill_tag = f" 🏆 KẾT LIỄU TẦNG {res['cleared_tier']}!" if res["defeated_now"] else ""
            message = (
                f"🐉 Kết thúc 8 hiệp Thần Thú: Gây {res['damage_dealt']:,} sát thương "
                f"({ctx['breaks_triggered']} lần Phá Giáp) • +{res['hit_coins']} Xu Bang, +{res['hit_gold']:,} 🪙!{kill_tag}"
            )
        except ValueError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
        finally:
            await db.close()

    return JSONResponse(
        {
            "ok": True,
            "board": _serialize_guild_boss_board(catalog, sess),
            "turn_events": turn_events,
            "turn_logs": turn_logs,
            "settlement": settlement,
            "message": message,
        }
    )


@router.post("/api/portal/me/guild/boss/claim")
async def api_portal_guild_boss_claim(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await claim_guild_boss_reward(db, uid, now=int(time.time()))
        parts = [f"+{res['gold']:,} 🪙", f"+{res['food']:,} 🍖", f"+{res['guild_coins']} Xu Bang"]
        for rar, qty in res["jokers"].items():
            parts.append(f"+{qty} 🃏({rar})")
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🎁 Nhận Rương Hạ Thần Thú Tầng {res['cleared_tier']}: {' • '.join(parts)}!",
            }
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    finally:
        await db.close()
