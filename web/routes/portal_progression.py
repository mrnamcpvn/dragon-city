from __future__ import annotations

from dataclasses import asdict
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.catalog import RARITY_META, calc_stats, load_catalog
from bot.engine.collection_engine import (
    claim_collection_reward,
    format_collection_rewards,
    get_player_collections_status,
)
from bot.engine.economy import InsufficientFundsError
from bot.engine.empower_engine import SUMMON_ORB_COSTS, get_player_orbs
from bot.engine.joker_engine import RARITY_ORDER, get_player_joker_orbs
from bot.engine.lookup_engine import get_dragon_lookup_info
from bot.engine.perk_rank_engine import (
    MAX_PERK_LEVEL,
    MAX_PERK_SLOTS,
    PERK_ORDER,
    PERK_SPECS,
    PERK_UPGRADE_COST,
    apply_rank_and_perk_stats,
    equip_or_upgrade_perk,
    get_dragons_rank_perk_map,
    get_player_perks,
    perk_value,
    unequip_dragon_perk,
)
from bot.engine.shop_engine import SHOP_ITEMS, buy_gem_shop_item
from bot.engine.skill_engine import (
    SKILL_SWAP_COST_GOLD,
    claim_skill_training,
    get_active_training,
    get_dragon_effective_skills,
    list_available_swap_skills,
    speedup_skill_training,
    start_skill_training,
    swap_dragon_skill,
)
from bot.engine.vip_engine import VIP_TIERS, get_player_vip_info
from web.routes.portal import _db_path, _get_player_user_id

router = APIRouter()


def _unauth_json() -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": "Bạn chưa đăng nhập! Hãy gõ /web trong Discord để lấy mã đăng nhập."},
        status_code=401,
    )


def _sprite_url(species_id: str, slug: str, stage: str = "lord") -> str:
    return f"/assets/dragons/{species_id}_{slug}/{stage}.webp"


# ==================== 1. DRAGON INSPECTOR: PERKS + SKILLS + TRAINING ====================


