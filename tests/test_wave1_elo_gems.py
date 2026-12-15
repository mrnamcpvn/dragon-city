from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.alliance_engine import ensure_alliances_and_cycle
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import build_combat_unit, settle_arena_match
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import awaken_dragon_shiny, list_player_dragons
from bot.engine.economy import ensure_player
from bot.engine.elo_war_engine import get_elo_production_modifier
from bot.engine.island_engine import collect_all_gold, harvest_ready_farms, plant_crop
from bot.engine.resonance_engine import (
    assign_resonance_slot,
    clear_resonance_slot_cooldown,
    remove_resonance_slot,
)
from bot.engine.skill_engine import (
    claim_skill_training,
    get_active_trainings,
    speedup_skill_training,
    start_skill_training,
    unlock_second_training_slot,
)
from bot.engine.world_boss_engine import buy_world_boss_attempt, get_world_boss_snapshot
from web.app import app

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.mark.asyncio
async def test_elo_rebalance_rules_and_defense_coin_daily_cap(tmp_path: Path):
    db = await open_db(tmp_path / "elo_rebal.db")
    t0 = 1_797_300_000  # 2026-12-14 VN morning
    try:
        await ensure_alliances_and_cycle(db, now=t0)
        await ensure_player(db, 1001, "LowAttacker", now=t0)
        await ensure_player(db, 1002, "HighDefender", now=t0)
        await ensure_player(db, 1003, "MidEnemy", now=t0)

        await db.execute("INSERT INTO alliance_members (user_id, alliance_id, joined_at) VALUES (1001, 'solar_vanguard', ?)", (t0,))
        await db.execute("INSERT INTO alliance_members (user_id, alliance_id, joined_at) VALUES (1002, 'frost_legion', ?)", (t0,))
        await db.execute("INSERT INTO alliance_members (user_id, alliance_id, joined_at) VALUES (1003, 'frost_legion', ?)", (t0,))

        # Case A: Diff = 100 (< 150) -> Enemy Guild hit (+10 + 5 = 15 coins), NO Bounty!
        await db.execute("UPDATE players SET arena_elo = 1000 WHERE user_id = 1001")
        await db.execute("UPDATE players SET arena_elo = 1100 WHERE user_id = 1003")
        await db.commit()
        r_no_bounty = await settle_arena_match(db, "m_nb", "2026-W51", "open_masters", 1001, 1003, 1, {}, now=t0)
        assert r_no_bounty["enemy_guild_hit"] is True
        assert r_no_bounty["bounty_triggered"] is False
        assert r_no_bounty["arena_coins_reward"] == 15

        # Case B: Low (1000) beats High (1800) -> Bounty (+15 coins, total 30 coins) WITHOUT x1.40 ELO swing;
        # Defender loss softened to 60% of gain capped at -16 ELO!
        await db.execute("UPDATE players SET arena_elo = 1000, arena_coins = 0 WHERE user_id = 1001")
        await db.execute("UPDATE players SET arena_elo = 1800, arena_coins = 0 WHERE user_id = 1002")
        await db.commit()
        r_upset = await settle_arena_match(db, "m_upset", "2026-W51", "open_masters", 1001, 1002, 1, {}, now=t0 + 10)
        assert r_upset["bounty_triggered"] is True
        assert r_upset["arena_coins_reward"] == 30  # 5 base + 10 enemy + 15 bounty (no x1.40 on ELO)
        gain_p1 = r_upset["p1_elo_after"] - 1000
        loss_p2 = 1800 - r_upset["p2_elo_after"]
        assert 20 <= gain_p1 <= 30  # raw calc_elo_change(1000, 1800) delta ~28, not 39!
        assert loss_p2 == min(16, round(gain_p1 * 0.60))
        assert loss_p2 <= 16

        # Case C: Low (1000) attacks High (1800) and LOSES -> Attacker loses >= 14 ELO, Defender gains >= 12 ELO + 10 Coins (max 5/day)
        await db.execute("UPDATE players SET arena_elo = 1000, arena_coins = 0 WHERE user_id = 1001")
        await db.execute("UPDATE players SET arena_elo = 1800, arena_coins = 0 WHERE user_id = 1002")
        await db.commit()

        for i in range(6):
            r_def = await settle_arena_match(
                db, f"m_def_{i}", "2026-W51", "open_masters", 1001, 1002, 2, {}, now=t0 + 100 + i
            )
            att_loss = r_def["p1_elo_before"] - r_def["p1_elo_after"]
            def_gain = r_def["p2_elo_after"] - r_def["p2_elo_before"]
            assert att_loss >= 14
            assert def_gain >= 12
            if i < 5:
                assert r_def["p2_arena_coins_reward"] == 10
            else:
                assert r_def["p2_arena_coins_reward"] == 0

        p2_cur = await db.execute("SELECT arena_coins FROM players WHERE user_id = 1002")
        assert int((await p2_cur.fetchone())["arena_coins"]) == 50
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_elo_production_tiers_gold_and_food(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "elo_prod.db")
    t0 = 1_797_300_000
    try:
        assert get_elo_production_modifier(3100)["pct_int"] == 10
        assert get_elo_production_modifier(2000)["pct_int"] == 5
        assert get_elo_production_modifier(1000)["pct_int"] == 0
        assert get_elo_production_modifier(450)["pct_int"] == -5
        assert get_elo_production_modifier(250)["pct_int"] == -10

        results_gold: dict[int, int] = {}
        results_food: dict[int, int] = {}
        for idx, elo_val in enumerate((1000, 2000, 3000, 400, 250), start=1):
            uid = 2000 + idx
            await ensure_player(db, uid, f"Elo_{elo_val}", now=t0)
            await db.execute("UPDATE players SET arena_elo = ?, gold = 100000 WHERE user_id = ?", (elo_val, uid))
            # Reset habitat last_collected_at to 60 minutes ago so accrued gold is deterministic
            await db.execute("UPDATE habitats SET last_collected_at = ? WHERE user_id = ?", (t0 - 3600, uid))
            await db.commit()

            g_res = await collect_all_gold(db, catalog, uid, now=t0)
            results_gold[elo_val] = g_res["collected_gold"]
            assert g_res["elo_prod_pct"] == get_elo_production_modifier(elo_val)["pct_int"]

            await plant_crop(db, uid, "berry_15m", slot_index=1, now=t0)
            f_res = await harvest_ready_farms(db, uid, now=t0 + 1000)
            results_food[elo_val] = f_res["food_gained"]
            assert f_res["elo_prod_pct"] == get_elo_production_modifier(elo_val)["pct_int"]

        base_g = results_gold[1000]
        assert results_gold[3000] == round(base_g * 1.10)
        assert results_gold[2000] == round(base_g * 1.05)
        assert results_gold[400] == round(base_g * 0.95)
        assert results_gold[250] == round(base_g * 0.90)

        # berry_15m yields 120 base food
        assert results_food[1000] == 120
        assert results_food[3000] == 132
        assert results_food[2000] == 126
        assert results_food[400] == 114
        assert results_food[250] == 108
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_shiny_awakening_and_3_gem_utilities(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "gems_util.db")
    t0 = 1_797_300_000
    try:
        await ensure_player(db, 3001, "GemSpender", now=t0)
        await db.execute("UPDATE players SET gems = 2000, gold = 500000 WHERE user_id = 3001")
        await db.execute(
            "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at) "
            "VALUES ('d_nat_shiny', 3001, '049', 25, 2, 1, 'IDLE', ?)",
            (t0,),
        )
        await db.commit()

        # 1. Shiny Awakening (150 Gems) works on both normal & natural Shiny, boosts HP & ATK by +5%
        dragons_before = await list_player_dragons(db, catalog, 3001)
        d0 = next(x for x in dragons_before if x["species_id"] == "001")
        d_nat = next(x for x in dragons_before if x["dragon_uid"] == "d_nat_shiny")
        hp_before, atk_before = d0["stats"]["hp"], d0["stats"]["atk"]
        nat_hp_before, nat_atk_before = d_nat["stats"]["hp"], d_nat["stats"]["atk"]

        aw1 = await awaken_dragon_shiny(db, catalog, 3001, d0["dragon_uid"], now=t0)
        assert aw1["gems_spent"] == 150 and aw1["was_already_shiny"] is False
        aw2 = await awaken_dragon_shiny(db, catalog, 3001, "d_nat_shiny", now=t0)
        assert aw2["gems_spent"] == 150 and aw2["was_already_shiny"] is True
        with pytest.raises(ValueError, match="Thức Tỉnh Shiny"):
            await awaken_dragon_shiny(db, catalog, 3001, d0["dragon_uid"], now=t0)

        dragons_after = await list_player_dragons(db, catalog, 3001)
        d0_after = next(x for x in dragons_after if x["dragon_uid"] == d0["dragon_uid"])
        d_nat_after = next(x for x in dragons_after if x["dragon_uid"] == "d_nat_shiny")
        assert d0_after["is_shiny"] is True and d0_after["shiny_awakened"] is True
        assert d0_after["stats"]["hp"] > hp_before and d0_after["stats"]["atk"] > atk_before
        assert d_nat_after["stats"]["hp"] > nat_hp_before and d_nat_after["stats"]["atk"] > nat_atk_before

        unit_normal = build_combat_unit(catalog, RULES_BY_ID["open_masters"], {**d_nat, "shiny_awakened": False})
        unit_aw = build_combat_unit(catalog, RULES_BY_ID["open_masters"], d_nat_after)
        assert unit_aw.max_hp > unit_normal.max_hp and unit_aw.atk > unit_normal.atk

        # 2. 2nd Skill Training Slot (250 Gems)
        d_other = next(x for x in dragons_after if x["species_id"] == "004")
        tr1 = await start_skill_training(db, catalog, 3001, d0["dragon_uid"], 0, now=t0)
        with pytest.raises(ValueError, match="250"):
            await start_skill_training(db, catalog, 3001, d_other["dragon_uid"], 0, now=t0)

        ul = await unlock_second_training_slot(db, 3001, now=t0)
        assert ul["gems_spent"] == 250 and ul["max_slots"] == 2
        # Same dragon cannot occupy 2 slots simultaneously
        with pytest.raises(ValueError, match="chiêu thức khác"):
            await start_skill_training(db, catalog, 3001, d0["dragon_uid"], 1, now=t0)
        # Different dragon cleanly uses slot #2!
        tr2 = await start_skill_training(db, catalog, 3001, d_other["dragon_uid"], 0, now=t0)
        active = await get_active_trainings(db, catalog, 3001, now=t0)
        assert len(active) == 2

        await speedup_skill_training(db, 3001, now=t0, training_id=tr2["training_id"])
        c2 = await claim_skill_training(db, catalog, 3001, now=t0, training_id=tr2["training_id"])
        assert c2["training_id"] == tr2["training_id"] and c2["new_level"] == 2
        assert len(await get_active_trainings(db, catalog, 3001, now=t0)) == 1
        await speedup_skill_training(db, 3001, now=t0, training_id=tr1["training_id"])
        c1 = await claim_skill_training(db, catalog, 3001, now=t0, training_id=tr1["training_id"])
        assert c1["training_id"] == tr1["training_id"] and c1["new_level"] == 2

        # 3. Buy extra World Boss attempts (40 Gems, max 2/day)
        snap0 = await get_world_boss_snapshot(db, catalog, 3001, now=t0)
        assert snap0["attacks_max"] == 3 and snap0["can_buy_attempt"] is True
        b1 = await buy_world_boss_attempt(db, catalog, 3001, now=t0)
        b2 = await buy_world_boss_attempt(db, catalog, 3001, now=t0 + 5)
        assert b1["attacks_max"] == 4 and b2["attacks_max"] == 5 and b2["extra_bought"] == 2
        with pytest.raises(ValueError, match="tối đa"):
            await buy_world_boss_attempt(db, catalog, 3001, now=t0 + 10)

        # 4. Clear Resonance 6h Cooldown (20 Gems)
        for i in range(10):
            await db.execute(
                "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, status, created_at) "
                "VALUES (?, 3001, '049', ?, 1, 'IDLE', ?)",
                (f"res_{i}", 35 - i if i < 9 else 1, t0 + i),
            )
        await db.commit()
        await assign_resonance_slot(db, catalog, 3001, 1, "res_9", now=t0)
        await remove_resonance_slot(db, 3001, 1, now=t0 + 10)
        with pytest.raises(ValueError, match="hồi năng lượng"):
            await assign_resonance_slot(db, catalog, 3001, 1, "res_9", now=t0 + 20)
        clr = await clear_resonance_slot_cooldown(db, 3001, 1, now=t0 + 20)
        assert clr["gems_spent"] == 20
        re_as = await assign_resonance_slot(db, catalog, 3001, 1, "res_9", now=t0 + 25)
        assert re_as["slot_index"] == 1
    finally:
        await db.close()


