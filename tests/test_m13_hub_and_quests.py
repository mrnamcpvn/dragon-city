from __future__ import annotations

import time
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import ensure_player, get_balances
from bot.engine.island_engine import plant_crop

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_daily_checkin_streak_7_days_cycle_and_zero_gems(tmp_path: Path):
    from bot.engine.quest_engine import claim_daily_checkin, get_quest_hub_state

    db = await open_db(tmp_path / "m13_streak.db")
    try:
        uid = 1001
        # Fixed base day: 2026-12-01 10:00 UTC+7
        day1_ts = 1796094000
        await ensure_player(db, uid, "AnhNam", now=day1_ts)
        bal0 = await get_balances(db, uid)

        # Day 1 check-in succeeds
        r1 = await claim_daily_checkin(db, uid, now=day1_ts)
        assert r1["streak_day"] == 1
        assert r1["total_checkins"] == 1
        assert r1["gold"] > 0 and r1["food"] > 0
        assert r1["pass_xp"] > 0

        # Duplicate check-in same day must fail cleanly
        with pytest.raises(ValueError, match="điểm danh"):
            await claim_daily_checkin(db, uid, now=day1_ts + 3600)

        # Consecutive days 2..7 climb to streak 7 and award Day 7 Damage Perk + E Joker Orbs (no Phoenix/Net/Stone!)
        for d in range(2, 8):
            res = await claim_daily_checkin(db, uid, now=day1_ts + (d - 1) * 86400)
            assert res["streak_day"] == d
            assert res["total_checkins"] == d
            assert res["breed_stones"] == 0 and res["golden_nets"] == 0
            assert res["perk_type"] != "phoenix"
            if d == 7:
                assert res["perk_type"] == "damage"
                assert res["joker_rarity"] == "E" and res["joker_amount"] == 5

        # Skipping 2 days resets streak back to 1 while keeping total_checkins
        r_reset = await claim_daily_checkin(db, uid, now=day1_ts + 9 * 86400)
        assert r_reset["streak_day"] == 1
        assert r_reset["total_checkins"] == 8

        # Strict Zero Free Gems guarantee
        bal_end = await get_balances(db, uid)
        assert bal_end["gems"] == bal0["gems"]
        assert bal_end["gold"] > bal0["gold"]
        assert bal_end["food"] > bal0["food"]

        hub = await get_quest_hub_state(db, uid, now=day1_ts + 9 * 86400)
        assert hub["checked_in_today"] is True
        assert hub["pass_points"] >= 160
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_daily_weekly_quests_dragon_pass_and_one_click_claim(tmp_path: Path):
    from bot.engine.quest_engine import (
        claim_all_quests_and_pass,
        get_quest_hub_state,
        record_quest_action,
    )

    db = await open_db(tmp_path / "m13_quests.db")
    try:
        uid = 2002
        ts = 1796094000
        await ensure_player(db, uid, "Tester", now=ts)
        bal0 = await get_balances(db, uid)

        # Record actions across all daily & some weekly quests
        await record_quest_action(db, uid, "collect_gold", amount=3, now=ts)
        await record_quest_action(db, uid, "harvest_food", amount=2, now=ts)
        await record_quest_action(db, uid, "feed_dragon", amount=5, now=ts)
        await record_quest_action(db, uid, "win_arena", amount=10, now=ts)  # completes daily & weekly arena!
        await record_quest_action(db, uid, "attack_boss", amount=1, now=ts)
        await record_quest_action(db, uid, "breed_or_hatch", amount=1, now=ts)

        st = await get_quest_hub_state(db, uid, now=ts)
        assert st["claimable_daily"] == 6
        assert st["claimable_weekly"] >= 1

        # 1-Click claim all completed quests AND auto-unlocked Dragon Pass tiers
        claimed = await claim_all_quests_and_pass(db, uid, now=ts)
        assert claimed["quests_claimed"] >= 7
        assert claimed["pass_tiers_claimed"] >= 2  # 6 dailies + 1 weekly = 225 XP -> Tier 1 & 2!
        assert claimed["total_gold"] > 0
        assert claimed["total_food"] > 0

        # Second claim is idempotent (0 new rewards)
        again = await claim_all_quests_and_pass(db, uid, now=ts)
        assert again["quests_claimed"] == 0
        assert again["pass_tiers_claimed"] == 0

        # Zero Free Gems guarantee
        bal_after = await get_balances(db, uid)
        assert bal_after["gems"] == bal0["gems"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_hub_snapshot_and_one_click_collect_all_resources(tmp_path: Path):
    from bot.engine.hub_engine import collect_all_hub_resources, get_player_hub_snapshot
    from bot.engine.quest_engine import get_quest_hub_state
    from bot.views.hub_quest_views import build_hub_embed, build_quest_embed

    catalog = load_catalog(ROOT / "data", active_phase=4)
    db = await open_db(tmp_path / "m13_hub.db")
    try:
        uid = 3003
        t0 = 1796094000
        await ensure_player(db, uid, "HubPlayer", now=t0)
        # Plant a 15-minute berry crop on farm slot 1
        await plant_crop(db, uid, "berry_15m", slot_index=1, now=t0)

        # Advance 1 hour: both habitats accumulate gold AND farm crop is ripe!
        t1 = t0 + 3600
        snap_before = await get_player_hub_snapshot(db, catalog, uid, now=t1)
        assert snap_before["island_collectable_gold"] > 0
        assert snap_before["farms_ready"] == 1
        assert snap_before["checked_in_today"] is False

        # Build Hub Embed cleanly
        emb = build_hub_embed(snap_before)
        assert "HubPlayer" in emb.title
        assert len(emb.fields) >= 4

        # 1-Click Collect All (Gold + Ready Farms) + auto-credit quests!
        res = await collect_all_hub_resources(db, catalog, uid, now=t1)
        assert res["collected_gold"] > 0
        assert res["habitats_collected"] >= 2
        assert res["harvested_food"] > 0
        assert res["farms_harvested"] == 1

        # Verify quest progress was credited automatically
        qst = await get_quest_hub_state(db, uid, now=t1)
        d_gold = next(q for q in qst["daily"] if q["quest_id"] == "d_collect_gold")
        d_food = next(q for q in qst["daily"] if q["quest_id"] == "d_harvest_food")
        assert d_gold["progress"] >= 2
        assert d_food["progress"] >= 1

        # Quest embed renders cleanly for all 4 tabs
        for tab in ("daily", "weekly", "pass", "streak"):
            q_emb = build_quest_embed("HubPlayer", qst, tab=tab)
            assert q_emb.title
    finally:
        await db.close()


def test_progression_cog_registers_hub_and_nhiemvu_commands():
    from bot.cogs.progression import ProgressionCog
    from bot.engine.quest_engine import ALL_QUESTS, DRAGON_PASS_TIERS, STREAK_REWARDS

    cmd_names = {c.name for c in ProgressionCog.__cog_app_commands__}
    assert "hub" in cmd_names
    assert "nhiemvu" in cmd_names

    # Economy guard: 0 Golden Nets, 0 Breed Stones, and Phoenix Perk strictly Tier 15 only
    for s in STREAK_REWARDS:
        assert s.golden_nets == 0 and s.breed_stones == 0 and s.perk_type != "phoenix"
    for q in ALL_QUESTS:
        assert q.golden_nets == 0 and q.breed_stones == 0 and q.perk_type != "phoenix"
    phoenix_tiers = [t.tier for t in DRAGON_PASS_TIERS if t.perk_type == "phoenix"]
    assert phoenix_tiers == [15]
    assert all(t.golden_nets == 0 and t.breed_stones == 0 for t in DRAGON_PASS_TIERS)
