from __future__ import annotations

import math
import random
import time
import uuid
from typing import Any

import aiosqlite

from bot.engine.catalog import DragonSpecies, ElementCode, GameCatalog, RARITY_META
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.island_engine import assert_storage_space_in_tx, habitat_max_dragons
from bot.engine.market_engine import is_dragon_listed, is_dragon_on_expedition
from bot.engine.perk_rank_engine import extract_breeding_perk_bonus, get_dragons_rank_perk_map
from bot.engine.skill_engine import is_dragon_training
from bot.engine.vip_engine import apply_vip_time, get_player_vip_level

RARITY_FREE_WEIGHTS: dict[str, float] = {
    "C": 45.0,
    "R": 32.0,
    "VR": 16.0,
    "E": 6.0,
    "L": 1.0,
}

MAX_BREEDING_PERK_BONUS: float = 0.50

BREED_GOLD_BY_RARITY: dict[str, int] = {
    "C": 10_000,
    "R": 25_000,
    "VR": 50_000,
    "E": 100_000,
    "L": 200_000,
    "M": 300_000,
    "H": 450_000,
}

HATCH_GOLD_BY_RARITY: dict[str, int] = {
    "C": 10_000,
    "R": 25_000,
    "VR": 50_000,
    "E": 100_000,
    "L": 200_000,
    "M": 350_000,
    "H": 500_000,
}


def calc_breed_gold_cost(p1_rarity: str, p2_rarity: str) -> int:
    c1 = int(BREED_GOLD_BY_RARITY.get(p1_rarity, 10_000))
    c2 = int(BREED_GOLD_BY_RARITY.get(p2_rarity, 10_000))
    return max(10_000, int(round(((c1 + c2) / 2.0) / 5_000.0) * 5_000))


def calc_hatch_gold_cost(rarity: str) -> int:
    return int(HATCH_GOLD_BY_RARITY.get(rarity, 1_000))


def calc_speedup_gem_cost(remaining_seconds: int) -> int:
    """Proportional Gem speed-up cost: 1 Gem per 30 minutes (2 Gems/hour), min 1 Gem, cap 40 Gems."""
    if remaining_seconds <= 0:
        return 0
    half_hours = math.ceil(remaining_seconds / 1800)
    return max(1, min(40, half_hours))


def _build_breeding_candidates(
    catalog: GameCatalog,
    p1: DragonSpecies,
    p2: DragonSpecies,
    p1_level: int,
    p2_level: int,
    use_breed_stone: bool,
    breeding_perk_bonus: float = 0.0,
) -> tuple[list[tuple[DragonSpecies, float]], bool]:
    """Build weighted candidate outcomes and whether the pair matched a signature recipe."""
    cfg = catalog.breeding_config
    lv_bonus = 0.0
    if p1_level >= 30 and p2_level >= 30:
        lv_bonus = float(cfg.get("level_bonus_30", 0.30))
    elif p1_level >= 15 and p2_level >= 15:
        lv_bonus = float(cfg.get("level_bonus_15", 0.15))

    stone_bonus = 0.20 if use_breed_stone else 0.0
    capped_perk_bonus = min(MAX_BREEDING_PERK_BONUS, max(0.0, float(breeding_perk_bonus)))
    total_rare_bonus = lv_bonus + stone_bonus + capped_perk_bonus
    pair_key = {p1.id, p2.id}

    # 1. Check signature recipes first
    matched_recipe = None
    for rec in catalog.recipes:
        if set(rec.parents) == pair_key:
            matched_recipe = rec
            break

    candidates: list[tuple[DragonSpecies, float]] = []
    if matched_recipe is not None:
        max_order = max(RARITY_META[catalog.dragons[o.species_id].rarity]["order"] for o in matched_recipe.outcomes)
        for o in matched_recipe.outcomes:
            sp = catalog.dragons[o.species_id]
            w = float(o.weight)
            if RARITY_META[sp.rarity]["order"] == max_order:
                w *= 1.0 + total_rare_bonus
            candidates.append((sp, w))
        return candidates, True

    # 2. Free elemental breeding: union of both parents' elements (only breedable C..L)
    pool_elements = set(p1.elements) | set(p2.elements)
    for sp in catalog.dragons.values():
        if sp.rarity in ("M", "H"):
            continue
        if set(sp.elements).issubset(pool_elements):
            w = RARITY_FREE_WEIGHTS.get(sp.rarity, 1.0)
            if sp.rarity in ("E", "L"):
                w *= 1.0 + total_rare_bonus
            candidates.append((sp, w))

    # 2b. Dragon City Breeding Perk Synergy: pairing two E/L/M/H dragons with Breeding Perk unlocks rare Pure & Primal mutations!
    if capped_perk_bonus > 0.0 and p1.rarity in ("E", "L", "M", "H") and p2.rarity in ("E", "L", "M", "H"):
        existing_ids = {c[0].id for c in candidates}
        for rare_sid in ("121", "125"):
            if rare_sid in catalog.dragons and rare_sid not in existing_ids:
                candidates.append((catalog.dragons[rare_sid], 4.0 * (1.0 + capped_perk_bonus)))

    if not candidates:
        safe_parents = [p for p in (p1, p2) if p.rarity not in ("M", "H")]
        if safe_parents:
            candidates = [(p, 50.0) for p in safe_parents]
        else:
            fallback_c = catalog.dragons.get("001") or next(
                sp for sp in catalog.dragons.values() if sp.rarity == "C"
            )
            candidates = [(fallback_c, 100.0)]

    return candidates, False


