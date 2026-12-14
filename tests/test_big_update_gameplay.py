from __future__ import annotations

import random
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.abyss_engine import (
    ABYSS_DAILY_ATTEMPTS,
    ABYSS_REFILL_GEMS,
    claim_abyss_weekly_reward,
    consume_abyss_attempt,
    fight_abyss_floor_auto,
    get_abyss_snapshot,
    refill_abyss_attempts_with_gems,
    settle_abyss_floor_victory,
)
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import create_battle, settle_arena_match
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import ensure_player, get_balances
from bot.engine.elo_war_engine import (
    buy_arena_shop_item,
    claim_daily_elo_tribute,
    get_elo_war_snapshot,
    get_guild_elo_dominance_bonus,
)
from bot.engine.empower_engine import recall_dragon
from bot.engine.market_engine import list_dragon_for_sale
from bot.engine.resonance_engine import (
    RESONANCE_ANCHOR_COUNT,
    RESONANCE_FREE_SLOTS,
    RESONANCE_REMOVE_COOLDOWN_SEC,
    RESONANCE_SLOT_GEM_COST,
    assign_resonance_slot,
    get_resonance_crystal_snapshot,
    remove_resonance_slot,
    unlock_resonance_slot,
)
from bot.engine.synergy_engine import evaluate_team_synergies
from bot.engine.tavern_engine import (
    TAVERN_MAX_REFRESHES,
    claim_tavern_bounty,
    get_tavern_snapshot,
    refresh_tavern_bounties,
    start_tavern_bounty,
)
from bot.engine.world_boss_engine import (
    attack_world_boss,
    claim_world_boss_clear_reward,
    claim_world_boss_milestone,
    compute_dynamic_boss_scaling,
    create_boss_raid_context,
    ensure_daily_world_boss,
    get_world_boss_snapshot,
    step_boss_raid_turn,
)
from web.app import app

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


@pytest.mark.asyncio
async def test_team_synergies_apply_genuinely_in_battle_engine():
    catalog = load_catalog(DATA_DIR, active_phase=1)
    rule = RULES_BY_ID["open_masters"]

    # Pick 3 Fire dragons -> Inferno 3 (+28% ATK & opening burn on enemy!)
    fire_sps = [sp for sp in catalog.dragons.values() if "FL" in sp.elements][:3]
    assert len(fire_sps) == 3
    team_fire = [{"species_id": sp.id, "level": 20, "stars": 0} for sp in fire_sps]
    syns = evaluate_team_synergies(catalog, team_fire)
    assert any(s.synergy_id == "inferno_3" for s in syns)

    # Pick Sea + Ice + 3rd dragon -> Frost Tide (18% opening shield & 12% DR)
    sea_sp = next(sp for sp in catalog.dragons.values() if "SE" in sp.elements and "FL" not in sp.elements)
    ice_sp = next(sp for sp in catalog.dragons.values() if "IC" in sp.elements and "FL" not in sp.elements and sp.id != sea_sp.id)
    third_sp = next(sp for sp in catalog.dragons.values() if sp.id not in (sea_sp.id, ice_sp.id) and "FL" not in sp.elements)
    team_frost = [
        {"species_id": sea_sp.id, "level": 20, "stars": 0},
        {"species_id": ice_sp.id, "level": 20, "stars": 0},
        {"species_id": third_sp.id, "level": 20, "stars": 0},
    ]

    st = create_battle(catalog, rule, "FireLord", team_fire, "FrostKing", team_frost)
    assert any(s["synergy_id"] == "inferno_3" for s in st.p1_synergies)
    assert any(s["synergy_id"] == "frost_tide" for s in st.p2_synergies)
    # Inferno 3 applied opening burn to FrostKing's active unit!
    assert "burn" in st.p2_team[0].statuses
    # Frost Tide applied opening 18% Max HP shield!
    assert st.p2_team[0].shield > 0
    # Underdog Rebellion triggers for 3 C/R/VR/E dragons
    low_sps = [sp for sp in catalog.dragons.values() if sp.rarity in ("C", "R")][:3]
    low_syns = evaluate_team_synergies(catalog, [{"species_id": sp.id, "level": 10} for sp in low_sps])
    assert any(s.synergy_id == "underdog_rebellion" for s in low_syns)


