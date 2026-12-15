from __future__ import annotations

import hmac
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import BadSignature, URLSafeTimedSerializer

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.alliance_roles import (
    ROLE_SPECS,
    admin_assign_alliance_member,
    ensure_alliance_leaders,
)
from urllib.parse import quote_plus

from bot.engine.catalog import MAX_LEVEL, MAX_STARS, RARITY_META, load_catalog
from bot.engine.economy import (
    DuplicateTransactionError,
    InsufficientFundsError,
    ensure_player,
    mutate_currency_in_tx,
)
from bot.engine.empower_engine import deduct_orbs_in_tx, grant_orbs_in_tx
from bot.engine.equipment_engine import (
    EQUIP_RARITIES,
    EQUIP_SLOT_ORDER,
    EQUIP_SLOTS,
    MAX_EQUIP_ENHANCE,
    grant_equipment_in_tx,
    grant_equipment_materials_in_tx,
)
from bot.engine.race_engine import (
    enroll_all_players_in_race,
    get_active_race,
    get_next_race_season_no,
    get_race_leaderboard,
    get_race_max_lap,
    get_race_qualify_lap,
    settle_heroic_race,
    start_heroic_race,
    update_active_race_prize,
)
from bot.engine.vip_engine import (
    ADMIN_GIFT_ITEMS,
    admin_grant_item_package,
    backfill_vip_from_ledger,
    calc_vip_level,
    get_monthly_donate_leaderboard,
    get_monthly_donate_payouts,
    get_party_buff_until,
    get_prev_vn_month_key,
    get_vn_month_key,
    grant_monthly_donate_rank_reward,
    is_non_donate_reason,
    record_vip_donation_in_tx,
)
from bot.engine.harvest_guard import (
    admin_update_harvest_guard,
    get_harvest_audit_logs,
    get_harvest_suspects,
)
from bot.engine.ledger_labels import LEDGER_CATEGORIES, query_ledger_entries
from bot.engine.wild_spawn import get_wild_audit_logs
from bot.engine.world_boss_engine import _vn_day_key
from web.counter_guide import build_counter_guide_context
from web.routes.admin_trades import router as admin_trades_router
from web.routes.portal import router as portal_router
from web.routes.portal_big_update import router as portal_big_update_router
from web.routes.portal_combat import router as portal_combat_router
from web.routes.portal_equipment import router as portal_equipment_router
from web.routes.portal_guild import router as portal_guild_router
from web.routes.portal_progression import router as portal_progression_router
from web.routes.portal_social import router as portal_social_router
from web.routes.portal_world import router as portal_world_router
from web.security import portal_security_middleware

WEB_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))
serializer = URLSafeTimedSerializer(settings.web_admin_secret, salt="dragon-realm-admin")

app = FastAPI(title="Dragon Realm — Admin Dashboard & Portal", version="0.4.0")
app.middleware("http")(portal_security_middleware)
if settings.assets_dir.exists():
    app.mount("/assets", StaticFiles(directory=str(settings.assets_dir)), name="assets")
static_dir = WEB_DIR / "static"
static_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
app.include_router(portal_router)
app.include_router(portal_big_update_router)
app.include_router(portal_guild_router)
app.include_router(portal_world_router)
app.include_router(portal_progression_router)
app.include_router(portal_combat_router)
app.include_router(portal_equipment_router)
app.include_router(portal_social_router)
app.include_router(admin_trades_router)


def _get_db_path(request: Request) -> Path:
    return Path(getattr(request.app.state, "db_path", settings.database_path))


def _is_authed(request: Request) -> bool:
    token = request.cookies.get("dr_admin_session")
    if not token:
        return False
    try:
        data = serializer.loads(token, max_age=86400 * 7)
        return data.get("role") == "admin"
    except BadSignature:
        return False


@app.get("/health")
async def health() -> dict[str, Any]:
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    return {
        "status": "ok",
        "active_phase": settings.active_phase,
        "dragons_loaded": len(catalog.dragons),
        "elements_loaded": len(catalog.elements),
    }


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, error: str = "") -> HTMLResponse:
    return templates.TemplateResponse(request, "login.html", {"error": error})


@app.post("/login")
async def login_submit(request: Request, password: str = Form(...)):
    expected = getattr(request.app.state, "admin_password", settings.web_admin_password)
    if hmac.compare_digest(password.encode("utf-8"), expected.encode("utf-8")):
        resp = RedirectResponse(url="/admin", status_code=303)
        resp.set_cookie(
            "dr_admin_session",
            serializer.dumps({"role": "admin", "ts": int(time.time())}),
            httponly=True,
            samesite="lax",
        )
        return resp
    return templates.TemplateResponse(
        request, "login.html", {"error": "Sai mật khẩu quản trị!"}, status_code=401
    )


@app.post("/logout")
async def logout():
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie("dr_admin_session")
    return resp