def _is_pity_eligible_breed(
    p1: DragonSpecies,
    p2: DragonSpecies,
    candidates: list[tuple[DragonSpecies, float]],
    is_signature_recipe: bool,
) -> bool:
    """
    Anti-exploit Pity gate: Pity only accumulates & triggers on genuine Legendary-hunt breeds:
      - Signature recipes containing a Legendary ('L') outcome, OR
      - Free-breeding pairs where BOTH parents are Epic+ (E/L/M/H) AND the pool contains 'L'.
    Prevents farming 15-minute Common/Rare breeds to charge Pity 10/10 for guaranteed Legendaries.
    """
    if not any(sp.rarity == "L" for sp, _ in candidates):
        return False
    if is_signature_recipe:
        return True
    return p1.rarity in ("E", "L", "M", "H") and p2.rarity in ("E", "L", "M", "H")


def _resolve_breeding_outcome(
    catalog: GameCatalog,
    p1: DragonSpecies,
    p2: DragonSpecies,
    p1_level: int,
    p2_level: int,
    pity_breed: int,
    use_breed_stone: bool,
    rng: random.Random,
    breeding_perk_bonus: float = 0.0,
) -> tuple[DragonSpecies, bool, bool]:
    """
    Pure deterministic-injectable breeding roll.
    Returns: (result_species, is_shiny, triggered_pity).
    """
    cfg = catalog.breeding_config
    pity_threshold = int(cfg.get("pity_epic_plus_threshold", 10))
    candidates, is_signature = _build_breeding_candidates(
        catalog, p1, p2, p1_level, p2_level, use_breed_stone, breeding_perk_bonus=breeding_perk_bonus
    )

    # 3. Apply Pity protection only on genuine Legendary-eligible breeds
    triggered_pity = False
    if pity_breed >= pity_threshold and _is_pity_eligible_breed(p1, p2, candidates, is_signature):
        legendary_pool = [c for c in candidates if c[0].rarity == "L"]
        if legendary_pool:
            candidates = legendary_pool
            triggered_pity = True

    total_w = sum(w for _, w in candidates)
    roll = rng.uniform(0, total_w)
    upto = 0.0
    chosen = candidates[-1][0]
    for sp, w in candidates:
        upto += w
        if roll <= upto:
            chosen = sp
            break

    shiny_chance = float(cfg.get("shiny_base_chance", 1 / 64))
    is_shiny = rng.random() < shiny_chance
    return chosen, is_shiny, triggered_pity


