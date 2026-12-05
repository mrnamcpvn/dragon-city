from __future__ import annotations

import random
import uuid
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.battle_engine import get_arena_energy, settle_arena_match
from bot.engine.catalog import load_catalog
from bot.engine.dungeon_engine import DUNGEON_WINGS, claim_dungeon_stage_victory
from bot.engine.economy import apply_currency_delta, ensure_player
from bot.engine.expedition_engine import start_expedition
from bot.engine.island_engine import FARM_CROPS, harvest_ready_farms, plant_crop
from bot.engine.market_engine import buy_market_listing, list_food_for_sale
from bot.engine.vip_engine import (
    apply_vip_reward,
    apply_vip_time,
    backfill_vip_from_ledger,
    calc_vip_level,
    get_player_vip_info,
    record_vip_donation,
)
from bot.engine.world_boss_engine import attack_world_boss, get_world_boss_snapshot

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


async def _add_dragon(db, user_id: int, species_id: str, level: int = 10, now: int = 1_796_100_000) -> str:
    uid = uuid.uuid4().hex[:16]
    await db.execute(
        """
        INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
        VALUES (?, ?, ?, ?, 0, 0, NULL, 'IDLE', ?)
        """,
        (uid, user_id, species_id, level, now),
    )
    return uid


def test_vip_tier_math_and_scaling():
    assert calc_vip_level(0) == 0
    assert calc_vip_level(99) == 0
    assert calc_vip_level(100) == 1
    assert calc_vip_level(300) == 2
    assert calc_vip_level(600) == 3
    assert calc_vip_level(1200) == 4
    assert calc_vip_level(2500) == 5
    assert calc_vip_level(5000) == 6
    assert calc_vip_level(99999) == 6

    # VIP 6: -30% time, +30% resources
    assert apply_vip_time(3600, 0) == 3600
    assert apply_vip_time(3600, 6) == 2520
    assert apply_vip_reward(1000, 0) == 1000
    assert apply_vip_reward(1000, 6) == 1300