@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(
    request: Request,
    msg: str = "",
    err: str = "",
    selected_uid: str = "",
    tab: str = "",
    donate_month: str = "",
    ledger_uid: str = "",
    ledger_currency: str = "",
    ledger_direction: str = "",
    ledger_category: str = "all",
    ledger_q: str = "",
    ledger_limit: int = 80,
):
    if not _is_authed(request):
        return RedirectResponse(url="/login", status_code=303)

    valid_tabs = {"trades", "ledger", "players", "security", "events"}
    active_tab = tab.strip().lower() if tab.strip().lower() in valid_tabs else "trades"
    parsed_luid = int(ledger_uid.strip()) if ledger_uid.strip().isdigit() else None
    safe_limit = max(20, min(200, int(ledger_limit or 80)))

    now_ts = int(time.time())
    cur_month_key = get_vn_month_key(now_ts)
    prev_month_key = get_prev_vn_month_key(cur_month_key)
    sel_donate_month = cur_month_key
    raw_dm = donate_month.strip()
    if len(raw_dm) == 7 and raw_dm[4] == "-" and raw_dm[:4].isdigit() and raw_dm[5:].isdigit():
        if 1 <= int(raw_dm[5:]) <= 12:
            sel_donate_month = raw_dm

    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_get_db_path(request))
    try:
        await ensure_alliance_leaders(db)
        p_cur = await db.execute(
            """
            SELECT p.*,
                   COALESCE(v.donated_gems, 0) AS donated_gems,
                   (SELECT COUNT(*) FROM player_dragons d WHERE d.user_id = p.user_id) AS dragon_count,
                   am.alliance_id AS alliance_id,
                   COALESCE(amp.role, 'member') AS alliance_role
            FROM players p
            LEFT JOIN player_vip_stats v ON v.user_id = p.user_id
            LEFT JOIN alliance_members am ON am.user_id = p.user_id
            LEFT JOIN alliance_member_profiles amp ON amp.user_id = p.user_id
            ORDER BY p.arena_elo DESC, p.gems DESC
            """
        )
        players = [dict(r) for r in await p_cur.fetchall()]

        ledger = await query_ledger_entries(
            db,
            user_id=parsed_luid,
            currency=ledger_currency.strip().lower() or None,
            direction=ledger_direction.strip().lower() or None,
            category=ledger_category.strip().lower() or "all",
            q=ledger_q,
            limit=safe_limit,
        )

        active_race = await get_active_race(db)
        next_season_no = await get_next_race_season_no(db)
        active_race_max_lap = None
        active_race_qualify_lap = None
        if active_race:
            await enroll_all_players_in_race(db, int(active_race["race_id"]))
            race_lb = await get_race_leaderboard(db, int(active_race["race_id"]))
            active_race_max_lap = get_race_max_lap(active_race)
            active_race_qualify_lap = get_race_qualify_lap(active_race_max_lap)
        else:
            race_lb = []

        donate_lb = await get_monthly_donate_leaderboard(
            db, month_key=sel_donate_month, limit=10, now=now_ts, include_prev=False
        )
        donate_payouts = await get_monthly_donate_payouts(db, sel_donate_month)
        party_buff_until = await get_party_buff_until(db)
        party_buff_remaining_min = max(0, (party_buff_until - now_ts + 59) // 60) if party_buff_until > now_ts else 0

        wb_cur = await db.execute(
            "SELECT * FROM world_bosses WHERE day_key = ? LIMIT 1",
            (_vn_day_key(now_ts),),
        )
        wb_row = await wb_cur.fetchone()
        today_boss = dict(wb_row) if wb_row is not None else None
        wild_audit = await get_wild_audit_logs(db, limit=30)
        harvest_audit = await get_harvest_audit_logs(db, limit=40)
        harvest_suspects = await get_harvest_suspects(db, limit=25)
    finally:
        await db.close()

    dragons_sorted = [catalog.dragons[k] for k in sorted(catalog.dragons.keys())]
    heroics = [d for d in dragons_sorted if d.rarity == "H"]
    mythics = [d for d in dragons_sorted if d.rarity == "M"]
    legendaries = [d for d in dragons_sorted if d.rarity == "L"]
    counter_ctx = build_counter_guide_context(catalog, today_boss=today_boss)
    return templates.TemplateResponse(
        request,
        "admin.html",
        {
            "players": players,
            "ledger": ledger,
            "ledger_categories": LEDGER_CATEGORIES,
            "ledger_filters": {
                "user_id": ledger_uid.strip(),
                "currency": ledger_currency.strip().lower(),
                "direction": ledger_direction.strip().lower(),
                "category": ledger_category.strip().lower() or "all",
                "q": ledger_q.strip(),
                "limit": safe_limit,
            },
            "active_tab": active_tab,
            "wild_audit": wild_audit,
            "harvest_audit": harvest_audit,
            "harvest_suspects": harvest_suspects,
            "dragons": dragons_sorted,
            "heroics": heroics,
            "mythics": mythics,
            "legendaries": legendaries,
            "admin_gift_items": ADMIN_GIFT_ITEMS,
            "donate_month": sel_donate_month,
            "cur_month_key": cur_month_key,
            "prev_month_key": prev_month_key,
            "donate_lb": donate_lb,
            "donate_payouts": donate_payouts,
            "party_buff_remaining_min": party_buff_remaining_min,
            "elements": catalog.elements,
            "active_race": active_race,
            "next_season_no": next_season_no,
            "active_race_max_lap": active_race_max_lap,
            "active_race_qualify_lap": active_race_qualify_lap,
            "race_lb": race_lb,
            "selected_uid": selected_uid.strip(),
            "msg": msg,
            "err": err,
            "counter": counter_ctx,
        },
    )


@app.get("/admin/api/ledger")
async def admin_api_ledger(
    request: Request,
    user_id: str = "",
    currency: str = "",
    direction: str = "",
    category: str = "all",
    q: str = "",
    limit: int = 80,
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    parsed_uid = int(user_id.strip()) if user_id.strip().isdigit() else None
    safe_limit = max(10, min(200, int(limit or 80)))
    db = await open_db(_get_db_path(request))
    try:
        entries = await query_ledger_entries(
            db,
            user_id=parsed_uid,
            currency=currency.strip().lower() or None,
            direction=direction.strip().lower() or None,
            category=category.strip().lower() or "all",
            q=q,
            limit=safe_limit,
        )
    finally:
        await db.close()

    by_curr: dict[str, dict[str, int]] = {
        "gold": {"in": 0, "out": 0},
        "gems": {"in": 0, "out": 0},
        "food": {"in": 0, "out": 0},
    }
    for e in entries:
        c = str(e.get("currency") or "")
        d = int(e.get("delta") or 0)
        if c in by_curr:
            if d >= 0:
                by_curr[c]["in"] += d
            else:
                by_curr[c]["out"] += abs(d)

    return JSONResponse(
        {"ok": True, "entries": entries, "total": len(entries), "summary": by_curr},
        headers={"Cache-Control": "no-store"},
    )


def _resolve_target_user_id(user_id: str, custom_user_id: str) -> int:
    raw = (custom_user_id or "").strip() or (user_id or "").strip()
    if not raw or not raw.isdigit():
        raise ValueError("Vui lòng chọn người chơi từ danh sách hoặc nhập Discord User ID hợp lệ.")
    return int(raw)


@app.post("/admin/grant_currency")
async def admin_grant_currency(
    request: Request,
    user_id: str = Form(""),
    custom_user_id: str = Form(""),
    currency: str = Form(...),
    delta: int = Form(...),
    bonus_delta: int = Form(0),
    reason: str = Form("admin_donate"),
    bill_ref: str = Form(""),
    count_vip: int = Form(1),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    try:
        target_uid = _resolve_target_user_id(user_id, custom_user_id)
    except ValueError as exc:
        return RedirectResponse(url=f"/admin?err={exc}", status_code=303)
    db = await open_db(_get_db_path(request))
    try:
        if bonus_delta < 0:
            raise ValueError("Số lượng khuyến mãi không được âm.")
        if delta == 0 and bonus_delta == 0:
            raise ValueError("Số lượng và khuyến mãi không thể cùng bằng 0.")
        prow = await ensure_player(db, target_uid)
        uname = prow.get("username") or str(target_uid)
        ref = bill_ref.strip() or None
        ts = int(time.time())
        new_bal = 0
        vres: dict[str, Any] | None = None

        await db.execute("BEGIN IMMEDIATE")
        try:
            raw_reason = reason.strip() or "admin_grant"
            should_count_donate = (
                currency == "gems"
                and delta > 0
                and bool(count_vip)
                and not is_non_donate_reason(raw_reason)
            )
            effective_reason = raw_reason
            if currency == "gems" and delta > 0 and not should_count_donate and "donate" in raw_reason.lower():
                effective_reason = "admin_gift_no_vip"

            if delta != 0:
                new_bal = await mutate_currency_in_tx(
                    db, target_uid, currency, delta, effective_reason, ref_id=ref, ts=ts, track_gem_spend=False
                )
            if bonus_delta > 0:
                bonus_ref = f"{ref}:bonus" if (ref and delta != 0) else ref
                new_bal = await mutate_currency_in_tx(
                    db, target_uid, currency, bonus_delta, "promo_bonus", ref_id=bonus_ref, ts=ts
                )
            if should_count_donate:
                vres = await record_vip_donation_in_tx(db, target_uid, delta, ts)
            await db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                await db.execute("ROLLBACK")
            raise

        vip_msg = ""
        if vres is not None:
            if vres["leveled_up"]:
                vip_msg = f"+|+👑+Lên+VIP+{vres['new_vip_level']}+(Tổng+donate:+{vres['donated_gems']:,}+💎)"
            else:
                vip_msg = f"+|+VIP+{vres['new_vip_level']}+(Tổng+donate:+{vres['donated_gems']:,}+💎)"
        if delta != 0 and bonus_delta > 0:
            summary_txt = f"{delta:+d}+{currency}+(+{bonus_delta:,}+khuyến+mãi+không+tính+VIP)"
        elif bonus_delta > 0:
            summary_txt = f"+{bonus_delta:,}+{currency}+(khuyến+mãi+không+tính+VIP)"
        else:
            summary_txt = f"{delta:+d}+{currency}"
        return RedirectResponse(
            url=f"/admin?tab=ledger&selected_uid={target_uid}&msg=Đã+cập+nhật+{summary_txt}+cho+{uname}+({target_uid})+-+Số+dư:+{new_bal:,}{vip_msg}",
            status_code=303,
        )
    except (ValueError, InsufficientFundsError, DuplicateTransactionError) as exc:
        return RedirectResponse(url=f"/admin?tab=ledger&selected_uid={target_uid}&err={exc}", status_code=303)
    finally:
        await db.close()


@app.get("/admin/api/player_assets")
async def admin_api_player_assets(request: Request, user_id: str = ""):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    raw_uid = user_id.strip()
    if not raw_uid.isdigit():
        return JSONResponse({"ok": False, "error": "Invalid user_id"}, status_code=400)
    uid = int(raw_uid)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_get_db_path(request))
    try:
        prow = await (
            await db.execute(
                """
                SELECT p.user_id, p.username, p.gold, p.food, p.gems, p.vip_level,
                       COALESCE(v.donated_gems, 0) AS donated_gems
                FROM players p
                LEFT JOIN player_vip_stats v ON v.user_id = p.user_id
                WHERE p.user_id = ?
                """,
                (uid,),
            )
        ).fetchone()
        if prow is None:
            return JSONResponse({"ok": False, "error": "Không tìm thấy người chơi."}, status_code=404)

        j_rows = await (
            await db.execute(
                "SELECT rarity, amount FROM player_joker_orbs WHERE user_id = ? AND amount > 0",
                (uid,),
            )
        ).fetchall()
        rarity_order = ("H", "M", "L", "E", "VR", "R", "C")
        j_map = {str(r["rarity"]): int(r["amount"]) for r in j_rows}
        joker_orbs = [{"rarity": r, "amount": j_map[r]} for r in rarity_order if j_map.get(r, 0) > 0]

        o_rows = await (
            await db.execute(
                "SELECT species_id, amount FROM player_orbs WHERE user_id = ? AND amount > 0 ORDER BY amount DESC LIMIT 30",
                (uid,),
            )
        ).fetchall()
        orbs = []
        for r in o_rows:
            sid = str(r["species_id"])
            sp = catalog.dragons.get(sid)
            orbs.append(
                {
                    "species_id": sid,
                    "name_vi": sp.name_vi if sp else sid,
                    "rarity": sp.rarity if sp else "?",
                    "amount": int(r["amount"]),
                }
            )

        rog_run = await (
            await db.execute(
                """
                SELECT COALESCE(SUM(total_gold_earned), 0) AS g,
                       COALESCE(SUM(total_food_earned), 0) AS f
                FROM roguelike_runs WHERE user_id = ?
                """,
                (uid,),
            )
        ).fetchone()
        rog_rec = await (
            await db.execute(
                "SELECT COALESCE(MAX(best_floor), 0) AS bf FROM roguelike_weekly_records WHERE user_id = ?",
                (uid,),
            )
        ).fetchone()

        player_out = dict(prow)
        player_out["user_id"] = str(player_out["user_id"])
        return JSONResponse(
            {
                "ok": True,
                "player": player_out,
                "joker_orbs": joker_orbs,
                "orbs": orbs,
                "roguelike": {
                    "best_floor": int(rog_rec["bf"]) if rog_rec else 0,
                    "gold_earned": int(rog_run["g"]) if rog_run else 0,
                    "food_earned": int(rog_run["f"]) if rog_run else 0,
                },
            },
            headers={"Cache-Control": "no-store"},
        )
    finally:
        await db.close()


@app.post("/admin/clawback_resources")
async def admin_clawback_resources(
    request: Request,
    user_id: str = Form(""),
    custom_user_id: str = Form(""),
    gold_amount: int = Form(0),
    food_amount: int = Form(0),
    gems_amount: int = Form(0),
    reduce_donated_gems: int = Form(0),
    joker_rarity: str = Form(""),
    joker_amount: int = Form(0),
    orb_species_id: str = Form(""),
    orb_amount: int = Form(0),
    clamp_to_balance: int = Form(1),
    reason: str = Form("admin_clawback"),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    try:
        target_uid = _resolve_target_user_id(user_id, custom_user_id)
    except ValueError as exc:
        return RedirectResponse(url=f"/admin?tab=players&err={quote_plus(str(exc))}", status_code=303)

    db = await open_db(_get_db_path(request))
    try:
        if any(x < 0 for x in (gold_amount, food_amount, gems_amount, joker_amount, orb_amount)):
            raise ValueError("Số lượng thu hồi phải lớn hơn hoặc bằng 0.")
        if gold_amount == 0 and food_amount == 0 and gems_amount == 0 and joker_amount == 0 and orb_amount == 0:
            raise ValueError("Vui lòng nhập ít nhất 1 loại tài nguyên cần thu hồi (> 0).")

        clean_reason = reason.strip() or "admin_clawback"
        if not clean_reason.lower().startswith("admin_clawback"):
            clean_reason = f"admin_clawback:{clean_reason}"
        ts = int(time.time())
        catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
        summary_parts: list[str] = []

        await db.execute("BEGIN IMMEDIATE")
        try:
            prow = await (
                await db.execute(
                    "SELECT username, gold, food, gems, vip_level FROM players WHERE user_id = ?",
                    (target_uid,),
                )
            ).fetchone()
            if prow is None:
                raise ValueError(f"Không tìm thấy người chơi ID {target_uid}.")
            uname = str(prow["username"] or target_uid)

            gems_deducted = 0
            for curr, label, req in (
                ("gold", "Vàng", gold_amount),
                ("food", "Trái Cây", food_amount),
                ("gems", "Gems", gems_amount),
            ):
                if req <= 0:
                    continue
                have = int(prow[curr])
                deduct = min(req, have) if clamp_to_balance else req
                if deduct > 0:
                    await mutate_currency_in_tx(db, target_uid, curr, -deduct, clean_reason, ts=ts, track_gem_spend=False)
                    summary_parts.append(f"-{deduct:,} {label}")
                    if curr == "gems":
                        gems_deducted = deduct

            if gems_deducted > 0 and reduce_donated_gems:
                vrow = await (
                    await db.execute(
                        "SELECT donated_gems FROM player_vip_stats WHERE user_id = ?",
                        (target_uid,),
                    )
                ).fetchone()
                if vrow is not None:
                    new_donated = max(0, int(vrow["donated_gems"]) - gems_deducted)
                    new_vip = calc_vip_level(new_donated)
                    await db.execute(
                        "UPDATE player_vip_stats SET donated_gems = ?, updated_at = ? WHERE user_id = ?",
                        (new_donated, ts, target_uid),
                    )
                    await db.execute(
                        "UPDATE players SET vip_level = ?, updated_at = ? WHERE user_id = ?",
                        (new_vip, ts, target_uid),
                    )
                    summary_parts.append(f"Donate→{new_donated:,} (VIP {new_vip})")

            if joker_amount > 0:
                jr = joker_rarity.strip().upper()
                if jr not in RARITY_META:
                    raise ValueError("Bậc hiếm Joker Orb không hợp lệ.")
                jrow = await (
                    await db.execute(
                        "SELECT amount FROM player_joker_orbs WHERE user_id = ? AND rarity = ?",
                        (target_uid, jr),
                    )
                ).fetchone()
                have_j = int(jrow["amount"]) if jrow is not None else 0
                deduct_j = min(joker_amount, have_j) if clamp_to_balance else joker_amount
                if not clamp_to_balance and have_j < deduct_j:
                    raise ValueError(f"Không đủ Joker Orb {jr}: đang có {have_j}, yêu cầu thu hồi {deduct_j}.")
                if deduct_j > 0:
                    await db.execute(
                        "UPDATE player_joker_orbs SET amount = ? WHERE user_id = ? AND rarity = ?",
                        (have_j - deduct_j, target_uid, jr),
                    )
                    summary_parts.append(f"-{deduct_j:,} Joker {jr}")

            if orb_amount > 0:
                sid = orb_species_id.strip().zfill(3)
                if sid not in catalog.dragons:
                    raise ValueError("Mã loài Rồng thu hồi Mảnh không hợp lệ.")
                orow = await (
                    await db.execute(
                        "SELECT amount FROM player_orbs WHERE user_id = ? AND species_id = ?",
                        (target_uid, sid),
                    )
                ).fetchone()
                have_o = int(orow["amount"]) if orow is not None else 0
                deduct_o = min(orb_amount, have_o) if clamp_to_balance else orb_amount
                if deduct_o > 0:
                    await deduct_orbs_in_tx(db, target_uid, sid, deduct_o)
                    summary_parts.append(f"-{deduct_o:,} Mảnh #{sid}")

            await db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                await db.execute("ROLLBACK")
            raise

        note = (
            f"Đã thu hồi {', '.join(summary_parts)} của {uname} ({target_uid})"
            if summary_parts
            else f"Số dư các mục chọn của {uname} ({target_uid}) đều đã bằng 0."
        )
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&msg={quote_plus(note)}",
            status_code=303,
        )
    except (ValueError, InsufficientFundsError) as exc:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus(str(exc))}",
            status_code=303,
        )
    finally:
        await db.close()


