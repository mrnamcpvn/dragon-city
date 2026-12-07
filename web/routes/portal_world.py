from __future__ import annotations

from dataclasses import asdict, is_dataclass
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.alliance_engine import record_alliance_action
from bot.engine.auction_engine import (
    get_active_auctions,
    place_auction_bid,
    settle_auction,
)
from bot.engine.catalog import (
    EMPOWER_ORB_COSTS,
    MAX_LEVEL,
    MAX_STARS,
    RARITY_META,
    calc_gold_per_min,
    load_catalog,
)
from bot.engine.dragon_engine import (
    GOLD_SHOP_DRAGONS,
    buy_gold_shop_dragon,
    calc_dragon_power,
    feed_dragon,
    list_player_dragons,
    total_food_cost,
)
from bot.engine.economy import InsufficientFundsError
from bot.engine.empower_engine import (
    SUMMON_ORB_COSTS,
    calc_empower_gold_cost,
    calc_recall_gold_cost,
    calc_recall_orbs,
    calc_summon_gold_cost,
    empower_dragon,
    get_player_orbs,
    recall_dragon,
    summon_dragon_from_orbs,
)
from bot.engine.endgame_engine import get_level_break_status
from bot.engine.perk_rank_engine import get_rank_progress
from bot.engine.hub_engine import collect_all_hub_resources
from bot.engine.island_engine import (
    FARM_CROPS,
    FARM_SLOT_COSTS_GEMS,
    FARM_SLOT_COSTS_GOLD,
    ISLAND_UNLOCK_COSTS,
    VIP_FARM_SLOT_COSTS_GEMS,
    VIP_FARM_SLOT_COSTS_GOLD,
    VIP_FARM_SPEED_BONUS,
    VIP_FARM_UNLOCK_GEMS,
    assign_dragon_to_habitat,
    auto_place_storage_dragons,
    build_habitat,
    collect_all_gold,
    get_farms_status,
    get_island_snapshot,
    habitat_capacity,
    habitat_max_dragons,
    habitat_upgrade_cost,
    harvest_ready_farms,
    list_compatible_habitats_for_dragon,
    plant_crop,
    speedup_growing_farms,
    unassign_dragon_to_storage,
    unlock_farm_slot,
    unlock_next_island,
    unlock_vip_farm,
    upgrade_habitat,
)
from bot.engine.harvest_guard import check_and_record_harvest_action, verify_harvest_captcha
from bot.engine.joker_engine import calc_max_joker_usable, get_player_joker_orbs, is_happy_hour
from bot.engine.quest_engine import record_quest_action
from bot.engine.race_engine import record_race_action
from bot.engine.skill_engine import get_active_training
from bot.renderer.card_renderer import _make_wild_captcha_data_uri
from web.routes.portal import _db_path, _get_player_user_id
from web.security import detect_web_source

router = APIRouter()


def _unauth_json() -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": "Bạn chưa đăng nhập! Hãy gõ /web trong Discord để lấy mã đăng nhập."},
        status_code=401,
    )


async def _run_web_harvest_guard(db: Any, request: Request, uid: int, action: str) -> JSONResponse | None:
    """Shared anti-bot guard across Discord & Web Portal for gold/food/farm actions."""
    pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
    prow = await pcur.fetchone()
    username = str(prow["username"] or "") if prow else ""
    source = detect_web_source(request)
    res = await check_and_record_harvest_action(
        db,
        uid,
        action=action,
        username=username,
        source=source,
    )
    status = res.get("status")
    if status == "ALLOW":
        return None
    if status == "LOCKED_OUT":
        return JSONResponse(
            {
                "ok": False,
                "code": "HARVEST_LOCKED",
                "error": str(res.get("message") or "Tài khoản đang tạm khóa thu hoạch."),
                "locked_until": int(res.get("locked_until", 0)),
            },
            status_code=429,
        )
    ch = res.get("challenge") or {}
    img_uri = _make_wild_captcha_data_uri(str(ch.get("answer", "")), challenge=ch)
    return JSONResponse(
        {
            "ok": False,
            "code": "NEED_CAPTCHA",
            "error": "Hệ thống bảo vệ phát hiện thao tác lặp — vui lòng xác minh người thật để tiếp tục!",
            "captcha": {
                "prompt": str(ch.get("prompt") or "Nhập chính xác mã trong ảnh"),
                "image_uri": img_uri,
                "action": action,
                "reasons": list(res.get("reasons") or []),
            },
        },
        status_code=403,
    )


def _sprite_url(species_id: str, slug: str, stage: str = "lord") -> str:
    return f"/assets/dragons/{species_id}_{slug}/{stage}.webp"