@pytest.mark.asyncio
async def test_resonance_crystal_9_anchors_3_free_20_gem_and_anti_exploit(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "res.db")
    t0 = 1_797_000_000
    try:
        await ensure_player(db, 1001, "ResHero", now=t0)
        await db.execute("UPDATE players SET gems = 100, gold = 500000 WHERE user_id = 1001")
        # Clear starter dragons and insert 11 dragons: Top 9 at levels 40..25 (9th is Lv.25), #10 and #11 at Lv.1
        await db.execute("DELETE FROM player_dragons WHERE user_id = 1001")
        uids: list[str] = []
        levels = [40, 38, 36, 35, 34, 32, 30, 28, 25, 1, 1]
        for idx, lv in enumerate(levels):
            duid = f"dr_{idx}"
            uids.append(duid)
            await db.execute(
                "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, status, created_at) VALUES (?, 1001, '001', ?, 0, 'IDLE', ?)",
                (duid, lv, t0 + idx),
            )
        await db.commit()

        snap = await get_resonance_crystal_snapshot(db, catalog, 1001, now=t0)
        assert snap["anchor_count"] == RESONANCE_ANCHOR_COUNT == 9
        assert snap["crystal_level"] == 25  # 9th highest dragon!
        assert snap["free_slots"] == RESONANCE_FREE_SLOTS == 3
        assert snap["unlocked_slots"] == 3
        assert snap["next_slot_gem_cost"] == RESONANCE_SLOT_GEM_COST == 50

        # Cannot assign a Top-9 Anchor dragon into a resonance slot
        with pytest.raises(ValueError, match="Top 9"):
            await assign_resonance_slot(db, catalog, 1001, 1, uids[0], now=t0)

        # Cannot assign into locked slot #4 before unlocking
        with pytest.raises(ValueError, match="chưa mở khóa"):
            await assign_resonance_slot(db, catalog, 1001, 4, uids[9], now=t0)

        # Unlock slot #4 for 50 Gems
        ul = await unlock_resonance_slot(db, 1001, now=t0)
        assert ul["unlocked_slots"] == 4
        assert ul["gems_spent"] == 50
        assert (await get_balances(db, 1001))["gems"] == 50

        # Assign Lv.1 Common (C) dragon #10 into Free Slot #1 -> TRANSCENDS C's Lv.20 feeding cap to full Crystal Lv.25 in combat, while DB raw level stays 1!
        await assign_resonance_slot(db, catalog, 1001, 1, uids[9], now=t0)
        dragons = await list_player_dragons(db, catalog, 1001)
        d10 = next(d for d in dragons if d["dragon_uid"] == uids[9])
        assert d10["is_resonant"] is True
        assert d10["own_level"] == 1
        assert d10["level_cap"] == 20
        assert d10["effective_level"] == 25
        assert d10["level"] == 25

        # Anti-exploit: Recalling the Lv.1 resonant dragon MUST yield Lv.1 orbs (40), NOT Lv.25 orbs (80)!
        rec = await recall_dragon(db, catalog, 1001, uids[9], now=t0 + 5)
        assert rec["orbs_gained"] == 40

        # Remove cooldown test on slot #2 with dragon #11
        await assign_resonance_slot(db, catalog, 1001, 2, uids[10], now=t0 + 10)
        await remove_resonance_slot(db, 1001, 2, now=t0 + 20)
        # Immediate re-assign blocked by 6h cooldown
        with pytest.raises(ValueError, match="đang hồi năng lượng"):
            await assign_resonance_slot(db, catalog, 1001, 2, uids[10], now=t0 + 30)
        # After 6h cooldown expires, re-assign succeeds!
        await assign_resonance_slot(db, catalog, 1001, 2, uids[10], now=t0 + 20 + RESONANCE_REMOVE_COOLDOWN_SEC + 1)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_elo_war_guild_dominance_bounty_revenge_tribute_and_shop(tmp_path: Path):
    db = await open_db(tmp_path / "elo.db")
    t0 = 1_797_010_000
    try:
        await ensure_player(db, 2001, "FireWarrior", now=t0)
        await ensure_player(db, 2002, "FrostKing", now=t0)
        await db.execute("UPDATE players SET arena_elo = 1600 WHERE user_id = 2001")
        await db.execute("UPDATE players SET arena_elo = 2100 WHERE user_id = 2002")
        from bot.engine.alliance_engine import ensure_alliances_and_cycle
        await ensure_alliances_and_cycle(db, now=t0)
        await db.execute("INSERT INTO alliance_members (user_id, alliance_id, joined_at) VALUES (2001, 'solar_vanguard', ?)", (t0,))
        await db.execute("INSERT INTO alliance_members (user_id, alliance_id, joined_at) VALUES (2002, 'frost_legion', ?)", (t0,))
        await db.commit()

        # Frost Legion leads total ELO (2100 > 1600) -> gets Dominance Buff!
        dom_frost = await get_guild_elo_dominance_bonus(db, 2002)
        dom_fire = await get_guild_elo_dominance_bonus(db, 2001)
        assert dom_frost["has_buff"] is True and dom_frost["boss_dmg_mult"] == 1.10
        assert dom_fire["has_buff"] is False and dom_fire["boss_dmg_mult"] == 1.0

        # FrostKing beats FireWarrior first (creates Revenge window for FireWarrior)
        await settle_arena_match(db, "m_first", "2026-W50", "open_masters", 2002, 2001, 1, {}, now=t0)

        # FireWarrior beats higher-ELO Enemy-Guild FrostKing -> Bounty (+40% ELO + 15 coins) + Enemy (+10) + Base (+5) + Revenge (+10) = +40 Arena Coins!
        res = await settle_arena_match(db, "m_bounty", "2026-W50", "open_masters", 2001, 2002, 1, {}, now=t0 + 60)
        assert res["enemy_guild_hit"] is True
        assert res["bounty_triggered"] is True
        assert res["revenge_triggered"] is True
        assert res["arena_coins_reward"] == 40

        # Daily ELO Tribute claimable once/day
        trib = await claim_daily_elo_tribute(db, 2001, now=t0 + 100)
        assert trib["coins_gained"] > 0 and trib["gold_gained"] > 0
        with pytest.raises(ValueError, match="đã nhận Cống Phẩm"):
            await claim_daily_elo_tribute(db, 2001, now=t0 + 120)

        # Arena Shop respects rebalanced prices & weekly limits (perk_phoenix=750 & 1/wk, perk_damage=550 & 2/wk)
        await db.execute("UPDATE players SET arena_coins = 3000 WHERE user_id = 2001")
        await db.commit()
        b1 = await buy_arena_shop_item(db, 2001, "perk_phoenix", now=t0 + 150)
        assert b1["bought_this_week"] == 1 and b1["cost_coins"] == 750
        with pytest.raises(ValueError, match="tối đa"):
            await buy_arena_shop_item(db, 2001, "perk_phoenix", now=t0 + 160)
        d1 = await buy_arena_shop_item(db, 2001, "perk_damage", now=t0 + 165)
        assert d1["bought_this_week"] == 1 and d1["cost_coins"] == 550
        d2 = await buy_arena_shop_item(db, 2001, "perk_damage", now=t0 + 170)
        assert d2["bought_this_week"] == 2
        with pytest.raises(ValueError, match="tối đa"):
            await buy_arena_shop_item(db, 2001, "perk_damage", now=t0 + 175)

        ew_snap = await get_elo_war_snapshot(db, 2001, now=t0 + 200)
        assert ew_snap["tribute"]["claimed_today"] is True
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_world_boss_multibar_endless_break_gauge_and_milestones(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "wb_v2.db")
    t0 = 1_797_020_000
    try:
        for uid, name in ((3001, "WhaleA"), (3002, "LatePlayerB")):
            await ensure_player(db, uid, name, now=t0)
        # Give WhaleA & LatePlayerB Rank 55 + Tempering + Lv.50 Heroics so scaling exceeds the old 2.5M cap!
        await db.execute("UPDATE player_dragons SET species_id = '056', level = 50, stars = 5")
        cur = await db.execute("SELECT dragon_uid FROM player_dragons WHERE user_id = 3001")
        for r in await cur.fetchall():
            await db.execute("INSERT INTO dragon_ranks (dragon_uid, kills, unlocked_tier, updated_at) VALUES (?, 50000, 11, ?)", (r["dragon_uid"], t0))
            await db.execute("INSERT INTO dragon_tempering (dragon_uid, hp_lv, atk_lv, spd_lv, crit_lv, updated_at) VALUES (?, 30, 30, 20, 20, ?)", (r["dragon_uid"], t0))
        await db.commit()

        boss_lv, bar_hp = await compute_dynamic_boss_scaling(db, catalog)
        assert boss_lv == 50
        assert bar_hp > 2_500_000, f"Expected endgame Boss scaling > 2.5M, got {bar_hp}"

        boss = await ensure_daily_world_boss(db, catalog, now=t0)
        boss_id = int(boss["boss_id"])
        # Set current_hp low to test Multi-Bar rollover cleanly
        await db.execute("UPDATE world_bosses SET current_hp = 5000 WHERE boss_id = ?", (boss_id,))
        await db.commit()

        team = [
            {"species_id": "056", "level": 50, "stars": 5},
            {"species_id": "049", "level": 50, "stars": 5},
            {"species_id": "052", "level": 50, "stars": 5},
        ]
        # Test Break Gauge interactive step
        ctx = create_boss_raid_context(catalog, "WhaleA", team, boss)
        assert ctx["break_gauge"] == 4
        while not ctx["finished"]:
            step_boss_raid_turn(catalog, ctx, {"type": "skill", "skill_id": ctx["state"].active_unit(1).unlocked_skills()[0]}, random.Random(7))
        assert ctx["breaks_triggered"] >= 1, "Expected at least 1 Break Gauge trigger during 8-turn raid"

        # WhaleA breaks Bar #1 -> Boss stays ACTIVE on Bar #2+ so LatePlayerB is NEVER locked out!
        r1 = await attack_world_boss(db, catalog, 3001, "WhaleA", team, now=t0, rng=random.Random(10))
        assert r1["bars_broken_this_hit"] >= 1
        assert r1["current_bar"] >= 2
        assert r1["hp_after"] > 0

        # LatePlayerB can STILL attack the Boss cleanly!
        r2 = await attack_world_boss(db, catalog, 3002, "LatePlayerB", team, now=t0 + 5, rng=random.Random(11))
        assert r2["damage_dealt"] > 0

        # Co-op Clear Reward unlocked once Bar #1 is broken
        cl = await claim_world_boss_clear_reward(db, catalog, 3001, now=t0 + 20)
        assert cl["orbs_reward"] > 0

        # Server Bar Milestone #1 claimable once & idempotent
        ms1 = await claim_world_boss_milestone(db, catalog, 3001, "srv_bar_1", now=t0 + 25)
        assert ms1["joker_qty"] == 5
        with pytest.raises(ValueError, match="đã nhận"):
            await claim_world_boss_milestone(db, catalog, 3001, "srv_bar_1", now=t0 + 30)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_tavern_bounty_anti_exploit_locks_and_refresh_cap(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "tavern.db")
    t0 = 1_797_030_000
    try:
        await ensure_player(db, 4001, "TavernBoss", now=t0)
        await db.execute("UPDATE players SET gems = 200, gold = 500000 WHERE user_id = 4001")
        # Give plenty of Heroic dragons across elements
        duids = []
        for idx, sid in enumerate(("049", "050", "051", "052", "053", "054", "055", "056")):
            duid = f"td_{idx}"
            duids.append(duid)
            await db.execute(
                "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, status, created_at) VALUES (?, 4001, ?, 30, 1, 'IDLE', ?)",
                (duid, sid, t0 + idx),
            )
        await db.commit()

        snap = await get_tavern_snapshot(db, catalog, 4001, now=t0)
        assert len(snap["bounties"]) == 5

        # Refresh cap: 1 free + 4 paid = 5 max/day; 6th rejected!
        for i in range(TAVERN_MAX_REFRESHES):
            rr = await refresh_tavern_bounties(db, 4001, now=t0 + i, rng=random.Random(100 + i))
            assert rr["gems_spent"] == (0 if i == 0 else 10)
        with pytest.raises(ValueError, match="dùng hết"):
            await refresh_tavern_bounties(db, 4001, now=t0 + 20)

        # Pick first OPEN bounty and select matching dragons
        snap2 = await get_tavern_snapshot(db, catalog, 4001, now=t0 + 30)
        b = snap2["bounties"][0]
        req_el = b["req_element"]["code"] if b["req_element"] else None
        chosen = []
        if req_el:
            for d in snap2["idle_dragons"]:
                if req_el in d["elements"]:
                    chosen.append(d["dragon_uid"])
                    break
        for d in snap2["idle_dragons"]:
            if len(chosen) >= b["req_count"]:
                break
            if d["dragon_uid"] not in chosen:
                chosen.append(d["dragon_uid"])

        # Duplicate dragon rejected
        if b["req_count"] >= 2:
            with pytest.raises(ValueError, match="trùng"):
                await start_tavern_bounty(db, catalog, 4001, b["bounty_id"], [chosen[0]] * b["req_count"], now=t0 + 35)

        started = await start_tavern_bounty(db, catalog, 4001, b["bounty_id"], chosen, now=t0 + 40)
        assert started["finish_at"] == t0 + 40 + b["duration_sec"]

        # Assigned dragon is locked on RUNNING bounty -> CANNOT be sold on Market, Recalled, or double-assigned!
        with pytest.raises(ValueError, match="Ủy Thác"):
            await list_dragon_for_sale(db, catalog, 4001, chosen[0], "gold", 50000, now=t0 + 50)
        with pytest.raises(ValueError, match="Ủy Thác"):
            await recall_dragon(db, catalog, 4001, chosen[0], now=t0 + 50)

        # Early claim blocked
        with pytest.raises(ValueError, match="Chưa hoàn thành"):
            await claim_tavern_bounty(db, 4001, b["bounty_id"], now=started["finish_at"] - 10)

        # On-time claim succeeds with STRICT 0 GEMS, unlocks dragons for next bounty, double-claim blocked!
        claimed = await claim_tavern_bounty(db, 4001, b["bounty_id"], now=started["finish_at"] + 1)
        assert claimed["reward"]["gold"] > 0
        assert claimed["reward"]["gems"] == 0
        with pytest.raises(ValueError, match="đã nhận thưởng"):
            await claim_tavern_bounty(db, 4001, b["bounty_id"], now=started["finish_at"] + 5)

        from bot.engine.tavern_engine import is_dragon_on_bounty
        assert await is_dragon_on_bounty(db, chosen[0]) is False
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_eternal_abyss_4_layer_anti_exploit(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "abyss.db")
    t0 = 1_797_040_000
    try:
        await ensure_player(db, 5001, "AbyssClimber", now=t0)
        strong_team = [
            {"species_id": "056", "level": 40, "stars": 3},
            {"species_id": "049", "level": 40, "stars": 3},
            {"species_id": "052", "level": 40, "stars": 3},
        ]

        # Layer 1: Cannot skip to Floor 2 before Floor 1
        with pytest.raises(ValueError, match="Tầng #1"):
            await consume_abyss_attempt(db, 5001, expected_floor=2, now=t0)

        # Beat Floor 1 cleanly
        f1 = await fight_abyss_floor_auto(db, catalog, 5001, "AbyssClimber", strong_team, expected_floor=1, now=t0, rng=random.Random(1))
        assert f1["won"] is True
        assert f1["settled"]["already_cleared"] is False
        assert f1["settled"]["reward"]["gold"] > 0

        # Layer 1b: Cannot replay Floor 1 for farming!
        with pytest.raises(ValueError, match="Tầng #2"):
            await consume_abyss_attempt(db, 5001, expected_floor=1, now=t0 + 5)

        # Layer 3: Double first-clear settlement on Floor 1 returns already_cleared=True with 0 duplicate payout
        bal_before = await get_balances(db, 5001)
        dup = await settle_abyss_floor_victory(db, 5001, 1, now=t0 + 10)
        assert dup["already_cleared"] is True
        assert (await get_balances(db, 5001))["gold"] == bal_before["gold"]

        # Layer 2: Exhaust remaining daily attempts (5/day) -> 6th rejected!
        for step in range(2, ABYSS_DAILY_ATTEMPTS + 1):
            await fight_abyss_floor_auto(db, catalog, 5001, "AbyssClimber", strong_team, expected_floor=step, now=t0 + step * 5, rng=random.Random(step))
        with pytest.raises(ValueError, match="dùng hết"):
            await consume_abyss_attempt(db, 5001, now=t0 + 200)

        # Gem Refill: spends 25 Gems -> restores 5/5 attempts, and blocks refill when already full!
        await db.execute("UPDATE players SET gems = 60 WHERE user_id = 5001")
        await db.commit()
        rf = await refill_abyss_attempts_with_gems(db, 5001, now=t0 + 210)
        assert rf["gems_spent"] == ABYSS_REFILL_GEMS == 25
        assert rf["attempts_left"] == ABYSS_DAILY_ATTEMPTS == 5
        assert rf["new_gems_balance"] == 35
        with pytest.raises(ValueError, match="đã đầy"):
            await refill_abyss_attempts_with_gems(db, 5001, now=t0 + 215)

        # Layer 4: Weekly reward claimable once per week
        wk = await claim_abyss_weekly_reward(db, 5001, now=t0 + 250)
        assert wk["floor_snapshot"] >= 1 and wk["reward"]["gold"] > 0
        with pytest.raises(ValueError, match="đã nhận thưởng tuần"):
            await claim_abyss_weekly_reward(db, 5001, now=t0 + 260)

        snap = await get_abyss_snapshot(db, catalog, 5001, now=t0 + 300)
        assert snap["highest_floor"] >= 1
        assert snap["attempts_left"] == ABYSS_DAILY_ATTEMPTS
        assert snap["weekly_claimed"] is True
    finally:
        await db.close()