def test_wave1_web_api_e2e(tmp_path: Path):
    from web.security import PLAYER_COOKIE, PLAYER_CSRF_COOKIE, dumps_player_session

    db_path = tmp_path / "web_wave1.db"

    async def _seed():
        db = await open_db(db_path)
        t0 = 1_797_300_000
        try:
            await ensure_player(db, 9501, "Wave1Web", now=t0)
            await db.execute("UPDATE players SET gems = 1000, gold = 500000, arena_elo = 3050 WHERE user_id = 9501")
            for i in range(10):
                await db.execute(
                    "INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, status, created_at) "
                    "VALUES (?, 9501, '049', ?, 1, 'IDLE', ?)",
                    (f"w1_{i}", 35 - i if i < 9 else 1, t0 + i),
                )
            await db.commit()
        finally:
            await db.close()

    asyncio.run(_seed())
    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        sess_val, csrf_val, _ = dumps_player_session(9501)
        client.cookies.set(PLAYER_COOKIE, sess_val)
        client.cookies.set(PLAYER_CSRF_COOKIE, csrf_val)
        hdrs = {"X-CSRF-Token": csrf_val, "Origin": "http://testserver"}

        r_w = client.get("/api/portal/me/world").json()
        assert r_w["ok"] is True and r_w["player"]["elo_prod"]["pct_int"] == 10

        r_aw = client.post("/api/portal/me/dragons/w1_0/awaken_shiny", headers=hdrs).json()
        assert r_aw["ok"] is True and r_aw["gems_spent"] == 150

        r_ins = client.get("/api/portal/me/dragons/w1_0/inspect").json()
        assert r_ins["ok"] is True and r_ins["dragon"]["shiny_awakened"] is True

        r_ul = client.post("/api/portal/me/training/unlock_slot", headers=hdrs).json()
        assert r_ul["ok"] is True and r_ul["max_slots"] == 2

        r_wb = client.post("/api/portal/me/boss/buy_attempt", headers=hdrs).json()
        assert r_wb["ok"] is True and r_wb["result"]["attacks_max"] == 4

        assert client.post("/api/portal/me/resonance/assign", json={"slot_index": 1, "dragon_uid": "w1_9"}, headers=hdrs).json()["ok"] is True
        assert client.post("/api/portal/me/resonance/remove", json={"slot_index": 1}, headers=hdrs).json()["ok"] is True
        r_rcd = client.post("/api/portal/me/resonance/clear_cooldown", json={"slot_index": 1}, headers=hdrs).json()
        assert r_rcd["ok"] is True and r_rcd["result"]["gems_spent"] == 20
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db


