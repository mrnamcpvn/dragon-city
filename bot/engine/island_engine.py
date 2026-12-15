from __future__ import annotations

import math
import time
from typing import Any

import aiosqlite

from bot.engine.catalog import ElementCode, GameCatalog, calc_gold_per_min
from bot.engine.economy import mutate_currency_in_tx
from bot.engine.elo_war_engine import get_elo_production_modifier, get_guild_elo_dominance_bonus
from bot.engine.guild_tech_engine import get_player_guild_bonuses
from bot.engine.endgame_engine import calc_shrine_gold_bonus_pct, get_active_gold_buffs, get_player_shrines
from bot.engine.vip_engine import apply_vip_time, get_player_vip_level, get_vip_spec

ISLAND_UNLOCK_COSTS: dict[int, dict[str, Any]] = {
    2: {"currency": "gold", "cost": 15_000, "theme": "volcanic", "name_vi": "Đảo Dung Nham"},
    3: {"currency": "gold", "cost": 65_000, "theme": "frost", "name_vi": "Đảo Băng Tâm"},
    4: {"currency": "gold", "cost": 220_000, "theme": "eclipse", "name_vi": "Đảo Quang Ám"},
    5: {"currency": "gems", "cost": 400, "theme": "crystal_vip", "name_vi": "Đảo Pha Lê VIP"},
}

FARM_SLOT_COSTS_GOLD: dict[int, int] = {
    2: 1_500,
    3: 6_000,
    4: 18_000,
    5: 50_000,
    6: 120_000,
}

FARM_SLOT_COSTS_GEMS: dict[int, int] = {
    2: 15,
    3: 30,
    4: 55,
    5: 90,
    6: 140,
}

# VIP Crystal Farm (Nông Trại Pha Lê VIP): unlocks 6 high-speed plots (#7..#12) with +25% faster growth!
VIP_FARM_UNLOCK_GEMS = 350
VIP_FARM_SPEED_BONUS = 0.25  # 25% shorter grow duration!
VIP_FARM_SLOT_COSTS_GOLD: dict[int, int] = {
    8: 25_000,
    9: 60_000,
    10: 150_000,
    11: 350_000,
    12: 750_000,
}
VIP_FARM_SLOT_COSTS_GEMS: dict[int, int] = {
    8: 30,
    9: 50,
    10: 80,
    11: 120,
    12: 160,
}

FARM_CROPS: dict[str, dict[str, Any]] = {
    "berry_15m": {
        "name_vi": "Quả Mọng Hỏa (15p)",
        "cost_gold": 150,
        "duration_sec": 900,
        "yield_food": 120,
    },
    "apple_2h": {
        "name_vi": "Táo Rồng (2 giờ)",
        "cost_gold": 1_200,
        "duration_sec": 7_200,
        "yield_food": 840,
    },
    "melon_8h": {
        "name_vi": "Dưa Nguyên Tố (8 giờ)",
        "cost_gold": 6_000,
        "duration_sec": 28_800,
        "yield_food": 3_600,
    },
    "starfruit_24h": {
        "name_vi": "Khế Tinh Vân (24 giờ)",
        "cost_gold": 25_000,
        "duration_sec": 86_400,
        "yield_food": 13_500,
    },
    "bloodfruit_4h": {
        "name_vi": "Huyết Long Quả (4 giờ)",
        "cost_gold": 60_000,
        "duration_sec": 14_400,
        "yield_food": 18_000,
    },
    "galaxy_12h": {
        "name_vi": "Trái Thiên Hà (12 giờ)",
        "cost_gold": 250_000,
        "duration_sec": 43_200,
        "yield_food": 70_000,
    },
    "eternal_24h": {
        "name_vi": "Thần Quả Vĩnh Hằng (24 giờ)",
        "cost_gold": 1_000_000,
        "duration_sec": 86_400,
        "yield_food": 260_000,
    },
}


def habitat_capacity(catalog: GameCatalog, element: ElementCode, level: int) -> int:
    base = catalog.elements[element].habitat.base_capacity_gold
    mult = {1: 1.0, 2: 2.2, 3: 4.5}.get(level, 1.0)
    return int(round(base * mult))


def habitat_max_dragons(catalog: GameCatalog, element: ElementCode, level: int) -> int:
    h = catalog.elements[element].habitat
    if level >= 3:
        return h.max_dragons_lv3
    if level == 2:
        return h.max_dragons_lv2
    return h.max_dragons_lv1


def habitat_upgrade_cost(catalog: GameCatalog, element: ElementCode, current_level: int) -> int:
    base = catalog.elements[element].habitat.base_cost_gold
    if current_level == 1:
        return int(base * 3)
    if current_level == 2:
        return int(base * 8)
    raise ValueError("Chuồng đã đạt cấp tối đa (Lv.3).")