@router.get("/api/portal/me/dragons/{dragon_uid}/inspect")
async def api_portal_dragon_inspect(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()

    catalog = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT gold, gems FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()

        dcur = await db.execute(
            "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, uid),
        )
        drow = await dcur.fetchone()
        if drow is None:
            return JSONResponse({"ok": False, "error": "Không tìm thấy con rồng này!"}, status_code=404)

        sp = catalog.dragons[str(drow["species_id"])]
        lv = int(drow["level"])
        st = int(drow["stars"])
        rmeta = RARITY_META[sp.rarity]

        rp_map = await get_dragons_rank_perk_map(db, [dragon_uid])
        rp = rp_map.get(dragon_uid, {"kills": 0, "rank": None, "perks": []})
        rank_spec = rp["rank"]
        base_stats = calc_stats(sp, lv, st)
        eff_stats = apply_rank_and_perk_stats(base_stats, kills=rp["kills"], perks=rp["perks"])

        perk_bag = await get_player_perks(db, uid)
        equipped_by_type = {str(pk["perk_type"]): dict(pk) for pk in rp["perks"]}
        perks_equipped_out = []
        for pk in rp["perks"]:
            pt = str(pk["perk_type"])
            plv = int(pk["perk_level"])
            pspec = PERK_SPECS[pt]
            perks_equipped_out.append(
                {
                    "slot_index": int(pk["slot_index"]),
                    "perk_type": pt,
                    "perk_level": plv,
                    "name_vi": pspec.name_vi,
                    "emoji": pspec.emoji,
                    "value_label": pspec.value_label,
                    "current_pct": int(round(perk_value(pt, plv) * 100)),
                    "can_upgrade": plv < MAX_PERK_LEVEL and perk_bag.get(pt, 0) >= PERK_UPGRADE_COST.get(plv + 1, 99),
                    "next_cost": PERK_UPGRADE_COST.get(plv + 1, 0) if plv < MAX_PERK_LEVEL else 0,
                }
            )

        perk_catalog_out = []
        free_slots_left = MAX_PERK_SLOTS - len(rp["perks"])
        for pt in PERK_ORDER:
            pspec = PERK_SPECS[pt]
            eq = equipped_by_type.get(pt)
            cur_lv = int(eq["perk_level"]) if eq else 0
            cost_needed = PERK_UPGRADE_COST.get(cur_lv + 1, 0) if cur_lv < MAX_PERK_LEVEL else 0
            can_act = (
                cur_lv < MAX_PERK_LEVEL
                and perk_bag.get(pt, 0) >= cost_needed
                and (eq is not None or free_slots_left > 0)
            )
            perk_catalog_out.append(
                {
                    "perk_type": pt,
                    "name_vi": pspec.name_vi,
                    "emoji": pspec.emoji,
                    "description_vi": pspec.description_vi,
                    "value_label": pspec.value_label,
                    "bag_amount": int(perk_bag.get(pt, 0)),
                    "equipped_level": cur_lv,
                    "next_cost": cost_needed,
                    "action_label": "MAX Lv.3" if cur_lv >= MAX_PERK_LEVEL else ("Nâng Lv." + str(cur_lv + 1) if eq else "Khảm Mới"),
                    "can_act": can_act,
                }
            )

        eff_skills = await get_dragon_effective_skills(db, catalog, dragon_uid, sp.id, lv)
        current_skill_ids = [s["skill_id"] for s in eff_skills]
        for sk_item in eff_skills:
            if sk_item["unlocked"]:
                sk_item["swap_options"] = list_available_swap_skills(
                    catalog, sp.id, current_skill_ids, int(sk_item["slot_index"])
                )
            else:
                sk_item["swap_options"] = []

        active_training = await get_active_training(db, catalog, uid, now=ts)
        raw_p = catalog.passives.get(sp.passive_id) if sp.passive_id else None
        passive = raw_p.model_dump() if raw_p is not None and hasattr(raw_p, "model_dump") else (asdict(raw_p) if raw_p is not None else None)
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            "player": {"gold": int(prow["gold"]), "gems": int(prow["gems"])},
            "dragon": {
                "dragon_uid": dragon_uid,
                "species_id": sp.id,
                "name_vi": drow["nickname"] or sp.name_vi,
                "rarity": sp.rarity,
                "rarity_color": rmeta["color"],
                "level": lv,
                "stars": st,
                "is_shiny": bool(drow["is_shiny"]),
                "status": str(drow["status"]),
                "kills": int(rp["kills"]),
                "rank": asdict(rank_spec) if rank_spec else None,
                "base_stats": base_stats,
                "effective_stats": eff_stats,
                "sprite": _sprite_url(sp.id, sp.slug, "lord"),
                "passive": passive,
            },
            "max_perk_slots": MAX_PERK_SLOTS,
            "perks_equipped": perks_equipped_out,
            "perk_catalog": perk_catalog_out,
            "skills": eff_skills,
            "skill_swap_cost_gold": SKILL_SWAP_COST_GOLD,
            "active_training": active_training,
        }
    )


@router.post("/api/portal/me/dragons/{dragon_uid}/perk/equip")
async def api_portal_equip_perk(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    perk_type = str(body.get("perk_type", "")).strip().lower()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await equip_or_upgrade_perk(db, catalog, uid, dragon_uid, perk_type)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    act_txt = "Khảm" if res["action"] == "EQUIP" else "Nâng cấp"
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"{res['perk_emoji']} Đã {act_txt} {res['perk_name']} Lv.{res['new_level']} cho {res['dragon_name']}!",
        }
    )


@router.post("/api/portal/me/dragons/{dragon_uid}/perk/unequip")
async def api_portal_unequip_perk(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    slot_index = int(body.get("slot_index", 0))
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await unequip_dragon_perk(db, catalog, uid, dragon_uid, slot_index)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"{res['perk_emoji']} Đã tháo {res['perk_name']} khỏi Ô #{slot_index} (hoàn +1 viên vào túi)!",
        }
    )