# ==================== 1. ISLAND, HABITATS, FARMS & 1-CLICK HUB ====================


@router.get("/api/portal/me/world")
async def api_portal_world(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()

    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT * FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        p = dict(prow)
        max_islands = int(p["max_islands"])

        # Fetch unlocked island themes
        icur = await db.execute(
            "SELECT slot_index, theme FROM islands WHERE user_id = ? ORDER BY slot_index ASC",
            (uid,),
        )
        theme_by_slot = {int(r["slot_index"]): str(r["theme"]) for r in await icur.fetchall()}

        islands_out: list[dict[str, Any]] = []
        total_collectable_gold = 0
        total_habitats = 0
        for slot in range(1, max_islands + 1):
            snap = await get_island_snapshot(db, catalog, uid, island_slot=slot, now=ts)
            for h in snap["habitats"]:
                el = catalog.elements[h["element"]]
                h["element_name"] = el.name_vi
                h["element_emoji"] = el.emoji
                h["element_color"] = el.color
                h["upgrade_cost"] = (
                    habitat_upgrade_cost(catalog, h["element"], h["level"])
                    if h["level"] < 3
                    else None
                )
                for d in h["dragons"]:
                    sp = catalog.dragons[d["species_id"]]
                    d["rarity"] = sp.rarity
                    d["rarity_color"] = RARITY_META[sp.rarity]["color"]
                    d["sprite"] = _sprite_url(sp.id, sp.slug, "lord")
            total_collectable_gold += int(snap["total_collectable"])
            total_habitats += len(snap["habitats"])
            unlock_spec = ISLAND_UNLOCK_COSTS.get(slot, {})
            islands_out.append(
                {
                    "slot": slot,
                    "theme": theme_by_slot.get(slot, unlock_spec.get("theme", "meadow")),
                    "name_vi": unlock_spec.get("name_vi", "Đảo Khởi Nguyên" if slot == 1 else f"Đảo #{slot}"),
                    "habitats": snap["habitats"],
                    "total_collectable": snap["total_collectable"],
                }
            )

        next_island_slot = max_islands + 1
        next_island = None
        if next_island_slot in ISLAND_UNLOCK_COSTS:
            ns = ISLAND_UNLOCK_COSTS[next_island_slot]
            next_island = {
                "slot": next_island_slot,
                "name_vi": ns["name_vi"],
                "theme": ns["theme"],
                "currency": ns["currency"],
                "cost": ns["cost"],
            }

        st_cur = await db.execute(
            "SELECT COUNT(*) FROM player_dragons WHERE user_id = ? AND habitat_id IS NULL",
            (uid,),
        )
        storage_count = int((await st_cur.fetchone())[0])

        farms = await get_farms_status(db, uid, now=ts)
        vip_farm_unlocked = int(p.get("vip_farm_unlocked") or 0) >= 1
        normal_farms = [f for f in farms if f["slot_index"] <= 6]
        vip_farms = [f for f in farms if f["slot_index"] >= 7]

        next_farm_slot = len(normal_farms) + 1
        next_farm = None
        if next_farm_slot in FARM_SLOT_COSTS_GOLD:
            next_farm = {
                "slot_index": next_farm_slot,
                "local_index": next_farm_slot,
                "garden": "normal",
                "cost_gold": FARM_SLOT_COSTS_GOLD[next_farm_slot],
                "cost_gems": FARM_SLOT_COSTS_GEMS[next_farm_slot],
            }

        next_vip_farm = None
        if vip_farm_unlocked:
            nxt_v = (max((f["slot_index"] for f in vip_farms), default=6)) + 1
            if nxt_v in VIP_FARM_SLOT_COSTS_GOLD:
                next_vip_farm = {
                    "slot_index": nxt_v,
                    "local_index": nxt_v - 6,
                    "garden": "vip",
                    "cost_gold": VIP_FARM_SLOT_COSTS_GOLD[nxt_v],
                    "cost_gems": VIP_FARM_SLOT_COSTS_GEMS[nxt_v],
                }

        # Habitat builder catalog (filter to active elements)
        habitat_choices = [
            {
                "code": el.code,
                "name_vi": el.name_vi,
                "emoji": el.emoji,
                "color": el.color,
                "cost_gold": el.habitat.base_cost_gold,
                "base_capacity_gold": el.habitat.base_capacity_gold,
                "max_dragons_lv1": el.habitat.max_dragons_lv1,
            }
            for el in catalog.elements.values()
        ]
    finally:
        await db.close()

    farms_ready = sum(1 for f in farms if f["state"] == "READY")
    farms_growing = sum(1 for f in farms if f["state"] == "GROWING")
    farms_empty = sum(1 for f in farms if f["state"] == "EMPTY")
    total_speedup_gems = sum(int(f.get("speedup_gems", 0)) for f in farms if f["state"] == "GROWING")

    return JSONResponse(
        {
            "ok": True,
            "server_now": ts,
            "player": {
                "gold": int(p["gold"]),
                "food": int(p["food"]),
                "gems": int(p["gems"]),
                "max_islands": max_islands,
                "vip_level": int(p.get("vip_level", 0)),
            },
            "islands": islands_out,
            "next_island": next_island,
            "total_collectable_gold": total_collectable_gold,
            "total_habitats": total_habitats,
            "storage_dragons": storage_count,
            "habitat_choices": habitat_choices,
            "farms": farms,
            "farms_summary": {
                "ready": farms_ready,
                "growing": farms_growing,
                "empty": farms_empty,
                "total_speedup_gems": total_speedup_gems,
            },
            "next_farm": next_farm,
            "next_vip_farm": next_vip_farm,
            "vip_farm": {
                "unlocked": vip_farm_unlocked,
                "cost_gems": VIP_FARM_UNLOCK_GEMS,
                "speed_bonus_pct": int(round(VIP_FARM_SPEED_BONUS * 100)),
                "slots_count": len(vip_farms),
            },
            "crops": [
                {"key": k, **v}
                for k, v in FARM_CROPS.items()
            ],
        }
    )


@router.post("/api/portal/me/harvest_guard/verify")
async def api_portal_harvest_guard_verify(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    answer = str(body.get("answer", "")).strip()
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        username = str(prow["username"] or "") if prow else ""
        res = await verify_harvest_captcha(
            db,
            uid,
            answer,
            username=username,
            source=detect_web_source(request),
        )
    finally:
        await db.close()

    if res.get("status") == "PASS":
        return JSONResponse(
            {
                "ok": True,
                "status": "PASS",
                "message": "✅ Xác minh thành công! Bạn có thể tiếp tục thu hoạch ngay.",
            }
        )
    code_status = 429 if res.get("status") == "LOCKED_OUT" else 400
    return JSONResponse(
        {
            "ok": False,
            "status": res.get("status"),
            "error": str(res.get("message") or "Xác minh chưa hợp lệ!"),
            "remaining_tries": res.get("remaining_tries"),
        },
        status_code=code_status,
    )


@router.post("/api/portal/me/hub/collect")
async def api_portal_hub_collect(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        guard_resp = await _run_web_harvest_guard(db, request, uid, "collect_hub")
        if guard_resp is not None:
            return guard_resp
        res = await collect_all_hub_resources(db, catalog, uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    g = int(res["collected_gold"])
    f = int(res["harvested_food"])
    if g == 0 and f == 0:
        msg = "Hiện chưa có Vàng trên chuồng hoặc Trái Cây chín để thu hoạch!"
    else:
        parts = []
        if g > 0:
            parts.append(f"+{g:,} 🪙 Vàng ({res['habitats_collected']} chuồng)")
        if f > 0:
            parts.append(f"+{f:,} 🍖 Trái Cây ({res['farms_harvested']} ô trại)")
        prosp_note = " (✨ +15% Phú Quý)" if res.get("prosperity_bonus") else ""
        msg = "✨ Thu Hoạch Toàn Tập thành công: " + " • ".join(parts) + prosp_note
    return JSONResponse({"ok": True, **res, "message": msg})


@router.post("/api/portal/me/island/collect_gold")
async def api_portal_collect_gold(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        guard_resp = await _run_web_harvest_guard(db, request, uid, "collect_gold")
        if guard_resp is not None:
            return guard_resp
        res = await collect_all_gold(db, catalog, uid)
        if res["collected_gold"] > 0:
            habs_n = max(1, int(res["habitats_collected"]))
            await record_race_action(db, uid, "collect_gold", amount=habs_n)
            await record_quest_action(db, uid, "collect_gold", amount=habs_n)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    prosp_note = " (✨ +15% Phú Quý)" if res.get("prosperity_bonus") else ""
    msg = (
        f"🪙 Đã thu +{res['collected_gold']:,} Vàng từ {res['habitats_collected']} chuồng{prosp_note}!"
        if res["collected_gold"] > 0
        else "Chưa có Vàng tích lũy mới trên các chuồng."
    )
    return JSONResponse({"ok": True, **res, "message": msg})


@router.post("/api/portal/me/island/unlock")
async def api_portal_unlock_island(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await unlock_next_island(db, uid)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🏝️ Đã mở khóa Đảo #{res['island_slot']}: {res['name_vi']}!",
        }
    )


@router.post("/api/portal/me/habitat/build")
async def api_portal_build_habitat(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    island_slot = int(body.get("island_slot", 1))
    grid_slot = int(body.get("grid_slot", 1))
    element = str(body.get("element", "")).strip().upper()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await build_habitat(db, catalog, uid, island_slot, grid_slot, element)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    el = catalog.elements[element]
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"{el.emoji} Đã xây Chuồng {el.name_vi} tại Đảo #{island_slot} (Ô #{grid_slot})!",
        }
    )


@router.post("/api/portal/me/habitat/{habitat_id}/upgrade")
async def api_portal_upgrade_habitat(request: Request, habitat_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await upgrade_habitat(db, catalog, uid, habitat_id)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"⬆️ Nâng cấp Chuồng lên Lv.{res['new_level']} (Sức chứa {res['new_capacity']:,} 🪙 • {res['new_max_dragons']} Rồng)!",
        }
    )


@router.post("/api/portal/me/farm/plant")
async def api_portal_farm_plant(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    crop_type = str(body.get("crop_type", "")).strip()
    slot_raw = body.get("slot_index")
    slot_index = int(slot_raw) if slot_raw not in (None, "", 0) else None
    garden_raw = str(body.get("garden", "")).strip().lower()
    garden = garden_raw if garden_raw in ("normal", "vip") else None
    db = await open_db(_db_path(request))
    try:
        guard_resp = await _run_web_harvest_guard(db, request, uid, "plant_crop")
        if guard_resp is not None:
            return guard_resp
        res = await plant_crop(db, uid, crop_type, slot_index=slot_index, garden=garden)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    slots_txt = ", ".join(f"#{s}" for s in res["planted_slots"])
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🌱 Đã gieo {res['crop_name']} vào Ô Trại {slots_txt} (-{res['total_cost_gold']:,} 🪙)!",
        }
    )


@router.post("/api/portal/me/farm/harvest")
async def api_portal_farm_harvest(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        guard_resp = await _run_web_harvest_guard(db, request, uid, "harvest_food")
        if guard_resp is not None:
            return guard_resp
        res = await harvest_ready_farms(db, uid)
        slots_n = int(res.get("harvested_slots", 0))
        if slots_n > 0:
            await record_race_action(db, uid, "harvest_food", amount=slots_n)
            await record_alliance_action(db, uid, "harvest_food", amount=slots_n)
            await record_quest_action(db, uid, "harvest_food", amount=slots_n)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    prosp_note = " (✨ +15% Phú Quý)" if res.get("prosperity_bonus") else ""
    msg = (
        f"🌾 Thu hoạch {res['harvested_slots']} ô vườn: +{res['food_gained']:,} 🍖 Trái Cây{prosp_note}!"
        if res["harvested_slots"] > 0
        else "Chưa có ô trang trại nào chín để thu hoạch!"
    )
    return JSONResponse({"ok": True, **res, "message": msg})


@router.post("/api/portal/me/farm/speedup")
async def api_portal_farm_speedup(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await speedup_growing_farms(db, uid)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"⚡ Đã làm chín tức thì {len(res['sped_up_slots'])} ô vườn (-{res['gems_spent']} 💎)!",
        }
    )


@router.post("/api/portal/me/farm/unlock")
async def api_portal_farm_unlock(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    currency = str(body.get("currency", "gold")).strip().lower()
    garden = str(body.get("garden", "normal")).strip().lower()
    db = await open_db(_db_path(request))
    try:
        res = await unlock_farm_slot(db, uid, currency=currency, garden=garden)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    label = f"Luống Pha Lê #{res['local_index']}" if res.get("garden") == "vip" else f"Ô Trang Trại #{res['slot_index']}"
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🌾 Đã mở khóa {label}!",
        }
    )