async def get_island_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    island_slot: int = 1,
    now: int | None = None,
) -> dict[str, Any]:
    """Deterministic island snapshot with live accrued gold calculated from timestamps."""
    ts = int(now if now is not None else time.time())
    p_cur = await db.execute("SELECT * FROM players WHERE user_id = ?", (user_id,))
    player = await p_cur.fetchone()
    if player is None:
        raise ValueError(f"Player {user_id} not found")

    h_cur = await db.execute(
        """
        SELECT * FROM habitats
        WHERE user_id = ? AND island_slot = ?
        ORDER BY grid_slot ASC
        """,
        (user_id, island_slot),
    )
    hab_rows = await h_cur.fetchall()
    shrines = await get_player_shrines(db, user_id)

    habitats_out: list[dict[str, Any]] = []
    total_collectable = 0

    for h in hab_rows:
        hab_id = int(h["habitat_id"])
        el_code: ElementCode = h["element"]
        hab_lv = int(h["level"])
        cap = habitat_capacity(catalog, el_code, hab_lv)
        max_d = habitat_max_dragons(catalog, el_code, hab_lv)

        d_cur = await db.execute(
            "SELECT * FROM player_dragons WHERE habitat_id = ? ORDER BY level DESC, created_at ASC",
            (hab_id,),
        )
        d_rows = await d_cur.fetchall()

        gpm_sum = 0
        dragons_list = []
        for d in d_rows:
            sp = catalog.dragons[d["species_id"]]
            base_gpm = calc_gold_per_min(sp, int(d["level"]), int(d["stars"]))
            shrine_g = calc_shrine_gold_bonus_pct(sp.primary_element, shrines)
            gpm = int(round(base_gpm * (1.0 + shrine_g)))
            gpm_sum += gpm
            dragons_list.append(
                {
                    "dragon_uid": d["dragon_uid"],
                    "species_id": d["species_id"],
                    "name_vi": sp.name_vi,
                    "level": int(d["level"]),
                    "stars": int(d["stars"]),
                    "is_shiny": bool(d["is_shiny"]),
                    "status": d["status"],
                    "gold_per_min": gpm,
                }
            )

        elapsed_sec = max(0, ts - int(h["last_collected_at"]))
        stored = min(cap, int(gpm_sum * elapsed_sec / 60))
        total_collectable += stored
        habitats_out.append(
            {
                "habitat_id": hab_id,
                "island_slot": int(h["island_slot"]),
                "grid_slot": int(h["grid_slot"]),
                "element": el_code,
                "level": hab_lv,
                "max_dragons": max_d,
                "dragons": dragons_list,
                "gold_per_min": gpm_sum,
                "stored_gold": stored,
                "capacity_gold": cap,
            }
        )

    elo_prod = get_elo_production_modifier(int(player["arena_elo"]))
    return {
        "user_id": user_id,
        "username": player["username"] or f"Player {user_id}",
        "island_slot": island_slot,
        "max_islands": int(player["max_islands"]),
        "gold": int(player["gold"]),
        "food": int(player["food"]),
        "gems": int(player["gems"]),
        "arena_elo": int(player["arena_elo"]),
        "elo_prod_pct": int(elo_prod["pct_int"]),
        "elo_prod_label": str(elo_prod["label_vi"]),
        "habitats": habitats_out,
        "total_collectable": total_collectable,
    }