async def start_breeding(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    parent1_uid: str,
    parent2_uid: str,
    use_breed_stone: bool = False,
    now: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """
    Start breeding 2 IDLE dragons (>= Lv4).
    Result species is locked silently inside breeding_slots, while UI hides species behind the countdown timer!
    """
    if parent1_uid == parent2_uid:
        raise ValueError("Phải chọn 2 con rồng khác nhau để lai tạo!")
    ts = int(now if now is not None else time.time())
    min_lv = int(catalog.breeding_config.get("min_parent_level", 4))
    rand = rng or random.Random()

    await db.execute("BEGIN IMMEDIATE")
    try:
        p_cur = await db.execute(
            "SELECT max_breed_slots, pity_breed, breed_stones FROM players WHERE user_id = ?",
            (user_id,),
        )
        prow = await p_cur.fetchone()
        if prow is None:
            raise ValueError(f"Player {user_id} not found")

        if use_breed_stone and int(prow["breed_stones"]) < 1:
            raise ValueError("Bạn không có Đá Bảo Toàn trong túi!")

        s_cur = await db.execute(
            "SELECT slot_index FROM breeding_slots WHERE user_id = ? AND claimed = 0",
            (user_id,),
        )
        used_slots = {int(r[0]) for r in await s_cur.fetchall()}
        max_slots = int(prow["max_breed_slots"])
        free_slot = next((i for i in range(1, max_slots + 1) if i not in used_slots), None)
        if free_slot is None:
            raise ValueError(f"Hang Lai Tạo đã đầy ({len(used_slots)}/{max_slots}). Hãy thu trứng hoặc dùng Gems tăng tốc!")

        d_cur = await db.execute(
            "SELECT * FROM player_dragons WHERE user_id = ? AND dragon_uid IN (?, ?)",
            (user_id, parent1_uid, parent2_uid),
        )
        d_map = {r["dragon_uid"]: r for r in await d_cur.fetchall()}
        if len(d_map) != 2:
            raise ValueError("Không tìm thấy đủ 2 con rồng thuộc sở hữu của bạn.")

        r1, r2 = d_map[parent1_uid], d_map[parent2_uid]
        for r in (r1, r2):
            if r["status"] != "IDLE":
                raise ValueError(f"Rồng {catalog.dragons[r['species_id']].name_vi} đang bận ({r['status']}).")
            if await is_dragon_training(db, str(r["dragon_uid"])):
                raise ValueError(
                    f"Rồng {catalog.dragons[r['species_id']].name_vi} đang rèn luyện kỹ năng trong Trung Tâm Rèn Luyện!"
                )
            if await is_dragon_listed(db, str(r["dragon_uid"])):
                raise ValueError(
                    f"Rồng {catalog.dragons[r['species_id']].name_vi} đang đăng bán trên Chợ (`/trade`)!"
                )
            if await is_dragon_on_expedition(db, str(r["dragon_uid"])):
                raise ValueError(
                    f"Rồng {catalog.dragons[r['species_id']].name_vi} đang đi Thám Hiểm (`/thamhiem`)!"
                )
            if int(r["level"]) < min_lv:
                raise ValueError(f"Cả 2 rồng bố mẹ phải đạt tối thiểu Lv.{min_lv} để lai tạo.")

        sp1 = catalog.dragons[r1["species_id"]]
        sp2 = catalog.dragons[r2["species_id"]]
        breed_cost_gold = calc_breed_gold_cost(sp1.rarity, sp2.rarity)
        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -breed_cost_gold, reason=f"breed:{sp1.id}x{sp2.id}", ts=ts
        )
        pity = int(prow["pity_breed"])
        rp_map = await get_dragons_rank_perk_map(db, [parent1_uid, parent2_uid])
        breed_perk_bonus = min(
            MAX_BREEDING_PERK_BONUS,
            extract_breeding_perk_bonus(rp_map[parent1_uid]["perks"])
            + extract_breeding_perk_bonus(rp_map[parent2_uid]["perks"]),
        )

        candidates_preview, is_signature = _build_breeding_candidates(
            catalog,
            sp1,
            sp2,
            int(r1["level"]),
            int(r2["level"]),
            use_breed_stone,
            breeding_perk_bonus=breed_perk_bonus,
        )
        pity_eligible = _is_pity_eligible_breed(sp1, sp2, candidates_preview, is_signature)

        result_sp, is_shiny, triggered_pity = _resolve_breeding_outcome(
            catalog,
            sp1,
            sp2,
            int(r1["level"]),
            int(r2["level"]),
            pity,
            use_breed_stone,
            rand,
            breeding_perk_bonus=breed_perk_bonus,
        )

        # Update pity counter only on genuine Legendary-hunt breeds (prevents 15m Common spam!)
        pity_threshold = int(catalog.breeding_config.get("pity_epic_plus_threshold", 10))
        if result_sp.rarity == "L" or triggered_pity:
            new_pity = 0
        elif pity_eligible:
            new_pity = min(pity_threshold, pity + 1)
        else:
            new_pity = min(pity_threshold, pity)

        if use_breed_stone:
            await db.execute(
                "UPDATE players SET breed_stones = breed_stones - 1, pity_breed = ?, updated_at = ? WHERE user_id = ?",
                (new_pity, ts, user_id),
            )
        else:
            await db.execute(
                "UPDATE players SET pity_breed = ?, updated_at = ? WHERE user_id = ?",
                (new_pity, ts, user_id),
            )

        await db.execute(
            "UPDATE player_dragons SET status = 'BREEDING' WHERE dragon_uid IN (?, ?)",
            (parent1_uid, parent2_uid),
        )

        vip_lv = await get_player_vip_level(db, user_id)
        base_dur = int(result_sp.hatch_seconds)
        duration_sec = apply_vip_time(base_dur, vip_lv)
        finish_at = ts + duration_sec
        cur = await db.execute(
            """
            INSERT INTO breeding_slots
              (user_id, slot_index, parent1_uid, parent2_uid, result_species_id, result_shiny, started_at, finish_at, claimed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (user_id, free_slot, parent1_uid, parent2_uid, result_sp.id, int(is_shiny), ts, finish_at),
        )
        slot_id = cur.lastrowid
        await db.execute("COMMIT")

        # Note: Do NOT expose result_species_name in normal UI! Only expose timer & mystery hype flag.
        return {
            "slot_id": slot_id,
            "slot_index": free_slot,
            "parent1_species": sp1.id,
            "parent2_species": sp2.id,
            "duration_sec": duration_sec,
            "finish_at": finish_at,
            "is_legendary_hype": duration_sec >= 50_400,
            "pity_after": new_pity,
            "triggered_pity": triggered_pity,
            "cost_gold": breed_cost_gold,
            "new_gold_balance": new_gold,
            # Internal metadata for tests / logging only (UI hides this until hatch!)
            "_hidden_species_id": result_sp.id,
            "_hidden_shiny": is_shiny,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def speedup_breeding(
    db: aiosqlite.Connection,
    user_id: int,
    slot_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT * FROM breeding_slots WHERE slot_id = ? AND user_id = ? AND claimed = 0",
            (slot_id, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy lượt lai tạo đang chạy.")
        remaining = max(0, int(row["finish_at"]) - ts)
        if remaining == 0:
            await db.execute("COMMIT")
            return {"slot_id": slot_id, "gems_spent": 0, "ready": True}

        cost = calc_speedup_gem_cost(remaining)
        new_gems = await mutate_currency_in_tx(
            db, user_id, "gems", -cost, reason=f"speedup_breed:{slot_id}", ref_id=f"sp_breed:{slot_id}", ts=ts
        )
        await db.execute("UPDATE breeding_slots SET finish_at = ? WHERE slot_id = ?", (ts, slot_id))
        await db.execute("COMMIT")
        return {"slot_id": slot_id, "gems_spent": cost, "new_gems_balance": new_gems, "ready": True}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def claim_breeding_to_hatchery(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    slot_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Move completed breeding egg into Hatchery and release both parents back to IDLE."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT * FROM breeding_slots WHERE slot_id = ? AND user_id = ? AND claimed = 0",
            (slot_id, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy lượt lai tạo này.")
        if ts < int(row["finish_at"]):
            rem = int(row["finish_at"]) - ts
            raise ValueError(f"Trứng chưa tạo xong! Còn {rem} giây nữa (có thể dùng Gems tăng tốc).")

        p_cur = await db.execute("SELECT max_hatch_slots FROM players WHERE user_id = ?", (user_id,))
        max_hatch = int((await p_cur.fetchone())[0])
        h_cur = await db.execute(
            "SELECT slot_index FROM hatchery_slots WHERE user_id = ? AND claimed = 0",
            (user_id,),
        )
        used = {int(r[0]) for r in await h_cur.fetchall()}
        free_slot = next((i for i in range(1, max_hatch + 1) if i not in used), None)
        if free_slot is None:
            raise ValueError(f"Nhà Ấp Trứng đã đầy ({len(used)}/{max_hatch}). Hãy nở bớt trứng trước!")

        vip_lv = await get_player_vip_level(db, user_id)
        sp = catalog.dragons[row["result_species_id"]]
        hatch_sec = apply_vip_time(max(300, sp.hatch_seconds // 2), vip_lv)
        finish_at = ts + hatch_sec

        await db.execute("UPDATE breeding_slots SET claimed = 1 WHERE slot_id = ?", (slot_id,))
        await db.execute(
            "UPDATE player_dragons SET status = 'IDLE' WHERE dragon_uid IN (?, ?)",
            (row["parent1_uid"], row["parent2_uid"]),
        )
        h_ins = await db.execute(
            """
            INSERT INTO hatchery_slots (user_id, slot_index, species_id, is_shiny, source, started_at, finish_at, claimed)
            VALUES (?, ?, ?, ?, 'BREED', ?, ?, 0)
            """,
            (user_id, free_slot, sp.id, int(row["result_shiny"]), ts, finish_at),
        )
        await db.execute("COMMIT")
        return {
            "hatch_slot_id": h_ins.lastrowid,
            "hatch_slot_index": free_slot,
            "primary_element": sp.primary_element,
            "hatch_seconds": hatch_sec,
            "finish_at": finish_at,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def speedup_hatch(
    db: aiosqlite.Connection,
    user_id: int,
    slot_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT * FROM hatchery_slots WHERE slot_id = ? AND user_id = ? AND claimed = 0",
            (slot_id, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy quả trứng đang ấp.")
        remaining = max(0, int(row["finish_at"]) - ts)
        if remaining == 0:
            await db.execute("COMMIT")
            return {"slot_id": slot_id, "gems_spent": 0, "ready": True}

        cost = calc_speedup_gem_cost(remaining)
        new_gems = await mutate_currency_in_tx(
            db, user_id, "gems", -cost, reason=f"speedup_hatch:{slot_id}", ref_id=f"sp_hatch:{slot_id}", ts=ts
        )
        await db.execute("UPDATE hatchery_slots SET finish_at = ? WHERE slot_id = ?", (ts, slot_id))
        await db.execute("COMMIT")
        return {"slot_id": slot_id, "gems_spent": cost, "new_gems_balance": new_gems, "ready": True}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def hatch_egg(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    slot_id: int,
    target_habitat_id: int | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Hatch a finished egg into a matching habitat (or Storage if no matching slot free — never soft-locks!)."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT * FROM hatchery_slots WHERE slot_id = ? AND user_id = ? AND claimed = 0",
            (slot_id, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy quả trứng này.")
        if ts < int(row["finish_at"]):
            rem = int(row["finish_at"]) - ts
            raise ValueError(f"Trứng chưa nở xong! Còn {rem} giây nữa.")

        sp = catalog.dragons[row["result_species_id"] if "result_species_id" in row.keys() else row["species_id"]]
        is_shiny = bool(row["is_shiny"])
        hatch_cost_gold = calc_hatch_gold_cost(sp.rarity)
        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -hatch_cost_gold, reason=f"hatch:{sp.id}", ts=ts
        )

        # Auto-find compatible habitat with space (or honor target_habitat_id)
        chosen_hab_id: int | None = None
        h_cur = await db.execute("SELECT * FROM habitats WHERE user_id = ? ORDER BY island_slot, grid_slot", (user_id,))
        all_habs = list(await h_cur.fetchall())
        ordered_habs = (
            [h for h in all_habs if int(h["habitat_id"]) == target_habitat_id]
            + [h for h in all_habs if int(h["habitat_id"]) != target_habitat_id]
            if target_habitat_id
            else all_habs
        )
        for h in ordered_habs:
            el_code: ElementCode = h["element"]
            if el_code not in sp.elements:
                continue
            cnt_cur = await db.execute("SELECT COUNT(*) FROM player_dragons WHERE habitat_id = ?", (int(h["habitat_id"]),))
            if int((await cnt_cur.fetchone())[0]) < habitat_max_dragons(catalog, el_code, int(h["level"])):
                chosen_hab_id = int(h["habitat_id"])
                break

        if chosen_hab_id is None:
            await assert_storage_space_in_tx(db, user_id, needed=1)

        dragon_uid = uuid.uuid4().hex
        await db.execute("UPDATE hatchery_slots SET claimed = 1 WHERE slot_id = ?", (slot_id,))
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
            VALUES (?, ?, ?, 1, 0, ?, ?, 'IDLE', ?)
            """,
            (dragon_uid, user_id, sp.id, int(is_shiny), chosen_hab_id, ts),
        )
        await db.execute("COMMIT")
        return {
            "dragon_uid": dragon_uid,
            "species_id": sp.id,
            "name_vi": sp.name_vi,
            "rarity": sp.rarity,
            "elements": sp.elements,
            "is_shiny": is_shiny,
            "habitat_id": chosen_hab_id,
            "placed_in_storage": chosen_hab_id is None,
            "cost_gold": hatch_cost_gold,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def get_breeding_and_hatchery_state(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Return full sanitized state of Breeding Cave + Hatchery (never leaks unhatched species name!)."""
    ts = int(now if now is not None else time.time())
    p_cur = await db.execute("SELECT max_breed_slots, max_hatch_slots, pity_breed FROM players WHERE user_id = ?", (user_id,))
    prow = await p_cur.fetchone()
    if prow is None:
        raise ValueError(f"Player {user_id} not found")

    b_cur = await db.execute(
        "SELECT * FROM breeding_slots WHERE user_id = ? AND claimed = 0 ORDER BY slot_index ASC",
        (user_id,),
    )
    breeding_list = []
    for r in await b_cur.fetchall():
        d_cur = await db.execute(
            "SELECT dragon_uid, species_id, level FROM player_dragons WHERE dragon_uid IN (?, ?)",
            (r["parent1_uid"], r["parent2_uid"]),
        )
        dmap = {d["dragon_uid"]: d for d in await d_cur.fetchall()}
        p1 = dmap[r["parent1_uid"]]
        p2 = dmap[r["parent2_uid"]]
        res_sp = catalog.dragons[r["result_species_id"]]
        total_sec = max(1, int(r["finish_at"]) - int(r["started_at"]))
        rem_sec = max(0, int(r["finish_at"]) - ts)
        breeding_list.append(
            {
                "slot_id": int(r["slot_id"]),
                "slot_index": int(r["slot_index"]),
                "parent1_species_id": p1["species_id"],
                "parent1_level": int(p1["level"]),
                "parent2_species_id": p2["species_id"],
                "parent2_level": int(p2["level"]),
                "egg_element": res_sp.primary_element,
                "remaining_sec": rem_sec,
                "total_sec": total_sec,
                "progress_pct": int((total_sec - rem_sec) / total_sec * 100),
                "ready": rem_sec == 0,
                "speedup_gems": calc_speedup_gem_cost(rem_sec),
            }
        )

    h_cur = await db.execute(
        "SELECT * FROM hatchery_slots WHERE user_id = ? AND claimed = 0 ORDER BY slot_index ASC",
        (user_id,),
    )
    hatchery_list = []
    for r in await h_cur.fetchall():
        sp = catalog.dragons[r["species_id"]]
        total_sec = max(1, int(r["finish_at"]) - int(r["started_at"]))
        rem_sec = max(0, int(r["finish_at"]) - ts)
        hatchery_list.append(
            {
                "slot_id": int(r["slot_id"]),
                "slot_index": int(r["slot_index"]),
                "egg_element": sp.primary_element,
                "source": r["source"],
                "remaining_sec": rem_sec,
                "total_sec": total_sec,
                "progress_pct": int((total_sec - rem_sec) / total_sec * 100),
                "ready": rem_sec == 0,
                "speedup_gems": calc_speedup_gem_cost(rem_sec),
                "hatch_cost_gold": calc_hatch_gold_cost(sp.rarity),
            }
        )

    pity_threshold = int(catalog.breeding_config.get("pity_epic_plus_threshold", 10))
    return {
        "max_breed_slots": int(prow["max_breed_slots"]),
        "max_hatch_slots": int(prow["max_hatch_slots"]),
        "pity_breed": min(pity_threshold, int(prow["pity_breed"])),
        "pity_threshold": pity_threshold,
        "breeding_slots": breeding_list,
        "hatchery_slots": hatchery_list,
    }