@router.post("/api/portal/me/farm/unlock_vip")
async def api_portal_farm_unlock_vip(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await unlock_vip_farm(db, uid)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"💎 Đã mở khóa Nông Trại Pha Lê VIP (+{res['speed_bonus_pct']}% tốc độ tăng trưởng • tặng sẵn Luống #1 • -{res['cost_gems']} 💎)!",
        }
    )


# ==================== 2. DRAGONS: FEED, EMPOWER, RECALL, SUMMON, HABITATS & GOLD SHOP ====================


@router.get("/api/portal/me/dragons_full")
async def api_portal_dragons_full(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()

    catalog = load_catalog(settings.data_dir, active_phase=4)
    active_cat = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    ts = int(time.time())
    happy = is_happy_hour(now=ts)

    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute(
            "SELECT user_id, username, gold, food, gems, max_islands, max_hatch_slots FROM players WHERE user_id = ?",
            (uid,),
        )
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        p = dict(prow)

        dragons = await list_player_dragons(db, catalog, uid)
        orbs_map = await get_player_orbs(db, uid)
        joker_map = await get_player_joker_orbs(db, uid)

        # Habitat labels
        hcur = await db.execute(
            "SELECT habitat_id, island_slot, grid_slot, element, level FROM habitats WHERE user_id = ?",
            (uid,),
        )
        hab_map: dict[int, dict[str, Any]] = {}
        for hr in await hcur.fetchall():
            el = catalog.elements[str(hr["element"])]
            hab_map[int(hr["habitat_id"])] = {
                "habitat_id": int(hr["habitat_id"]),
                "island_slot": int(hr["island_slot"]),
                "grid_slot": int(hr["grid_slot"]),
                "element": el.code,
                "element_emoji": el.emoji,
                "element_name": el.name_vi,
                "level": int(hr["level"]),
            }

        dragons_out: list[dict[str, Any]] = []
        for d in dragons:
            sp = catalog.dragons[d["species_id"]]
            rmeta = RARITY_META[sp.rarity]
            lv = int(d["level"])
            lcap = int(d.get("level_cap", 40))
            stars = int(d["stars"])
            stage = d["stage"]
            power = calc_dragon_power(d["stats"], crit_pct=d.get("crit_pct", 0.0))
            gpm = calc_gold_per_min(sp, lv, stars)

            # Empower readiness calculation (identical to joker_engine logic!)
            if stars < MAX_STARS:
                next_star = stars + 1
                orb_cost = int(EMPOWER_ORB_COSTS[next_star])
                own_orbs = int(orbs_map.get(sp.id, 0))
                joker_avail = int(joker_map.get(sp.rarity, 0))
                max_joker = calc_max_joker_usable(orb_cost, own_orbs, happy)
                usable_joker = min(joker_avail, max_joker, max(0, orb_cost - own_orbs))
                can_empower = (d["status"] == "IDLE") and (own_orbs + usable_joker >= orb_cost)
            else:
                next_star = None
                orb_cost = 0
                own_orbs = int(orbs_map.get(sp.id, 0))
                usable_joker = 0
                can_empower = False

            feed_5 = total_food_cost(lv, 5, level_cap=lcap) if lv < lcap else 0
            milestones = tuple(m for m in (4, 10, 25, 40, 45, 50) if m <= lcap)
            next_milestone = next((m for m in milestones if lv < m), lcap)
            to_milestone = max(0, next_milestone - lv)

            rank_obj = d.get("rank")
            rank_out = asdict(rank_obj) if is_dataclass(rank_obj) else rank_obj
            rp_prog_raw = get_rank_progress(int(d.get("kills", 0)), int(d.get("unlocked_tier", 1)))
            rank_progress_out = {
                "kills": rp_prog_raw["kills"],
                "unlocked_tier": rp_prog_raw["unlocked_tier"],
                "kills_to_next": rp_prog_raw["kills_to_next"],
                "progress_pct": rp_prog_raw["progress_pct"],
                "ascension_ready": rp_prog_raw["ascension_ready"],
                "ascension_gold_cost": rp_prog_raw["ascension_gold_cost"],
                "ascension_target_name": rp_prog_raw["ascension_target"].name_vi if rp_prog_raw["ascension_target"] else None,
                "next_rank_name": rp_prog_raw["next_rank"].name_vi if rp_prog_raw["next_rank"] else None,
                "is_max_rank": rp_prog_raw["is_max_rank"],
            }
            lb_info = get_level_break_status(lv, lcap, stars)
            perks_out = [
                asdict(pk) if is_dataclass(pk) else pk
                for pk in (d.get("perks") or [])
            ]

            dragons_out.append(
                {
                    **d,
                    "rank": rank_out,
                    "rank_progress": rank_progress_out,
                    "level_break": lb_info,
                    "perks": perks_out,
                    "name_display": d["nickname"] or sp.name_vi,
                    "rarity_name": rmeta["name_vi"],
                    "rarity_color": rmeta["color"],
                    "power": power,
                    "gold_per_min": gpm,
                    "sprite": _sprite_url(sp.id, sp.slug, stage),
                    "sprites": {
                        "baby": _sprite_url(sp.id, sp.slug, "baby"),
                        "warrior": _sprite_url(sp.id, sp.slug, "warrior"),
                        "lord": _sprite_url(sp.id, sp.slug, "lord"),
                    },
                    "elements_detail": [
                        {
                            "code": e,
                            "name_vi": catalog.elements[e].name_vi,
                            "emoji": catalog.elements[e].emoji,
                            "color": catalog.elements[e].color,
                        }
                        for e in sp.elements
                    ],
                    "habitat_info": hab_map.get(int(d["habitat_id"])) if d["habitat_id"] else None,
                    "recall_orbs": calc_recall_orbs(lv),
                    "recall_cost_gold": calc_recall_gold_cost(sp.rarity),
                    "feed_costs": {
                        "plus_1": total_food_cost(lv, 1, level_cap=lcap),
                        "plus_5": feed_5,
                        "plus_5_levels": min(5, max(0, lcap - lv)),
                        "milestone_lv": next_milestone,
                        "milestone_levels": to_milestone,
                        "milestone_cost": total_food_cost(lv, to_milestone, level_cap=lcap) if to_milestone > 0 else 0,
                    },
                    "empower_info": {
                        "next_star": next_star,
                        "orb_cost": orb_cost,
                        "gold_cost": calc_empower_gold_cost(sp.rarity, next_star) if next_star is not None else 0,
                        "own_orbs": own_orbs,
                        "usable_joker": usable_joker,
                        "joker_pool": int(joker_map.get(sp.rarity, 0)),
                        "can_empower": can_empower,
                    },
                }
            )

        # Summonable species catalog (active phase + orbs > 0 or close to threshold)
        summon_list: list[dict[str, Any]] = []
        for sp in sorted(active_cat.dragons.values(), key=lambda s: (-RARITY_META[s.rarity]["order"], int(s.id))):
            own_orbs = int(orbs_map.get(sp.id, 0))
            if own_orbs <= 0:
                continue
            cost = int(SUMMON_ORB_COSTS[sp.rarity])
            joker_pool = int(joker_map.get(sp.rarity, 0))
            max_joker = calc_max_joker_usable(cost, own_orbs, happy)
            usable_joker = min(joker_pool, max_joker, max(0, cost - own_orbs))
            summon_list.append(
                {
                    "species_id": sp.id,
                    "name_vi": sp.name_vi,
                    "rarity": sp.rarity,
                    "rarity_color": RARITY_META[sp.rarity]["color"],
                    "sprite": _sprite_url(sp.id, sp.slug, "lord"),
                    "own_orbs": own_orbs,
                    "joker_pool": joker_pool,
                    "usable_joker": usable_joker,
                    "cost_orbs": cost,
                    "cost_gold": calc_summon_gold_cost(sp.rarity),
                    "can_summon": (own_orbs + usable_joker) >= cost,
                }
            )

        # Gold shop pure dragons
        gold_shop: list[dict[str, Any]] = []
        max_isl = int(p["max_islands"])
        for sid, cfg in GOLD_SHOP_DRAGONS.items():
            sp = catalog.dragons[sid]
            gold_shop.append(
                {
                    "species_id": sid,
                    "name_vi": sp.name_vi,
                    "rarity": sp.rarity,
                    "element_emoji": catalog.elements[sp.primary_element].emoji,
                    "element_name": catalog.elements[sp.primary_element].name_vi,
                    "cost_gold": int(cfg["cost_gold"]),
                    "min_islands": int(cfg["min_islands"]),
                    "unlocked": max_isl >= int(cfg["min_islands"]),
                    "sprite": _sprite_url(sp.id, sp.slug, "baby"),
                }
            )
        active_training = await get_active_training(db, catalog, uid, now=ts)
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            "max_level": MAX_LEVEL,
            "max_stars": MAX_STARS,
            "happy_hour": happy,
            "active_training": active_training,
            "player": {
                "gold": int(p["gold"]),
                "food": int(p["food"]),
                "gems": int(p["gems"]),
                "max_islands": int(p["max_islands"]),
            },
            "dragons": dragons_out,
            "joker_orbs": joker_map,
            "orbs_count": len(orbs_map),
            "summon_list": summon_list,
            "gold_shop": gold_shop,
        }
    )


