from __future__ import annotations

import time
from typing import Any

import aiosqlite

from bot.engine.arena_rules import ArenaRule, validate_team_for_rule
from bot.engine.catalog import GameCatalog
from bot.engine.dragon_engine import calc_dragon_power, list_player_dragons


def pick_auto_team_for_rule(
    catalog: GameCatalog,
    dragons: list[dict[str, Any]],
    rule: ArenaRule,
) -> list[dict[str, Any]]:
    """
    Pick up to 3 strongest dragons complying with ALL Weekly Arena Rule constraints:
    - banned_rarities
    - banned_elements
    - max_mythics
    - require_min_common_or_rare (e.g., Pure Academy)
    """
    eligible: list[dict[str, Any]] = []
    for d in dragons:
        sp = catalog.dragons[d["species_id"]]
        if sp.rarity in rule.banned_rarities:
            continue
        if any(el in rule.banned_elements for el in sp.elements):
            continue
        eligible.append(d)
    if not eligible:
        return []

    eligible.sort(
        key=lambda d: (d["level"], d["stars"], d["stats"]["atk"] + d["stats"]["hp"]),
        reverse=True,
    )

    team: list[dict[str, Any]] = []
    mythics = 0
    for d in eligible:
        sp = catalog.dragons[d["species_id"]]
        if sp.rarity == "M" and rule.max_mythics is not None and mythics >= rule.max_mythics:
            continue
        if sp.rarity == "M":
            mythics += 1
        team.append(d)
        if len(team) == 3:
            break

    # Enforce require_min_common_or_rare when picking a 3-dragon team
    req_low = int(rule.require_min_common_or_rare or 0)
    if len(team) == 3 and req_low > 0:
        low_in_team = sum(1 for d in team if catalog.dragons[d["species_id"]].rarity in ("C", "R"))
        if low_in_team < req_low:
            team_uids = {d["dragon_uid"] for d in team}
            spare_lows = [
                d
                for d in eligible
                if d["dragon_uid"] not in team_uids and catalog.dragons[d["species_id"]].rarity in ("C", "R")
            ]
            # Replace weakest non-low slots from the tail
            for low_d in spare_lows:
                if low_in_team >= req_low:
                    break
                for idx in range(len(team) - 1, -1, -1):
                    if catalog.dragons[team[idx]["species_id"]].rarity not in ("C", "R"):
                        team[idx] = low_d
                        low_in_team += 1
                        break

    return team


async def get_player_team(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
) -> dict[str, Any]:
    """Return player's saved custom Arena team slots (1..3) with full dragon payloads."""
    all_dragons = await list_player_dragons(db, catalog, user_id)
    by_uid = {d["dragon_uid"]: d for d in all_dragons}

    cur = await db.execute(
        "SELECT slot_index, dragon_uid FROM player_arena_teams WHERE user_id = ? ORDER BY slot_index ASC",
        (user_id,),
    )
    rows = await cur.fetchall()

    slots: dict[int, dict[str, Any] | None] = {1: None, 2: None, 3: None}
    ordered: list[dict[str, Any]] = []
    for r in rows:
        idx = int(r["slot_index"])
        duid = str(r["dragon_uid"])
        if idx in slots and duid in by_uid:
            slots[idx] = by_uid[duid]
            ordered.append(by_uid[duid])

    total_cp = sum(calc_dragon_power(d["stats"], crit_pct=d.get("crit_pct", 0.0)) for d in ordered)
    return {
        "has_custom_team": len(ordered) > 0,
        "slots": slots,
        "dragons": ordered,
        "total_power": total_cp,
    }