@pytest.mark.asyncio
async def test_vip_donation_backfill_and_all_tier_perks(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "vip.db")
    t0 = 1_796_100_000
    try:
        await ensure_player(db, 9501, "VipPlayer", now=t0)
        await ensure_player(db, 9502, "NormalBuyer", now=t0)
        await db.execute("UPDATE players SET gold = 500000, food = 200000, gems = 500 WHERE user_id IN (9501, 9502)")

        # 1. Historical ledger donate -> backfill upgrades VIP idempotently!
        await apply_currency_delta(db, 9501, "gems", 350, reason="admin_donate_approved", ref_id="BILL-1", now=t0)
        # Promo bonus must NOT count toward donated_gems even after backfill!
        await apply_currency_delta(db, 9501, "gems", 300, reason="promo_bonus", ref_id="BILL-1:bonus", now=t0)
        synced1 = await backfill_vip_from_ledger(db, now=t0 + 1)
        assert len(synced1) == 1 and synced1[0]["new_vip_level"] == 2 and synced1[0]["donated_gems"] == 350
        # Running backfill twice does NOT double-count!
        synced2 = await backfill_vip_from_ledger(db, now=t0 + 2)
        assert synced2[0]["donated_gems"] == 350 and synced2[0]["new_vip_level"] == 2

        # 2. Additional donation via record_vip_donation -> reaches VIP 6 (5,000+)
        up = await record_vip_donation(db, 9501, 4_700, now=t0 + 5)
        assert up["leveled_up"] is True
        assert up["new_vip_level"] == 6
        info = await get_player_vip_info(db, 9501)
        assert info["vip_level"] == 6 and info["gems_to_next"] == 0 and info["progress_pct"] == 100

        # 3. Farm time (-30%) and harvest food (+30%)
        crop_key = "starfruit_24h"
        base_dur = FARM_CROPS[crop_key]["duration_sec"]
        base_yield = FARM_CROPS[crop_key]["yield_food"]
        planted = await plant_crop(db, 9501, crop_key, slot_index=1, now=t0 + 10)
        assert planted["finish_at"] == (t0 + 10) + int(round(base_dur * 0.70))
        harv = await harvest_ready_farms(db, 9501, now=planted["finish_at"] + 1)
        assert harv["food_gained"] == int(round(base_yield * 1.30))

        # 4. Dungeon reward (+30% Gold & Food)
        st1 = DUNGEON_WINGS["orb_tower"].stages[0]
        d_res = await claim_dungeon_stage_victory(db, catalog, 9501, "orb_tower", 1, now=t0 + 20)
        assert d_res["gold_reward"] == int(round(st1.gold_reward * 1.30))
        assert d_res["food_reward"] == int(round(st1.food_reward * 1.30))

        # 5. Arena Energy max (VIP 5+ -> 7/7) & Arena reward (+30%)
        en_vip = await get_arena_energy(db, 9501, now=t0 + 25)
        en_f2p = await get_arena_energy(db, 9502, now=t0 + 25)
        assert en_vip["max_energy"] == 7 and en_f2p["max_energy"] == 6
        settled = await settle_arena_match(
            db, "m_vip_1", "2026-W49", "open_masters", 9501, None, 1, {"turns": 3}, now=t0 + 30
        )
        assert settled["gold_reward"] == int(round(600 * 1.30))
        assert settled["food_reward"] == int(round(350 * 1.30))

        # 6. Market VIP 2+ (6 open listings allowed) & VIP 3+ (50% tax discount: 10% -> 5% Gold & Gems!)
        lids = []
        for i in range(6):
            l = await list_food_for_sale(db, 9501, 1000, "gold", 10_000, now=t0 + 40 + i)
            lids.append(l["listing_id"])
        assert len(lids) == 6  # VIP 0 would fail at #6!
        bought = await buy_market_listing(db, catalog, lids[0], 9502, now=t0 + 50)
        assert bought["tax_amount"] == 500 and bought["seller_net"] == 9_500

        # 7. Expedition VIP 4+ (3 parallel missions & -30% duration)
        d1 = await _add_dragon(db, 9501, "001", 10, now=t0)
        d2 = await _add_dragon(db, 9501, "002", 10, now=t0)
        d3 = await _add_dragon(db, 9501, "003", 10, now=t0)
        e1 = await start_expedition(db, catalog, 9501, "ember_ruins", 4, [d1], now=t0 + 60)
        e2 = await start_expedition(db, catalog, 9501, "coral_abyss", 4, [d2], now=t0 + 61)
        e3 = await start_expedition(db, catalog, 9501, "storm_spire", 4, [d3], now=t0 + 62)
        assert e1["finish_at"] == (t0 + 60) + int(round(4 * 3600 * 0.70))
        assert e3["mission_id"] > e2["mission_id"]

        # 8. World Boss VIP 6 (4/4 daily attempts!)
        snap_vip = await get_world_boss_snapshot(db, catalog, 9501, now=t0 + 100)
        snap_f2p = await get_world_boss_snapshot(db, catalog, 9502, now=t0 + 100)
        assert snap_vip["attacks_max"] == 4 and snap_f2p["attacks_max"] == 3
        team = [{"species_id": "001", "level": 10, "stars": 0}]
        for hit_i in range(4):
            res = await attack_world_boss(
                db, catalog, 9501, "VipPlayer", team, now=t0 + 200 + hit_i * 60, rng=random.Random(hit_i + 1)
            )
            assert res["attacks_max"] == 4
            assert res["attacks_left"] == 3 - hit_i
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_serialized_tx_connection_handles_concurrent_transactions(tmp_path: Path):
    """Regression test: 20 simultaneous BEGIN IMMEDIATE transactions on one shared DB never raise OperationalError."""
    import asyncio

    db = await open_db(tmp_path / "concurrent.db")
    t0 = 1_796_200_000
    try:
        await ensure_player(db, 9601, "ConcurrentUser", now=t0)
        start_gold = int((await (await db.execute("SELECT gold FROM players WHERE user_id = 9601")).fetchone())[0])

        async def _tx(i: int) -> int:
            return await apply_currency_delta(db, 9601, "gold", 100, reason=f"conc:{i}", now=t0 + i)

        results = await asyncio.gather(*[_tx(i) for i in range(20)])
        assert len(results) == 20
        end_gold = int((await (await db.execute("SELECT gold FROM players WHERE user_id = 9601")).fetchone())[0])
        assert end_gold == start_gold + 20 * 100
    finally:
        await db.close()