@router.post("/api/portal/me/dragons/{dragon_uid}/feed")
async def api_portal_feed_dragon(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    levels = max(1, min(MAX_LEVEL, int(body.get("levels", 1))))
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await feed_dragon(db, catalog, uid, dragon_uid, levels=levels)
        added = max(1, int(res["new_level"]) - int(res["old_level"]))
        await record_race_action(db, uid, "feed_dragon", amount=added)
        await record_quest_action(db, uid, "feed_dragon", amount=added)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    sp = catalog.dragons[res["species_id"]]
    evo_msg = f" 🎉 TIẾN HÓA THÀNH {res['new_stage'].upper()}!" if res["evolved"] else ""
    return JSONResponse(
        {
            "ok": True,
            **res,
            "sprite": _sprite_url(sp.id, sp.slug, res["new_stage"]),
            "power": calc_dragon_power(res["new_stats"]),
            "message": f"🍖 {res['name_vi']} đã lên Lv.{res['new_level']} (-{res['food_spent']:,} 🍖)!{evo_msg}",
        }
    )


@router.post("/api/portal/me/dragons/{dragon_uid}/empower")
async def api_portal_empower_dragon(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await empower_dragon(db, catalog, uid, dragon_uid)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    sp = catalog.dragons[res["species_id"]]
    joker_note = f" (dùng bù {res['joker_orbs_used']} 🃏 Vạn Năng)" if res["joker_orbs_used"] else ""
    return JSONResponse(
        {
            "ok": True,
            **res,
            "sprite": _sprite_url(sp.id, sp.slug, "lord"),
            "message": f"⭐ CHÚC MỪNG! {res['name_vi']} đã thăng lên {res['new_stars']}★{joker_note} (-{res['cost_gold']:,} 🪙)!",
        }
    )


@router.post("/api/portal/me/dragons/{dragon_uid}/rename")
async def api_portal_rename_dragon(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    raw_nick = str(body.get("nickname") or "").strip()
    if len(raw_nick) > 24:
        return JSONResponse({"ok": False, "error": "Biệt danh tối đa 24 ký tự!"}, status_code=400)
    clean_nick = raw_nick or None

    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        cur = await db.execute(
            "SELECT species_id FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, uid),
        )
        row = await cur.fetchone()
        if row is None:
            return JSONResponse({"ok": False, "error": "Không tìm thấy con rồng này trong tài khoản của bạn."}, status_code=404)
        await db.execute(
            "UPDATE player_dragons SET nickname = ? WHERE dragon_uid = ? AND user_id = ?",
            (clean_nick, dragon_uid, uid),
        )
        await db.commit()
    finally:
        await db.close()

    sp = catalog.dragons.get(str(row["species_id"]))
    base_name = sp.name_vi if sp else f"#{row['species_id']}"
    display = clean_nick or base_name
    msg = (
        f"✏️ Đã đặt biệt danh rồng thành **{display}**!"
        if clean_nick
        else f"♻️ Đã khôi phục tên gốc **{base_name}**!"
    )
    return JSONResponse({"ok": True, "nickname": clean_nick, "name_display": display, "message": msg})


@router.post("/api/portal/me/dragons/{dragon_uid}/recall")
async def api_portal_recall_dragon(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await recall_dragon(db, catalog, uid, dragon_uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"♻️ Đã phân rã {res['name_vi']} (-{res['cost_gold']:,} 🪙) nhận +{res['orbs_gained']} Mảnh (Tổng: {res['total_orbs']})!",
        }
    )


@router.post("/api/portal/me/dragons/summon")
async def api_portal_summon_dragon(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    species_id = str(body.get("species_id", "")).strip().zfill(3)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_db_path(request))
    try:
        res = await summon_dragon_from_orbs(db, catalog, uid, species_id)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🔮 Triệu hồi thành công Trứng #{res['species_id']} {res['name_vi']} (-{res['cost_gold']:,} 🪙) vào Ô Ấp #{res['slot_index']}!",
        }
    )


@router.post("/api/portal/me/dragons/buy_gold")
async def api_portal_buy_gold_dragon(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    species_id = str(body.get("species_id", "")).strip().zfill(3)
    catalog = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_db_path(request))
    try:
        res = await buy_gold_shop_dragon(db, catalog, uid, species_id)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🥚 Đã mua {res['name_vi']} (-{res['cost_gold']:,} 🪙) vào Ô Ấp #{res['slot_index']}!",
        }
    )