@app.post("/admin/grant_equipment")
async def admin_grant_equipment(
    request: Request,
    user_id: str = Form(""),
    custom_user_id: str = Form(""),
    slot_type: str = Form("RANDOM"),
    rarity: str = Form("ORANGE"),
    enhance_level: int = Form(0),
    quantity: int = Form(1),
    trade_locked: int = Form(0),
    enhance_stones: int = Form(0),
    protect_stones: int = Form(0),
    lock_stones: int = Form(0),
    prismatic_cores: int = Form(0),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    try:
        target_uid = _resolve_target_user_id(user_id, custom_user_id)
    except ValueError as exc:
        return RedirectResponse(url=f"/admin?tab=players&err={quote_plus(str(exc))}", status_code=303)

    import random
    enh = max(0, min(MAX_EQUIP_ENHANCE, int(enhance_level or 0)))
    qty = max(0, min(20, int(quantity or 0)))
    tc = 1 if int(trade_locked or 0) >= 1 else 0
    e_stones = max(0, min(100_000, int(enhance_stones or 0)))
    p_stones = max(0, min(10_000, int(protect_stones or 0)))
    l_stones = max(0, min(10_000, int(lock_stones or 0)))
    p_cores = max(0, min(1_000, int(prismatic_cores or 0)))

    rar = rarity.strip().upper()
    if rar not in EQUIP_RARITIES:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus('Phẩm chất trang bị không hợp lệ!')}",
            status_code=303,
        )
    sl_in = slot_type.strip().upper()
    if sl_in != "RANDOM" and sl_in not in EQUIP_SLOTS:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus('Loại slot trang bị không hợp lệ!')}",
            status_code=303,
        )
    if qty == 0 and (e_stones + p_stones + l_stones + p_cores) == 0:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus('Cần chọn ít nhất 1 trang bị hoặc 1 nguyên liệu để tặng!')}",
            status_code=303,
        )

    db = await open_db(_get_db_path(request))
    try:
        await ensure_player(db, target_uid)
        ts = int(time.time())
        granted_titles: list[str] = []
        await db.execute("BEGIN IMMEDIATE")
        try:
            for _ in range(qty):
                picked_slot = random.choice(EQUIP_SLOT_ORDER) if sl_in == "RANDOM" else sl_in
                it = await grant_equipment_in_tx(
                    db,
                    target_uid,
                    picked_slot,
                    rar,
                    enhance_level=enh,
                    trade_count=tc,
                    now=ts,
                )
                granted_titles.append(it["title_vi"])
            if (e_stones + p_stones + l_stones + p_cores) > 0:
                await grant_equipment_materials_in_tx(
                    db,
                    target_uid,
                    enhance_stones=e_stones,
                    protect_stones=p_stones,
                    lock_stones=l_stones,
                    prismatic_cores=p_cores,
                    now=ts,
                )
            await db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                await db.execute("ROLLBACK")
            raise

        parts: list[str] = []
        if granted_titles:
            preview = ", ".join(granted_titles[:3]) + (f" (+{len(granted_titles)-3})" if len(granted_titles) > 3 else "")
            parts.append(f"{len(granted_titles)}x Trang bị ({preview})")
        if e_stones:
            parts.append(f"+{e_stones:,} Đá Cường Hóa")
        if p_stones:
            parts.append(f"+{p_stones:,} Đá Bảo Hộ")
        if l_stones:
            parts.append(f"+{l_stones:,} Đá Khóa Dòng")
        if p_cores:
            parts.append(f"+{p_cores:,} Hồn Thạch 7 Màu")
        msg_txt = f"Đã tặng cho ID {target_uid}: " + " • ".join(parts)
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&msg={quote_plus(msg_txt)}",
            status_code=303,
        )
    except ValueError as exc:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus(str(exc))}",
            status_code=303,
        )
    finally:
        await db.close()


