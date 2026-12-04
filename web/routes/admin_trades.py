from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import InsufficientFundsError
from bot.engine.empower_engine import accept_trade_offer
from bot.engine.market_engine import buy_market_listing
from bot.engine.trade_hub_engine import (
    admin_cancel_market_listing,
    admin_cancel_trade_offer,
    get_unified_trades_snapshot,
)

router = APIRouter()
admin_serializer = URLSafeTimedSerializer(settings.web_admin_secret, salt="dragon-realm-admin")


def _is_admin_authed(request: Request) -> bool:
    token = request.cookies.get("dr_admin_session")
    if not token:
        return False
    try:
        data = admin_serializer.loads(token, max_age=86400 * 7)
        return data.get("role") == "admin"
    except BadSignature:
        return False


def _db_path(request: Request) -> Path:
    return Path(getattr(request.app.state, "db_path", settings.database_path))


def _sse_frame(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get("/admin/api/trades")
async def admin_api_trades(request: Request, limit: int = 40):
    if not _is_admin_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        snap = await get_unified_trades_snapshot(db, catalog, include_history=True, limit=max(10, min(100, limit)))
    finally:
        await db.close()
    return JSONResponse(
        {"ok": True, **snap},
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@router.get("/admin/trades/stream")
async def admin_trades_sse(request: Request, once: int = 0):
    """
    Realtime Server-Sent Events (SSE) stream for Web Admin Chrome Notifications.
    Polls shared SQLite WAL every 2s cleanly (zero persistent write lock) and emits:
      - `snapshot`: initial payload & whenever any listing/trade changes
      - `new_trade`: whenever a brand-new OPEN Dragon/Food listing or Orb trade appears
    """
    if not _is_admin_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)

    db_path = _db_path(request)
    catalog = load_catalog(settings.data_dir, active_phase=4)

    async def event_gen() -> AsyncGenerator[str, None]:
        last_fp = ""
        max_market_id = 0
        max_orb_id = 0
        initialized = False
        idle_ticks = 0
        max_ticks = 15  # Rotate stream cleanly every ~30s so proxy/uvicorn restarts never stall

        try:
            for _ in range(max_ticks):
                if await request.is_disconnected():
                    break

                db = await open_db(db_path)
                try:
                    snap = await get_unified_trades_snapshot(db, catalog, include_history=True, limit=40)
                finally:
                    await db.close()

                if not initialized:
                    initialized = True
                    last_fp = snap["fingerprint"]
                    max_market_id = int(snap["latest_open_market_id"])
                    max_orb_id = int(snap["latest_open_orb_id"])
                    yield _sse_frame("snapshot", snap)
                    if once:
                        break
                else:
                    # Emit dedicated `new_trade` alerts for any newly opened Market or Orb trade
                    new_markets = [
                        m
                        for m in snap["market_listings"]
                        if m["status"] == "OPEN" and int(m["listing_id"]) > max_market_id
                    ]
                    for m in sorted(new_markets, key=lambda x: x["listing_id"]):
                        max_market_id = max(max_market_id, int(m["listing_id"]))
                        kind_title = "🐉 Trade Rồng Mới!" if m["item_type"] == "DRAGON" else "🍖 Trade Trái Cây Mới!"
                        yield _sse_frame(
                            "new_trade",
                            {
                                "kind": "market",
                                "item_type": m["item_type"],
                                "id": m["listing_id"],
                                "notif_title": f"{kind_title} (#{m['listing_id']})",
                                "notif_body": m["notif_body"],
                                "icon": m["sprite"] or "",
                            },
                        )

                    new_orbs = [
                        o
                        for o in snap["orb_trades"]
                        if o["status"] == "OPEN" and int(o["trade_id"]) > max_orb_id
                    ]
                    for o in sorted(new_orbs, key=lambda x: x["trade_id"]):
                        max_orb_id = max(max_orb_id, int(o["trade_id"]))
                        yield _sse_frame(
                            "new_trade",
                            {
                                "kind": "orb",
                                "item_type": "ORB",
                                "id": o["trade_id"],
                                "notif_title": f"🔮 Lệnh Đổi Mảnh Mới! (#{o['trade_id']})",
                                "notif_body": o["notif_body"],
                                "icon": o["give_sprite"] or "",
                            },
                        )

                    if snap["fingerprint"] != last_fp:
                        last_fp = snap["fingerprint"]
                        idle_ticks = 0
                        yield _sse_frame("snapshot", snap)
                    else:
                        idle_ticks += 1
                        if idle_ticks >= 10:
                            idle_ticks = 0
                            yield ": ping\n\n"

                await asyncio.sleep(2.0)
        except asyncio.CancelledError:
            return

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/admin/api/trades/market/{listing_id}/buy")
async def admin_quick_buy_market(request: Request, listing_id: int):
    if not _is_admin_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    body = await request.json()
    try:
        buyer_id = int(str(body.get("buyer_id") or "0").strip())
    except (ValueError, TypeError):
        return JSONResponse({"ok": False, "error": "Vui lòng chọn tài khoản người mua hợp lệ!"}, status_code=400)
    if buyer_id <= 0:
        return JSONResponse({"ok": False, "error": "Vui lòng chọn tài khoản thao tác ở thanh công cụ trước!"}, status_code=400)

    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await buy_market_listing(db, catalog, listing_id, buyer_id)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=True, limit=40)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    icon = "💎" if res["price_currency"] == "gems" else "🪙"
    item_desc = (
        f"Rồng #{res['species_id']} {res['name_vi']} Lv.{res['level']}"
        if res["item_type"] == "DRAGON"
        else f"{res['food_amount']:,} 🍖 Trái Cây"
    )
    msg = f"Đã mua thành công #{listing_id} ({item_desc}) với giá {res['price_amount']:,} {icon}!"
    return JSONResponse({"ok": True, "message": msg, "result": res, "snapshot": snap})