@router.get("/api/portal/me/dragons/{dragon_uid}/compatible_habitats")
async def api_portal_compatible_habitats(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        habs = await list_compatible_habitats_for_dragon(db, catalog, uid, dragon_uid)
    finally:
        await db.close()
    return JSONResponse({"ok": True, "habitats": habs})


@router.post("/api/portal/me/dragons/{dragon_uid}/habitat")
async def api_portal_assign_dragon_habitat(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    hab_raw = body.get("habitat_id")
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        if hab_raw in (None, "", 0):
            res = await unassign_dragon_to_storage(db, uid, dragon_uid)
            msg = "📦 Đã đưa rồng về Kho Lưu Trữ!"
        else:
            res = await assign_dragon_to_habitat(db, catalog, uid, dragon_uid, int(hab_raw))
            msg = f"🏡 Đã xếp {res['species_name']} lên Đảo #{res['island_slot']} (Chuồng #{res['grid_slot']})!"
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse({"ok": True, **res, "message": msg})


@router.post("/api/portal/me/dragons/auto_place")
async def api_portal_auto_place_dragons(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await auto_place_storage_dragons(db, catalog, uid)
    finally:
        await db.close()
    n_ok = len(res["placed"])
    n_fail = len(res["unplaced"])
    msg = (
        f"✨ Tự động xếp {n_ok} rồng lên chuồng thành công!"
        + (f" ({n_fail} rồng chưa có chuồng trống hợp hệ)" if n_fail else "")
        if n_ok > 0
        else (f"Không có chuồng trống phù hợp cho {n_fail} rồng trong kho." if n_fail else "Kho rồng hiện đang trống!")
    )
    return JSONResponse({"ok": True, **res, "message": msg})


# ==================== 3. LIVE SERVER AUCTION HALL ====================


def _enrich_auction(row: dict[str, Any], catalog) -> dict[str, Any]:
    rtype = str(row["reward_type"])
    rcode = str(row["reward_code"])
    sprite = None
    rarity = None
    rarity_color = "#facc15"
    if rtype in ("dragon", "dragon_shiny"):
        sp = catalog.dragons.get(rcode.zfill(3))
        if sp:
            sprite = _sprite_url(sp.id, sp.slug, "lord")
            rarity = sp.rarity
            rarity_color = RARITY_META[sp.rarity]["color"]
    return {
        **row,
        "highest_bidder_id_str": str(row["highest_bidder_id"]) if row.get("highest_bidder_id") is not None else "",
        "sprite": sprite,
        "rarity": rarity,
        "rarity_color": rarity_color,
        "is_shiny": rtype == "dragon_shiny",
    }


@router.get("/api/portal/auctions")
async def api_portal_auctions(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        active = await get_active_auctions(db, now=ts)
        active_out = [_enrich_auction(a, catalog) for a in active]
        h_cur = await db.execute(
            """
            SELECT * FROM server_auctions
            WHERE status != 'OPEN'
            ORDER BY settled_at DESC, auction_id DESC
            LIMIT 8
            """
        )
        history_out = [_enrich_auction(dict(r), catalog) for r in await h_cur.fetchall()]
        player_gold = None
        if uid is not None:
            pcur = await db.execute("SELECT gold FROM players WHERE user_id = ?", (uid,))
            prow = await pcur.fetchone()
            if prow is not None:
                player_gold = int(prow["gold"])
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            "server_now": ts,
            "current_user_id": uid,
            "current_user_id_str": str(uid) if uid is not None else "",
            "player_gold": player_gold,
            "active": active_out,
            "history": history_out,
        }
    )


@router.post("/api/portal/auctions/{auction_id}/bid")
async def api_portal_auction_bid(request: Request, auction_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    bid_amount = int(body.get("bid_amount", 0))
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT username FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        uname = str(prow["username"] or f"Player {uid}")
        res = await place_auction_bid(db, auction_id, uid, uname, bid_amount)
        gcur = await db.execute("SELECT gold FROM players WHERE user_id = ?", (uid,))
        new_gold = int((await gcur.fetchone())[0])
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    snipe_note = " ⏱️ ANTI-SNIPE +30 giây!" if res["anti_snipe_extended"] else ""
    return JSONResponse(
        {
            "ok": True,
            **res,
            "new_gold_balance": new_gold,
            "message": f"🔨 Bạn đang dẫn đầu {res['title_vi']} với {res['current_bid']:,} 🪙!{snipe_note}",
        }
    )


@router.post("/api/portal/auctions/{auction_id}/settle")
async def api_portal_auction_settle(request: Request, auction_id: int) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await settle_auction(db, catalog, auction_id, force_admin=False)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    if res.get("already_settled"):
        msg = "Phiên đấu giá này đã được chốt sổ trước đó."
    elif res.get("status") == "EXPIRED":
        msg = f"⌛ Phiên {res.get('title_vi', '')} kết thúc mà chưa có người trả giá."
    else:
        msg = f"🏆 Chốt sổ thành công! {res['winner_name']} trúng {res['title_vi']} ({res['winning_bid']:,} 🪙)!"
    return JSONResponse({"ok": True, **res, "message": msg})
