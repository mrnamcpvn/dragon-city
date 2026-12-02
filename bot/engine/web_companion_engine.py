from __future__ import annotations

import secrets
import time
from typing import Any

import aiosqlite

from bot.engine.breeding_engine import RARITY_FREE_WEIGHTS
from bot.engine.catalog import DragonSpecies, GameCatalog, RARITY_META
from bot.engine.dragon_engine import list_player_dragons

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
) -> tuple[dict[str, float], bool]:
    """Compute exact probability distribution {species_id: prob_0_to_1} for breeding (p1, p2)."""
    cfg = catalog.breeding_config
    lv_bonus = 0.0
    if p1_level >= 30 and p2_level >= 30:
        lv_bonus = float(cfg.get("level_bonus_30", 0.30))
    elif p1_level >= 15 and p2_level >= 15:
        lv_bonus = float(cfg.get("level_bonus_15", 0.15))

    pair_key = {p1.id, p2.id}
    matched_recipe = next((rec for rec in catalog.recipes if set(rec.parents) == pair_key), None)

    weights: list[tuple[str, float]] = []
    is_recipe = matched_recipe is not None
    if matched_recipe is not None:
        max_order = max(RARITY_META[catalog.dragons[o.species_id].rarity]["order"] for o in matched_recipe.outcomes)
        for o in matched_recipe.outcomes:
            sp = catalog.dragons[o.species_id]
            w = float(o.weight)
            if RARITY_META[sp.rarity]["order"] == max_order:
                w *= 1.0 + lv_bonus
            weights.append((sp.id, w))
    else:
        pool_elements = set(p1.elements) | set(p2.elements)
        for sp in catalog.dragons.values():
            if sp.rarity in ("M", "H"):
                continue
            if set(sp.elements).issubset(pool_elements):
                w = RARITY_FREE_WEIGHTS.get(sp.rarity, 1.0)
                if sp.rarity in ("E", "L"):
                    w *= 1.0 + lv_bonus
                weights.append((sp.id, w))

    total_w = sum(w for _, w in weights)
    if total_w <= 0:
        return {}, is_recipe
    probs: dict[str, float] = {}
    for sid, w in weights:
        probs[sid] = probs.get(sid, 0.0) + (w / total_w)
    return probs, is_recipe


async def compute_smart_breeding_plan(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    *,
    limit: int = 24,
) -> dict[str, Any]:
    """
    Scan player's real owned Lv.4+ dragons and recommend the highest-probability parent pairs
    to unlock MISSING species in the catalog!
    """
    dragons = await list_player_dragons(db, catalog, user_id)
    owned_species = {str(d["species_id"]) for d in dragons}
    min_lv = int(catalog.breeding_config.get("min_parent_level", 4))

    # Keep highest-level owned copy per species for parent pairing (keeps O(S^2) super fast!)
    best_by_species: dict[str, dict[str, Any]] = {}
    for d in dragons:
        if int(d["level"]) < min_lv:
            continue
        sid = str(d["species_id"])
        prev = best_by_species.get(sid)
        if prev is None or int(d["level"]) > int(prev["level"]):
            best_by_species[sid] = d

    parents = list(best_by_species.values())
    best_pair_for_missing: dict[str, dict[str, Any]] = {}

    for i in range(len(parents)):
        for j in range(i + 1, len(parents)):
            d1, d2 = parents[i], parents[j]
            sp1 = catalog.dragons[str(d1["species_id"])]
            sp2 = catalog.dragons[str(d2["species_id"])]
            probs, is_recipe = _pair_outcome_probs(catalog, sp1, sp2, int(d1["level"]), int(d2["level"]))
            for target_id, prob in probs.items():
                if target_id in owned_species or prob <= 0:
                    continue
                cur_best = best_pair_for_missing.get(target_id)
                if cur_best is None or prob > cur_best["_prob"]:
                    tsp = catalog.dragons[target_id]
                    rmeta = RARITY_META[tsp.rarity]
                    best_pair_for_missing[target_id] = {
                        "_prob": prob,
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
                        "parent1_id": sp1.id,
                        "parent1_name": sp1.name_vi,
                        "parent1_level": int(d1["level"]),
                        "parent1_sprite": f"/assets/dragons/{sp1.id}_{sp1.slug}/lord.webp",
                        "parent2_id": sp2.id,
                        "parent2_name": sp2.name_vi,
                        "parent2_level": int(d2["level"]),
                        "parent2_sprite": f"/assets/dragons/{sp2.id}_{sp2.slug}/lord.webp",
                        "chance_pct": round(prob * 100.0, 1),
                        "is_recipe": is_recipe,
                    }

    ranked = sorted(
        best_pair_for_missing.values(),
        key=lambda x: (x["target_order"], x["is_recipe"], x["_prob"]),
        reverse=True,
    )[:limit]
    for item in ranked:
        item.pop("_prob", None)

    return {
        "owned_unique_count": len(owned_species),
        "total_catalog_count": len(catalog.dragons),
        "missing_count": max(0, len(catalog.dragons) - len(owned_species)),
        "eligible_parents_count": len(parents),
        "recommendations": ranked,
    }