async def collect_all_gold(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Collect accrued gold across ALL islands atomically and reset habitat timestamps."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        p_cur = await db.execute("SELECT monthly_pass_until, vip_level, arena_elo FROM players WHERE user_id = ?", (user_id,))
        prow = await p_cur.fetchone()
        if prow is None:
            raise ValueError(f"Player {user_id} not found")
        arena_elo = int(prow["arena_elo"]) if prow["arena_elo"] is not None else 1000
        if arena_elo <= 0:
            raise ValueError("🚫 Tài khoản có **ELO = 0** nên không thể thu hoạch Vàng và Trái Cây! Hãy đánh Đấu Trường để có ELO > 0.")
        vip_lv = int(prow["vip_level"])
        vip_spec = get_vip_spec(vip_lv)
        pass_bonus = 0.20 if int(prow["monthly_pass_until"]) > ts else 0.0
        gold_buffs = await get_active_gold_buffs(db, user_id, now=ts)
        prosperity_bonus = 0.15 if "blessing_prosperity" in gold_buffs else 0.0
        guild_dom = await get_guild_elo_dominance_bonus(db, user_id)
        guild_bon = await get_player_guild_bonuses(db, user_id)
        guild_gold_bonus = float(guild_dom.get("gold_bonus", 0.0) or 0.0) + float(guild_bon.get("harvest_bonus_pct", 0.0) or 0.0)
        elo_prod = get_elo_production_modifier(arena_elo)
        elo_bonus = float(elo_prod["bonus_pct"])
        vip_mult = max(0.50, 1.0 + pass_bonus + vip_spec.resource_bonus + prosperity_bonus + guild_gold_bonus + elo_bonus)

        h_cur = await db.execute("SELECT * FROM habitats WHERE user_id = ?", (user_id,))
        hab_rows = await h_cur.fetchall()
        shrines = await get_player_shrines(db, user_id)

        total_gold = 0
        habitats_collected = 0
        for h in hab_rows:
            hab_id = int(h["habitat_id"])
            el_code: ElementCode = h["element"]
            hab_lv = int(h["level"])
            cap = habitat_capacity(catalog, el_code, hab_lv)

            d_cur = await db.execute(
                "SELECT species_id, level, stars FROM player_dragons WHERE habitat_id = ?",
                (hab_id,),
            )
            d_rows = await d_cur.fetchall()
            gpm_sum = 0
            for d in d_rows:
                sp = catalog.dragons[d["species_id"]]
                base_gpm = calc_gold_per_min(sp, int(d["level"]), int(d["stars"]))
                gpm_sum += int(round(base_gpm * (1.0 + calc_shrine_gold_bonus_pct(sp.primary_element, shrines))))
            elapsed_sec = max(0, ts - int(h["last_collected_at"]))
            earned = min(cap, int(gpm_sum * elapsed_sec / 60))
            if earned > 0:
                total_gold += earned
                habitats_collected += 1
                await db.execute(
                    "UPDATE habitats SET last_collected_at = ? WHERE habitat_id = ?",
                    (ts, hab_id),
                )

        final_gold = int(round(total_gold * vip_mult))
        new_balance = None
        if final_gold > 0:
            new_balance = await mutate_currency_in_tx(
                db, user_id, "gold", final_gold, reason="Thu hoạch vàng chuồng rồng", ts=ts
            )
        else:
            b_cur = await db.execute("SELECT gold FROM players WHERE user_id = ?", (user_id,))
            new_balance = int((await b_cur.fetchone())[0])

        await db.execute("COMMIT")
        return {
            "collected_gold": final_gold,
            "habitats_collected": habitats_collected,
            "vip_bonus": vip_mult > 1.0,
            "prosperity_bonus": prosperity_bonus > 0,
            "guild_dominance_bonus": guild_gold_bonus > 0,
            "elo_prod_pct": int(elo_prod["pct_int"]),
            "new_gold_balance": new_balance,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def build_habitat(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    island_slot: int,
    grid_slot: int,
    element: ElementCode,
    now: int | None = None,
) -> dict[str, Any]:
    if not (1 <= grid_slot <= 6):
        raise ValueError("Ô đất phải từ 1 đến 6.")
    if element not in catalog.elements:
        raise ValueError(f"Nguyên tố không hợp lệ: {element}")
    el_spec = catalog.elements[element]
    cost = el_spec.habitat.base_cost_gold
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        ic = await db.execute(
            "SELECT 1 FROM islands WHERE user_id = ? AND slot_index = ?",
            (user_id, island_slot),
        )
        if await ic.fetchone() is None:
            raise ValueError(f"Bạn chưa mở khóa Đảo #{island_slot}.")

        occ = await db.execute(
            "SELECT 1 FROM habitats WHERE user_id = ? AND island_slot = ? AND grid_slot = ?",
            (user_id, island_slot, grid_slot),
        )
        if await occ.fetchone() is not None:
            raise ValueError(f"Ô đất #{grid_slot} trên Đảo #{island_slot} đã có chuồng.")

        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -cost, reason=f"build_habitat:{element}", ts=ts
        )
        cur = await db.execute(
            """
            INSERT INTO habitats (user_id, island_slot, grid_slot, element, level, last_collected_at, created_at)
            VALUES (?, ?, ?, ?, 1, ?, ?)
            """,
            (user_id, island_slot, grid_slot, element, ts, ts),
        )
        hab_id = cur.lastrowid
        await db.execute("COMMIT")
        return {
            "habitat_id": hab_id,
            "element": element,
            "island_slot": island_slot,
            "grid_slot": grid_slot,
            "cost_gold": cost,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def upgrade_habitat(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    habitat_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT * FROM habitats WHERE habitat_id = ? AND user_id = ?",
            (habitat_id, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy chuồng này.")
        cur_lv = int(row["level"])
        el_code: ElementCode = row["element"]
        cost = habitat_upgrade_cost(catalog, el_code, cur_lv)
        new_lv = cur_lv + 1

        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -cost, reason=f"upgrade_habitat:{habitat_id}:lv{new_lv}", ts=ts
        )
        await db.execute(
            "UPDATE habitats SET level = ? WHERE habitat_id = ?",
            (new_lv, habitat_id),
        )
        await db.execute("COMMIT")
        return {
            "habitat_id": habitat_id,
            "element": el_code,
            "new_level": new_lv,
            "new_capacity": habitat_capacity(catalog, el_code, new_lv),
            "new_max_dragons": habitat_max_dragons(catalog, el_code, new_lv),
            "cost_gold": cost,
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def unlock_next_island(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT max_islands FROM players WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if row is None:
            raise ValueError(f"Player {user_id} not found")
        next_slot = int(row["max_islands"]) + 1
        if next_slot not in ISLAND_UNLOCK_COSTS:
            raise ValueError("Bạn đã mở khóa toàn bộ 5 Hòn Đảo!")
        spec = ISLAND_UNLOCK_COSTS[next_slot]

        new_bal = await mutate_currency_in_tx(
            db,
            user_id,
            spec["currency"],
            -spec["cost"],
            reason=f"unlock_island:{next_slot}",
            ref_id=f"unlock_island:{user_id}:{next_slot}",
            ts=ts,
        )
        await db.execute(
            "INSERT INTO islands (user_id, slot_index, theme, unlocked_at) VALUES (?, ?, ?, ?)",
            (user_id, next_slot, spec["theme"], ts),
        )
        await db.execute(
            "UPDATE players SET max_islands = ?, updated_at = ? WHERE user_id = ?",
            (next_slot, ts, user_id),
        )
        await db.execute("COMMIT")
        return {
            "island_slot": next_slot,
            "name_vi": spec["name_vi"],
            "currency": spec["currency"],
            "cost": spec["cost"],
            "new_balance": new_bal,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def assign_dragon_to_habitat(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
    habitat_id: int,
) -> dict[str, Any]:
    await db.execute("BEGIN IMMEDIATE")
    try:
        d_cur = await db.execute(
            "SELECT * FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        d = await d_cur.fetchone()
        if d is None:
            raise ValueError("Không tìm thấy con rồng này.")

        h_cur = await db.execute(
            "SELECT * FROM habitats WHERE habitat_id = ? AND user_id = ?",
            (habitat_id, user_id),
        )
        h = await h_cur.fetchone()
        if h is None:
            raise ValueError("Không tìm thấy chuồng đích.")

        species = catalog.dragons[d["species_id"]]
        el_code: ElementCode = h["element"]
        if el_code not in species.elements:
            raise ValueError(
                f"{species.name_vi} không mang hệ {catalog.elements[el_code].name_vi} để vào chuồng này."
            )

        cnt_cur = await db.execute(
            "SELECT COUNT(*) FROM player_dragons WHERE habitat_id = ? AND dragon_uid != ?",
            (habitat_id, dragon_uid),
        )
        occupied = int((await cnt_cur.fetchone())[0])
        cap = habitat_max_dragons(catalog, el_code, int(h["level"]))
        if occupied >= cap:
            raise ValueError(f"Chuồng đã đầy ({occupied}/{cap}). Hãy nâng cấp chuồng hoặc xây thêm!")

        await db.execute(
            "UPDATE player_dragons SET habitat_id = ? WHERE dragon_uid = ?",
            (habitat_id, dragon_uid),
        )
        await db.execute("COMMIT")
        return {
            "dragon_uid": dragon_uid,
            "habitat_id": habitat_id,
            "island_slot": int(h["island_slot"]),
            "grid_slot": int(h["grid_slot"]),
            "element": el_code,
            "species_name": species.name_vi,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


DEFAULT_STORAGE_SLOTS = 50


async def get_storage_usage_in_tx(db: aiosqlite.Connection, user_id: int) -> tuple[int, int]:
    """Return (dragons_in_storage, max_storage_slots) for a player inside an active transaction."""
    p_cur = await db.execute("SELECT max_storage_slots FROM players WHERE user_id = ?", (user_id,))
    prow = await p_cur.fetchone()
    max_cap = int(prow["max_storage_slots"]) if prow is not None else DEFAULT_STORAGE_SLOTS
    c_cur = await db.execute(
        "SELECT COUNT(*) FROM player_dragons WHERE user_id = ? AND habitat_id IS NULL",
        (user_id,),
    )
    used = int((await c_cur.fetchone())[0])
    return used, max_cap


async def assert_storage_space_in_tx(db: aiosqlite.Connection, user_id: int, needed: int = 1) -> tuple[int, int]:
    """Raise a clear error if Storage (Kho Rồng) has reached max_storage_slots."""
    used, max_cap = await get_storage_usage_in_tx(db, user_id)
    if used + needed > max_cap:
        raise ValueError(
            f"📦 Kho Rồng đã đầy ({used}/{max_cap} con)! "
            "Hãy xếp rồng lên Chuồng, Phân Rã bớt hoặc vào `/shop` mua thêm **+50 ô Kho Rồng (100 💎)**."
        )
    return used, max_cap


async def unassign_dragon_to_storage(
    db: aiosqlite.Connection,
    user_id: int,
    dragon_uid: str,
) -> dict[str, Any]:
    """Move a dragon from its habitat back into Storage (habitat_id = NULL), enforcing max_storage_slots."""
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT species_id, habitat_id FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise ValueError("Không tìm thấy con rồng này.")
        if row["habitat_id"] is not None:
            await assert_storage_space_in_tx(db, user_id, needed=1)
        await db.execute(
            "UPDATE player_dragons SET habitat_id = NULL WHERE dragon_uid = ?",
            (dragon_uid,),
        )
        await db.execute("COMMIT")
        return {"dragon_uid": dragon_uid, "species_id": row["species_id"], "was_in_habitat": row["habitat_id"]}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def list_compatible_habitats_for_dragon(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    dragon_uid: str,
) -> list[dict[str, Any]]:
    """List all habitats owned by user that match the dragon's elements and have open space."""
    d_cur = await db.execute(
        "SELECT species_id, habitat_id FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
        (dragon_uid, user_id),
    )
    d = await d_cur.fetchone()
    if d is None:
        return []
    sp = catalog.dragons[d["species_id"]]
    current_hab = d["habitat_id"]

    h_cur = await db.execute(
        "SELECT * FROM habitats WHERE user_id = ? ORDER BY island_slot ASC, grid_slot ASC",
        (user_id,),
    )
    habs = await h_cur.fetchall()
    out: list[dict[str, Any]] = []
    for h in habs:
        el_code: ElementCode = h["element"]
        if el_code not in sp.elements:
            continue
        hid = int(h["habitat_id"])
        if current_hab is not None and int(current_hab) == hid:
            continue
        cnt_cur = await db.execute(
            "SELECT COUNT(*) FROM player_dragons WHERE habitat_id = ? AND dragon_uid != ?",
            (hid, dragon_uid),
        )
        occupied = int((await cnt_cur.fetchone())[0])
        cap = habitat_max_dragons(catalog, el_code, int(h["level"]))
        if occupied >= cap:
            continue
        el = catalog.elements[el_code]
        out.append(
            {
                "habitat_id": hid,
                "island_slot": int(h["island_slot"]),
                "grid_slot": int(h["grid_slot"]),
                "element": el_code,
                "element_name": el.name_vi,
                "emoji": el.emoji,
                "level": int(h["level"]),
                "occupied": occupied,
                "capacity": cap,
            }
        )
    return out


async def auto_place_storage_dragons(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
) -> dict[str, Any]:
    """Automatically place as many Storage dragons (habitat_id IS NULL) as possible into compatible free habitats."""
    await db.execute("BEGIN IMMEDIATE")
    try:
        d_cur = await db.execute(
            """
            SELECT dragon_uid, species_id, level, stars FROM player_dragons
            WHERE user_id = ? AND habitat_id IS NULL
            ORDER BY level DESC, stars DESC, created_at ASC
            """,
            (user_id,),
        )
        storage_dragons = list(await d_cur.fetchall())

        h_cur = await db.execute(
            "SELECT habitat_id, island_slot, grid_slot, element, level FROM habitats WHERE user_id = ? ORDER BY island_slot ASC, grid_slot ASC",
            (user_id,),
        )
        habs = [dict(r) for r in await h_cur.fetchall()]
        for h in habs:
            cnt_cur = await db.execute(
                "SELECT COUNT(*) FROM player_dragons WHERE habitat_id = ?",
                (int(h["habitat_id"]),),
            )
            h["occupied"] = int((await cnt_cur.fetchone())[0])
            h["capacity"] = habitat_max_dragons(catalog, h["element"], int(h["level"]))

        placed: list[dict[str, Any]] = []
        unplaced: list[dict[str, Any]] = []
        for d in storage_dragons:
            sp = catalog.dragons[d["species_id"]]
            target_h = None
            for h in habs:
                if h["element"] in sp.elements and h["occupied"] < h["capacity"]:
                    target_h = h
                    break
            if target_h is not None:
                await db.execute(
                    "UPDATE player_dragons SET habitat_id = ? WHERE dragon_uid = ?",
                    (int(target_h["habitat_id"]), d["dragon_uid"]),
                )
                target_h["occupied"] += 1
                el = catalog.elements[target_h["element"]]
                placed.append(
                    {
                        "dragon_uid": d["dragon_uid"],
                        "species_name": sp.name_vi,
                        "island_slot": int(target_h["island_slot"]),
                        "grid_slot": int(target_h["grid_slot"]),
                        "element_name": el.name_vi,
                        "emoji": el.emoji,
                    }
                )
            else:
                req_els = ", ".join(f"{catalog.elements[e].emoji} {catalog.elements[e].name_vi}" for e in sp.elements)
                unplaced.append(
                    {
                        "dragon_uid": d["dragon_uid"],
                        "species_name": sp.name_vi,
                        "needed_elements": req_els,
                    }
                )

        await db.execute("COMMIT")
        return {"placed": placed, "unplaced": unplaced}
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


# ==================== FARMS (FOOD PRODUCTION) ====================


def calc_farm_speedup_gem_cost(remaining_seconds: int) -> int:
    """Proportional Gem speed-up cost for a farm slot: 1 Gem per 30 minutes (min 1, cap 40)."""
    if remaining_seconds <= 0:
        return 0
    return max(1, min(40, math.ceil(remaining_seconds / 1800)))


async def get_farms_status(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> list[dict[str, Any]]:
    ts = int(now if now is not None else time.time())
    cur = await db.execute("SELECT * FROM farms WHERE user_id = ? ORDER BY slot_index ASC", (user_id,))
    rows = await cur.fetchall()
    out = []
    for r in rows:
        crop = r["crop_type"]
        claimed = bool(r["claimed"])
        finish_at = int(r["finish_at"])
        remaining = max(0, finish_at - ts) if (not claimed and crop) else 0
        state = "EMPTY" if claimed or not crop else ("READY" if remaining == 0 else "GROWING")
        s_idx = int(r["slot_index"])
        is_vip_plot = s_idx >= 7
        out.append(
            {
                "farm_id": int(r["farm_id"]),
                "slot_index": s_idx,
                "local_index": s_idx - 6 if is_vip_plot else s_idx,
                "garden": "vip" if is_vip_plot else "normal",
                "speed_bonus_pct": int(round(VIP_FARM_SPEED_BONUS * 100)) if is_vip_plot else 0,
                "crop_type": crop,
                "crop_name": FARM_CROPS[crop]["name_vi"] if crop in FARM_CROPS else None,
                "yield_food": FARM_CROPS[crop]["yield_food"] if crop in FARM_CROPS else 0,
                "state": state,
                "remaining_sec": remaining,
                "speedup_gems": calc_farm_speedup_gem_cost(remaining) if state == "GROWING" else 0,
                "finish_at": finish_at,
            }
        )
    return out


async def speedup_growing_farms(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Instantly finish all currently growing farm slots using Gems (1 Gem / 30m per slot)."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute(
            "SELECT farm_id, slot_index, finish_at FROM farms WHERE user_id = ? AND claimed = 0 AND finish_at > ? ORDER BY slot_index ASC",
            (user_id, ts),
        )
        growing = list(await cur.fetchall())
        if not growing:
            raise ValueError("Không có ô trang trại nào đang trồng cần tăng tốc!")

        total_gems = sum(calc_farm_speedup_gem_cost(int(r["finish_at"]) - ts) for r in growing)
        new_gems = await mutate_currency_in_tx(
            db, user_id, "gems", -total_gems, reason=f"speedup_farms:{len(growing)}", ts=ts
        )
        for r in growing:
            await db.execute(
                "UPDATE farms SET finish_at = ? WHERE farm_id = ?",
                (ts, int(r["farm_id"])),
            )
        await db.execute("COMMIT")
        return {
            "sped_up_slots": [int(r["slot_index"]) for r in growing],
            "gems_spent": total_gems,
            "new_gems_balance": new_gems,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def unlock_vip_farm(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Unlock the permanent VIP Crystal Farm (350 Gems) granting 6 high-speed plots (#7..#12, +25% faster growth)."""
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        cur = await db.execute("SELECT vip_farm_unlocked FROM players WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        if row is None:
            raise ValueError(f"Player {user_id} not found")
        if int(row["vip_farm_unlocked"] or 0) >= 1:
            raise ValueError("Bạn đã mở khóa Nông Trại Pha Lê VIP rồi!")

        new_gems = await mutate_currency_in_tx(
            db,
            user_id,
            "gems",
            -VIP_FARM_UNLOCK_GEMS,
            reason="unlock_vip_farm",
            ref_id=f"vip_farm:{user_id}",
            ts=ts,
        )
        await db.execute(
            "UPDATE players SET vip_farm_unlocked = 1, updated_at = ? WHERE user_id = ?",
            (ts, user_id),
        )
        await db.execute(
            "INSERT OR IGNORE INTO farms (user_id, slot_index, claimed) VALUES (?, 7, 1)",
            (user_id,),
        )
        await db.execute("COMMIT")
        return {
            "vip_farm_unlocked": True,
            "cost_gems": VIP_FARM_UNLOCK_GEMS,
            "speed_bonus_pct": int(round(VIP_FARM_SPEED_BONUS * 100)),
            "starter_slot_index": 7,
            "new_gems_balance": new_gems,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def unlock_farm_slot(
    db: aiosqlite.Connection,
    user_id: int,
    currency: str = "gold",
    garden: str = "normal",
    now: int | None = None,
) -> dict[str, Any]:
    if currency not in ("gold", "gems"):
        raise ValueError("Chỉ hỗ trợ mở ô trại bằng Vàng (gold) hoặc Gems (gems).")
    g = garden.strip().lower()
    if g not in ("normal", "vip"):
        raise ValueError("Khu vườn không hợp lệ (chỉ hỗ trợ normal hoặc vip).")
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        if g == "vip":
            pcur = await db.execute("SELECT vip_farm_unlocked FROM players WHERE user_id = ?", (user_id,))
            prow = await pcur.fetchone()
            if prow is None or int(prow["vip_farm_unlocked"] or 0) < 1:
                raise ValueError("Bạn cần mở khóa Nông Trại Pha Lê VIP (350 💎) trước khi mở thêm luống VIP!")
            cur = await db.execute(
                "SELECT MAX(slot_index) FROM farms WHERE user_id = ? AND slot_index >= 7",
                (user_id,),
            )
            max_slot = (await cur.fetchone())[0]
            next_idx = int(max_slot) + 1 if max_slot is not None else 7
            cost_table = VIP_FARM_SLOT_COSTS_GEMS if currency == "gems" else VIP_FARM_SLOT_COSTS_GOLD
            if next_idx not in cost_table:
                raise ValueError("Bạn đã mở tối đa 6 luống của Nông Trại Pha Lê VIP!")
        else:
            cur = await db.execute(
                "SELECT COUNT(*) FROM farms WHERE user_id = ? AND slot_index <= 6",
                (user_id,),
            )
            next_idx = int((await cur.fetchone())[0]) + 1
            cost_table = FARM_SLOT_COSTS_GEMS if currency == "gems" else FARM_SLOT_COSTS_GOLD
            if next_idx not in cost_table:
                raise ValueError("Bạn đã mở tối đa 6 ô Trang Trại Thường!")

        cost = cost_table[next_idx]
        new_bal = await mutate_currency_in_tx(
            db,
            user_id,
            currency,
            -cost,
            reason=f"unlock_farm_{g}_{currency}:{next_idx}",
            ref_id=f"farm:{user_id}:{next_idx}",
            ts=ts,
        )
        await db.execute("INSERT INTO farms (user_id, slot_index, claimed) VALUES (?, ?, 1)", (user_id, next_idx))
        await db.execute("COMMIT")
        out: dict[str, Any] = {
            "slot_index": next_idx,
            "local_index": next_idx - 6 if g == "vip" else next_idx,
            "garden": g,
            "currency": currency,
            "cost": cost,
            "new_balance": new_bal,
        }
        if currency == "gold":
            out["cost_gold"] = cost
            out["new_gold_balance"] = new_bal
        else:
            out["cost_gems"] = cost
            out["new_gems_balance"] = new_bal
        return out
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def plant_crop(
    db: aiosqlite.Connection,
    user_id: int,
    crop_type: str,
    slot_index: int | None = None,
    garden: str | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Plant a crop in the specified empty farm slot (or ALL empty slots in the selected garden)."""
    if crop_type not in FARM_CROPS:
        raise ValueError(f"Loại hạt giống không hợp lệ: {crop_type}")
    spec = FARM_CROPS[crop_type]
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        if slot_index is not None:
            cur = await db.execute(
                "SELECT * FROM farms WHERE user_id = ? AND slot_index = ?",
                (user_id, slot_index),
            )
            row = await cur.fetchone()
            if row is None:
                raise ValueError(f"Không tìm thấy ô trang trại #{slot_index}.")
            if not bool(row["claimed"]):
                raise ValueError(f"Ô trang trại #{slot_index} đang có cây trồng.")
            targets = [row]
        else:
            if garden == "vip":
                cur = await db.execute(
                    "SELECT * FROM farms WHERE user_id = ? AND claimed = 1 AND slot_index >= 7 ORDER BY slot_index ASC",
                    (user_id,),
                )
            elif garden == "normal":
                cur = await db.execute(
                    "SELECT * FROM farms WHERE user_id = ? AND claimed = 1 AND slot_index <= 6 ORDER BY slot_index ASC",
                    (user_id,),
                )
            else:
                cur = await db.execute(
                    "SELECT * FROM farms WHERE user_id = ? AND claimed = 1 ORDER BY slot_index ASC",
                    (user_id,),
                )
            targets = list(await cur.fetchall())
            if not targets:
                raise ValueError("Không còn ô trang trại trống nào.")

        vip_lv = await get_player_vip_level(db, user_id)
        total_cost = spec["cost_gold"] * len(targets)
        new_gold = await mutate_currency_in_tx(
            db, user_id, "gold", -total_cost, reason=f"Trồng cây ({spec['name_vi']} × {len(targets)} ô)", ts=ts
        )
        base_dur_sec = apply_vip_time(spec["duration_sec"], vip_lv)
        vip_dur_sec = max(60, int(round(base_dur_sec * (1.0 - VIP_FARM_SPEED_BONUS))))
        last_finish = ts + base_dur_sec
        for row in targets:
            fid = int(row["farm_id"])
            s_idx = int(row["slot_index"])
            dur = vip_dur_sec if s_idx >= 7 else base_dur_sec
            fin = ts + dur
            last_finish = fin
            await db.execute(
                """
                UPDATE farms SET crop_type = ?, started_at = ?, finish_at = ?, claimed = 0
                WHERE farm_id = ?
                """,
                (crop_type, ts, fin, fid),
            )
            await db.execute("DELETE FROM farm_stolen_pool WHERE farm_id = ?", (fid,))
        await db.execute("COMMIT")
        return {
            "planted_slots": [int(r["slot_index"]) for r in targets],
            "crop_type": crop_type,
            "crop_name": spec["name_vi"],
            "total_cost_gold": total_cost,
            "finish_at": last_finish,
            "vip_speed_applied": any(int(r["slot_index"]) >= 7 for r in targets),
            "new_gold_balance": new_gold,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def harvest_ready_farms(
    db: aiosqlite.Connection,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    ts = int(now if now is not None else time.time())
    await db.execute("BEGIN IMMEDIATE")
    try:
        p_cur = await db.execute("SELECT monthly_pass_until, vip_level, arena_elo FROM players WHERE user_id = ?", (user_id,))
        prow = await p_cur.fetchone()
        if prow is None:
            raise ValueError(f"Player {user_id} not found")
        arena_elo = int(prow["arena_elo"]) if prow["arena_elo"] is not None else 1000
        if arena_elo <= 0:
            raise ValueError("🚫 Tài khoản có **ELO = 0** nên không thể thu hoạch Vàng và Trái Cây! Hãy đánh Đấu Trường để có ELO > 0.")
        vip_lv = int(prow["vip_level"])
        vip_spec = get_vip_spec(vip_lv)
        pass_bonus = 0.20 if int(prow["monthly_pass_until"]) > ts else 0.0
        gold_buffs = await get_active_gold_buffs(db, user_id, now=ts)
        prosperity_bonus = 0.15 if "blessing_prosperity" in gold_buffs else 0.0
        guild_dom = await get_guild_elo_dominance_bonus(db, user_id)
        guild_bon = await get_player_guild_bonuses(db, user_id)
        guild_food_bonus = float(guild_dom.get("food_bonus", 0.0) or 0.0) + float(guild_bon.get("harvest_bonus_pct", 0.0) or 0.0)
        elo_prod = get_elo_production_modifier(arena_elo)
        elo_bonus = float(elo_prod["bonus_pct"])
        vip_mult = max(0.50, 1.0 + pass_bonus + vip_spec.resource_bonus + prosperity_bonus + guild_food_bonus + elo_bonus)

        cur = await db.execute(
            "SELECT * FROM farms WHERE user_id = ? AND claimed = 0 AND finish_at <= ?",
            (user_id, ts),
        )
        ready = list(await cur.fetchall())
        if not ready:
            await db.execute("COMMIT")
            return {"harvested_slots": 0, "food_gained": 0, "vip_bonus": False}

        raw_food = 0
        total_stolen = 0
        for row in ready:
            fid = int(row["farm_id"])
            crop = row["crop_type"]
            gross = FARM_CROPS[crop]["yield_food"]
            st_cur = await db.execute("SELECT stolen_food FROM farm_stolen_pool WHERE farm_id = ?", (fid,))
            st_row = await st_cur.fetchone()
            stolen = min(int(gross * 0.40), int(st_row["stolen_food"])) if st_row is not None else 0
            total_stolen += stolen
            raw_food += max(1, gross - stolen)
            await db.execute(
                "UPDATE farms SET claimed = 1, crop_type = NULL, started_at = 0, finish_at = 0 WHERE farm_id = ?",
                (fid,),
            )
            await db.execute("DELETE FROM farm_stolen_pool WHERE farm_id = ?", (fid,))

        final_food = int(round(raw_food * vip_mult))
        new_food = await mutate_currency_in_tx(
            db, user_id, "food", final_food, reason=f"Thu hoạch trái cây ({len(ready)} ô)", ts=ts
        )
        await db.execute("COMMIT")
        return {
            "harvested_slots": len(ready),
            "food_gained": final_food,
            "stolen_deducted": total_stolen,
            "vip_bonus": vip_mult > 1.0,
            "prosperity_bonus": prosperity_bonus > 0,
            "guild_dominance_bonus": guild_food_bonus > 0,
            "elo_prod_pct": int(elo_prod["pct_int"]),
            "new_food_balance": new_food,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