@router.post("/api/portal/me/dragons/{dragon_uid}/skill/swap")
async def api_portal_swap_skill(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    slot_index = int(body.get("slot_index", -1))
    new_skill_id = str(body.get("new_skill_id", "")).strip()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await swap_dragon_skill(db, catalog, uid, dragon_uid, slot_index, new_skill_id)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"⚔️ Đã đổi Ô Kỹ Năng #{slot_index + 1} thành {res['new_skill_name']} (-{res['cost_gold']:,} 🪙)!",
        }
    )


@router.post("/api/portal/me/dragons/{dragon_uid}/skill/train")
async def api_portal_train_skill(request: Request, dragon_uid: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    slot_index = int(body.get("slot_index", -1))
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await start_skill_training(db, catalog, uid, dragon_uid, slot_index)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    hrs = max(1, int(res["duration_sec"]) // 3600)
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🏋️ Bắt đầu rèn {res['skill_name']} lên Lv.{res['target_level']} (~{hrs} giờ • -{res['cost_gold']:,} 🪙)!",
        }
    )


@router.post("/api/portal/me/training/speedup")
async def api_portal_speedup_training(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    db = await open_db(_db_path(request))
    try:
        res = await speedup_skill_training(db, uid)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"⚡ Đã hoàn tất Rèn Kỹ Năng tức thì (-{res['gems_spent']} 💎)! Hãy bấm Nhận Kết Quả!",
        }
    )


@router.post("/api/portal/me/training/claim")
async def api_portal_claim_training(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(_db_path(request))
    try:
        res = await claim_skill_training(db, catalog, uid)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"🎓 Hoàn tất rèn {res['skill_name']} lên Lv.{res['new_level']} (Uy lực {res['old_power']} → {res['new_power']})!",
        }
    )


# ==================== 2. COLLECTION BOOK, INVENTORY BAG, GEM SHOP & VIP ====================


