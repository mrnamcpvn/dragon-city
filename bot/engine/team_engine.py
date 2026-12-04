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
    return await get_player_team(db, catalog, user_id)


async def clear_player_team(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
) -> dict[str, Any]:
    await db.execute("DELETE FROM player_arena_teams WHERE user_id = ?", (user_id,))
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