def test_big_update_web_api_endpoints_e2e(tmp_path: Path):
    """End-to-end FastAPI TestClient check across all new Big Update HTTP endpoints."""
    import asyncio
    from bot.engine.alliance_engine import ensure_alliances_and_cycle
    from web.security import PLAYER_COOKIE, PLAYER_CSRF_COOKIE, dumps_player_session

    db_path = tmp_path / "web_big.db"

    async def _seed():
        db = await open_db(db_path)
        t0 = 1_797_050_000
        try:
            await ensure_alliances_and_cycle(db, now=t0)
            await ensure_player(db, 9001, "WebHero", now=t0)
            await db.execute("UPDATE players SET gems = 200, gold = 500000, arena_elo = 1800, arena_coins = 200 WHERE user_id = 9001")
            await db.execute("INSERT INTO alliance_members (user_id, alliance_id, joined_at) VALUES (9001, 'solar_vanguard', ?)", (t0,))
            for i in range(10):
                await db.execute(
                    "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, status, created_at) VALUES (?, 9001, ?, ?, 1, 'IDLE', ?)",
                    (f"wh_{i}", "049" if i < 5 else "050", 30 - i * 2 if i < 9 else 1, t0 + i),
                )
            await db.commit()
        finally:
            await db.close()

    asyncio.run(_seed())
    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        sess_val, csrf_val, _ = dumps_player_session(9001)
        client.cookies.set(PLAYER_COOKIE, sess_val)
        client.cookies.set(PLAYER_CSRF_COOKIE, csrf_val)
        hdrs = {"X-CSRF-Token": csrf_val, "Origin": "http://testserver"}

        # 1. ELO War + Tribute + Shop
        r_ew = client.get("/api/portal/me/elo_war").json()
        assert r_ew["ok"] is True and r_ew["elo_war"]["tier"]["tier_id"] == "platinum"
        r_tr = client.post("/api/portal/me/elo_war/claim_tribute", headers=hdrs).json()
        assert r_tr["ok"] is True
        r_sh = client.post("/api/portal/me/elo_war/shop/buy", json={"item_id": "gold_crate"}, headers=hdrs).json()
        assert r_sh["ok"] is True

        # 2. Resonance Crystal 9-anchor + Unlock 20 Gems + Assign
        r_rc = client.get("/api/portal/me/resonance").json()
        assert r_rc["ok"] is True and r_rc["resonance"]["anchor_count"] == 9 and r_rc["resonance"]["free_slots"] == 3
        r_ul = client.post("/api/portal/me/resonance/unlock", headers=hdrs).json()
        assert r_ul["ok"] is True and r_ul["result"]["unlocked_slots"] == 4
        r_as = client.post("/api/portal/me/resonance/assign", json={"slot_index": 1, "dragon_uid": "wh_9"}, headers=hdrs).json()
        assert r_as["ok"] is True

        # 3. Interactive Boss Break-Gauge TCG Card Duel -> Auto Finish -> Atomic Commit
        r_bs = client.post("/api/portal/me/boss/card_battle/start", headers=hdrs).json()
        assert r_bs["ok"] is True and r_bs["board"]["break_max"] == 4
        sid = r_bs["board"]["session_id"]
        r_ba = client.post("/api/portal/me/boss/card_battle/act", json={"session_id": sid, "type": "auto_finish"}, headers=hdrs).json()
        assert r_ba["ok"] is True and r_ba["board"]["finished"] is True and r_ba["settlement"]["damage_dealt"] > 0

        # 4. Tavern Snapshot + Free Refresh
        r_tv = client.get("/api/portal/me/tavern").json()
        assert r_tv["ok"] is True and len(r_tv["tavern"]["bounties"]) == 5
        r_trf = client.post("/api/portal/me/tavern/refresh", headers=hdrs).json()
        assert r_trf["ok"] is True and r_trf["result"]["gems_spent"] == 0

        # 5. Eternal Abyss Interactive Card Duel Floor 1 -> Auto Finish -> Weekly Claim
        r_ab = client.get("/api/portal/me/abyss").json()
        assert r_ab["ok"] is True and r_ab["abyss"]["next_floor"] == 1
        r_as1 = client.post("/api/portal/me/abyss/card_battle/start", json={"floor_no": 1}, headers=hdrs).json()
        assert r_as1["ok"] is True
        ab_sid = r_as1["board"]["session_id"]
        r_aa1 = client.post("/api/portal/me/abyss/card_battle/act", json={"session_id": ab_sid, "type": "auto_finish"}, headers=hdrs).json()
        assert r_aa1["ok"] is True and r_aa1["board"]["finished"] is True
        r_rf = client.post("/api/portal/me/abyss/refill", headers=hdrs).json()
        assert r_rf["ok"] is True and r_rf["result"]["gems_spent"] == 25 and r_rf["result"]["attempts_left"] == 5
        r_wk = client.post("/api/portal/me/abyss/claim_weekly", headers=hdrs).json()
        assert r_wk["ok"] is True

        # 6. Player profile guild name uses real name Hỏa Diệm Hội!
        r_prof = client.get("/api/portal/player/9001/profile").json()
        assert r_prof["ok"] is True and r_prof["profile"]["alliance"]["name_vi"] == "Hỏa Diệm Hội"
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db