async def set_team_slot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    slot_index: int,
    dragon_uid: str,
    now: int | None = None,
) -> dict[str, Any]:
    """
    Assign a player's dragon to Arena Slot 1..3.
    If that dragon is already assigned to another slot, automatically swaps the two slots!
    """
    if slot_index not in (1, 2, 3):
        raise ValueError("Vị trí đội hình phải là Slot 1, Slot 2 hoặc Slot 3.")
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        d_cur = await db.execute(
            "SELECT dragon_uid, species_id, nickname FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (dragon_uid, user_id),
        )
        drow = await d_cur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này trong tài khoản của bạn.")

        existing_cur = await db.execute(
            "SELECT slot_index, dragon_uid FROM player_arena_teams WHERE user_id = ?",
            (user_id,),
        )
        existing = {int(r["slot_index"]): str(r["dragon_uid"]) for r in await existing_cur.fetchall()}
        prev_slot_of_dragon = next((k for k, v in existing.items() if v == dragon_uid), None)
        displaced_uid = existing.get(slot_index)

        swapped_with_slot: int | None = None
        if prev_slot_of_dragon == slot_index:
            # Already in this exact slot
            await db.execute("COMMIT")
        else:
            if prev_slot_of_dragon is not None:
                await db.execute(
                    "DELETE FROM player_arena_teams WHERE user_id = ? AND slot_index = ?",
                    (user_id, prev_slot_of_dragon),
                )
            if displaced_uid is not None:
                await db.execute(
                    "DELETE FROM player_arena_teams WHERE user_id = ? AND slot_index = ?",
                    (user_id, slot_index),
                )
            await db.execute(
                "INSERT INTO player_arena_teams (user_id, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?)",
                (user_id, slot_index, dragon_uid, ts),
            )
            if prev_slot_of_dragon is not None and displaced_uid is not None and displaced_uid != dragon_uid:
                await db.execute(
                    "INSERT INTO player_arena_teams (user_id, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?)",
                    (user_id, prev_slot_of_dragon, displaced_uid, ts),
                )
                swapped_with_slot = prev_slot_of_dragon
            await _sync_team_to_squad1_in_tx(db, user_id, ts)
            await db.execute("COMMIT")

        sp = catalog.dragons[str(drow["species_id"])]
        team = await get_player_team(db, catalog, user_id)
        return {
            "slot_index": slot_index,
            "dragon_uid": dragon_uid,
            "dragon_name": drow["nickname"] or sp.name_vi,
            "swapped_with_slot": swapped_with_slot,
            "team": team,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def clear_team_slot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    slot_index: int,
) -> dict[str, Any]:
    if slot_index not in (1, 2, 3):
        raise ValueError("Vị trí đội hình phải là Slot 1, Slot 2 hoặc Slot 3.")
    await db.execute(
        "DELETE FROM player_arena_teams WHERE user_id = ? AND slot_index = ?",
        (user_id, slot_index),
    )
    await db.execute(
        "DELETE FROM player_arena_squads WHERE user_id = ? AND squad_index = 1 AND slot_index = ?",
        (user_id, slot_index),
    )
    return await get_player_team(db, catalog, user_id)


async def clear_player_team(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
) -> dict[str, Any]:
    await db.execute("DELETE FROM player_arena_teams WHERE user_id = ?", (user_id,))
    await db.execute("DELETE FROM player_arena_squads WHERE user_id = ? AND squad_index = 1", (user_id,))
    return await get_player_team(db, catalog, user_id)


async def auto_fill_team_for_rule(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    rule: ArenaRule,
    now: int | None = None,
) -> dict[str, Any]:
    """Auto-populate Slot 1..3 with the player's strongest rule-compliant dragons."""
    ts = int(now if now is not None else time.time())
    all_dragons = await list_player_dragons(db, catalog, user_id)
    picked = pick_auto_team_for_rule(catalog, all_dragons, rule)
    if not picked:
        raise ValueError(f"Bạn chưa có con rồng nào phù hợp với Luật Tuần **{rule.name_vi}**!")

    await db.execute("BEGIN IMMEDIATE")
    try:
        await db.execute("DELETE FROM player_arena_teams WHERE user_id = ?", (user_id,))
        for idx, d in enumerate(picked[:3], start=1):
            await db.execute(
                "INSERT INTO player_arena_teams (user_id, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?)",
                (user_id, idx, d["dragon_uid"], ts),
            )
        await _sync_team_to_squad1_in_tx(db, user_id, ts)
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise

    return await get_player_team(db, catalog, user_id)


