from __future__ import annotations

import random
import time
from pathlib import Path

import aiosqlite
import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import create_battle, execute_battle_turn
from bot.engine.catalog import MAX_LEVEL, calc_stats, load_catalog
from bot.engine.dragon_engine import calc_dragon_power, feed_dragon, list_player_dragons
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from bot.engine.endgame_engine import (
    GOLD_VAULT_ITEMS,
    MAX_SHRINE_LEVEL,
    buy_gold_vault_item,
    calc_dragon_shrine_bonus,
    get_gold_vault_state,
    limit_break_dragon,
    upgrade_dragon_tempering,
    upgrade_element_shrine,
)
from bot.engine.island_engine import (
    FARM_CROPS,
    VIP_FARM_SPEED_BONUS,
    VIP_FARM_UNLOCK_GEMS,
    get_farms_status,
    harvest_ready_farms,
    plant_crop,
    unlock_farm_slot,
    unlock_vip_farm,
)
from bot.engine.perk_rank_engine import (
    RANK_MAJOR_TIERS,
    RANK_TIERS,
    ascend_dragon_rank,
    get_rank_progress,
    get_rank_spec,
    record_dragon_kills,
)
from bot.engine.web_companion_engine import issue_web_login_code
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


def test_55_tier_rank_ladder_integrity():
    assert len(RANK_MAJOR_TIERS) == 11
    assert len(RANK_TIERS) == 56  # UNRANKED + 11 * 5 divisions
    prev_kills = -1
    prev_bonus = -1.0
    for tier in RANK_TIERS:
        assert tier.min_kills > prev_kills
        assert tier.stat_bonus_pct > prev_bonus
        prev_kills = tier.min_kills
        prev_bonus = tier.stat_bonus_pct

    assert RANK_TIERS[0].code == "UNRANKED"
    assert RANK_TIERS[-1].code == "ETERNAL_5"
    assert RANK_TIERS[-1].name_vi == "Sử Thi V"
    assert RANK_TIERS[-1].stat_bonus_pct == pytest.approx(1.35)

    # Capped vs uncapped behavior
    assert get_rank_spec(40, unlocked_tier=1).code == "BRONZE_5"
    assert get_rank_spec(40, unlocked_tier=2).code == "SILVER_1"
    assert get_rank_spec(40, unlocked_tier=None).code == "SILVER_1"