@router.get("/api/portal/me/progression")
async def api_portal_progression(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()

    active_cat = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    full_cat = load_catalog(settings.data_dir, active_phase=4)
    ts = int(time.time())
    db = await open_db(_db_path(request))
    try:
        pcur = await db.execute("SELECT * FROM players WHERE user_id = ?", (uid,))
        prow = await pcur.fetchone()
        if prow is None:
            return _unauth_json()
        p = dict(prow)

        # 1. Collection Sets (filtered by active_phase catalog inside engine)
        coll_raw = await get_player_collections_status(db, active_cat, uid)
        collections_out: list[dict[str, Any]] = []
        for item in coll_raw["collections"]:
            spec = item["spec"]
            req_list = []
            owned_set = set(item["owned_species"])
            for sid in spec.required_species:
                sp = full_cat.dragons.get(sid)
                if sp:
                    req_list.append(
                        {
                            "species_id": sp.id,
                            "name_vi": sp.name_vi,
                            "rarity": sp.rarity,
                            "rarity_color": RARITY_META[sp.rarity]["color"],
                            "sprite": _sprite_url(sp.id, sp.slug, "lord"),
                            "owned": sp.id in owned_set,
                        }
                    )
            collections_out.append(
                {
                    "collection_id": spec.collection_id,
                    "name_vi": spec.name_vi,
                    "emoji": spec.emoji,
                    "description_vi": spec.description_vi,
                    "required_shiny_count": int(spec.required_shiny_count),
                    "required_list": req_list,
                    "progress": int(item["progress"]),
                    "total": int(item["total"]),
                    "completed": bool(item["completed"]),
                    "claimed": bool(item["claimed"]),
                    "can_claim": bool(item["can_claim"]),
                    "is_shiny_set": bool(item["is_shiny_set"]),
                    "reward_summary": format_collection_rewards(spec),
                }
            )

        # 2. Inventory Bag (Currencies, Tools, Perks, Joker Orbs, Species Orbs)
        perk_bag = await get_player_perks(db, uid)
        perks_out = [
            {
                "perk_type": pt,
                "name_vi": PERK_SPECS[pt].name_vi,
                "emoji": PERK_SPECS[pt].emoji,
                "description_vi": PERK_SPECS[pt].description_vi,
                "amount": int(perk_bag.get(pt, 0)),
            }
            for pt in PERK_ORDER
        ]
        joker_map = await get_player_joker_orbs(db, uid)
        joker_out = [
            {
                "rarity": rar,
                "rarity_name": RARITY_META[rar]["name_vi"],
                "rarity_color": RARITY_META[rar]["color"],
                "amount": int(joker_map.get(rar, 0)),
            }
            for rar in RARITY_ORDER
        ]
        orbs_map = await get_player_orbs(db, uid)
        species_orbs_out = []
        for sid, amt in orbs_map.items():
            sp = full_cat.dragons.get(sid)
            if sp is None:
                continue
            species_orbs_out.append(
                {
                    "species_id": sp.id,
                    "name_vi": sp.name_vi,
                    "rarity": sp.rarity,
                    "rarity_color": RARITY_META[sp.rarity]["color"],
                    "sprite": _sprite_url(sp.id, sp.slug, "lord"),
                    "amount": int(amt),
                    "summon_cost": int(SUMMON_ORB_COSTS[sp.rarity]),
                }
            )

        # 3. Gem Shop Catalog
        max_breed = int(p.get("max_breed_slots", 1))
        max_hatch = int(p.get("max_hatch_slots", 2))
        shop_out = []
        for iid, spec in SHOP_ITEMS.items():
            owned = False
            locked_reason = ""
            if iid == "breed_slot_2" and max_breed >= 2:
                owned = True
            elif iid == "hatch_slot_3" and max_hatch >= 3:
                owned = True
            elif iid == "hatch_slot_4":
                if max_hatch >= 4:
                    owned = True
                elif max_hatch < 3:
                    locked_reason = "Cần mở Ô Ấp #3 trước"
            shop_out.append(
                {
                    "item_id": iid,
                    "name_vi": spec["name_vi"],
                    "cost_gems": int(spec["cost_gems"]),
                    "desc": str(spec["desc"]).replace("`", ""),
                    "owned": owned,
                    "locked_reason": locked_reason,
                }
            )

        # 4. VIP Info
        vip_info = await get_player_vip_info(db, uid)
        vip_out = {
            "vip_level": vip_info["vip_level"],
            "donated_gems": vip_info["donated_gems"],
            "gems_to_next": vip_info["gems_to_next"],
            "progress_pct": vip_info["progress_pct"],
            "badge": vip_info["badge"],
            "spec": asdict(vip_info["spec"]),
            "next_spec": asdict(vip_info["next_spec"]) if vip_info["next_spec"] else None,
            "tiers": [asdict(t) for t in VIP_TIERS],
        }
    finally:
        await db.close()

    monthly_rem_days = max(0, (int(p.get("monthly_pass_until", 0)) - ts) // 86400)
    return JSONResponse(
        {
            "ok": True,
            "active_phase": settings.active_phase,
            "player": {
                "gold": int(p["gold"]),
                "food": int(p["food"]),
                "gems": int(p["gems"]),
                "golden_nets": int(p.get("golden_nets", 0)),
                "breed_stones": int(p.get("breed_stones", 0)),
                "pity_gacha": int(p.get("pity_gacha", 0)),
                "max_breed_slots": max_breed,
                "max_hatch_slots": max_hatch,
                "monthly_pass_days": monthly_rem_days,
            },
            "collections": {
                "owned_unique_count": coll_raw["owned_unique_count"],
                "owned_shiny_count": coll_raw["owned_shiny_count"],
                "catalog_size": coll_raw["catalog_size"],
                "completed_count": coll_raw["completed_count"],
                "claimable_count": coll_raw["claimable_count"],
                "items": collections_out,
            },
            "inventory": {
                "perks": perks_out,
                "joker_orbs": joker_out,
                "species_orbs": species_orbs_out,
            },
            "shop": shop_out,
            "vip": vip_out,
        }
    )


@router.post("/api/portal/me/collections/{collection_id}/claim")
async def api_portal_claim_collection(request: Request, collection_id: str) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    active_cat = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_db_path(request))
    try:
        res = await claim_collection_reward(db, active_cat, uid, collection_id)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()
    return JSONResponse(
        {
            "ok": True,
            **res,
            "message": f"{res['emoji']} Đã nhận thưởng Bộ Sưu Tập {res['name_vi']}: {res['reward_summary']}!",
        }
    )


@router.post("/api/portal/me/shop/buy")
async def api_portal_shop_buy(request: Request) -> JSONResponse:
    uid = _get_player_user_id(request)
    if uid is None:
        return _unauth_json()
    body = await request.json()
    item_id = str(body.get("item_id", "")).strip()
    active_cat = load_catalog(settings.data_dir, active_phase=settings.active_phase)
    db = await open_db(_db_path(request))
    try:
        res = await buy_gem_shop_item(db, active_cat, uid, item_id)
    except (ValueError, InsufficientFundsError) as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    finally:
        await db.close()

    extra_ui: dict[str, Any] = {}
    if res.get("species_id") and res["species_id"] in active_cat.dragons:
        sp = active_cat.dragons[res["species_id"]]
        extra_ui["species_name"] = sp.name_vi
        extra_ui["rarity"] = sp.rarity
        extra_ui["rarity_color"] = RARITY_META[sp.rarity]["color"]
        extra_ui["sprite"] = _sprite_url(sp.id, sp.slug, "lord")

    clean_summary = str(res["summary"]).replace("**", "")
    return JSONResponse(
        {
            "ok": True,
            **res,
            **extra_ui,
            "message": clean_summary,
        }
    )


# ==================== 3. FULL DRAGON LOOKUP (RECIPES, COUNTER, DROPS) ====================


@router.get("/api/portal/lookup/{species_id}")
async def api_portal_lookup(species_id: str) -> JSONResponse:
    catalog = load_catalog(settings.data_dir, active_phase=4)
    sid = species_id.strip().zfill(3)
    if sid not in catalog.dragons:
        return JSONResponse({"ok": False, "error": f"Không tìm thấy mã rồng #{sid}"}, status_code=404)

    info = get_dragon_lookup_info(catalog, sid)
    sp = info["species"]
    sig_out = []
    for sr in info["signature_recipes"]:
        p1 = catalog.dragons[sr["p1_id"]]
        p2 = catalog.dragons[sr["p2_id"]]
        sig_out.append(
            {
                **sr,
                "p1_sprite": _sprite_url(p1.id, p1.slug, "lord"),
                "p2_sprite": _sprite_url(p2.id, p2.slug, "lord"),
            }
        )

    return JSONResponse(
        {
            "ok": True,
            "species_id": sp.id,
            "phase": sp.phase,
            "rarity": sp.rarity,
            "strong_against": [{"code": e.code, "name_vi": e.name_vi, "emoji": e.emoji, "color": e.color} for e in info["strong_against"]],
            "weak_against": [{"code": e.code, "name_vi": e.name_vi, "emoji": e.emoji, "color": e.color} for e in info["weak_against"]],
            "stats_lv1": info["stats_lv1"],
            "stats_lv40_0s": info["stats_lv40_0s"],
            "stats_lv40_5s": info["stats_lv40_5s"],
            "gold_per_min_lv40": info["gold_per_min_lv40"],
            "hatch_time_str": info["hatch_time_str"],
            "summon_orbs": info["summon_orbs"],
            "signature_recipes": sig_out,
            "free_pairs": info.get("free_breed_pairs", []),
            "drop_sources": info.get("drop_sources", []),
            "obtain_lines": [line.replace("**", "").replace("`", "") for line in info.get("obtain_lines", [])],
        }
    )