@router.post("/admin/api/trades/market/{listing_id}/cancel")
async def admin_quick_cancel_market(request: Request, listing_id: int):
    if not _is_admin_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await admin_cancel_market_listing(db, listing_id)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=True, limit=40)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    refund_note = f" (đã hoàn {res['refunded_food']:,} 🍖 về người bán)" if res["refunded_food"] > 0 else ""
    msg = f"Admin đã hủy tin rao #{listing_id}{refund_note}."
    return JSONResponse({"ok": True, "message": msg, "result": res, "snapshot": snap})


@router.post("/admin/api/trades/orb/{trade_id}/accept")
async def admin_quick_accept_orb(request: Request, trade_id: int):
    if not _is_admin_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    body = await request.json()
    try:
        acceptor_id = int(str(body.get("acceptor_id") or "0").strip())
    except (ValueError, TypeError):
        return JSONResponse({"ok": False, "error": "Vui lòng chọn tài khoản khớp lệnh hợp lệ!"}, status_code=400)
    if acceptor_id <= 0:
        return JSONResponse({"ok": False, "error": "Vui lòng chọn tài khoản thao tác ở thanh công cụ trước!"}, status_code=400)

    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await accept_trade_offer(db, trade_id, acceptor_id)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=True, limit=40)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    give_sp = catalog.dragons.get(res["give_species_id"])
    want_sp = catalog.dragons.get(res["want_species_id"])
    g_name = give_sp.name_vi if give_sp else f"#{res['give_species_id']}"
    w_name = want_sp.name_vi if want_sp else f"#{res['want_species_id']}"
    tax_note = f" (thuế sàn {res['acceptor_tax']} mảnh)" if res.get("acceptor_tax", 0) > 0 else ""
    msg = f"Đã khớp lệnh đổi mảnh #{trade_id} ({res['proposer_name']} ⇄ {res['acceptor_name']}): nhận {res['acceptor_net']}/{res['amount']}x {g_name}{tax_note} (đưa {res['amount']}x {w_name})!"
    return JSONResponse({"ok": True, "message": msg, "result": res, "snapshot": snap})


@router.post("/admin/api/trades/orb/{trade_id}/cancel")
async def admin_quick_cancel_orb(request: Request, trade_id: int):
    if not _is_admin_authed(request):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await admin_cancel_trade_offer(db, trade_id)
        snap = await get_unified_trades_snapshot(db, catalog, include_history=True, limit=40)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    sp = catalog.dragons.get(res["refunded_species_id"])
    sp_name = sp.name_vi if sp else f"#{res['refunded_species_id']}"
    msg = f"Admin đã hủy lệnh đổi mảnh #{trade_id} (hoàn {res['refunded_amount']}x {sp_name} về người đăng)."
    return JSONResponse({"ok": True, "message": msg, "result": res, "snapshot": snap})
