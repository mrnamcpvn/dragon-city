from __future__ import annotations

import secrets
import time
from typing import Any

import aiosqlite

from bot.engine.breeding_engine import MAX_BREEDING_PERK_BONUS, _build_breeding_candidates, calc_breed_gold_cost
from bot.engine.catalog import DragonSpecies, GameCatalog, RARITY_META
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.perk_rank_engine import extract_breeding_perk_bonus

OTP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
OTP_TTL_SEC = 600


async def issue_web_login_code(
    db: aiosqlite.Connection,
    user_id: int,
    *,
    ttl_sec: int = OTP_TTL_SEC,
    now: int | None = None,
) -> dict[str, Any]:
    """Generate a single-use 6-character login code for Web Portal Companion auth."""
    ts = int(now if now is not None else time.time())
    expires_at = ts + max(60, int(ttl_sec))
    code = "".join(secrets.choice(OTP_ALPHABET) for _ in range(6))

    await db.execute("BEGIN IMMEDIATE")
    try:
        await db.execute("DELETE FROM web_login_codes WHERE expires_at < ? OR used = 1", (ts,))
        await db.execute(
            """
            INSERT INTO web_login_codes (code, user_id, expires_at, used, created_at)
            VALUES (?, ?, ?, 0, ?)
            """,
            (code, user_id, expires_at, ts),
        )
        await db.execute("COMMIT")
        return {"code": code, "user_id": user_id, "expires_at": expires_at, "ttl_sec": expires_at - ts}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def consume_web_login_code(
    db: aiosqlite.Connection,
    code: str,
    *,
    now: int | None = None,
) -> int | None:
    """Atomically verify and consume a single-use login code. Returns user_id or None."""
    norm = (code or "").strip().upper()
    if len(norm) != 6:
        return None
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT user_id, expires_at, used FROM web_login_codes WHERE code = ?",
            (norm,),
        )
        row = await cur.fetchone()
        if row is None or int(row["used"]) != 0 or ts > int(row["expires_at"]):
            await db.execute("COMMIT")
            return None
        uid = int(row["user_id"])
        await db.execute("UPDATE web_login_codes SET used = 1 WHERE code = ?", (norm,))
        await db.execute("COMMIT")
        return uid
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


def _pair_outcome_probs(
    catalog: GameCatalog,
    p1: DragonSpecies,
    p2: DragonSpecies,
    p1_level: int,
    p2_level: int,
    breeding_perk_bonus: float = 0.0,
) -> tuple[dict[str, float], bool]:
    """Compute exact probability distribution {species_id: prob_0_to_1} using breeding_engine weights."""
    candidates, is_recipe = _build_breeding_candidates(
        catalog,
        p1,
        p2,
        p1_level,
        p2_level,
        use_breed_stone=False,
        breeding_perk_bonus=breeding_perk_bonus,
    )
    total_w = sum(w for _, w in candidates)
    if total_w <= 0:
        return {}, is_recipe
    probs: dict[str, float] = {}
    for sp, w in candidates:
        probs[sp.id] = probs.get(sp.id, 0.0) + (w / total_w)
    return probs, is_recipe


def _dragon_breed_block_reason(
    d: dict[str, Any],
    *,
    min_lv: int,
    training_uids: set[str],
    listed_uids: set[str],
    exp_uids: set[str],
) -> str:
    duid = str(d["dragon_uid"])
    if duid in training_uids:
        return "Đang rèn skill"
    if duid in listed_uids:
        return "Đang bán trên Chợ"
    if duid in exp_uids:
        return "Đang Thám Hiểm"
    if str(d.get("status", "IDLE")) != "IDLE":
        return "Đang bận trong Hang Lai" if d.get("status") == "BREEDING" else f"Đang bận ({d.get('status')})"
    if int(d.get("level", 1)) < min_lv:
        return f"Chưa đủ Lv.{min_lv}"
    return ""


