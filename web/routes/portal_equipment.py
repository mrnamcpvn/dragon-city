from __future__ import annotations

import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from bot.db.schema import open_db
from bot.engine.economy import InsufficientFundsError
from bot.engine.equipment_engine import (
    buy_equipment_material,
    dismantle_equipment,
    enhance_equipment,
    equip_item,
    forge_equipment,
    get_equipment_inventory,
    merge_equipment,
    reroll_equipment_substats,
    unequip_item,
)
from web.routes.portal import _db_path, _get_player_user_id

router = APIRouter()


def _unauth_json() -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": "Bạn chưa đăng nhập! Hãy gõ /web trong Discord để lấy mã đăng nhập."},
        status_code=401,
    )


@router.get("/api/portal/me/equipment")
async def api_portal_equipment_get(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        inv = await get_equipment_inventory(db, uid, now=int(time.time()))
        return JSONResponse({"ok": True, **inv})
    finally:
        await db.close()


@router.post("/api/portal/me/equipment/forge")
async def api_portal_equipment_forge(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json() if (await request.body()) else {}
    count = int(body.get("count", 1))
    use_free = bool(body.get("use_free", False))
    db = await open_db(_db_path(request))
    try:
        res = await forge_equipment(db, uid, count=count, use_free=use_free, now=int(time.time()))
        best = max(res["items"], key=lambda x: x["rarity_order"])
        free_tag = " (Miễn phí/ngày)" if res["used_free"] else f" (-{res['gems_spent']} 💎)"
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": (
                    f"⚒️ Đúc {res['count']} trang bị{free_tag}: nổi bật nhất {best['title_vi']} "
                    f"& +{res['bonus_enhance_stones']} Đá Cường Hóa!"
                ),
            }
        )
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/equipment/buy_material")
async def api_portal_equipment_buy_material(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    mat_id = str(body.get("mat_id") or "").strip()
    qty = int(body.get("qty", 1))
    db = await open_db(_db_path(request))
    try:
        res = await buy_equipment_material(db, uid, mat_id, qty=qty, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🛒 Đã mua {res['qty']}× {res['name_vi']} (-{res['gems_spent']} 💎)!",
            }
        )
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/equipment/{equip_uid}/equip")
async def api_portal_equipment_equip(request: Request, equip_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    dragon_uid = str(body.get("dragon_uid") or "").strip()
    db = await open_db(_db_path(request))
    try:
        res = await equip_item(db, uid, equip_uid, dragon_uid)
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"⚔️ Đã trang bị {res['equipment']['title_vi']} cho rồng!",
            }
        )
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/equipment/{equip_uid}/unequip")
async def api_portal_equipment_unequip(request: Request, equip_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await unequip_item(db, uid, equip_uid)
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🎒 Đã tháo {res['equipment']['title_vi']} về túi trang bị!",
            }
        )
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/equipment/{equip_uid}/enhance")
async def api_portal_equipment_enhance(request: Request, equip_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json() if (await request.body()) else {}
    use_protect = bool(body.get("use_protect", False))
    db = await open_db(_db_path(request))
    try:
        res = await enhance_equipment(db, uid, equip_uid, use_protect=use_protect, now=int(time.time()))
        eq = res["equipment"]
        if res["success"]:
            msg = f"✨ Cường hóa thành công {eq['title_vi']} (+{res['old_level']} → +{res['new_level']})!"
        elif res["new_level"] < res["old_level"]:
            msg = f"💥 Cường hóa thất bại — {eq['title_vi']} tụt xuống +{res['new_level']}!"
        else:
            msg = f"🛡️ Cường hóa thất bại — Đá Bảo Hộ giữ nguyên +{res['new_level']}!"
        return JSONResponse({"ok": True, "result": res, "message": msg})
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/equipment/merge")
async def api_portal_equipment_merge(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    equip_uids = list(body.get("equip_uids") or [])
    db = await open_db(_db_path(request))
    try:
        res = await merge_equipment(db, uid, equip_uids, now=int(time.time()))
        eq = res["equipment"]
        lock_note = " (🔒 Đã khóa giao dịch theo nguyên liệu khóa)" if res["inherited_lock"] else ""
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🔮 Ghép thành công {eq['title_vi']}{lock_note}!",
            }
        )
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/equipment/{equip_uid}/reroll")
async def api_portal_equipment_reroll(request: Request, equip_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json() if (await request.body()) else {}
    locked_indices = list(body.get("locked_indices") or [])
    db = await open_db(_db_path(request))
    try:
        res = await reroll_equipment_substats(db, uid, equip_uid, locked_indices=locked_indices, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"🎲 Đã tẩy dòng phụ cho {res['equipment']['title_vi']} (-{res['gold_spent']:,} 🪙)!",
            }
        )
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()


@router.post("/api/portal/me/equipment/{equip_uid}/dismantle")
async def api_portal_equipment_dismantle(request: Request, equip_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await dismantle_equipment(db, uid, equip_uid, now=int(time.time()))
        return JSONResponse(
            {
                "ok": True,
                "result": res,
                "message": f"♻️ Phân giải trang bị nhận +{res['stones_gained']} Đá Cường Hóa!",
            }
        )
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