async def resolve_battle_team(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    rule: ArenaRule,
    for_defense: bool = False,
) -> dict[str, Any]:
    """
    Resolve the 1..3 dragon team to enter an Arena battle under `rule`:
    - If player configured a custom team (Slot 1 -> 2 -> 3):
        - Validate against `rule`.
        - If valid -> use exact custom team in Slot 1..3 order!
        - If invalid:
            - Offense (`for_defense=False`) -> return ok=False with exact violation message so player can fix / 1-click Auto-fill.
            - Defense (`for_defense=True`)  -> gracefully fall back to auto valid team so challengers aren't blocked by a stale defender team.
    - If player has NOT configured a custom team yet -> auto-pick strongest valid team (100% backward compatible).
    """
    team_info = await get_player_team(db, catalog, user_id)
    if team_info["has_custom_team"]:
        custom = team_info["dragons"]
        ok, err = validate_team_for_rule(catalog, rule, [d["species_id"] for d in custom])
        if ok:
            return {"ok": True, "source": "CUSTOM", "team": custom, "error": ""}
        if not for_defense:
            return {"ok": False, "source": "CUSTOM", "team": custom, "error": err}

    all_dragons = await list_player_dragons(db, catalog, user_id)
    auto_team = pick_auto_team_for_rule(catalog, all_dragons, rule)
    ok, err = validate_team_for_rule(catalog, rule, [d["species_id"] for d in auto_team])
    if not ok:
        return {"ok": False, "source": "AUTO", "team": auto_team, "error": err}
    return {"ok": True, "source": "AUTO", "team": auto_team, "error": ""}


# ==================== 3-SQUAD ARENA BO3 LINEUP (Trước / Giữa / Sau) ====================

SQUAD_NAMES_VI: dict[int, str] = {1: "Đội Trước", 2: "Đội Giữa", 3: "Đội Sau"}


async def _sync_team_to_squad1_in_tx(db: aiosqlite.Connection, user_id: int, ts: int) -> None:
    """Keep Squad 1 in sync whenever legacy single-team `player_arena_teams` changes."""
    t_cur = await db.execute(
        "SELECT slot_index, dragon_uid FROM player_arena_teams WHERE user_id = ? ORDER BY slot_index ASC",
        (user_id,),
    )
    t_rows = await t_cur.fetchall()
    await db.execute("DELETE FROM player_arena_squads WHERE user_id = ? AND squad_index = 1", (user_id,))
    for r in t_rows:
        duid = str(r["dragon_uid"])
        sl = int(r["slot_index"])
        await db.execute("DELETE FROM player_arena_squads WHERE user_id = ? AND dragon_uid = ?", (user_id, duid))
        await db.execute(
            "INSERT INTO player_arena_squads (user_id, squad_index, slot_index, dragon_uid, updated_at) VALUES (?, 1, ?, ?, ?)",
            (user_id, sl, duid, ts),
        )


async def _sync_squad1_to_team_in_tx(db: aiosqlite.Connection, user_id: int, ts: int) -> None:
    """Keep legacy `player_arena_teams` mirrored to Squad 1 (Trước) when populated."""
    s_cur = await db.execute(
        "SELECT slot_index, dragon_uid FROM player_arena_squads WHERE user_id = ? AND squad_index = 1 ORDER BY slot_index ASC",
        (user_id,),
    )
    s_rows = await s_cur.fetchall()
    await db.execute("DELETE FROM player_arena_teams WHERE user_id = ?", (user_id,))
    for r in s_rows:
        await db.execute(
            "INSERT INTO player_arena_teams (user_id, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?)",
            (user_id, int(r["slot_index"]), str(r["dragon_uid"]), ts),
        )


