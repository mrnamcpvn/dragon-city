from __future__ import annotations

import random
import uuid
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import build_combat_unit, create_battle, execute_battle_turn
from bot.engine.breeding_engine import _resolve_breeding_outcome
from bot.engine.catalog import calc_stats, load_catalog
from bot.engine.collection_engine import claim_collection_reward, get_player_collections_status
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from bot.engine.joker_engine import get_player_joker_orbs
from bot.engine.perk_rank_engine import (
    equip_or_upgrade_perk,
    get_player_perks,
    get_rank_spec,
    grant_perk_in_tx,
    record_dragon_kills,
    unequip_dragon_perk,
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_combat_rank_and_perks_progression(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "m10.db")
    try:
        await ensure_player(db, 1001, "Nam", now=1700000000)
        await apply_currency_delta(db, 1001, "gold", 600_000, "test_perk_gold", now=1700000001)
        dragons = await list_player_dragons(db, catalog, 1001)
        d0 = dragons[0]
        uid = d0["dragon_uid"]
        base_stats = calc_stats(catalog.dragons[d0["species_id"]], d0["level"], d0["stars"])
        assert d0["stats"] == base_stats
        assert d0["kills"] == 0

        # Accumulate 3 kills -> Bronze I (+3% HP & ATK)
        ups = await record_dragon_kills(db, [uid], kills_delta=3, now=1700000100)
        assert len(ups) == 1
        assert ups[0]["new_rank"].code == "BRONZE_1"
        assert get_rank_spec(16000).code == "ETERNAL_5"
        assert get_rank_spec(16000).stat_bonus_pct == 1.35

        # Grant perks and equip Damage Lv.1 (+8% ATK) + Health Lv.1 (+8% HP), then upgrade Damage -> Lv.2 (+14% ATK)
        await db.execute("BEGIN IMMEDIATE")
        await grant_perk_in_tx(db, 1001, "damage", 3)
        await grant_perk_in_tx(db, 1001, "health", 2)
        await grant_perk_in_tx(db, 1001, "phoenix", 1)
        await db.execute("COMMIT")

        r1 = await equip_or_upgrade_perk(db, catalog, 1001, uid, "damage")
        assert r1["action"] == "EQUIP" and r1["slot_index"] == 1 and r1["new_level"] == 1
        assert r1["cost_gold"] == 100_000

        r2 = await equip_or_upgrade_perk(db, catalog, 1001, uid, "health")
        assert r2["action"] == "EQUIP" and r2["slot_index"] == 2 and r2["new_level"] == 1

        # 3rd distinct perk rejected (max 2 slots!)
        with pytest.raises(ValueError, match="2/2 ô Ngọc"):
            await equip_or_upgrade_perk(db, catalog, 1001, uid, "phoenix")

        # Upgrade existing Damage Lv.1 -> Lv.2
        r3 = await equip_or_upgrade_perk(db, catalog, 1001, uid, "damage")
        assert r3["action"] == "UPGRADE" and r3["new_level"] == 2
        assert r3["cost_gold"] == 250_000

        # Verify boosted stats reflected in list_player_dragons: Bronze I (+3%) + Health Lv.1 (+8%) = +11% HP; Bronze I (+3%) + Damage Lv.2 (+14%) = +17% ATK
        refreshed = next(x for x in await list_player_dragons(db, catalog, 1001) if x["dragon_uid"] == uid)
        assert refreshed["stats"]["hp"] == int(round(base_stats["hp"] * 1.11))
        assert refreshed["stats"]["atk"] == int(round(base_stats["atk"] * 1.17))

        # Unequip slot 2 refunds 1 stone back to bag (costs Gold)
        un = await unequip_dragon_perk(db, catalog, 1001, uid, 2)
        assert un["refunded_stones"] == 1
        assert un["cost_gold"] == 50_000
        bag = await get_player_perks(db, 1001)
        assert bag["health"] == 2
    finally:
        await db.close()


def test_phoenix_perk_revives_once_in_real_battle():
    catalog = load_catalog(ROOT / "data", active_phase=1)
    rule = RULES_BY_ID["open_masters"]

    # Defender Lv.10 Flame with Phoenix Lv.2 (22% revive) vs Heroic Lv.40 5* attacker
    state = create_battle(
        catalog,
        rule,
        "P1",
        [{"species_id": "001", "level": 10, "stars": 0, "perks": [{"perk_type": "phoenix", "perk_level": 2}]}],
        "P2",
        [{"species_id": "056", "level": 40, "stars": 5}],
    )
    u1 = state.active_unit(1)
    assert u1.phoenix_revive_pct == pytest.approx(0.22)
    u1.hp = 50
    u1.statuses["burn"] = {"pct": 0.08, "turns": 2}

    # Turn 1: Lethal hit triggers Phoenix Revive ONCE + clears burn debuff!
    execute_battle_turn(
        catalog,
        state,
        {"type": "skill", "skill_id": "FL1"},
        {"type": "skill", "skill_id": "TI1"},
        rng=random.Random(7),
    )
    assert u1.phoenix_used is True
    assert u1.alive is True
    assert "burn" not in u1.statuses
    assert any("Ngọc Phượng Hoàng" in line for line in state.logs)
    assert state.winner_side is None

    # Turn 2: Next lethal hit KOs permanently (no second revive!)
    u1.hp = 10
    execute_battle_turn(
        catalog,
        state,
        {"type": "skill", "skill_id": "FL1"},
        {"type": "skill", "skill_id": "TI1"},
        rng=random.Random(8),
    )
    assert u1.alive is False
    assert state.winner_side == 2


def test_breeding_perk_unlocks_pure_primal_outcomes():
    catalog = load_catalog(ROOT / "data", active_phase=1)
    p1 = catalog.dragons["049"]
    p2 = catalog.dragons["050"]  # Not a signature recipe -> goes through free breeding

    rng = random.Random(42)
    hits_pure_or_primal = 0
    for _ in range(300):
        sp, _, _ = _resolve_breeding_outcome(
            catalog, p1, p2, 30, 30, pity_breed=0, use_breed_stone=False, rng=rng, breeding_perk_bonus=0.35
        )
        if sp.id in ("121", "125"):
            hits_pure_or_primal += 1
    assert hits_pure_or_primal > 0, "Breeding perk on two Legendaries should unlock Pure/Primal mutations!"


@pytest.mark.asyncio
async def test_dragon_book_collections_claim_zero_gems(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "m10_coll.db")
    try:
        await ensure_player(db, 2001, "Collector", now=1700000000)
        # Starter gives 001 & 004 -> add 002 & 003 to complete starter_elements (001..004)
        for sid in ("002", "003"):
            await db.execute(
                "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at) "
                "VALUES (?, 2001, ?, 1, 0, 0, NULL, 'IDLE', 1700000000)",
                (uuid.uuid4().hex, sid),
            )

        status = await get_player_collections_status(db, catalog, 2001)
        starter = next(c for c in status["collections"] if c["collection_id"] == "starter_elements")
        assert starter["can_claim"] is True

        bal_before = await get_balances(db, 2001)
        res = await claim_collection_reward(db, catalog, 2001, "starter_elements", now=1700000010)
        assert res["gold_reward"] == 3_000
        assert res["food_reward"] == 1_500

        bal_after = await get_balances(db, 2001)
        assert bal_after["gold"] == bal_before["gold"] + 3_000
        assert bal_after["food"] == bal_before["food"] + 1_500
        assert bal_after["gems"] == bal_before["gems"]  # STRICT: 0 Gems!

        perks = await get_player_perks(db, 2001)
        assert perks["health"] == 1
        jokers = await get_player_joker_orbs(db, 2001)
        assert jokers["R"] == 15

        # Idempotent double-claim rejected
        with pytest.raises(ValueError, match="đã nhận thưởng"):
            await claim_collection_reward(db, catalog, 2001, "starter_elements", now=1700000020)

        # Shiny Collections: 0 shiny -> cannot claim shiny_first; add 3 distinct shiny species -> claim shiny_first & shiny_trio!
        with pytest.raises(ValueError, match="Rồng Shiny"):
            await claim_collection_reward(db, catalog, 2001, "shiny_first", now=1700000025)

        for sid in ("001", "002", "009"):
            await db.execute(
                "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at) "
                "VALUES (?, 2001, ?, 1, 0, 1, NULL, 'IDLE', 1700000030)",
                (uuid.uuid4().hex, sid),
            )
        st2 = await get_player_collections_status(db, catalog, 2001)
        assert st2["owned_shiny_count"] == 3
        sh3 = next(c for c in st2["collections"] if c["collection_id"] == "shiny_trio")
        assert sh3["can_claim"] is True

        bal_pre = await get_balances(db, 2001)
        res_sh = await claim_collection_reward(db, catalog, 2001, "shiny_trio", now=1700000035)
        assert res_sh["gold_reward"] == 25_000
        assert (await get_balances(db, 2001))["gems"] == bal_pre["gems"]  # 0 Gems!
        assert (await get_player_perks(db, 2001))["phoenix"] == 1
        assert (await get_player_joker_orbs(db, 2001))["L"] == 25
    finally:
        await db.close()
