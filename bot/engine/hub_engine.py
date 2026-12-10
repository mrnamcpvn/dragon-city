from __future__ import annotations

import time
from typing import Any

import aiosqlite

from bot.engine.alliance_engine import format_alliance_credit_note, record_alliance_action
from bot.engine.arena_rules import get_current_week_info
from bot.engine.battle_engine import get_arena_energy
from bot.engine.breeding_engine import get_breeding_and_hatchery_state
from bot.engine.catalog import GameCatalog, calc_gold_per_min
from bot.engine.dungeon_engine import get_dungeon_overview
from bot.engine.expedition_engine import get_expedition_hub
from bot.engine.island_engine import (
    collect_all_gold,
    get_farms_status,
    habitat_capacity,
    harvest_ready_farms,
)
from bot.engine.quest_engine import format_quest_credit_note, get_quest_hub_state, record_quest_action
from bot.engine.race_engine import format_race_credit_note, record_race_action
from bot.engine.skill_engine import get_active_training
from bot.engine.vip_engine import get_player_vip_level, vip_badge
from bot.engine.world_boss_engine import get_world_boss_snapshot


async def get_player_hub_snapshot(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """Aggregate all active timers, collectables, energy & quests into one zero-lag dashboard snapshot."""
    ts = int(now if now is not None else time.time())

    pcur = await db.execute("SELECT * FROM players WHERE user_id = ?", (user_id,))
    prow = await pcur.fetchone()
    if prow is None:
        raise ValueError(f"Player {user_id} does not exist")
    p = dict(prow)

    # 1. Total collectable gold across ALL islands + storage dragon count
    hcur = await db.execute(
        "SELECT habitat_id, element, level, last_collected_at FROM habitats WHERE user_id = ?",
        (user_id,),
    )
    habs = await hcur.fetchall()
    dcur = await db.execute(
        "SELECT species_id, level, stars, habitat_id FROM player_dragons WHERE user_id = ?",
        (user_id,),
    )
    all_dragons = await dcur.fetchall()
    dragons_by_hab: dict[int, list[Any]] = {}
    storage_count = 0
    for d in all_dragons:
        hid = d["habitat_id"]
        if hid is None:
            storage_count += 1
        else:
            dragons_by_hab.setdefault(int(hid), []).append(d)

    total_collectable = 0
    full_habitats = 0
    for h in habs:
        cap = habitat_capacity(catalog, str(h["element"]), int(h["level"]))
        elapsed_min = max(0.0, (ts - int(h["last_collected_at"])) / 60.0)
        gpm = sum(
            calc_gold_per_min(catalog.dragons[str(d["species_id"])], int(d["level"]), int(d["stars"]))
            for d in dragons_by_hab.get(int(h["habitat_id"]), [])
        )
        stored = min(cap, int(gpm * elapsed_min))
        total_collectable += stored
        if cap > 0 and stored >= int(cap * 0.95):
            full_habitats += 1

    # 2. Farms status
    farms = await get_farms_status(db, user_id, now=ts)
    farms_ready = sum(1 for f in farms if f["state"] == "READY")
    farms_growing = sum(1 for f in farms if f["state"] == "GROWING")
    farms_empty = sum(1 for f in farms if f["state"] == "IDLE")

    # 3. Breeding & Hatchery
    bh = await get_breeding_and_hatchery_state(db, catalog, user_id, now=ts)
    breed_ready = sum(1 for b in bh["breeding_slots"] if b["ready"])
    breed_running = len(bh["breeding_slots"]) - breed_ready
    hatch_ready = sum(1 for h in bh["hatchery_slots"] if h["ready"])
    hatch_running = len(bh["hatchery_slots"]) - hatch_ready

    # 4. Arena energy & weekly rule
    _, arena_rule = get_current_week_info()
    arena_en = await get_arena_energy(db, user_id, now=ts)

    # 5. World Boss today
    boss_snap = await get_world_boss_snapshot(db, catalog, user_id, now=ts)
    boss_info = boss_snap["boss"]
    boss_hp_pct = int(boss_snap["hp_pct"])
    boss_attacks_left = int(boss_snap["attacks_left"])
    boss_attacks_max = int(boss_snap["attacks_max"])
    boss_can_claim = bool(boss_snap.get("can_claim_clear", False))

    # 6. Weekly Dungeons
    dg = await get_dungeon_overview(db, user_id, now=ts)
    wings_list = list(dg["wings"].values()) if isinstance(dg["wings"], dict) else list(dg["wings"])
    dg_cleared = sum(int(w["cleared_stage"]) for w in wings_list)
    dg_total = sum(int(w["total_stages"]) for w in wings_list)

    # 7. Expeditions
    exp_hub = await get_expedition_hub(db, catalog, user_id, now=ts)
    exp_ready_count = int(exp_hub.get("ready_count", 0))
    exp_running_count = max(0, len(exp_hub.get("missions", [])) - exp_ready_count)
    exp_ready = exp_ready_count > 0
    exp_running = exp_running_count > 0

    # 8. Skill Training
    active_train = await get_active_training(db, catalog, user_id, now=ts)
    train_ready = bool(active_train and active_train.get("ready"))
    train_running = bool(active_train and not active_train.get("ready"))

    # 9. Quests, Streak & Dragon Pass
    qstate = await get_quest_hub_state(db, user_id, now=ts)
    vip_lv = await get_player_vip_level(db, user_id)

    return {
        "user_id": user_id,
        "username": str(p["username"] or f"Player {user_id}"),
        "vip_level": vip_lv,
        "vip_tag": vip_badge(vip_lv) if vip_lv > 0 else "",
        "gold": int(p["gold"]),
        "food": int(p["food"]),
        "gems": int(p["gems"]),
        "arena_elo": int(p["arena_elo"]),
        "max_islands": int(p["max_islands"]),
        "total_dragons": len(all_dragons),
        "storage_dragons": storage_count,
        "habitat_count": len(habs),
        "full_habitats": full_habitats,
        "island_collectable_gold": total_collectable,
        "farms_ready": farms_ready,
        "farms_growing": farms_growing,
        "farms_empty": farms_empty,
        "breed_ready": breed_ready,
        "breed_running": breed_running,
        "hatch_ready": hatch_ready,
        "hatch_running": hatch_running,
        "pity_breed": int(bh["pity_breed"]),
        "arena_energy": int(arena_en["energy"]),
        "arena_max_energy": int(arena_en["max_energy"]),
        "arena_rule_name": arena_rule.name_vi,
        "boss_name": str(boss_info["boss_name"]),
        "boss_hp_pct": boss_hp_pct,
        "boss_current_bar": int(boss_snap.get("current_bar", 1)),
        "boss_bars_broken": int(boss_snap.get("bars_broken", 0)),
        "boss_defeated": boss_info["status"] == "DEFEATED",
        "boss_attacks_left": boss_attacks_left,
        "boss_attacks_max": boss_attacks_max,
        "boss_can_claim": boss_can_claim,
        "dungeon_cleared": dg_cleared,
        "dungeon_total": dg_total,
        "exp_ready": exp_ready,
        "exp_running": exp_running,
        "train_ready": train_ready,
        "train_running": train_running,
        "checked_in_today": qstate["checked_in_today"],
        "current_streak": qstate["current_streak"],
        "next_streak_day": qstate["next_streak_day"],
        "claimable_quests": qstate["claimable_daily"] + qstate["claimable_weekly"],
        "claimable_pass": qstate["claimable_pass"],
        "pass_points": qstate["pass_points"],
        "pass_max_points": qstate["pass_max_points"],
    }


async def collect_all_hub_resources(
    db: aiosqlite.Connection,
    catalog: GameCatalog,
    user_id: int,
    now: int | None = None,
) -> dict[str, Any]:
    """1-Click Harvest: collect gold across ALL islands + harvest all ripe farms + credit Race/Alliance/Quests."""
    ts = int(now if now is not None else time.time())
    gold_res = await collect_all_gold(db, catalog, user_id, now=ts)
    farm_res = await harvest_ready_farms(db, user_id, now=ts)

    notes: list[str] = []
    if gold_res["collected_gold"] > 0:
        habs_n = max(1, int(gold_res["habitats_collected"]))
        r1 = await record_race_action(db, user_id, "collect_gold", amount=habs_n, now=ts)
        q1 = await record_quest_action(db, user_id, "collect_gold", amount=habs_n, now=ts)
        extra = format_race_credit_note(r1) + format_quest_credit_note(q1)
        if extra:
            notes.append(extra.strip())

    food_gained = int(farm_res.get("food_gained", 0))
    harvested_slots = int(farm_res.get("harvested_slots", 0))
    if harvested_slots > 0:
        r2 = await record_race_action(db, user_id, "harvest_food", amount=harvested_slots, now=ts)
        a2 = await record_alliance_action(db, user_id, "harvest_food", amount=harvested_slots, now=ts)
        q2 = await record_quest_action(db, user_id, "harvest_food", amount=harvested_slots, now=ts)
        extra = format_race_credit_note(r2) + format_alliance_credit_note(a2) + format_quest_credit_note(q2)
        if extra:
            notes.append(extra.strip())

    return {
        "collected_gold": int(gold_res["collected_gold"]),
        "habitats_collected": int(gold_res["habitats_collected"]),
        "harvested_food": food_gained,
        "farms_harvested": harvested_slots,
        "prosperity_bonus": bool(gold_res.get("prosperity_bonus") or farm_res.get("prosperity_bonus")),
        "bonus_note": " ".join(notes),
    }