def pick_auto_squads_for_rule(
    catalog: GameCatalog,
    dragons: list[dict[str, Any]],
    rule: ArenaRule,
) -> list[list[dict[str, Any]]]:
    """
    Build up to 3 distinct rule-compliant squads (Trước / Giữa / Sau, up to 9 dragons total).
    Distributes across squads smoothly so players with 3..8 dragons still field all 3 rounds when possible.
    """
    eligible: list[dict[str, Any]] = []
    for d in dragons:
        sp = catalog.dragons[d["species_id"]]
        if sp.rarity in rule.banned_rarities:
            continue
        if any(el in rule.banned_elements for el in sp.elements):
            continue
        eligible.append(d)
    if not eligible:
        return [[], [], []]

    eligible.sort(
        key=lambda d: (d["level"], d["stars"], d["stats"]["atk"] + d["stats"]["hp"]),
        reverse=True,
    )
    pool = eligible[:9]
    n = len(pool)
    if n >= 9:
        targets = [3, 3, 3]
    elif n >= 3:
        # Spread e.g. 4->[2,1,1], 5->[2,2,1], 6->[2,2,2], 7->[3,2,2], 8->[3,3,2]
        base, rem = divmod(n, 3)
        targets = [base + (1 if i < rem else 0) for i in range(3)]
    else:
        targets = [1 if i < n else 0 for i in range(3)]

    used: set[str] = set()
    squads: list[list[dict[str, Any]]] = [[], [], []]
    for sq_idx, cap in enumerate(targets):
        if cap <= 0:
            continue
        remaining = [d for d in eligible if d["dragon_uid"] not in used]
        if not remaining:
            continue
        picked = pick_auto_team_for_rule(catalog, remaining, rule)[:cap]
        if picked:
            ok, _ = validate_team_for_rule(catalog, rule, [d["species_id"] for d in picked])
            if not ok and len(picked) == 3:
                picked = picked[:2]
                ok, _ = validate_team_for_rule(catalog, rule, [d["species_id"] for d in picked])
            if ok:
                squads[sq_idx] = picked
                used.update(d["dragon_uid"] for d in picked)
    return squads


_ALLOWED_SQUAD_TABLES = frozenset({"player_arena_squads", "campaign_squads"})


def _validate_squad_table(table_name: str) -> str:
    if table_name not in _ALLOWED_SQUAD_TABLES:
        raise ValueError(f"Unsupported squad table: {table_name}")
    return table_name


async def get_player_squads(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    *,
    table_name: str = "player_arena_squads",
) -> dict[str, Any]:
    """Return player's 3 Bo3 squads (1=Trước, 2=Giữa, 3=Sau) with full dragon payloads."""
    tbl = _validate_squad_table(table_name)
    all_dragons = await list_player_dragons(db, catalog, user_id)
    by_uid = {d["dragon_uid"]: d for d in all_dragons}

    cur = await db.execute(
        f"SELECT squad_index, slot_index, dragon_uid FROM {tbl} WHERE user_id = ? ORDER BY squad_index ASC, slot_index ASC",
        (user_id,),
    )
    rows = await cur.fetchall()
    from_legacy = False
    if not rows and tbl == "player_arena_squads":
        tcur = await db.execute(
            "SELECT 1 AS squad_index, slot_index, dragon_uid FROM player_arena_teams WHERE user_id = ? ORDER BY slot_index ASC",
            (user_id,),
        )
        rows = await tcur.fetchall()
        from_legacy = bool(rows)

    squads_map: dict[int, dict[str, Any]] = {}
    for sq_idx in (1, 2, 3):
        squads_map[sq_idx] = {
            "squad_index": sq_idx,
            "name_vi": SQUAD_NAMES_VI[sq_idx],
            "slots": {1: None, 2: None, 3: None},
            "dragons": [],
            "total_power": 0,
        }

    assigned_map: dict[str, tuple[int, int]] = {}
    for r in rows:
        sq_idx = int(r["squad_index"])
        sl_idx = int(r["slot_index"])
        duid = str(r["dragon_uid"])
        if sq_idx in squads_map and sl_idx in (1, 2, 3) and duid in by_uid and duid not in assigned_map:
            d = by_uid[duid]
            squads_map[sq_idx]["slots"][sl_idx] = d
            squads_map[sq_idx]["dragons"].append(d)
            assigned_map[duid] = (sq_idx, sl_idx)

    total_power = 0
    has_any = False
    for sq_idx in (1, 2, 3):
        sq_cp = sum(calc_dragon_power(d["stats"], crit_pct=d.get("crit_pct", 0.0)) for d in squads_map[sq_idx]["dragons"])
        squads_map[sq_idx]["total_power"] = sq_cp
        total_power += sq_cp
        if squads_map[sq_idx]["dragons"]:
            has_any = True

    return {
        "has_custom_squads": has_any and not from_legacy or has_any,
        "from_legacy_team": from_legacy,
        "squads": squads_map,
        "assigned_map": assigned_map,
        "total_power": total_power,
    }