async def compute_smart_breeding_plan(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    *,
    limit: int = 24,
    dragons: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Scan ALL owned dragons (including Lv < 4 so players never miss upgradeable parents!),
    compute exact breeding odds for missing catalog species, and include live readiness flags
    for 1-click Web Breeding on /portal.
    """
    if dragons is None:
        dragons = await list_player_dragons(db, catalog, user_id)
    owned_species = {str(d["species_id"]) for d in dragons if str(d["species_id"]) in catalog.dragons}
    min_lv = int(catalog.breeding_config.get("min_parent_level", 4))

    # Batch-check busy states & free breeding slots (zero N+1 queries)
    pcur = await db.execute("SELECT max_breed_slots, breed_stones FROM players WHERE user_id = ?", (user_id,))
    prow = await pcur.fetchone()
    max_breed_slots = int(prow["max_breed_slots"]) if prow else 1
    breed_stones = int(prow["breed_stones"]) if prow else 0

    bcur = await db.execute("SELECT COUNT(*) FROM breeding_slots WHERE user_id = ? AND claimed = 0", (user_id,))
    used_breed_slots = int((await bcur.fetchone())[0])
    free_breed_slots = max(0, max_breed_slots - used_breed_slots)

    tcur = await db.execute("SELECT dragon_uid FROM skill_training_slots WHERE user_id = ? AND claimed = 0", (user_id,))
    training_uids = {str(r[0]) for r in await tcur.fetchall()}

    mcur = await db.execute(
        "SELECT dragon_uid FROM market_listings WHERE seller_id = ? AND status = 'OPEN' AND dragon_uid IS NOT NULL",
        (user_id,),
    )
    listed_uids = {str(r[0]) for r in await mcur.fetchall()}

    ecur = await db.execute(
        "SELECT dragon1_uid, dragon2_uid, dragon3_uid FROM expedition_missions WHERE user_id = ? AND claimed = 0",
        (user_id,),
    )
    exp_uids: set[str] = set()
    for er in await ecur.fetchall():
        for col in ("dragon1_uid", "dragon2_uid", "dragon3_uid"):
            if er[col]:
                exp_uids.add(str(er[col]))

    # Pick the best representative copy per species (prefer IDLE & Lv >= 4 first, then highest Lv/Stars)
    best_by_species: dict[str, dict[str, Any]] = {}
    for d in dragons:
        sid = str(d["species_id"])
        if sid not in catalog.dragons:
            continue
        reason = _dragon_breed_block_reason(
            d,
            min_lv=min_lv,
            training_uids=training_uids,
            listed_uids=listed_uids,
            exp_uids=exp_uids,
        )
        score = (
            1 if not reason else 0,
            1 if int(d["level"]) >= min_lv else 0,
            1 if str(d.get("status", "IDLE")) == "IDLE" else 0,
            int(d["level"]),
            int(d["stars"]),
        )
        prev = best_by_species.get(sid)
        if prev is None or score > prev["_score"]:
            best_by_species[sid] = {**d, "_reason": reason, "_ready": not reason, "_score": score}

    parents = list(best_by_species.values())
    best_pair_for_missing: dict[str, dict[str, Any]] = {}

    for i in range(len(parents)):
        for j in range(i + 1, len(parents)):
            d1, d2 = parents[i], parents[j]
            sp1 = catalog.dragons[str(d1["species_id"])]
            sp2 = catalog.dragons[str(d2["species_id"])]
            perk_bonus = min(
                MAX_BREEDING_PERK_BONUS,
                extract_breeding_perk_bonus(d1.get("perks")) + extract_breeding_perk_bonus(d2.get("perks")),
            )
            probs, is_recipe = _pair_outcome_probs(
                catalog,
                sp1,
                sp2,
                int(d1["level"]),
                int(d2["level"]),
                breeding_perk_bonus=perk_bonus,
            )
            p1_ready, p2_ready = bool(d1["_ready"]), bool(d2["_ready"])
            r1_reason, r2_reason = str(d1["_reason"]), str(d2["_reason"])
            pair_parents_ready = p1_ready and p2_ready and (str(d1["dragon_uid"]) != str(d2["dragon_uid"]))
            can_breed = pair_parents_ready and free_breed_slots > 0

            if can_breed:
                block_reason = ""
            elif not p1_ready and not p2_ready:
                block_reason = f"#{sp1.id} ({r1_reason}) & #{sp2.id} ({r2_reason})"
            elif not p1_ready:
                block_reason = f"#{sp1.id}: {r1_reason}"
            elif not p2_ready:
                block_reason = f"#{sp2.id}: {r2_reason}"
            else:
                block_reason = f"Hang Lai đầy ({used_breed_slots}/{max_breed_slots})"

            for target_id, prob in probs.items():
                if target_id in owned_species or prob <= 0:
                    continue
                cur_best = best_pair_for_missing.get(target_id)
                # Prefer higher probability; break ties in favor of immediately breedable pairs!
                cand_rank = (prob, 1 if can_breed else 0, 1 if pair_parents_ready else 0)
                cur_rank = (
                    (cur_best["_prob"], 1 if cur_best["can_breed"] else 0, 1 if cur_best["_p_ready"] else 0)
                    if cur_best is not None
                    else (-1.0, -1, -1)
                )
                if cand_rank > cur_rank:
                    tsp = catalog.dragons[target_id]
                    rmeta = RARITY_META[tsp.rarity]
                    best_pair_for_missing[target_id] = {
                        "_prob": prob,
                        "_p_ready": pair_parents_ready,
                        "target_id": tsp.id,
                        "target_name": tsp.name_vi,
                        "target_rarity": tsp.rarity,
                        "target_rarity_color": rmeta["color"],
                        "target_order": int(rmeta["order"]),
                        "target_sprite": f"/assets/dragons/{tsp.id}_{tsp.slug}/lord.webp",
                        "target_elements": [
                            {"emoji": catalog.elements[e].emoji, "name_vi": catalog.elements[e].name_vi, "color": catalog.elements[e].color}
                            for e in tsp.elements
                        ],
                        "parent1_uid": str(d1["dragon_uid"]),
                        "parent1_id": sp1.id,
                        "parent1_name": sp1.name_vi,
                        "parent1_level": int(d1["level"]),
                        "parent1_ready": p1_ready,
                        "parent1_reason": r1_reason,
                        "parent1_sprite": f"/assets/dragons/{sp1.id}_{sp1.slug}/lord.webp",
                        "parent2_uid": str(d2["dragon_uid"]),
                        "parent2_id": sp2.id,
                        "parent2_name": sp2.name_vi,
                        "parent2_level": int(d2["level"]),
                        "parent2_ready": p2_ready,
                        "parent2_reason": r2_reason,
                        "parent2_sprite": f"/assets/dragons/{sp2.id}_{sp2.slug}/lord.webp",
                        "chance_pct": round(prob * 100.0, 1),
                        "breed_cost_gold": calc_breed_gold_cost(sp1.rarity, sp2.rarity),
                        "is_recipe": is_recipe,
                        "can_breed": can_breed,
                        "block_reason": block_reason,
                    }

    ranked = sorted(
        best_pair_for_missing.values(),
        key=lambda x: (x["target_order"], x["can_breed"], x["is_recipe"], x["_prob"]),
        reverse=True,
    )[:limit]
    for item in ranked:
        item.pop("_prob", None)
        item.pop("_p_ready", None)

    return {
        "owned_unique_count": len(owned_species),
        "total_catalog_count": len(catalog.dragons),
        "missing_count": max(0, len(catalog.dragons) - len(owned_species)),
        "min_parent_level": min_lv,
        "eligible_parents_count": sum(1 for d in parents if int(d["level"]) >= min_lv),
        "total_parent_species_count": len(parents),
        "used_breed_slots": used_breed_slots,
        "max_breed_slots": max_breed_slots,
        "free_breed_slots": free_breed_slots,
        "breed_stones": breed_stones,
        "recommendations": ranked,
    }