@pytest.mark.asyncio
async def test_rank_ascension_gold_gate_and_excess_kills_preserved(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=2)
    db = await open_db(tmp_path / "rank_asc.db")
    try:
        uid = 2001
        t0 = 1_796_350_000
        await ensure_player(db, uid, "Ascender", now=t0)
        await apply_currency_delta(db, uid, "gold", 100_000, "test_seed", now=t0)
        dragons = await list_player_dragons(db, catalog, uid)
        duid = dragons[0]["dragon_uid"]

        # Earn 50 kills (enough for Silver II, but unlocked_tier=1 caps at Bronze V without losing kills!)
        await record_dragon_kills(db, [duid], kills_delta=50, now=t0 + 1)
        d_before = next(d for d in await list_player_dragons(db, catalog, uid) if d["dragon_uid"] == duid)
        assert d_before["kills"] == 50
        assert d_before["unlocked_tier"] == 1
        assert d_before["rank"].code == "BRONZE_5"

        prog = get_rank_progress(d_before["kills"], d_before["unlocked_tier"])
        assert prog["ascension_ready"] is True
        assert prog["ascension_target"].code == "SILVER_1"
        assert prog["ascension_gold_cost"] == 15_000

        # Perform Gold Ascension Breakthrough -> jumps straight to SILVER_2 (since kills=50 >= 46!)
        res = await ascend_dragon_rank(db, catalog, uid, duid, now=t0 + 2)
        assert res["cost_gold"] == 15_000
        assert res["new_unlocked_tier"] == 2
        assert res["new_rank"].code == "SILVER_2"

        d_after = next(d for d in await list_player_dragons(db, catalog, uid) if d["dragon_uid"] == duid)
        assert d_after["rank"].code == "SILVER_2"
        assert d_after["stats"]["atk"] > d_before["stats"]["atk"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_tempering_shrines_and_battle_crit_integration(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=2)
    db = await open_db(tmp_path / "temper_shrine.db")
    try:
        uid = 2002
        t0 = 1_796_350_000
        await ensure_player(db, uid, "Blacksmith", now=t0)
        await apply_currency_delta(db, uid, "gold", 20_000_000, "test_seed", now=t0)
        d0 = (await list_player_dragons(db, catalog, uid))[0]  # #001 Flame Dragon
        duid = d0["dragon_uid"]
        base_cp = calc_dragon_power(d0["stats"], crit_pct=d0["crit_pct"])

        # Temper HP +5, ATK +5, SPD +5, CRIT +5
        r_hp = await upgrade_dragon_tempering(db, catalog, uid, duid, "hp", steps=5, now=t0 + 1)
        assert r_hp["new_level"] == 5 and r_hp["cost_gold"] > 0
        await upgrade_dragon_tempering(db, catalog, uid, duid, "atk", steps=5, now=t0 + 2)
        await upgrade_dragon_tempering(db, catalog, uid, duid, "spd", steps=5, now=t0 + 3)
        await upgrade_dragon_tempering(db, catalog, uid, duid, "crit", steps=5, now=t0 + 4)

        # Upgrade Flame Shrine to Lv.5 (+5% HP/ATK and +2% Gold milestone!)
        for i in range(5):
            sr = await upgrade_element_shrine(db, catalog, uid, "FL", now=t0 + 10 + i)
        assert sr["new_level"] == 5
        assert sr["milestone_unlocked"] is True
        assert sr["gold_bonus_pct"] == 2

        d_up = next(d for d in await list_player_dragons(db, catalog, uid) if d["dragon_uid"] == duid)
        assert d_up["tempering"] == {"hp_lv": 5, "atk_lv": 5, "spd_lv": 5, "crit_lv": 5}
        assert d_up["crit_pct"] == pytest.approx(0.05)
        assert d_up["shrine_bonus_pct"] == pytest.approx(0.05)
        assert d_up["stats"]["spd"] == d0["stats"]["spd"] + 10
        assert calc_dragon_power(d_up["stats"], crit_pct=d_up["crit_pct"]) > base_cp

        # Verify Bloodline Crit triggers in real battle_engine
        rule = RULES_BY_ID["open_masters"]
        crit_seen = False
        for seed in range(40):
            state = create_battle(
                catalog,
                rule,
                "P1",
                [{"species_id": "001", "level": 30, "stars": 0, "tempering": {"crit_lv": 20}}],
                "P2",
                [{"species_id": "004", "level": 30, "stars": 0}],
            )
            execute_battle_turn(
                catalog,
                state,
                {"type": "skill", "skill_id": "FL1"},
                {"type": "skill", "skill_id": "TE1"},
                rng=random.Random(seed),
            )
            if any("CHÍ MẠNG x1.5!" in line for line in state.logs):
                crit_seen = True
                break
        assert crit_seen is True
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_mega_crops_gold_vault_and_prosperity_buff(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=2)
    db = await open_db(tmp_path / "vault_crops.db")
    try:
        uid = 2003
        t0 = 1_796_350_000
        await ensure_player(db, uid, "Tycoon", now=t0)
        await apply_currency_delta(db, uid, "gold", 10_000_000, "test_seed", now=t0)

        # Verify all 3 Mega Crops exist & can be planted/harvested
        for ck in ("bloodfruit_4h", "galaxy_12h", "eternal_24h"):
            assert ck in FARM_CROPS

        # Buy Prosperity Blessing (+15% farm food yield) + Food Caravan + Orb Mystery Box + Perk Forge
        b1 = await buy_gold_vault_item(db, catalog, uid, "blessing_prosperity", now=t0, rng=random.Random(1))
        assert b1["bought_today"] == 1
        with pytest.raises(ValueError, match="tối đa"):
            await buy_gold_vault_item(db, catalog, uid, "blessing_prosperity", now=t0 + 1)

        b_food = await buy_gold_vault_item(db, catalog, uid, "food_caravan", now=t0 + 2)
        assert b_food["food_gained"] == 35_000
        # Escalating price on 2nd purchase
        b_food2 = await buy_gold_vault_item(db, catalog, uid, "food_caravan", now=t0 + 3)
        assert b_food2["cost_gold"] > b_food["cost_gold"]

        b_perk = await buy_gold_vault_item(db, catalog, uid, "perk_gold_forge", now=t0 + 4, rng=random.Random(2))
        assert b_perk["total_perk"] >= 1

        # Plant bloodfruit_4h inside the 24h Prosperity window -> 18,000 * 1.15 = 20,700 Food!
        pl1 = await plant_crop(db, uid, "bloodfruit_4h", slot_index=1, now=t0 + 10)
        assert pl1["total_cost_gold"] == 60_000
        harv1 = await harvest_ready_farms(db, uid, now=t0 + 10 + 14_400)
        assert harv1["food_gained"] == int(round(18_000 * 1.15))

        # Plant eternal_24h (1,000,000 Gold -> 260,000 base Food after 24h buff expires!)
        pl2 = await plant_crop(db, uid, "eternal_24h", slot_index=1, now=t0 + 20_000)
        assert pl2["total_cost_gold"] == 1_000_000
        harv2 = await harvest_ready_farms(db, uid, now=t0 + 20_000 + 86_400)
        assert harv2["food_gained"] == 260_000
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_level_limit_break_lv40_to_lv50_and_legacy_db_migration(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=2)
    db_path = tmp_path / "legacy_lv40.db"

    # 1. Create a legacy player_dragons table with CHECK (level BETWEEN 1 AND 40) & verify lossless migration
    raw_conn = await aiosqlite.connect(str(db_path))
    try:
        await raw_conn.executescript(
            """
            CREATE TABLE players (
                user_id INTEGER PRIMARY KEY, username TEXT NOT NULL DEFAULT '',
                gold INTEGER NOT NULL DEFAULT 1500, food INTEGER NOT NULL DEFAULT 500,
                gems INTEGER NOT NULL DEFAULT 30, vip_level INTEGER NOT NULL DEFAULT 0,
                monthly_pass_until INTEGER NOT NULL DEFAULT 0, max_islands INTEGER NOT NULL DEFAULT 1,
                max_breed_slots INTEGER NOT NULL DEFAULT 1, max_hatch_slots INTEGER NOT NULL DEFAULT 2,
                pity_breed INTEGER NOT NULL DEFAULT 0, pity_gacha INTEGER NOT NULL DEFAULT 0,
                golden_nets INTEGER NOT NULL DEFAULT 0, breed_stones INTEGER NOT NULL DEFAULT 0,
                arena_elo INTEGER NOT NULL DEFAULT 1000, version INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE habitats (
                habitat_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                island_slot INTEGER NOT NULL DEFAULT 1, grid_slot INTEGER NOT NULL,
                element TEXT NOT NULL, level INTEGER NOT NULL DEFAULT 1,
                last_collected_at INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE player_dragons (
                dragon_uid TEXT PRIMARY KEY, user_id INTEGER NOT NULL, species_id TEXT NOT NULL,
                nickname TEXT, level INTEGER NOT NULL DEFAULT 1 CHECK (level BETWEEN 1 AND 40),
                stars INTEGER NOT NULL DEFAULT 0 CHECK (stars BETWEEN 0 AND 5),
                is_shiny INTEGER NOT NULL DEFAULT 0, habitat_id INTEGER,
                status TEXT NOT NULL DEFAULT 'IDLE', trade_count INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO players (user_id, username, gold, food) VALUES (3001, 'LegacyKing', 5000000, 10000000);
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, created_at)
                VALUES ('dr_legacy_1', 3001, '049', 40, 2, 1700000000);
            """
        )
        await raw_conn.commit()
    finally:
        await raw_conn.close()

    # 2. Open with open_db() -> automatically migrates CHECK to 1..50 and adds level_cap=40
    db = await open_db(db_path)
    try:
        # Feeding at Lv.40 fails before Limit Break
        with pytest.raises(ValueError, match="Đột Phá Cực Hạn"):
            await feed_dragon(db, catalog, 3001, "dr_legacy_1", levels=1)

        # Limit Break Lv.40 -> Lv.45 (meets Lv.40 + 2*)
        lb1 = await limit_break_dragon(db, catalog, 3001, "dr_legacy_1")
        assert lb1["new_level_cap"] == 45
        assert lb1["cost_gold"] == 500_000 and lb1["cost_food"] == 150_000

        # Feed Lv.40 -> Lv.45 succeeds!
        f1 = await feed_dragon(db, catalog, 3001, "dr_legacy_1", levels=5)
        assert f1["new_level"] == 45
        assert f1["new_stats"]["hp"] > calc_stats(catalog.dragons["001"], 40, 2)["hp"]

        # Limit Break Lv.45 -> Lv.50 rejected when stars=2 (needs 4*)
        with pytest.raises(ValueError, match="4★"):
            await limit_break_dragon(db, catalog, 3001, "dr_legacy_1")

        # Promote to 4* -> Limit Break Lv.45 -> Lv.50 succeeds -> feed to Lv.50!
        await db.execute("UPDATE player_dragons SET stars = 4 WHERE dragon_uid = 'dr_legacy_1'")
        await db.commit()
        lb2 = await limit_break_dragon(db, catalog, 3001, "dr_legacy_1")
        assert lb2["new_level_cap"] == 50
        f2 = await feed_dragon(db, catalog, 3001, "dr_legacy_1", levels=5)
        assert f2["new_level"] == 50
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_phase2_endgame_web_api_end_to_end(tmp_path: Path):
    db_path = tmp_path / "web_endgame.db"
    db = await open_db(db_path)
    uid = 4001
    t0 = int(time.time())
    try:
        await ensure_player(db, uid, "WebEndgame", now=t0)
        await apply_currency_delta(db, uid, "gold", 5_000_000, "test_seed", now=t0)
        await apply_currency_delta(db, uid, "food", 2_000_000, "test_seed", now=t0)
        cur = await db.execute("SELECT dragon_uid FROM player_dragons WHERE user_id = ? LIMIT 1", (uid,))
        duid = str((await cur.fetchone())[0])
        await db.execute("UPDATE player_dragons SET species_id = '049', level = 40, stars = 2 WHERE dragon_uid = ?", (duid,))
        await db.commit()
        await record_dragon_kills(db, [duid], kills_delta=40, now=t0)
        otp = await issue_web_login_code(db, uid, now=t0)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        # 1. Inspect dragon shows ascension_ready + tempering + level_break
        insp = client.get(f"/api/portal/me/dragons/{duid}/inspect")
        assert insp.status_code == 200
        idata = insp.json()
        assert idata["dragon"]["rank_progress"]["ascension_ready"] is True
        assert len(idata["rank_roadmap"]) == 11
        assert len(idata["tempering"]) == 4
        assert idata["level_break"]["can_break"] is True

        # 2. Ascend rank via API
        asc = client.post(f"/api/portal/me/dragons/{duid}/rank/ascend")
        assert asc.status_code == 200
        assert asc.json()["new_rank"]["code"] == "SILVER_1"

        # 3. Temper ATK +5 via API
        tmp_res = client.post(f"/api/portal/me/dragons/{duid}/temper", json={"stat_key": "atk", "steps": 5})
        assert tmp_res.status_code == 200
        assert tmp_res.json()["new_level"] == 5

        # 4. Limit break to Lv.45 via API
        lb_res = client.post(f"/api/portal/me/dragons/{duid}/limit_break")
        assert lb_res.status_code == 200
        assert lb_res.json()["new_level_cap"] == 45

        # 5. Shrines & Gold Vault GET + Upgrade + Buy
        sv = client.get("/api/portal/me/shrines_vault")
        assert sv.status_code == 200
        assert len(sv.json()["shrines"]) == 12
        assert len(sv.json()["vault"]["items"]) == len(GOLD_VAULT_ITEMS)

        sh_up = client.post("/api/portal/me/shrines/FL/upgrade")
        assert sh_up.status_code == 200
        assert sh_up.json()["new_level"] == 1

        vb = client.post("/api/portal/me/gold_vault/buy", json={"item_id": "food_caravan"})
        assert vb.status_code == 200
        assert vb.json()["food_gained"] == 35_000
    finally:
        app.state.db_path = old_db


@pytest.mark.asyncio
async def test_vip_crystal_farm_unlock_and_25pct_faster_growth(tmp_path: Path):
    db_path = tmp_path / "vip_farm.db"
    db = await open_db(db_path)
    uid = 4002
    t0 = int(time.time())
    try:
        await ensure_player(db, uid, "CrystalFarmer", now=t0)
        await apply_currency_delta(db, uid, "gems", 600, "test_seed", now=t0)
        await apply_currency_delta(db, uid, "gold", 500_000, "test_seed", now=t0)

        # Unlock VIP Crystal Farm (350 Gems -> grants starter slot #7 + 25% faster growth!)
        res_vip = await unlock_vip_farm(db, uid, now=t0)
        assert res_vip["cost_gems"] == VIP_FARM_UNLOCK_GEMS == 350
        assert res_vip["speed_bonus_pct"] == 25
        assert res_vip["starter_slot_index"] == 7

        # Unlock slot #8 in VIP garden using Gold
        res_s8 = await unlock_farm_slot(db, uid, currency="gold", garden="vip", now=t0 + 1)
        assert res_s8["slot_index"] == 8 and res_s8["local_index"] == 2 and res_s8["garden"] == "vip"

        # Plant apple_2h (7200s base) in Normal slot #1 vs VIP slot #7 -> VIP must finish 25% faster (5400s)!
        p_norm = await plant_crop(db, uid, "apple_2h", slot_index=1, now=t0 + 10)
        p_vip = await plant_crop(db, uid, "apple_2h", slot_index=7, now=t0 + 10)
        norm_dur = p_norm["finish_at"] - (t0 + 10)
        vip_dur = p_vip["finish_at"] - (t0 + 10)
        assert norm_dur == 7200
        assert vip_dur == int(round(7200 * (1.0 - VIP_FARM_SPEED_BONUS))) == 5400

        farms = await get_farms_status(db, uid, now=t0 + 10)
        vip_f = next(f for f in farms if f["slot_index"] == 7)
        assert vip_f["garden"] == "vip" and vip_f["speed_bonus_pct"] == 25
    finally:
        await db.close()