@pytest.mark.asyncio
async def test_zero_elo_blocks_gold_and_food_harvest(tmp_path: Path):
    from bot.engine.hub_engine import collect_all_hub_resources
    from bot.engine.island_engine import FARM_CROPS
    from web.security import PLAYER_COOKIE, PLAYER_CSRF_COOKIE, dumps_player_session

    db_path = tmp_path / "zero_elo.db"
    db = await open_db(db_path)
    catalog = load_catalog(DATA_DIR)
    t0 = 1_797_300_000
    uid = 9601
    try:
        await ensure_player(db, uid, "ZeroElo", now=t0)
        await db.execute("UPDATE players SET arena_elo = 0, gold = 50000 WHERE user_id = ?", (uid,))
        await db.execute("UPDATE habitats SET last_collected_at = ? WHERE user_id = ?", (t0 - 3600, uid))
        await plant_crop(db, uid, next(iter(FARM_CROPS)), slot_index=1, now=t0 - 3600)
        await db.commit()

        with pytest.raises(ValueError, match="ELO = 0"):
            await collect_all_gold(db, catalog, uid, now=t0)
        with pytest.raises(ValueError, match="ELO = 0"):
            await harvest_ready_farms(db, uid, now=t0)
        with pytest.raises(ValueError, match="ELO = 0"):
            await collect_all_hub_resources(db, catalog, uid, now=t0)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        sess_val, csrf_val, _ = dumps_player_session(uid)
        client.cookies.set(PLAYER_COOKIE, sess_val)
        client.cookies.set(PLAYER_CSRF_COOKIE, csrf_val)
        hdrs = {"X-CSRF-Token": csrf_val, "Origin": "http://testserver"}

        for ep in ("/api/portal/me/island/collect_gold", "/api/portal/me/farm/harvest", "/api/portal/me/hub/collect"):
            r = client.post(ep, headers=hdrs)
            assert r.status_code == 400
            assert r.json()["ok"] is False
            assert "ELO = 0" in r.json()["error"]
    finally:
        app.state.db_path = old_db