@app.post("/admin/sync_vip")
async def admin_sync_vip(request: Request):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    db = await open_db(_get_db_path(request))
    try:
        synced = await backfill_vip_from_ledger(db)
        return RedirectResponse(
            url=f"/admin?tab=players&msg=Đã+đồng+bộ+VIP+từ+sổ+cái+cho+{len(synced)}+người+chơi+đã+donate!",
            status_code=303,
        )
    finally:
        await db.close()


@app.post("/admin/grant_dragon")
async def admin_grant_dragon(
    request: Request,
    user_id: str = Form(""),
    custom_user_id: str = Form(""),
    species_id: str = Form(...),
    level: int = Form(1),
    stars: int = Form(0),
    is_shiny: int = Form(0),
    trade_locked: int = Form(0),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    try:
        target_uid = _resolve_target_user_id(user_id, custom_user_id)
    except ValueError as exc:
        return RedirectResponse(url=f"/admin?tab=players&err={quote_plus(str(exc))}", status_code=303)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    sid = species_id.zfill(3)
    if sid not in catalog.dragons:
        return RedirectResponse(url="/admin?tab=players&err=Mã+rồng+không+tồn+tại", status_code=303)
    lv = max(1, min(MAX_LEVEL, level))
    st = max(0, min(MAX_STARS, stars))
    locked_flag = 1 if trade_locked else 0
    ts = int(time.time())

    db = await open_db(_get_db_path(request))
    try:
        prow = await ensure_player(db, target_uid)
        uname = prow.get("username") or str(target_uid)
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, trade_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, NULL, 'IDLE', ?, ?)
            """,
            (uuid.uuid4().hex, target_uid, sid, lv, st, 1 if is_shiny else 0, locked_flag, ts),
        )
        await db.execute("COMMIT")
        sp = catalog.dragons[sid]
        shiny_tag = " ✨ Shiny" if is_shiny else ""
        lock_tag = " 🔒 Khóa Trade" if locked_flag else ""
        msg_txt = f"Đã tặng {sp.name_vi} Lv.{lv} {st}★{shiny_tag}{lock_tag} cho {uname} ({target_uid})"
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&msg={quote_plus(msg_txt)}",
            status_code=303,
        )
    finally:
        await db.close()


@app.post("/admin/grant_item")
async def admin_grant_item(
    request: Request,
    user_id: str = Form(""),
    custom_user_id: str = Form(""),
    item_type: str = Form(...),
    amount: int = Form(1),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    try:
        target_uid = _resolve_target_user_id(user_id, custom_user_id)
    except ValueError as exc:
        return RedirectResponse(url=f"/admin?tab=players&err={quote_plus(str(exc))}", status_code=303)

    db = await open_db(_get_db_path(request))
    try:
        await ensure_player(db, target_uid)
        res = await admin_grant_item_package(db, target_uid, item_type, amount)
        msg_txt = f"Đã cấp quà cho {res['username']} ({target_uid}): {res['summary_vi']}"
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&msg={quote_plus(msg_txt)}",
            status_code=303,
        )
    except ValueError as exc:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus(str(exc))}",
            status_code=303,
        )
    finally:
        await db.close()


@app.post("/admin/grant_equipment")
async def admin_grant_equipment(
    request: Request,
    user_id: str = Form(""),
    custom_user_id: str = Form(""),
    slot_type: str = Form("RANDOM"),
    rarity: str = Form("ORANGE"),
    enhance_level: int = Form(0),
    quantity: int = Form(1),
    trade_locked: int = Form(0),
    enhance_stones: int = Form(0),
    protect_stones: int = Form(0),
    lock_stones: int = Form(0),
    prismatic_cores: int = Form(0),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    try:
        target_uid = _resolve_target_user_id(user_id, custom_user_id)
    except ValueError as exc:
        return RedirectResponse(url=f"/admin?tab=players&err={quote_plus(str(exc))}", status_code=303)

    import random
    enh = max(0, min(MAX_EQUIP_ENHANCE, int(enhance_level or 0)))
    qty = max(0, min(20, int(quantity or 0)))
    tc = 1 if int(trade_locked or 0) >= 1 else 0
    e_stones = max(0, min(100_000, int(enhance_stones or 0)))
    p_stones = max(0, min(10_000, int(protect_stones or 0)))
    l_stones = max(0, min(10_000, int(lock_stones or 0)))
    p_cores = max(0, min(1_000, int(prismatic_cores or 0)))

    rar = rarity.strip().upper()
    if rar not in EQUIP_RARITIES:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus('Phẩm chất trang bị không hợp lệ!')}",
            status_code=303,
        )
    sl_in = slot_type.strip().upper()
    if sl_in != "RANDOM" and sl_in not in EQUIP_SLOTS:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus('Loại slot trang bị không hợp lệ!')}",
            status_code=303,
        )
    if qty == 0 and (e_stones + p_stones + l_stones + p_cores) == 0:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus('Cần chọn ít nhất 1 trang bị hoặc 1 nguyên liệu để tặng!')}",
            status_code=303,
        )

    db = await open_db(_get_db_path(request))
    try:
        await ensure_player(db, target_uid)
        ts = int(time.time())
        granted_titles: list[str] = []
        await db.execute("BEGIN IMMEDIATE")
        try:
            for _ in range(qty):
                picked_slot = random.choice(EQUIP_SLOT_ORDER) if sl_in == "RANDOM" else sl_in
                it = await grant_equipment_in_tx(
                    db,
                    target_uid,
                    picked_slot,
                    rar,
                    enhance_level=enh,
                    trade_count=tc,
                    now=ts,
                )
                granted_titles.append(it["title_vi"])
            if (e_stones + p_stones + l_stones + p_cores) > 0:
                await grant_equipment_materials_in_tx(
                    db,
                    target_uid,
                    enhance_stones=e_stones,
                    protect_stones=p_stones,
                    lock_stones=l_stones,
                    prismatic_cores=p_cores,
                    now=ts,
                )
            await db.execute("COMMIT")
        except Exception:
            if db.in_transaction:
                await db.execute("ROLLBACK")
            raise

        parts: list[str] = []
        if granted_titles:
            preview = ", ".join(granted_titles[:3]) + (f" (+{len(granted_titles)-3})" if len(granted_titles) > 3 else "")
            parts.append(f"{len(granted_titles)}x Trang bị ({preview})")
        if e_stones:
            parts.append(f"+{e_stones:,} Đá Cường Hóa")
        if p_stones:
            parts.append(f"+{p_stones:,} Đá Bảo Hộ")
        if l_stones:
            parts.append(f"+{l_stones:,} Đá Khóa Dòng")
        if p_cores:
            parts.append(f"+{p_cores:,} Hồn Thạch 7 Màu")
        msg_txt = f"Đã tặng cho ID {target_uid}: " + " • ".join(parts)
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&msg={quote_plus(msg_txt)}",
            status_code=303,
        )
    except ValueError as exc:
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&err={quote_plus(str(exc))}",
            status_code=303,
        )
    finally:
        await db.close()


@app.post("/admin/donate/grant_reward")
async def admin_grant_donate_reward(
    request: Request,
    month_key: str = Form(...),
    rank: int = Form(...),
    dragon_species_id: str = Form(...),
    activate_fireworks: int = Form(0),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_get_db_path(request))
    try:
        res = await grant_monthly_donate_rank_reward(
            db,
            catalog,
            month_key=month_key,
            rank=rank,
            dragon_species_id=dragon_species_id,
            activate_fireworks=bool(activate_fireworks),
        )
        msg_txt = (
            f"Đã trao trọn gói Top #{res['rank']} Donate Tháng {res['month_label']} "
            f"cho {res['username']} ({res['user_id']}): {res['summary_vi']}"
        )
        return RedirectResponse(
            url=f"/admin?tab=events&donate_month={quote_plus(res['month_key'])}&msg={quote_plus(msg_txt)}",
            status_code=303,
        )
    except ValueError as exc:
        return RedirectResponse(
            url=f"/admin?tab=events&donate_month={quote_plus(month_key.strip())}&err={quote_plus(str(exc))}",
            status_code=303,
        )
    finally:
        await db.close()


@app.post("/admin/grant_orbs")
async def admin_grant_orbs(
    request: Request,
    user_id: str = Form(""),
    custom_user_id: str = Form(""),
    species_id: str = Form(...),
    amount: int = Form(...),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    try:
        target_uid = _resolve_target_user_id(user_id, custom_user_id)
    except ValueError as exc:
        return RedirectResponse(url=f"/admin?err={exc}", status_code=303)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    sid = species_id.zfill(3)
    if sid not in catalog.dragons or amount <= 0:
        return RedirectResponse(url="/admin?err=Tham+số+Mảnh+không+hợp+lệ", status_code=303)
    db = await open_db(_get_db_path(request))
    try:
        prow = await ensure_player(db, target_uid)
        uname = prow.get("username") or str(target_uid)
        await db.execute("BEGIN IMMEDIATE")
        total = await grant_orbs_in_tx(db, target_uid, sid, amount)
        await db.execute("COMMIT")
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&msg=Đã+cấp+{amount}+Mảnh+#{sid}+cho+{uname}+({target_uid})+-+Tổng:+{total}",
            status_code=303,
        )
    finally:
        await db.close()


@app.post("/admin/race/start")
async def admin_start_race(
    request: Request,
    season_no: str = Form(""),
    heroic_species_id: str = Form("056"),
    duration_days: int = Form(7),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    from urllib.parse import quote_plus

    db = await open_db(_get_db_path(request))
    try:
        parsed_season = int(season_no.strip()) if season_no.strip().isdigit() else None
        safe_days = max(1, min(30, int(duration_days)))
        res = await start_heroic_race(db, parsed_season, heroic_species_id.zfill(3), safe_days)
        msg_txt = f"Đã mở Heroic Race Mùa {res['season_no']} ({res['max_lap']} Vòng / {res['duration_days']} Ngày)"
        return RedirectResponse(
            url=f"/admin?tab=events&msg={quote_plus(msg_txt)}",
            status_code=303,
        )
    except Exception as exc:
        return RedirectResponse(url=f"/admin?tab=events&err={quote_plus(str(exc))}", status_code=303)
    finally:
        await db.close()


@app.post("/admin/race/update_prize")
async def admin_update_race_prize(
    request: Request,
    race_id: int = Form(...),
    heroic_species_id: str = Form(...),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    from urllib.parse import quote_plus

    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_get_db_path(request))
    try:
        res = await update_active_race_prize(db, catalog, race_id, heroic_species_id)
        msg_txt = f"Đã đổi quà Heroic Race Mùa #{res['season_no']}: #{res['old_species_id']} → #{res['new_species_id']} {res['new_name_vi']}"
        return RedirectResponse(url=f"/admin?tab=events&msg={quote_plus(msg_txt)}", status_code=303)
    except Exception as exc:
        return RedirectResponse(url=f"/admin?tab=events&err={quote_plus(str(exc))}", status_code=303)
    finally:
        await db.close()


@app.post("/admin/race/settle")
async def admin_settle_race(request: Request, race_id: int = Form(...)):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_get_db_path(request))
    try:
        res = await settle_heroic_race(db, catalog, race_id)
        return RedirectResponse(
            url=f"/admin?tab=events&msg=Đã+chốt+sổ+Heroic+Race+Mùa+{race_id}+({len(res['payouts'])}+người+nhận+thưởng)",
            status_code=303,
        )
    except Exception as exc:
        return RedirectResponse(url=f"/admin?tab=events&err={exc}", status_code=303)
    finally:
        await db.close()


@app.post("/admin/alliance/assign")
async def admin_alliance_assign(
    request: Request,
    user_id: str = Form(""),
    custom_user_id: str = Form(""),
    alliance_id: str = Form(...),
    role: str = Form("member"),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    try:
        target_uid = _resolve_target_user_id(user_id, custom_user_id)
    except ValueError as exc:
        return RedirectResponse(url=f"/admin?err={exc}", status_code=303)

    db = await open_db(_get_db_path(request))
    try:
        await ensure_player(db, target_uid)
        role_val = None if alliance_id == "none" else (role if role in ROLE_SPECS else "member")
        res = await admin_assign_alliance_member(db, target_uid, alliance_id, role=role_val)
        if res["action"] == "removed":
            note = f"Đã gỡ {res['target_name']} ({target_uid}) khỏi Bang Hội"
        else:
            rs = ROLE_SPECS[res["role"]]
            note = f"Đã xếp {res['target_name']} ({target_uid}) vào {res['alliance_name']} ({rs.name_vi})"
        from urllib.parse import quote_plus
        return RedirectResponse(
            url=f"/admin?tab=players&selected_uid={target_uid}&msg={quote_plus(note)}",
            status_code=303,
        )
    except Exception as exc:
        from urllib.parse import quote_plus
        return RedirectResponse(url=f"/admin?tab=players&err={quote_plus(str(exc))}", status_code=303)
    finally:
        await db.close()


@app.post("/admin/harvest-guard/action")
async def admin_harvest_guard_action(
    request: Request,
    user_id: str = Form(...),
    mode: str = Form(...),
    duration_minutes: str = Form(""),
):
    if not _is_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    from urllib.parse import quote_plus

    if not user_id.strip().isdigit():
        return RedirectResponse(url="/admin?err=User+ID+không+hợp+lệ", status_code=303)
    target_uid = int(user_id.strip())
    dur_val: int | None = None
    if duration_minutes.strip():
        if not duration_minutes.strip().isdigit():
            return RedirectResponse(url="/admin?err=Thời+lượng+khóa+phải+là+số+phút+hợp+lệ", status_code=303)
        dur_val = int(duration_minutes.strip())

    db = await open_db(_get_db_path(request))
    try:
        await ensure_player(db, target_uid)
        res = await admin_update_harvest_guard(db, target_uid, mode, duration_minutes=dur_val)
        if mode == "reset":
            note = f"Đã reset điểm nghi vấn & mở khóa tài khoản {target_uid}"
        elif mode == "force_captcha":
            note = f"Đã bật bắt buộc CAPTCHA cho lượt thu hoạch kế tiếp của tài khoản {target_uid}"
        else:
            note = f"Đã khóa/ban tạm {res['duration_label']} (thu hoạch & săn rồng lạc) cho tài khoản {target_uid}"
        return RedirectResponse(url=f"/admin?tab=security&msg={quote_plus(note)}", status_code=303)
    except Exception as exc:
        return RedirectResponse(url=f"/admin?tab=security&err={quote_plus(str(exc))}", status_code=303)
    finally:
        await db.close()
