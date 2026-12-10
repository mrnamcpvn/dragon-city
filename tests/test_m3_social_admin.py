from __future__ import annotations

import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from bot.engine.empower_engine import (
    accept_trade_offer,
    cancel_trade_offer,
    create_trade_offer,
    empower_dragon,
    get_player_orbs,
    grant_orbs_in_tx,
    recall_dragon,
    summon_dragon_from_orbs,
)
from bot.engine.race_engine import (
    get_race_leaderboard,
    record_race_action,
    settle_heroic_race,
    skip_race_node_with_gems,
    start_heroic_race,
)
from bot.engine.shop_engine import buy_gem_shop_item
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_recall_empower_summon_and_13_player_orb_trade(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "orbs.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 5001, "Alice", now=t0)
        await ensure_player(db, 5002, "Bob", now=t0)
        await apply_currency_delta(db, 5001, "gold", 100_000, "test_orbs_gold", now=t0)
        await apply_currency_delta(db, 5002, "gold", 250_000, "test_orbs_gold", now=t0)

        # Starter Alice has 2 dragons (#001 Lv4, #004 Lv4). Recall #004 -> +40 Orbs (costs 5,000 Gold)!
        dragons = await list_player_dragons(db, catalog, 5001)
        d004 = next(d for d in dragons if d["species_id"] == "004")
        d001 = next(d for d in dragons if d["species_id"] == "001")
        rec = await recall_dragon(db, catalog, 5001, d004["dragon_uid"])
        assert rec["orbs_gained"] == 40
        assert rec["cost_gold"] == 5_000

        # Cannot recall last remaining dragon (#001)
        with pytest.raises(ValueError):
            await recall_dragon(db, catalog, 5001, d001["dragon_uid"])

        # Grant 80 Orbs of #001 -> Empower #001 to 1★ (exact delta + 4,000 Gold!)
        await db.execute("BEGIN IMMEDIATE")
        await grant_orbs_in_tx(db, 5001, "001", 100)
        await grant_orbs_in_tx(db, 5001, "049", 50)
        await grant_orbs_in_tx(db, 5002, "050", 50)
        await db.execute("COMMIT")

        emp = await empower_dragon(db, catalog, 5001, d001["dragon_uid"])
        assert emp["new_stars"] == 1
        assert emp["remaining_orbs"] == 20
        assert emp["cost_gold"] == 40_000

        # Summon #004 from 40 Orbs into Hatchery (costs 10,000 Gold!)
        sum_res = await summon_dragon_from_orbs(db, catalog, 5001, "004", now=t0)
        assert sum_res["orbs_spent"] == 40
        assert sum_res["remaining_orbs"] == 0
        assert sum_res["cost_gold"] == 10_000

        # Atomic Trade between Alice (gives 20x #049) & Bob (gives 20x #050) — 10,000 Gold anti-spam fee + 10% orb tax!
        await apply_currency_delta(db, 5001, "gold", 25_000, "test_trade_fee_seed", now=t0)
        g_alice_before = (await get_balances(db, 5001))["gold"]
        offer = await create_trade_offer(db, catalog, 5001, "049", "050", 20, now=t0)
        assert (await get_balances(db, 5001))["gold"] == g_alice_before - 10_000
        assert (await get_player_orbs(db, 5001))["049"] == 30  # 20 escrowed

        await accept_trade_offer(db, offer["trade_id"], 5002)
        alice_orbs = await get_player_orbs(db, 5001)
        bob_orbs = await get_player_orbs(db, 5002)
        assert alice_orbs["049"] == 30 and alice_orbs["050"] == 18
        assert bob_orbs["049"] == 18 and bob_orbs["050"] == 30

        # Double-accept MUST fail
        with pytest.raises(ValueError):
            await accept_trade_offer(db, offer["trade_id"], 5002)

        # Create + Cancel refunds escrowed Orbs cleanly
        offer2 = await create_trade_offer(db, catalog, 5001, "049", "050", 10, now=t0 + 5)
        assert (await get_player_orbs(db, 5001))["049"] == 20
        await cancel_trade_offer(db, offer2["trade_id"], 5001)
        assert (await get_player_orbs(db, 5001))["049"] == 30

        # Regression: recalling a dragon that previously completed breeding (breeding_slots.claimed=1) MUST NOT fail FK!
        from bot.engine.breeding_engine import claim_breeding_to_hatchery, start_breeding
        from bot.engine.perk_rank_engine import equip_or_upgrade_perk, grant_perk_in_tx, unequip_dragon_perk

        bob_dragons = await list_player_dragons(db, catalog, 5002)
        b1, b2 = bob_dragons[0], bob_dragons[1]
        br = await start_breeding(db, catalog, 5002, b1["dragon_uid"], b2["dragon_uid"], now=t0)
        await claim_breeding_to_hatchery(db, catalog, 5002, br["slot_id"], now=br["finish_at"] + 1)

        # Also protect dragons with equipped Perks from accidental dismantling!
        await db.execute("BEGIN IMMEDIATE")
        await grant_perk_in_tx(db, 5002, "damage", 1)
        await db.execute("COMMIT")
        await equip_or_upgrade_perk(db, catalog, 5002, b1["dragon_uid"], "damage")
        with pytest.raises(ValueError, match="Ngọc Rồng"):
            await recall_dragon(db, catalog, 5002, b1["dragon_uid"])
        await unequip_dragon_perk(db, catalog, 5002, b1["dragon_uid"], 1)

        # Verify anti-exploit Gold sinks on Recall, Summon, Hatch, Breed, Empower & Perks
        await db.execute("UPDATE players SET gold = 25000 WHERE user_id = 5002")
        await db.commit()
        rec_bred = await recall_dragon(db, catalog, 5002, b1["dragon_uid"])
        assert rec_bred["orbs_gained"] >= 40
        assert rec_bred["cost_gold"] == 5_000
        # 25,000 - 5,000 = 20,000 -> Summon C (10,000) succeeds leaving 10,000 -> Hatch C (10,000) succeeds leaving 0 -> Recall blocked!
        sum2 = await summon_dragon_from_orbs(db, catalog, 5002, "001", now=t0 + 1000)
        assert sum2["cost_gold"] == 10_000
        assert (await get_balances(db, 5002))["gold"] == 10_000
        from bot.engine.breeding_engine import hatch_egg
        from bot.engine.economy import InsufficientFundsError

        hat = await hatch_egg(db, catalog, 5002, sum2["hatch_slot_id"], now=t0 + 5000)
        assert hat["cost_gold"] == 10_000
        assert (await get_balances(db, 5002))["gold"] == 0
        with pytest.raises(InsufficientFundsError):
            await recall_dragon(db, catalog, 5002, hat["dragon_uid"])
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_heroic_race_full_lifecycle_anti_farm_and_idempotent_settle(tmp_path: Path):
    import random

    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "race.db")
    t0 = 1_700_000_000
    try:
        for uid in (6001, 6002, 6003, 6004):
            await ensure_player(db, uid, f"Racer{uid}", now=t0)
            await apply_currency_delta(db, uid, "gems", 5000, "test_gems", now=t0)

        race = await start_heroic_race(db, season_no=1, heroic_species_id="056", duration_days=14, now=t0)
        assert race["max_lap"] == 14 and race["qualify_lap"] == 5 and race["milestone_lap"] == 10
        rid = race["race_id"]

        # Lap 1 Node 1 is collect_gold (target=4, pool_max=3, regen=1800s) -> anti-farm caps at 3 immediately!
        r1 = await record_race_action(db, 6001, "collect_gold", amount=5, now=t0)
        assert r1["credited"] == 3
        r2 = await record_race_action(db, 6001, "collect_gold", amount=1, now=t0 + 60)
        assert r2["credited"] == 0 and r2["pool_empty"] is True
        # After 30 minutes (1800s), pool regens 1 -> completes Node 1 -> advances to Lap 1 Node 2!
        r3 = await record_race_action(db, 6001, "collect_gold", amount=1, now=t0 + 1800)
        assert r3["node_completed"] is True and r3["lap"] == 1 and r3["node"] == 2

        # Racer 6001 rushes all the way to Lap 14 Node 4 finish (14 days = 14 laps = 56 nodes -> 55 skips remaining)!
        for step in range(55):
            sk = await skip_race_node_with_gems(db, 6001, now=t0 + 2000 + step)
        assert sk["finished"] is True and sk["lap"] == 14

        # Racer 6002 ALSO reaches Lap 14 finish slightly later (Rank 2) -> MUST get random Legendary (NOT Heroic!)
        for step in range(56):
            sk2 = await skip_race_node_with_gems(db, 6002, now=t0 + 3000 + step)
        assert sk2["finished"] is True and sk2["lap"] == 14

        # Racer 6003 reaches Lap 5 Node 1 (16 skips -> qualifies for Rank 3 random Epic + 20 Joker L)
        for step in range(16):
            await skip_race_node_with_gems(db, 6003, now=t0 + 4000 + step)

        # Racer 6004 stays at Lap 1 Node 1 (participation tier)
        await record_race_action(db, 6004, "collect_gold", amount=1, now=t0 + 2100)

        lb = await get_race_leaderboard(db, rid)
        assert [r["user_id"] for r in lb] == [6001, 6002, 6003, 6004]

        # Settle race & verify strictly differentiated payouts (0 Gems across all tiers!)
        gems_before_settle = {uid: (await get_balances(db, uid))["gems"] for uid in (6001, 6002, 6003, 6004)}
        settled = await settle_heroic_race(db, catalog, rid, now=t0 + 50000, rng=random.Random(42))
        assert settled["already_settled"] is False
        p_map = {p["user_id"]: p["items"] for p in settled["payouts"]}
        for uid, items in p_map.items():
            assert not any(it.startswith("gems:") for it in items)
            assert (await get_balances(db, uid))["gems"] == gems_before_settle[uid]

        # Top 1 ONLY gets Heroic #056 + Lap 10/15 milestones
        assert any(it in ("egg:056", "orbs:056x200") for it in p_map[6001])
        assert "joker:Lx25" in p_map[6001]

        # Top 2 does NOT get Heroic egg; gets a random Legendary (L) dragon + 30 Heroic Orbs!
        assert "egg:056" not in p_map[6002]
        top2_eggs = [it.split(":")[1] for it in p_map[6002] if it.startswith("egg:")]
        assert len(top2_eggs) == 1 and catalog.dragons[top2_eggs[0]].rarity == "L"
        assert "orbs:056x30" in p_map[6002]

        # Top 3 gets a random Epic (E) dragon + 20 Joker (L)
        top3_eggs = [it.split(":")[1] for it in p_map[6003] if it.startswith("egg:")]
        assert len(top3_eggs) == 1 and catalog.dragons[top3_eggs[0]].rarity == "E"
        assert "joker:Lx20" in p_map[6003]

        # Participation (Lap < 5) gets food/gold/epic orbs
        assert "food:+15000" in p_map[6004]

        # Idempotent re-settle MUST NOT double-reward
        gold1_before = (await get_balances(db, 6001))["gold"]
        settled2 = await settle_heroic_race(db, catalog, rid, now=t0 + 50010)
        assert settled2["already_settled"] is True
        assert (await get_balances(db, 6001))["gold"] == gold1_before
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_race_progress_legacy_5lap_schema_migrates_to_15_laps(tmp_path: Path):
    """Verify existing VPS DB with CHECK (lap BETWEEN 1 AND 5) upgrades safely to 1..15 keeping progress."""
    import aiosqlite

    db_file = tmp_path / "legacy_race.db"
    raw = await aiosqlite.connect(str(db_file))
    await raw.executescript(
        """
        CREATE TABLE players (user_id INTEGER PRIMARY KEY, username TEXT NOT NULL DEFAULT '');
        CREATE TABLE heroic_races (
            race_id INTEGER PRIMARY KEY AUTOINCREMENT, season_no INTEGER NOT NULL UNIQUE,
            heroic_species_id TEXT NOT NULL, starts_at INTEGER NOT NULL, ends_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE'
        );
        CREATE TABLE race_progress (
            race_id INTEGER NOT NULL REFERENCES heroic_races(race_id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES players(user_id) ON DELETE CASCADE,
            lap INTEGER NOT NULL DEFAULT 1 CHECK (lap BETWEEN 1 AND 5),
            node INTEGER NOT NULL DEFAULT 1 CHECK (node BETWEEN 1 AND 4),
            task_progress_json TEXT NOT NULL DEFAULT '{}',
            pool_json TEXT NOT NULL DEFAULT '{}',
            finished_at INTEGER,
            rewarded INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (race_id, user_id)
        );
        INSERT INTO players (user_id, username) VALUES (7001, 'Leader');
        INSERT INTO heroic_races (race_id, season_no, heroic_species_id, starts_at, ends_at, status)
        VALUES (1, 1, '056', 1000, 9999999, 'ACTIVE');
        INSERT INTO race_progress (race_id, user_id, lap, node, task_progress_json, pool_json)
        VALUES (1, 7001, 4, 2, '{"count":2}', '{"available":2,"last_regen_at":1000}');
        """
    )
    await raw.commit()
    await raw.close()

    # Opening via open_db MUST auto-migrate CHECK constraint while preserving (lap=4, node=2)!
    db = await open_db(db_file)
    try:
        cur = await db.execute("SELECT lap, node FROM race_progress WHERE race_id = 1 AND user_id = 7001")
        row = await cur.fetchone()
        assert int(row["lap"]) == 4 and int(row["node"]) == 2
        # Updating to Lap 8 and Lap 21 must now succeed!
        await db.execute("UPDATE race_progress SET lap = 8, node = 1 WHERE race_id = 1 AND user_id = 7001")
        await db.execute("UPDATE race_progress SET lap = 21, node = 1 WHERE race_id = 1 AND user_id = 7001")
        cur2 = await db.execute("SELECT lap FROM race_progress WHERE race_id = 1 AND user_id = 7001")
        assert int((await cur2.fetchone())["lap"]) == 21
        rcur = await db.execute("SELECT max_lap FROM heroic_races WHERE race_id = 1")
        assert int((await rcur.fetchone())["max_lap"]) >= 1
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_heroic_race_dynamic_laps_7d_and_21d(tmp_path: Path):
    """7-day race -> 7 laps (qualify Lap 3, milestone Lap 5); 21-day race -> 21 laps (beyond old 15-lap cap)."""
    import random

    catalog = load_catalog(ROOT / "data", active_phase=2)
    db = await open_db(tmp_path / "race_dyn.db")
    t0 = 1_700_000_000
    try:
        for uid in (6101, 6102, 6103):
            await ensure_player(db, uid, f"Dyn{uid}", now=t0)
            await apply_currency_delta(db, uid, "gems", 15000, "test_gems", now=t0)

        # 1-week (7 days) -> 7 laps (28 nodes total)
        r7 = await start_heroic_race(db, season_no=1, heroic_species_id="077", duration_days=7, now=t0)
        assert r7["max_lap"] == 7 and r7["qualify_lap"] == 3 and r7["milestone_lap"] == 5

        for step in range(28):
            sk = await skip_race_node_with_gems(db, 6101, now=t0 + 10 + step)
        assert sk["finished"] is True and sk["lap"] == 7 and sk["max_lap"] == 7

        # 6102 reaches Lap 3 Node 1 (8 skips -> qualifies for Top 2 prize on 7-lap race!)
        for step in range(8):
            sk2 = await skip_race_node_with_gems(db, 6102, now=t0 + 100 + step)
        assert sk2["lap"] == 3 and sk2["finished"] is False

        # 6103 stays at Lap 2 Node 1 (4 skips -> below qualify Lap 3 -> participation tier)
        for step in range(4):
            await skip_race_node_with_gems(db, 6103, now=t0 + 200 + step)

        settled = await settle_heroic_race(db, catalog, r7["race_id"], now=t0 + 5000, rng=random.Random(7))
        pmap = {p["user_id"]: p["items"] for p in settled["payouts"]}
        assert any(it in ("egg:077", "orbs:077x200") for it in pmap[6101])
        assert "joker:Lx25" in pmap[6101] and "perk:phoenixx1" in pmap[6101]
        assert "orbs:077x30" in pmap[6102]  # qualified at Lap 3!
        assert "food:+15000" in pmap[6103] and "orbs:077x30" not in pmap[6103]

        # 3-week (21 days) -> 21 laps (84 nodes total, auto-increments season_no=2!)
        r21 = await start_heroic_race(db, season_no=None, heroic_species_id="078", duration_days=21, now=t0 + 10000)
        assert r21["max_lap"] == 21 and r21["season_no"] == 2
        for step in range(84):
            sk21 = await skip_race_node_with_gems(db, 6101, now=t0 + 10010 + step)
        assert sk21["finished"] is True and sk21["lap"] == 21 and sk21["max_lap"] == 21
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_heroic_race_lap7_and_lap14_node4_spend_200_gems(tmp_path: Path):
    """Lap 7 Node 4 and Lap 14 Node 4 require spending 200 system Gems (excludes P2P market/admin; 1:1 skip cost)."""
    from bot.engine.market_engine import buy_market_listing, list_dragon_for_sale
    from bot.engine.race_engine import calc_node_skip_gems, get_node_spec

    for lap in (7, 14):
        sp = get_node_spec(lap, 4, max_lap=14)
        assert sp["task_type"] == "spend_gems"
        assert sp["target"] == 200 and sp["pool_max"] == 200 and sp["skip_gems"] == 200
        assert calc_node_skip_gems(sp, 0) == 200
        assert calc_node_skip_gems(sp, 145) == 55
    assert get_node_spec(7, 3, max_lap=14)["task_type"] != "spend_gems"
    assert get_node_spec(8, 4, max_lap=14)["task_type"] != "spend_gems"

    catalog = load_catalog(ROOT / "data", active_phase=2)
    db = await open_db(tmp_path / "race_gem_gate.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 6201, "GemSpender", now=t0)
        await ensure_player(db, 6202, "SellerP2P", now=t0)
        await apply_currency_delta(db, 6201, "gems", 2_000, "seed_gems", now=t0)
        await apply_currency_delta(db, 6202, "gold", 50_000, "seed_gold", now=t0)

        race = await start_heroic_race(db, season_no=1, heroic_species_id="056", duration_days=14, now=t0)
        rid = race["race_id"]

        # Place GemSpender directly at Lap 7 Node 4
        await db.execute(
            "UPDATE race_progress SET lap = 7, node = 4, task_progress_json = '{\"count\":0}' WHERE race_id = ? AND user_id = 6201",
            (rid,),
        )
        s_drag = (await list_player_dragons(db, catalog, 6202))[0]
        lst = await list_dragon_for_sale(db, catalog, 6202, s_drag["dragon_uid"], "gems", 50, now=t0 + 5)
        await db.commit()

        # P2P Market Gem purchase MUST NOT count toward spend_gems!
        await buy_market_listing(db, catalog, int(lst["listing_id"]), 6201, now=t0 + 10)
        lb0 = await get_race_leaderboard(db, rid)
        me0 = next(r for r in lb0 if r["user_id"] == 6201)
        assert me0["lap"] == 7 and me0["node"] == 4 and me0["progress_count"] == 0 and me0["skip_gems"] == 200

        # System Gem sinks (Shop: Golden Net 30 + Storage +50 100 = 130) DO count -> 130/200, skip_gems drops to 70!
        await buy_gem_shop_item(db, catalog, 6201, "golden_net", now=t0 + 20)
        await buy_gem_shop_item(db, catalog, 6201, "storage_50", now=t0 + 25)
        lb1 = await get_race_leaderboard(db, rid)
        me1 = next(r for r in lb1 if r["user_id"] == 6201)
        assert me1["lap"] == 7 and me1["node"] == 4 and me1["progress_count"] == 130 and me1["skip_gems"] == 70

        # Buying another Storage +50 (100 Gems) completes 200/200 -> advances cleanly to Lap 8 Node 1!
        await buy_gem_shop_item(db, catalog, 6201, "storage_50", now=t0 + 30)
        lb2 = await get_race_leaderboard(db, rid)
        me2 = next(r for r in lb2 if r["user_id"] == 6201)
        assert me2["lap"] == 8 and me2["node"] == 1 and me2["progress_count"] == 0

        # Place at Lap 14 Node 4 -> buying Monthly Pass (300 Gems >= 200) completes 200/200 and finishes the race!
        await db.execute(
            "UPDATE race_progress SET lap = 14, node = 4, task_progress_json = '{\"count\":0}', finished_at = NULL WHERE race_id = ? AND user_id = 6201",
            (rid,),
        )
        await db.commit()
        await buy_gem_shop_item(db, catalog, 6201, "monthly_pass", now=t0 + 40)
        lb3 = await get_race_leaderboard(db, rid)
        me3 = next(r for r in lb3 if r["user_id"] == 6201)
        assert me3["lap"] == 14 and me3["node"] == 4 and me3["finished_at"] is not None
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_dragon_storage_limit_50_and_100gem_expansion(tmp_path: Path):
    """Storage caps at 50 dragons by default; unassign/hatch-to-storage/market-buy block at 50/50 until buying +50 for 100 Gems."""
    from bot.engine.breeding_engine import hatch_egg
    from bot.engine.island_engine import unassign_dragon_to_storage
    from bot.engine.market_engine import buy_market_listing, list_dragon_for_sale

    catalog = load_catalog(ROOT / "data", active_phase=2)
    db = await open_db(tmp_path / "storage_cap.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 7701, "Hoarder", now=t0)
        await ensure_player(db, 7702, "Seller", now=t0)
        await apply_currency_delta(db, 7701, "gold", 200_000, "seed_gold", now=t0)
        await apply_currency_delta(db, 7701, "gems", 250, "seed_gems", now=t0)
        await apply_currency_delta(db, 7702, "gold", 50_000, "seed_gold", now=t0)

        # Seed 50 dragons directly into Hoarder's storage (habitat_id IS NULL)
        for i in range(50):
            await db.execute(
                "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at) "
                "VALUES (?, 7701, '001', 1, 0, 0, NULL, 'IDLE', ?)",
                (f"st_{i}", t0 + i),
            )
        # Fill Hoarder's FL habitat (cap 2) by adding 1 extra FL dragon so #001 hatch cannot go to habitat
        await db.execute(
            "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at) "
            "VALUES ('hab_extra_fl', 7701, '001', 1, 0, 0, (SELECT habitat_id FROM habitats WHERE user_id = 7701 AND element = 'FL' LIMIT 1), 'IDLE', ?)",
            (t0 + 60,),
        )
        # Ready egg #001 in hatchery (would go to storage because FL habitat is 2/2) & ready egg #004 (TE habitat is 1/2!)
        await db.execute(
            "INSERT INTO hatchery_slots (user_id, slot_index, species_id, is_shiny, source, started_at, finish_at, claimed) "
            "VALUES (7701, 1, '001', 0, 'BREED', ?, ?, 0), (7701, 2, '004', 0, 'BREED', ?, ?, 0)",
            (t0, t0 + 1, t0, t0 + 1),
        )
        # Seller lists a dragon on Market
        s_drag = (await list_player_dragons(db, catalog, 7702))[0]
        lst = await list_dragon_for_sale(db, catalog, 7702, s_drag["dragon_uid"], "gold", 5_000, now=t0 + 10)
        await db.commit()

        # 1) Unassigning a dragon from habitat fails at 50/50
        with pytest.raises(ValueError, match="Kho Rồng đã đầy"):
            await unassign_dragon_to_storage(db, 7701, "hab_extra_fl")

        # 2) Hatching #001 fails because FL habitat is full AND storage is 50/50
        with pytest.raises(ValueError, match="Kho Rồng đã đầy"):
            await hatch_egg(db, catalog, 7701, 1, now=t0 + 100)

        # 3) Hatching #004 SUCCEEDS because TE habitat has space (1/2) — does not need storage!
        h_te = await hatch_egg(db, catalog, 7701, 2, now=t0 + 100)
        assert h_te["placed_in_storage"] is False

        # 4) Market buy dragon fails at 50/50 storage
        with pytest.raises(ValueError, match="Kho Rồng đã đầy"):
            await buy_market_listing(db, catalog, int(lst["listing_id"]), 7701, now=t0 + 110)

        # 5) Buy +50 Storage Slots for 100 Gems -> capacity becomes 100, repeatable -> 150!
        sh1 = await buy_gem_shop_item(db, catalog, 7701, "storage_50", now=t0 + 120)
        assert sh1["cost_gems"] == 100 and sh1["max_storage_slots"] == 100
        sh2 = await buy_gem_shop_item(db, catalog, 7701, "storage_50", now=t0 + 125)
        assert sh2["max_storage_slots"] == 150

        # Now unassign, hatch-to-storage, and market buy ALL succeed!
        await unassign_dragon_to_storage(db, 7701, "hab_extra_fl")
        h_fl = await hatch_egg(db, catalog, 7701, 1, now=t0 + 130)
        assert h_fl["species_id"] == "001"
        mb = await buy_market_listing(db, catalog, int(lst["listing_id"]), 7701, now=t0 + 140)
        assert mb["species_id"] == s_drag["species_id"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_gem_shop_mythic_pity_and_party_fireworks(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "shop.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 7001, "Whale", now=t0)
        await apply_currency_delta(db, 7001, "gems", 2000, "donate", now=t0)

        # Unlock Breed Slot #2 & Hatch Slot #3
        b2 = await buy_gem_shop_item(db, catalog, 7001, "breed_slot_2", now=t0)
        assert b2["cost_gems"] == 250
        with pytest.raises(ValueError):
            await buy_gem_shop_item(db, catalog, 7001, "breed_slot_2", now=t0 + 1)

        # Party Fireworks grants +1 Golden Net and 60m server buff
        fw = await buy_gem_shop_item(db, catalog, 7001, "party_fireworks", now=t0 + 2)
        assert fw["party_buff_until"] == t0 + 2 + 3600

        # Force Mythic Chest pity=9 -> 10th pull GUARANTEES Mythic (#054 or #055)!
        await db.execute("UPDATE players SET pity_gacha = 9 WHERE user_id = 7001")
        gacha = await buy_gem_shop_item(db, catalog, 7001, "mythic_chest", now=t0 + 3, rng=random.Random(1))
        assert gacha["gacha_tier"] == "MYTHIC"
        assert gacha["species_id"] in ("054", "055")
        assert gacha["pity_after"] == 0
    finally:
        await db.close()


def test_web_admin_dashboard_auth_grants_and_css_resilience(tmp_path: Path):
    app.state.db_path = tmp_path / "web_admin.db"
    app.state.admin_password = "test-secret-password"

    with TestClient(app) as client:
        # Unauthenticated /admin redirects to /login
        r0 = client.get("/admin", follow_redirects=False)
        assert r0.status_code == 303 and r0.headers["location"] == "/login"

        # Login with correct password
        r_login = client.post("/login", data={"password": "test-secret-password"}, follow_redirects=False)
        assert r_login.status_code == 303

        # Grant 500 Gems with bill_ref (idempotent!)
        r_g1 = client.post(
            "/admin/grant_currency",
            data={"user_id": 8001, "currency": "gems", "delta": 500, "reason": "donate_vcb", "bill_ref": "VCB-999"},
            follow_redirects=False,
        )
        assert r_g1.status_code == 303 and "msg=" in r_g1.headers["location"]

        # Duplicate bill_ref rejected cleanly (no double Gems!)
        r_g2 = client.post(
            "/admin/grant_currency",
            data={"user_id": 8001, "currency": "gems", "delta": 500, "reason": "donate_vcb", "bill_ref": "VCB-999"},
            follow_redirects=False,
        )
        assert r_g2.status_code == 303 and "err=" in r_g2.headers["location"]

        # Grant Dragon #056 & Start Heroic Race via Admin
        r_d = client.post(
            "/admin/grant_dragon",
            data={"user_id": 8001, "species_id": "056", "level": 40, "stars": 5, "is_shiny": 1},
            follow_redirects=False,
        )
        assert r_d.status_code == 303 and "msg=" in r_d.headers["location"]

        r_race = client.post(
            "/admin/race/start",
            data={"season_no": 1, "heroic_species_id": "056", "duration_days": 7},
            follow_redirects=False,
        )
        assert r_race.status_code == 303 and "msg=" in r_race.headers["location"]

        # Grant 450 Gems + 225 Promo Bonus (bonus must NOT count toward VIP/donated_gems!)
        r_g3 = client.post(
            "/admin/grant_currency",
            data={
                "user_id": 8001,
                "currency": "gems",
                "delta": 450,
                "bonus_delta": 225,
                "reason": "admin_donate_approved",
                "bill_ref": "VCB-PROMO-1",
                "count_vip": 1,
            },
            follow_redirects=False,
        )
        assert r_g3.status_code == 303 and "msg=" in r_g3.headers["location"]
        # Duplicate bill_ref on combo grant must be rejected atomically without partial commit
        r_g4 = client.post(
            "/admin/grant_currency",
            data={
                "user_id": 8001,
                "currency": "gems",
                "delta": 450,
                "bonus_delta": 225,
                "reason": "admin_donate_approved",
                "bill_ref": "VCB-PROMO-1",
                "count_vip": 1,
            },
            follow_redirects=False,
        )
        assert r_g4.status_code == 303 and "err=" in r_g4.headers["location"]

        import sqlite3

        conn = sqlite3.connect(app.state.db_path)
        conn.row_factory = sqlite3.Row
        try:
            prow = conn.execute("SELECT gems, vip_level FROM players WHERE user_id = 8001").fetchone()
            vrow = conn.execute("SELECT donated_gems FROM player_vip_stats WHERE user_id = 8001").fetchone()
            # Starter 30 + 500 (VCB-999) + 450 + 225 = 1205 gems; donated_gems = 500 + 450 = 950 (VIP 3, NOT 1175!)
            assert int(prow["gems"]) == 1205
            assert int(vrow["donated_gems"]) == 950
            assert int(prow["vip_level"]) == 3
            # Sync VIP from ledger must NOT count promo_bonus!
            r_sync = client.post("/admin/sync_vip", follow_redirects=False)
            assert r_sync.status_code == 303
            vrow2 = conn.execute("SELECT donated_gems FROM player_vip_stats WHERE user_id = 8001").fetchone()
            assert int(vrow2["donated_gems"]) == 950
        finally:
            conn.close()

        # Verify /admin/api/player_assets and /admin/clawback_resources (multi-resource + clamp + strict error + VIP reduction)
        r_orbs = client.post("/admin/grant_orbs", data={"user_id": 8001, "species_id": "056", "amount": 50}, follow_redirects=False)
        assert r_orbs.status_code == 303
        conn = sqlite3.connect(app.state.db_path)
        conn.execute("INSERT OR REPLACE INTO player_joker_orbs (user_id, rarity, amount) VALUES (8001, 'L', 12)")
        conn.commit()
        conn.close()

        assets_res = client.get("/admin/api/player_assets?user_id=8001")
        assert assets_res.status_code == 200
        aj = assets_res.json()
        assert aj["ok"] is True
        assert aj["player"]["gold"] == 1500
        assert aj["player"]["food"] == 500
        assert aj["player"]["gems"] == 1205
        assert aj["joker_orbs"] == [{"rarity": "L", "amount": 12}]
        assert aj["orbs"][0]["species_id"] == "056" and aj["orbs"][0]["amount"] == 50

        # Strict mode (clamp_to_balance=0) rejects if gold_amount > balance without partial deduction!
        r_cb_fail = client.post(
            "/admin/clawback_resources",
            data={
                "user_id": 8001,
                "gold_amount": 999999,
                "food_amount": 100,
                "clamp_to_balance": 0,
                "reason": "roguelike_exploit",
            },
            follow_redirects=False,
        )
        assert r_cb_fail.status_code == 303 and "err=" in r_cb_fail.headers["location"]

        # Clamp mode (clamp_to_balance=1): claws back Gold (clamped to 1500->0), Food 300, Gems 400 (with donated_gems reduction 950->550 => VIP 2), Joker L 5, Orbs #056 20
        r_cb_ok = client.post(
            "/admin/clawback_resources",
            data={
                "user_id": 8001,
                "gold_amount": 999999,
                "food_amount": 300,
                "gems_amount": 400,
                "reduce_donated_gems": 1,
                "joker_rarity": "L",
                "joker_amount": 5,
                "orb_species_id": "056",
                "orb_amount": 20,
                "clamp_to_balance": 1,
                "reason": "roguelike_exploit",
            },
            follow_redirects=False,
        )
        assert r_cb_ok.status_code == 303 and "msg=" in r_cb_ok.headers["location"]

        conn = sqlite3.connect(app.state.db_path)
        conn.row_factory = sqlite3.Row
        try:
            p2 = conn.execute("SELECT gold, food, gems, vip_level FROM players WHERE user_id = 8001").fetchone()
            v2 = conn.execute("SELECT donated_gems FROM player_vip_stats WHERE user_id = 8001").fetchone()
            j2 = conn.execute("SELECT amount FROM player_joker_orbs WHERE user_id = 8001 AND rarity = 'L'").fetchone()
            o2 = conn.execute("SELECT amount FROM player_orbs WHERE user_id = 8001 AND species_id = '056'").fetchone()
            assert int(p2["gold"]) == 0
            assert int(p2["food"]) == 200
            assert int(p2["gems"]) == 805
            assert int(v2["donated_gems"]) == 550
            assert int(p2["vip_level"]) == 2
            assert int(j2["amount"]) == 7
            assert int(o2["amount"]) == 30
            cb_rows = conn.execute(
                "SELECT currency, delta, reason FROM currency_ledger WHERE user_id = 8001 AND reason = 'admin_clawback:roguelike_exploit'"
            ).fetchall()
            assert {(r["currency"], int(r["delta"])) for r in cb_rows} == {
                ("gold", -1500),
                ("food", -300),
                ("gems", -400),
            }
        finally:
            conn.close()

        # Verify Admin HTML renders cleanly, includes player dropdown selects, bonus_delta & clawback inputs, and enforces CSS Resilience Protocol
        page = client.get("/admin")
        assert page.status_code == 200
        assert "8001" in page.text and "VCB-999" in page.text
        assert '<select name="user_id">' in page.text
        assert 'name="custom_user_id"' in page.text
        assert 'name="bonus_delta"' in page.text
        assert 'action="/admin/clawback_resources"' in page.text
        assert "openPlayerClawback(" in page.text
        assert "text-overflow: ellipsis" in page.text
        assert "max-width: 100%" in page.text

        # Settle Season 1 -> Admin /admin?tab=events MUST auto-suggest season_no=2 & allow empty season_no to auto-increment
        r_settle = client.post("/admin/race/settle", data={"race_id": 1}, follow_redirects=False)
        assert r_settle.status_code == 303 and "msg=" in r_settle.headers["location"]
        page_ev = client.get("/admin?tab=events")
        assert page_ev.status_code == 200
        assert 'name="season_no" min="1" value="2"' in page_ev.text
        r_race2 = client.post(
            "/admin/race/start",
            data={"season_no": "", "heroic_species_id": "077", "duration_days": 7},
            follow_redirects=False,
        )
        assert r_race2.status_code == 303 and "msg=" in r_race2.headers["location"]
        assert "M%C3%B9a+2" in r_race2.headers["location"] or "Mùa+2" in r_race2.headers["location"]


@pytest.mark.asyncio
async def test_render_heroic_race_track_13_players(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=1)
    await pool.start()
    try:
        renderer = CardRenderer(pool, catalog, ROOT / "assets", tmp_path / "cache")
        names = ["AnhNam", "MinhPro", "LinhKute", "DucDev", "HuyBoss", "TrangQA", "TuanBA", "PhongOps", "VyUI", "KhoaBE", "NganPM", "BaoTest", "SonLead"]
        lb = [
            {
                "rank": i + 1,
                "user_id": 9000 + i,
                "username": names[i],
                "lap": max(1, 5 - i // 3),
                "node": max(1, 4 - (i % 4)),
                "nodes_cleared": max(1, 19 - i),
                "progress_count": 3,
                "target_count": 4,
                "task_label": "Thắng Đấu Trường 3v3" if i % 2 == 0 else "Lai Tạo / Ấp Nở Rồng",
                "finished_at": 1700005000 if i == 0 else None,
            }
            for i in range(13)
        ]
        png = await renderer.render_heroic_race(1, "056", 2 * 86400 + 5 * 3600, lb, max_lap=7)
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 35_000
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_heroic_race_auto_enrolls_players_and_formats_notes(tmp_path: Path):
    from bot.engine.race_engine import (
        enroll_all_players_in_race,
        format_race_credit_note,
        get_race_leaderboard,
        record_race_action,
        start_heroic_race,
    )

    db = await open_db(tmp_path / "race_enroll.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 9101, "Alpha", now=t0)
        await ensure_player(db, 9102, "Beta", now=t0)
        race = await start_heroic_race(db, season_no=1, heroic_species_id="056", duration_days=7, now=t0)
        lb = await get_race_leaderboard(db, race["race_id"])
        assert len(lb) == 2
        assert all(r["lap"] == 1 and r["node"] == 1 for r in lb)

        # Late joiner enrolled via enroll_all_players_in_race
        await ensure_player(db, 9103, "Gamma", now=t0 + 5)
        added = await enroll_all_players_in_race(db, race["race_id"], now=t0 + 5)
        assert added == 1
        assert len(await get_race_leaderboard(db, race["race_id"])) == 3

        # Collect gold credits Lap 1 Node 1 (target 4, pool_max 3 -> 4th hit returns pool_empty with regen timer!)
        res = await record_race_action(db, 9101, "collect_gold", amount=2, now=t0 + 10)
        assert res["credited"] == 2
        note = format_race_credit_note(res)
        assert "Đua Rồng" in note and "2/4" in note

        res2 = await record_race_action(db, 9101, "collect_gold", amount=1, now=t0 + 20)
        assert res2["credited"] == 1 and res2["pool_empty_after"] is True
        res3 = await record_race_action(db, 9101, "collect_gold", amount=1, now=t0 + 30)
        assert res3["credited"] == 0 and res3["pool_empty"] is True and res3["pool_regen_in_sec"] > 0
        assert "đang hồi" in format_race_credit_note(res3)

        # Proportional skip cost at 3/4 (only 1 of 4 left -> ceil(15 * 1/4) = 4 Gems instead of 15!)
        lb_now = await get_race_leaderboard(db, race["race_id"])
        alpha = next(x for x in lb_now if x["user_id"] == 9101)
        assert alpha["skip_gems"] == 4
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_update_active_race_prize_to_077_quang_minh(tmp_path: Path):
    """Admin can switch an ACTIVE Heroic Race prize (e.g., #056 -> #077 Quang Minh Thần Long) cleanly before settlement."""
    from bot.engine.race_engine import get_active_race, update_active_race_prize

    catalog = load_catalog(ROOT / "data", active_phase=2)
    db = await open_db(tmp_path / "race_prize_edit.db")
    t0 = 1_700_100_000
    try:
        await ensure_player(db, 9201, "RacerOne", now=t0)
        race = await start_heroic_race(db, season_no=1, heroic_species_id="056", duration_days=7, now=t0)
        rid = int(race["race_id"])

        # Non-Heroic species rejected
        with pytest.raises(ValueError, match="Heroic"):
            await update_active_race_prize(db, catalog, rid, "001")

        # Update to #077 Quang Minh Thần Long succeeds
        upd = await update_active_race_prize(db, catalog, rid, "077")
        assert upd["old_species_id"] == "056"
        assert upd["new_species_id"] == "077"
        assert "Quang Minh" in upd["new_name_vi"]

        active = await get_active_race(db)
        assert active is not None and active["heroic_species_id"] == "077"

        # Settled race cannot be modified
        await settle_heroic_race(db, catalog, rid, now=t0 + 1000)
        with pytest.raises(ValueError, match="ACTIVE"):
            await update_active_race_prize(db, catalog, rid, "056")
    finally:
        await db.close()