async def _ensure_squads_seeded_from_legacy_in_tx(db: aiosqlite.Connection, user_id: int, ts: int) -> None:
    cur = await db.execute("SELECT 1 FROM player_arena_squads WHERE user_id = ? LIMIT 1", (user_id,))
    if await cur.fetchone() is None:
        await _sync_team_to_squad1_in_tx(db, user_id, ts)


async def set_squad_slot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    squad_index: int,
    slot_index: int,
    dragon_uid: str | None,
    now: int | None = None,
    *,
    table_name: str = "player_arena_squads",
) -> dict[str, Any]:
    """
    Assign (or clear when dragon_uid is None/empty) a dragon to Squad 1..3, Slot 1..3.
    Automatically swaps positions if the dragon is already assigned in any squad/slot!
    """
    tbl = _validate_squad_table(table_name)
    is_arena = tbl == "player_arena_squads"
    if squad_index not in (1, 2, 3) or slot_index not in (1, 2, 3):
        raise ValueError("Đội hình và Slot phải nằm trong khoảng 1..3.")
    ts = int(now if now is not None else time.time())
    duid_clean = (dragon_uid or "").strip()

    await db.execute("BEGIN IMMEDIATE")
    try:
        if is_arena:
            await _ensure_squads_seeded_from_legacy_in_tx(db, user_id, ts)
        if not duid_clean:
            await db.execute(
                f"DELETE FROM {tbl} WHERE user_id = ? AND squad_index = ? AND slot_index = ?",
                (user_id, squad_index, slot_index),
            )
            if is_arena and squad_index == 1:
                await _sync_squad1_to_team_in_tx(db, user_id, ts)
            await db.execute("COMMIT")
            squads_info = await get_player_squads(db, catalog, user_id, table_name=tbl)
            return {"squad_index": squad_index, "slot_index": slot_index, "dragon_uid": "", "dragon_name": "", "swapped_from": None, "squads": squads_info}

        d_cur = await db.execute(
            "SELECT dragon_uid, species_id, nickname FROM player_dragons WHERE dragon_uid = ? AND user_id = ?",
            (duid_clean, user_id),
        )
        drow = await d_cur.fetchone()
        if drow is None:
            raise ValueError("Không tìm thấy con rồng này trong tài khoản của bạn.")

        ex_cur = await db.execute(
            f"SELECT squad_index, slot_index, dragon_uid FROM {tbl} WHERE user_id = ?",
            (user_id,),
        )
        existing = {(int(r["squad_index"]), int(r["slot_index"])): str(r["dragon_uid"]) for r in await ex_cur.fetchall()}
        prev_pos = next((k for k, v in existing.items() if v == duid_clean), None)
        displaced_uid = existing.get((squad_index, slot_index))
        swapped_from: tuple[int, int] | None = None

        if prev_pos == (squad_index, slot_index):
            await db.execute("COMMIT")
        else:
            if prev_pos is not None:
                await db.execute(
                    f"DELETE FROM {tbl} WHERE user_id = ? AND squad_index = ? AND slot_index = ?",
                    (user_id, prev_pos[0], prev_pos[1]),
                )
            if displaced_uid is not None:
                await db.execute(
                    f"DELETE FROM {tbl} WHERE user_id = ? AND squad_index = ? AND slot_index = ?",
                    (user_id, squad_index, slot_index),
                )
            await db.execute(
                f"INSERT INTO {tbl} (user_id, squad_index, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, squad_index, slot_index, duid_clean, ts),
            )
            if prev_pos is not None and displaced_uid is not None and displaced_uid != duid_clean:
                await db.execute(
                    f"INSERT INTO {tbl} (user_id, squad_index, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (user_id, prev_pos[0], prev_pos[1], displaced_uid, ts),
                )
                swapped_from = prev_pos
            if is_arena and (squad_index == 1 or (prev_pos and prev_pos[0] == 1)):
                await _sync_squad1_to_team_in_tx(db, user_id, ts)
            await db.execute("COMMIT")

        sp = catalog.dragons[str(drow["species_id"])]
        squads_info = await get_player_squads(db, catalog, user_id, table_name=tbl)
        return {
            "squad_index": squad_index,
            "slot_index": slot_index,
            "dragon_uid": duid_clean,
            "dragon_name": drow["nickname"] or sp.name_vi,
            "swapped_from": swapped_from,
            "squads": squads_info,
        }
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise


