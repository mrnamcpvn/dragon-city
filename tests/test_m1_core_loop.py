from __future__ import annotations

import random
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.breeding_engine import (
    calc_speedup_gem_cost,
    claim_breeding_to_hatchery,
    get_breeding_and_hatchery_state,
    hatch_egg,
    speedup_breeding,
    speedup_hatch,
    start_breeding,
)
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import (
    buy_gold_shop_dragon,
    feed_dragon,
    food_cost_for_next_level,
    list_player_dragons,
)
from bot.engine.economy import InsufficientFundsError, apply_currency_delta, ensure_player, get_balances
from bot.engine.island_engine import (
    FARM_CROPS,
    assign_dragon_to_habitat,
    build_habitat,
    collect_all_gold,
    get_farms_status,
    get_island_snapshot,
    harvest_ready_farms,
    plant_crop,
    unlock_farm_slot,
    unlock_next_island,
    upgrade_habitat,
)
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_island_collect_build_upgrade_and_restart_resilience(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db_path = tmp_path / "m1.db"
    t0 = 1_700_000_000

    db = await open_db(db_path)
    try:
        await ensure_player(db, user_id=2001, username="PlayerA", now=t0)
        # Simulate bot restart by closing & reopening DB 2 hours later
    finally:
        await db.close()

    db = await open_db(db_path)
    try:
        t_later = t0 + 7200  # +120 minutes
        snap = await get_island_snapshot(db, catalog, 2001, island_slot=1, now=t_later)
        assert len(snap["habitats"]) == 2
        assert snap["total_collectable"] > 0

        gold_before = (await get_balances(db, 2001))["gold"]
        res = await collect_all_gold(db, catalog, 2001, now=t_later)
        gold_after = (await get_balances(db, 2001))["gold"]
        # Exact State Delta Assertion (no double-reward)
        assert res["collected_gold"] == snap["total_collectable"]
        assert gold_after == gold_before + res["collected_gold"]

        # Immediate second collect yields 0
        res2 = await collect_all_gold(db, catalog, 2001, now=t_later)
        assert res2["collected_gold"] == 0

        # Build Sea Habitat on slot 3 (-800 gold)
        g_pre = (await get_balances(db, 2001))["gold"]
        built = await build_habitat(db, catalog, 2001, island_slot=1, grid_slot=3, element="SE", now=t_later)
        assert (await get_balances(db, 2001))["gold"] == g_pre - 800

        # Upgrade FL habitat #1 Lv1 -> Lv2 (-1500 gold)
        g_pre2 = (await get_balances(db, 2001))["gold"]
        up = await upgrade_habitat(db, catalog, 2001, snap["habitats"][0]["habitat_id"], now=t_later)
        assert up["new_level"] == 2
        assert up["new_max_dragons"] == 3
        assert (await get_balances(db, 2001))["gold"] == g_pre2 - up["cost_gold"]

        # Cannot assign Flame dragon into Sea habitat
        dragons = await list_player_dragons(db, catalog, 2001)
        flame_uid = next(d["dragon_uid"] for d in dragons if d["species_id"] == "001")
        with pytest.raises(ValueError):
            await assign_dragon_to_habitat(db, catalog, 2001, flame_uid, built["habitat_id"])
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_farms_plant_harvest_and_unlock(tmp_path: Path):
    db = await open_db(tmp_path / "farm.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 2002, "Farmer", now=t0)
        await apply_currency_delta(db, 2002, "gold", 5000, "test_grant", now=t0)
        await unlock_farm_slot(db, 2002, now=t0)  # now 2 farm slots

        g_before = (await get_balances(db, 2002))["gold"]
        f_before = (await get_balances(db, 2002))["food"]

        planted = await plant_crop(db, 2002, "berry_15m", now=t0)
        assert len(planted["planted_slots"]) == 2
        assert (await get_balances(db, 2002))["gold"] == g_before - FARM_CROPS["berry_15m"]["cost_gold"] * 2

        # Too early: 0 harvested
        early = await harvest_ready_farms(db, 2002, now=t0 + 300)
        assert early["harvested_slots"] == 0

        # After 15 minutes: harvest exact 2 * 120 = 240 food
        done = await harvest_ready_farms(db, 2002, now=t0 + 900)
        assert done["harvested_slots"] == 2
        assert done["food_gained"] == 240
        assert (await get_balances(db, 2002))["food"] == f_before + 240

        farms = await get_farms_status(db, 2002, now=t0 + 901)
        assert all(f["state"] == "EMPTY" for f in farms)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_feed_dragon_evolution_milestones_and_cap(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "feed.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 2003, "Tamer", now=t0)
        await apply_currency_delta(db, 2003, "food", 5_000_000, "test_food", now=t0)
        dragons = await list_player_dragons(db, catalog, 2003)
        uid = dragons[0]["dragon_uid"]  # starts at Lv 4

        # Feed 6 levels: Lv 4 -> Lv 10 (baby -> warrior evolution!)
        f_pre = (await get_balances(db, 2003))["food"]
        res1 = await feed_dragon(db, catalog, 2003, uid, levels=6, now=t0)
        assert res1["new_level"] == 10
        assert res1["old_stage"] == "baby"
        assert res1["new_stage"] == "warrior"
        assert res1["evolved"] is True
        assert (await get_balances(db, 2003))["food"] == f_pre - res1["food_spent"]

        # Feed 15 levels: Lv 10 -> Lv 25 (warrior -> lord evolution!)
        res2 = await feed_dragon(db, catalog, 2003, uid, levels=15, now=t0)
        assert res2["new_level"] == 25
        assert res2["new_stage"] == "lord"
        assert res2["evolved"] is True

        # Feed 15 levels: Lv 25 -> Lv 40 (base cap before Limit Break!)
        res3 = await feed_dragon(db, catalog, 2003, uid, levels=30, now=t0)
        assert res3["new_level"] == 40
        assert food_cost_for_next_level(50) == 0

        # Cannot exceed Lv 40
        with pytest.raises(ValueError):
            await feed_dragon(db, catalog, 2003, uid, levels=1, now=t0)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_breeding_pity_speedup_and_hatch_full_lifecycle(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "breed.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 2004, "Breeder", now=t0)
        await apply_currency_delta(db, 2004, "gold", 10_000, "test_breed_gold", now=t0)
        await apply_currency_delta(db, 2004, "gems", 100, "test_gems", now=t0)
        dragons = await list_player_dragons(db, catalog, 2004)
        p1, p2 = dragons[0]["dragon_uid"], dragons[1]["dragon_uid"]  # 001 FL + 004 TE -> Volcano/Flaming Rock

        # Start breeding
        br = await start_breeding(db, catalog, 2004, p1, p2, now=t0, rng=random.Random(42))
        assert br["_hidden_species_id"] in ("009", "010", "001", "004")

        # Parents locked in BREEDING; sanitized state does NOT leak species_id
        state = await get_breeding_and_hatchery_state(db, catalog, 2004, now=t0 + 10)
        assert len(state["breeding_slots"]) == 1
        assert "species_id" not in state["breeding_slots"][0]
        assert "result_species_id" not in state["breeding_slots"][0]

        # Gem speed-up breeding (State Delta Assertion)
        gems_pre = (await get_balances(db, 2004))["gems"]
        expected_cost = calc_speedup_gem_cost(state["breeding_slots"][0]["remaining_sec"])
        sp_res = await speedup_breeding(db, 2004, br["slot_id"], now=t0 + 10)
        assert sp_res["gems_spent"] == expected_cost
        assert (await get_balances(db, 2004))["gems"] == gems_pre - expected_cost

        # Claim breeding -> Hatchery (parents released back to IDLE!)
        cl = await claim_breeding_to_hatchery(db, catalog, 2004, br["slot_id"], now=t0 + 10)
        dragons_after = await list_player_dragons(db, catalog, 2004)
        assert all(d["status"] == "IDLE" for d in dragons_after)

        # Speed-up hatch & hatch egg
        gems_pre2 = (await get_balances(db, 2004))["gems"]
        sp_h = await speedup_hatch(db, 2004, cl["hatch_slot_id"], now=t0 + 15)
        assert (await get_balances(db, 2004))["gems"] == gems_pre2 - sp_h["gems_spent"]

        hatched = await hatch_egg(db, catalog, 2004, cl["hatch_slot_id"], now=t0 + 15)
        assert hatched["species_id"] == br["_hidden_species_id"]
        assert len(await list_player_dragons(db, catalog, 2004)) == 3

        # Buy Sea dragon from Gold Shop into Hatchery
        bought = await buy_gold_shop_dragon(db, catalog, 2004, "002", now=t0 + 20)
        assert bought["species_id"] == "002"
        # Unlock Island 2 fails when gold insufficient
        with pytest.raises(InsufficientFundsError):
            await unlock_next_island(db, 2004, now=t0 + 20)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_pity_guarantees_legendary_on_recipe(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "pity.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 2005, "Lucky", now=t0)
        await apply_currency_delta(db, 2005, "gold", 25_000, "test_pity_gold", now=t0)
        # Seed pity_breed = 10 and insert Epic parents 039 & 044 (recipe -> 049 Ignis Phoenix Legendary!)
        await db.execute("UPDATE players SET pity_breed = 10 WHERE user_id = 2005")
        await db.execute(
            "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at) "
            "VALUES ('u39', 2005, '039', 20, 0, 0, 'IDLE', ?), ('u44', 2005, '044', 20, 0, 0, 'IDLE', ?)",
            (t0, t0),
        )
        br = await start_breeding(db, catalog, 2005, "u39", "u44", now=t0, rng=random.Random(99))
        assert br["triggered_pity"] is True
        assert br["_hidden_species_id"] == "049"
        assert br["is_legendary_hype"] is True
        assert br["pity_after"] == 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_render_breeding_and_evolution_splash(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=1)
    await pool.start()
    try:
        renderer = CardRenderer(pool, catalog, ROOT / "assets", tmp_path / "cache")
        breed_png = await renderer.render_breeding_hatchery(
            username="AnhNam",
            state={
                "max_breed_slots": 1,
                "max_hatch_slots": 2,
                "pity_breed": 7,
                "breeding_slots": [
                    {
                        "slot_id": 1,
                        "slot_index": 1,
                        "parent1_species_id": "001",
                        "parent1_level": 28,
                        "parent2_species_id": "056",
                        "parent2_level": 40,
                        "egg_element": "TI",
                        "remaining_sec": 50400,
                        "total_sec": 50400,
                        "progress_pct": 12,
                        "ready": False,
                        "speedup_gems": 28,
                    }
                ],
                "hatchery_slots": [
                    {
                        "slot_id": 1,
                        "slot_index": 1,
                        "egg_element": "FL",
                        "source": "BREED",
                        "remaining_sec": 0,
                        "total_sec": 1800,
                        "progress_pct": 100,
                        "ready": True,
                        "speedup_gems": 0,
                    },
                    {
                        "slot_id": 2,
                        "slot_index": 2,
                        "egg_element": "TI",
                        "source": "WILD",
                        "remaining_sec": 7200,
                        "total_sec": 14400,
                        "progress_pct": 50,
                        "ready": False,
                        "speedup_gems": 5,
                    },
                ],
            },
        )
        assert breed_png[:8] == b"\x89PNG\r\n\x1a\n" and len(breed_png) > 30_000

        evo_png = await renderer.render_evolution_splash(
            username="AnhNam",
            species_id="056",
            old_level=24,
            new_level=25,
            stars=3,
            is_shiny=False,
        )
        assert evo_png[:8] == b"\x89PNG\r\n\x1a\n" and len(evo_png) > 30_000
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_storage_dragon_placement_and_auto_place(tmp_path: Path):
    """Verify moving dragons between Storage and Habitats + auto_place_storage_dragons."""
    from bot.engine.island_engine import (
        assign_dragon_to_habitat,
        auto_place_storage_dragons,
        list_compatible_habitats_for_dragon,
        unassign_dragon_to_storage,
    )

    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "storage.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 2006, "Organizer", now=t0)
        # Insert 2 storage dragons: #001 (FL - fits starter FL habitat Lv.1 which has capacity 2!) and #006 (IC - no Ice habitat yet)
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
            VALUES ('st_fl', 2006, '001', 10, 0, 0, NULL, 'IDLE', ?),
                   ('st_ic', 2006, '006', 5, 0, 0, NULL, 'IDLE', ?)
            """,
            (t0, t0),
        )
        await db.commit()

        habs_fl = await list_compatible_habitats_for_dragon(db, catalog, 2006, "st_fl")
        assert len(habs_fl) == 1 and habs_fl[0]["element"] == "FL"
        habs_ic = await list_compatible_habitats_for_dragon(db, catalog, 2006, "st_ic")
        assert habs_ic == []

        res = await auto_place_storage_dragons(db, catalog, 2006)
        assert len(res["placed"]) == 1 and res["placed"][0]["dragon_uid"] == "st_fl"
        assert len(res["unplaced"]) == 1 and res["unplaced"][0]["dragon_uid"] == "st_ic"

        # Move st_fl back to storage, then manually assign back
        un = await unassign_dragon_to_storage(db, 2006, "st_fl")
        assert un["was_in_habitat"] is not None
        asgn = await assign_dragon_to_habitat(db, catalog, 2006, "st_fl", habs_fl[0]["habitat_id"])
        assert asgn["habitat_id"] == habs_fl[0]["habitat_id"]
    finally:
        await db.close()


def test_speedup_gem_cost_scales_proportionally():
    assert calc_speedup_gem_cost(0) == 0
    assert calc_speedup_gem_cost(600) == 1       # 10m -> 1 Gem
    assert calc_speedup_gem_cost(1800) == 1      # 30m -> 1 Gem
    assert calc_speedup_gem_cost(3600) == 2      # 1h -> 2 Gems
    assert calc_speedup_gem_cost(7200) == 4      # 2h -> 4 Gems
    assert calc_speedup_gem_cost(10800) == 6     # 3h -> 6 Gems (3x of 1h!)
    assert calc_speedup_gem_cost(21600) == 12    # 6h -> 12 Gems
    assert calc_speedup_gem_cost(86400) == 40    # 24h -> capped at 40 Gems


@pytest.mark.asyncio
async def test_farm_speedup_with_gems_and_state_delta(tmp_path: Path):
    from bot.engine.island_engine import get_farms_status, speedup_growing_farms

    db = await open_db(tmp_path / "farm_speedup.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 2007, "FarmerSpeed", now=t0)
        # Empty farm cannot be sped up
        with pytest.raises(ValueError):
            await speedup_growing_farms(db, 2007, now=t0)

        # Plant 2h Apple (1,200 Gold, 840 Food) -> costs 4 Gems to speed up
        await plant_crop(db, 2007, "apple_2h", now=t0)
        status = await get_farms_status(db, 2007, now=t0 + 10)
        assert status[0]["state"] == "GROWING" and status[0]["speedup_gems"] == 4

        gems_before = (await get_balances(db, 2007))["gems"]
        res = await speedup_growing_farms(db, 2007, now=t0 + 10)
        assert res["gems_spent"] == 4
        assert res["sped_up_slots"] == [1]
        assert (await get_balances(db, 2007))["gems"] == gems_before - 4

        # Immediately ready & harvestable
        h = await harvest_ready_farms(db, 2007, now=t0 + 10)
        assert h["harvested_slots"] == 1 and h["food_gained"] == 840

        # Unlock farm slot #2 using Gems (15 Gems)
        gems_pre_unlock = (await get_balances(db, 2007))["gems"]
        u2 = await unlock_farm_slot(db, 2007, currency="gems", now=t0 + 20)
        assert u2["slot_index"] == 2 and u2["cost_gems"] == 15
        assert (await get_balances(db, 2007))["gems"] == gems_pre_unlock - 15
        assert len(await get_farms_status(db, 2007, now=t0 + 20)) == 2
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_dragon_list_order_is_stable_by_species_id_even_after_feeding(tmp_path: Path):
    """Feeding/leveling a dragon MUST NOT scramble the order of list_player_dragons."""
    from bot.engine.dragon_engine import resolve_player_dragon

    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "stable_order.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 2008, "StableUser", now=t0)
        await apply_currency_delta(db, 2008, "food", 200_000, "test_food", now=t0)
        # Insert #023 and #002
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at)
            VALUES ('d023', 2008, '023', 1, 0, 0, 'IDLE', ?), ('d002', 2008, '002', 1, 0, 0, 'IDLE', ?)
            """,
            (t0 + 1, t0 + 2),
        )
        await db.commit()

        before = await list_player_dragons(db, catalog, 2008)
        assert [d["species_id"] for d in before] == ["001", "002", "004", "023"]

        # Feed #023 up +15 levels -> order MUST remain identical (#001, #002, #004, #023)!
        await feed_dragon(db, catalog, 2008, "d023", levels=15, now=t0 + 5)
        after = await list_player_dragons(db, catalog, 2008)
        assert [d["species_id"] for d in after] == ["001", "002", "004", "023"]

        # Resolver finds #023 cleanly by species_id ('23' or '023'), uid, or name
        assert resolve_player_dragon(after, "23")["dragon_uid"] == "d023"
        assert resolve_player_dragon(after, "023")["dragon_uid"] == "d023"
        assert resolve_player_dragon(after, "d023")["species_id"] == "023"
        assert resolve_player_dragon(after, "băng lôi")["dragon_uid"] == "d023"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_dragon_leaderboards_ranking(tmp_path: Path):
    from bot.engine.dragon_engine import get_dragon_leaderboards

    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "bxh.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 2101, "CollectorPro", now=t0)
        await ensure_player(db, 2102, "WhaleHeroic", now=t0)
        # CollectorPro has 4 unique species (001, 004 starter + 002, 003)
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at)
            VALUES ('c1', 2101, '002', 10, 0, 1, 'IDLE', ?),
                   ('c2', 2101, '003', 10, 0, 0, 'IDLE', ?),
                   ('w1', 2102, '056', 40, 5, 1, 'IDLE', ?)
            """,
            (t0 + 1, t0 + 2, t0 + 3),
        )
        await db.commit()

        bxh = await get_dragon_leaderboards(db, catalog, limit=10)
        assert bxh["top_dragons"][0]["species_id"] == "056"
        assert bxh["top_dragons"][0]["owner_name"] == "WhaleHeroic"
        assert bxh["top_teams"][0]["username"] == "WhaleHeroic"
        assert bxh["top_collectors"][0]["username"] == "CollectorPro"
        assert bxh["top_collectors"][0]["unique_species"] == 4
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_pity_caps_at_10_on_low_tier_breeding_and_displays_clamped(tmp_path: Path):
    """Pity must never climb past 10/10 on C/R/VR recipes, and legacy >10 DB rows display clamped at 10."""
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "pity_cap.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 2201, "PityCapUser", now=t0)
        await apply_currency_delta(db, 2201, "gold", 25_000, "test_pity_cap_gold", now=t0)
        # Simulate legacy player who already reached 16/10 in DB before this fix
        await db.execute("UPDATE players SET pity_breed = 16 WHERE user_id = 2201")
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at)
            VALUES ('p_dark', 2201, '008', 7, 0, 0, 'IDLE', ?),
                   ('p_ice', 2201, '006', 4, 0, 0, 'IDLE', ?)
            """,
            (t0 + 1, t0 + 2),
        )
        await db.commit()

        st_before = await get_breeding_and_hatchery_state(db, catalog, 2201, now=t0 + 5)
        assert st_before["pity_breed"] == 10

        # Breeding #008 + #006 (max VR) must keep pity capped at 10 (not 17)
        res = await start_breeding(db, catalog, 2201, "p_dark", "p_ice", now=t0 + 10, rng=random.Random(1))
        assert res["triggered_pity"] is False
        assert res["pity_after"] == 10

        st_after = await get_breeding_and_hatchery_state(db, catalog, 2201, now=t0 + 15)
        assert st_after["pity_breed"] == 10
    finally:
        await db.close()