@pytest.mark.asyncio
async def test_rarity_level_caps_and_limit_break_l_plus_only(tmp_path: Path):
    """Verify rarity level caps (C=20, R=25, VR=30, E=35, L=40->50, M=45->55, H=50->60) & L+ only Limit Break."""
    from bot.engine.dragon_engine import feed_dragon
    from bot.engine.endgame_engine import get_level_break_status, limit_break_dragon

    catalog = load_catalog(DATA_DIR, active_phase=4)
    db = await open_db(tmp_path / "rar_caps.db")
    t0 = 1_797_060_000
    try:
        await ensure_player(db, 6001, "RarityMaster", now=t0)
        await db.execute("UPDATE players SET gold = 50000000, food = 50000000 WHERE user_id = 6001")
        await db.execute("DELETE FROM player_dragons WHERE user_id = 6001")

        # Pick 1 species per rarity
        sp_by_rar = {}
        for rar in ("C", "R", "VR", "E", "L", "M", "H"):
            sp_by_rar[rar] = next(sp.id for sp in catalog.dragons.values() if sp.rarity == rar)

        expected_base = {"C": 20, "R": 25, "VR": 30, "E": 35, "L": 40, "M": 45, "H": 50}
        for idx, (rar, cap) in enumerate(expected_base.items()):
            await db.execute(
                "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, level_cap, stars, status, created_at) VALUES (?, 6001, ?, ?, 40, 4, 'IDLE', ?)",
                (f"rc_{rar}", sp_by_rar[rar], cap - 1, t0 + idx),
            )
        await db.commit()

        # Feed each rarity +5 -> clamps cleanly to its exact base cap, then rejects further feeding!
        for rar, cap in expected_base.items():
            f_res = await feed_dragon(db, catalog, 6001, f"rc_{rar}", levels=5, now=t0 + 10)
            assert f_res["new_level"] == cap
            with pytest.raises(ValueError):
                await feed_dragon(db, catalog, 6001, f"rc_{rar}", levels=1, now=t0 + 15)

        # C, R, VR, E are strictly BLOCKED from Limit Break!
        for rar in ("C", "R", "VR", "E"):
            st = get_level_break_status(expected_base[rar], 40, 4, rarity=rar)
            assert st["eligible_rarity"] is False and st["can_break"] is False
            with pytest.raises(ValueError, match="bậc L trở lên"):
                await limit_break_dragon(db, catalog, 6001, f"rc_{rar}", now=t0 + 20)

        # L (40->45->50), M (45->50->55), H (50->55->60) ALL Limit Break & feed up to max!
        for rar, (cap1, cap2) in (("L", (45, 50)), ("M", (50, 55)), ("H", (55, 60))):
            lb1 = await limit_break_dragon(db, catalog, 6001, f"rc_{rar}", now=t0 + 30)
            assert lb1["new_level_cap"] == cap1
            f1 = await feed_dragon(db, catalog, 6001, f"rc_{rar}", levels=5, now=t0 + 35)
            assert f1["new_level"] == cap1
            lb2 = await limit_break_dragon(db, catalog, 6001, f"rc_{rar}", now=t0 + 40)
            assert lb2["new_level_cap"] == cap2
            f2 = await feed_dragon(db, catalog, 6001, f"rc_{rar}", levels=5, now=t0 + 45)
            assert f2["new_level"] == cap2
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_resonance_dragon_unlocks_skills_and_trade_locked_recall_blocked(tmp_path: Path):
    """
    Regression tests for two production fixes:
    1) Dragons placed in Resonance Crystal unlock Lv.10 & Lv.25 skills according to their resonated level
       across Web inspect modal, skill swap, skill training, and combat.
    2) Trade-locked dragons (trade_count >= 1) CANNOT be recalled/dismantled into tradable Orbs even at Lv.10+
       via either Discord (`recall_dragon`) or Web (`/api/portal/me/dragons/{uid}/recall`).
    """
    from fastapi.testclient import TestClient

    from bot.engine.arena_rules import RULES_BY_ID
    from bot.engine.battle_engine import build_combat_unit
    from bot.engine.dragon_engine import list_player_dragons
    from bot.engine.empower_engine import get_player_orbs
    from bot.engine.skill_engine import list_available_swap_skills, start_skill_training, swap_dragon_skill
    from web.app import app
    from web.security import PLAYER_COOKIE, PLAYER_CSRF_COOKIE, dumps_player_session

    catalog = load_catalog(DATA_DIR, active_phase=4)
    db_path = tmp_path / "res_skill_and_lock_recall.db"
    db = await open_db(db_path)
    uid = 7001
    t0 = 1_797_070_000
    try:
        await ensure_player(db, uid, "ResonanceTester", now=t0)
        await db.execute("UPDATE players SET gold = 5000000, food = 5000000 WHERE user_id = ?", (uid,))
        await db.execute("DELETE FROM player_dragons WHERE user_id = ?", (uid,))

        # 9 Lv.30 anchors -> crystal_level = 30
        for i in range(9):
            await db.execute(
                "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, status, trade_count, created_at) VALUES (?, ?, '001', 30, 0, 'IDLE', 0, ?)",
                (f"anc_{i}", uid, t0 + i),
            )
        # Resonated Lv.1 dragon (#056)
        await db.execute(
            "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, status, trade_count, created_at) VALUES ('res_baby', ?, '056', 1, 0, 'IDLE', 0, ?)",
            (uid, t0 + 20),
        )
        # Trade-locked Lv.10 dragon (campaign / donate / market-bought)
        await db.execute(
            "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, status, trade_count, created_at) VALUES ('locked_lv10', ?, '049', 10, 0, 'IDLE', 1, ?)",
            (uid, t0 + 21),
        )
        # Normal unlocked Lv.10 dragon
        await db.execute(
            "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, status, trade_count, created_at) VALUES ('open_lv10', ?, '049', 10, 0, 'IDLE', 0, ?)",
            (uid, t0 + 22),
        )
        await db.commit()

        # Assign Lv.1 dragon to Resonance Slot #1 -> effective Lv.30
        asg = await assign_resonance_slot(db, catalog, uid, 1, "res_baby", now=t0 + 30)
        assert asg["crystal_level"] == 30

        # 1A. Combat unit unlocks all 4 skills at resonated Lv.30
        dragons = await list_player_dragons(db, catalog, uid)
        rb = next(d for d in dragons if d["dragon_uid"] == "res_baby")
        assert rb["own_level"] == 1 and rb["level"] == 30 and rb["is_resonant"] is True
        unit = build_combat_unit(catalog, RULES_BY_ID["open_masters"], rb)
        assert len(unit.unlocked_skills()) == 4

        # 1B. Skill Swap on Slot #2 (req Lv.10) succeeds on resonated Lv.1 dragon!
        sw_opts = list_available_swap_skills(catalog, "056", rb["skills"], 2)
        assert sw_opts, "Expected swap options for slot #2"
        sw_res = await swap_dragon_skill(db, catalog, uid, "res_baby", 2, sw_opts[0]["skill_id"], now=t0 + 40)
        assert sw_res["new_skill_id"] == sw_opts[0]["skill_id"]

        # 1C. Skill Training on Slot #3 (req Lv.25) succeeds on resonated Lv.1 dragon!
        tr_res = await start_skill_training(db, catalog, uid, "res_baby", 3, now=t0 + 50)
        assert tr_res["slot_index"] == 3 and tr_res["target_level"] == 2

        # 2A. Recall blocked on trade-locked Lv.10 dragon (anti-exploit!)
        with pytest.raises(ValueError, match="Khóa Giao Dịch"):
            await recall_dragon(db, catalog, uid, "locked_lv10", now=t0 + 60)
        assert (await get_player_orbs(db, uid)).get("049", 0) == 0
    finally:
        await db.close()

    # End-to-end Web Portal verification
    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        sess_val, csrf_val, _ = dumps_player_session(uid)
        client.cookies.set(PLAYER_COOKIE, sess_val)
        client.cookies.set(PLAYER_CSRF_COOKIE, csrf_val)
        hdrs = {"Origin": "http://testserver", "X-CSRF-Token": csrf_val}

        # 1D. Web Dragon Armory inspect shows resonated Lv.30 and ALL 4 skills unlocked!
        insp = client.get("/api/portal/me/dragons/res_baby/inspect").json()
        assert insp["ok"] is True
        assert insp["dragon"]["level"] == 30
        assert insp["dragon"]["own_level"] == 1
        assert insp["dragon"]["is_resonant"] is True
        assert all(s["unlocked"] is True for s in insp["skills"])

        # 1E. Web dragons_full shows recall_orbs based on own_level (40 for Lv.1, NOT 100 for Lv.30) and trade_locked flag
        full = client.get("/api/portal/me/dragons_full").json()
        assert full["ok"] is True
        by_uid = {d["dragon_uid"]: d for d in full["dragons"]}
        assert by_uid["res_baby"]["recall_orbs"] == 40
        assert by_uid["locked_lv10"]["trade_locked"] is True

        # 2C. Web POST recall on trade-locked Lv.10 dragon returns 400 error
        r_lock = client.post("/api/portal/me/dragons/locked_lv10/recall", headers=hdrs)
        assert r_lock.status_code == 400
        assert r_lock.json()["ok"] is False and "Khóa Giao Dịch" in r_lock.json()["error"]

        # 2D. Web POST recall on normal unlocked Lv.10 dragon succeeds (+60 orbs)
        r_ok = client.post("/api/portal/me/dragons/open_lv10/recall", headers=hdrs)
        assert r_ok.status_code == 200
        assert r_ok.json()["ok"] is True and r_ok.json()["orbs_gained"] == 60
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db