async def save_player_squads_bulk(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    squads_slots: dict[int, dict[int, str]],
    now: int | None = None,
    *,
    table_name: str = "player_arena_squads",
) -> dict[str, Any]:
    """Atomically save all 3 squads' slots (rejecting duplicate dragons across squads)."""
    tbl = _validate_squad_table(table_name)
    is_arena = tbl == "player_arena_squads"
    ts = int(now if now is not None else time.time())
    entries: list[tuple[int, int, str]] = []
    seen_uids: set[str] = set()
    for sq_idx in (1, 2, 3):
        sl_map = squads_slots.get(sq_idx) or {}
        for sl_idx in (1, 2, 3):
            duid = str(sl_map.get(sl_idx, "") or "").strip()
            if not duid:
                continue
            if duid in seen_uids:
                raise ValueError("Mỗi con rồng chỉ được xếp vào tối đa 1 vị trí trong 3 đội!")
            seen_uids.add(duid)
            entries.append((sq_idx, sl_idx, duid))

    await db.execute("BEGIN IMMEDIATE")
    try:
        if seen_uids:
            placeholders = ",".join("?" for _ in seen_uids)
            cur = await db.execute(
                f"SELECT dragon_uid FROM player_dragons WHERE user_id = ? AND dragon_uid IN ({placeholders})",
                (user_id, *seen_uids),
            )
            owned = {str(r["dragon_uid"]) for r in await cur.fetchall()}
            if owned != seen_uids:
                raise ValueError("Có rồng không thuộc tài khoản của bạn trong danh sách đội hình.")

        await db.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (user_id,))
        for sq_idx, sl_idx, duid in entries:
            await db.execute(
                f"INSERT INTO {tbl} (user_id, squad_index, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, sq_idx, sl_idx, duid, ts),
            )
        if is_arena:
            await _sync_squad1_to_team_in_tx(db, user_id, ts)
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
    return await get_player_squads(db, catalog, user_id, table_name=tbl)


async def swap_player_squads(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    squad_a: int,
    squad_b: int,
    now: int | None = None,
    *,
    table_name: str = "player_arena_squads",
) -> dict[str, Any]:
    """Swap all dragon slots between two squads (e.g. Trước ↔ Giữa or Giữa ↔ Sau)."""
    tbl = _validate_squad_table(table_name)
    is_arena = tbl == "player_arena_squads"
    if squad_a not in (1, 2, 3) or squad_b not in (1, 2, 3) or squad_a == squad_b:
        raise ValueError("Hãy chọn 2 đội khác nhau trong (1: Trước, 2: Giữa, 3: Sau) để đổi vị trí.")
    ts = int(now if now is not None else time.time())

    await db.execute("BEGIN IMMEDIATE")
    try:
        if is_arena:
            await _ensure_squads_seeded_from_legacy_in_tx(db, user_id, ts)
        cur = await db.execute(
            f"SELECT squad_index, slot_index, dragon_uid FROM {tbl} WHERE user_id = ? AND squad_index IN (?, ?)",
            (user_id, squad_a, squad_b),
        )
        rows = await cur.fetchall()
        await db.execute(
            f"DELETE FROM {tbl} WHERE user_id = ? AND squad_index IN (?, ?)",
            (user_id, squad_a, squad_b),
        )
        for r in rows:
            cur_sq = int(r["squad_index"])
            new_sq = squad_b if cur_sq == squad_a else squad_a
            await db.execute(
                f"INSERT INTO {tbl} (user_id, squad_index, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, new_sq, int(r["slot_index"]), str(r["dragon_uid"]), ts),
            )
        if is_arena and 1 in (squad_a, squad_b):
            await _sync_squad1_to_team_in_tx(db, user_id, ts)
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
    return await get_player_squads(db, catalog, user_id, table_name=tbl)


async def auto_fill_all_squads_for_rule(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    rule: ArenaRule,
    now: int | None = None,
    *,
    table_name: str = "player_arena_squads",
) -> dict[str, Any]:
    """Auto-populate Squad 1..3 (up to 9 distinct dragons) complying with `rule`."""
    tbl = _validate_squad_table(table_name)
    is_arena = tbl == "player_arena_squads"
    ts = int(now if now is not None else time.time())
    all_dragons = await list_player_dragons(db, catalog, user_id)
    squads = pick_auto_squads_for_rule(catalog, all_dragons, rule)
    if not any(squads):
        raise ValueError(f"Bạn chưa có con rồng nào phù hợp với Luật Tuần **{rule.name_vi}**!")

    await db.execute("BEGIN IMMEDIATE")
    try:
        await db.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (user_id,))
        for sq_idx, sq_dragons in enumerate(squads, start=1):
            for sl_idx, d in enumerate(sq_dragons[:3], start=1):
                await db.execute(
                    f"INSERT INTO {tbl} (user_id, squad_index, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (user_id, sq_idx, sl_idx, d["dragon_uid"], ts),
                )
        if is_arena:
            await _sync_squad1_to_team_in_tx(db, user_id, ts)
        await db.execute("COMMIT")
    except Exception:
        if db.in_transaction:
            await db.execute("ROLLBACK")
        raise
    return await get_player_squads(db, catalog, user_id, table_name=tbl)


async def copy_arena_squads_to_campaign(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Copy player's current 3 Arena squads into `campaign_squads` without modifying Arena."""
    ts = int(now if now is not None else time.time())
    arena_info = await get_player_squads(db, catalog, user_id, table_name="player_arena_squads")
    slots_payload: dict[int, dict[int, str]] = {}
    for sq_idx in (1, 2, 3):
        slots_payload[sq_idx] = {}
        for sl_idx in (1, 2, 3):
            dr = arena_info["squads"][sq_idx]["slots"].get(sl_idx)
            if dr is not None:
                slots_payload[sq_idx][sl_idx] = str(dr["dragon_uid"])
    return await save_player_squads_bulk(db, catalog, user_id, slots_payload, now=ts, table_name="campaign_squads")


async def resolve_arena_bo3_squads(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    rule: ArenaRule,
    for_defense: bool = False,
    squad_order: list[int] | None = None,
) -> dict[str, Any]:
    """
    Resolve the 3 squads (Trước / Giữa / Sau) for a Bo3 Arena battle under `rule`.
    `squad_order` can permute positions (e.g. [2, 1, 3]) per match without overwriting saved default!
    """
    order = squad_order if (squad_order and sorted(squad_order) == [1, 2, 3]) else [1, 2, 3]
    info = await get_player_squads(db, catalog, user_id)
    has_multi_or_saved = any(info["squads"][i]["dragons"] for i in (1, 2, 3)) and not info["from_legacy_team"]

    if has_multi_or_saved:
        ordered_squads = [info["squads"][idx]["dragons"] for idx in order]
        if not any(ordered_squads):
            if not for_defense:
                return {"ok": False, "source": "CUSTOM", "squads": ordered_squads, "error": "Cả 3 đội hình đều đang trống."}
        else:
            bad_errs: list[str] = []
            for pos_idx, sq in enumerate(ordered_squads, start=1):
                if not sq:
                    continue
                ok, err = validate_team_for_rule(catalog, rule, [d["species_id"] for d in sq])
                if not ok:
                    bad_errs.append(f"{SQUAD_NAMES_VI[pos_idx]}: {err}")
            if not bad_errs:
                return {"ok": True, "source": "CUSTOM", "squads": ordered_squads, "error": ""}
            if not for_defense:
                return {"ok": False, "source": "CUSTOM", "squads": ordered_squads, "error": " | ".join(bad_errs)}

    # Fallback / Auto-distribute up to 9 legal dragons across 3 squads
    all_dragons = await list_player_dragons(db, catalog, user_id)
    auto_sq = pick_auto_squads_for_rule(catalog, all_dragons, rule)
    if not any(auto_sq):
        _, err = validate_team_for_rule(catalog, rule, [])
        return {"ok": False, "source": "AUTO", "squads": [[], [], []], "error": err}
    ordered_auto = [auto_sq[idx - 1] for idx in order]
    return {"ok": True, "source": "AUTO", "squads": ordered_auto, "error": ""}
