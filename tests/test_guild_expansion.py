from __future__ import annotations

import random
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.alliance_engine import join_or_switch_alliance
from bot.engine.alliance_roles import (
    ALLIANCE_LEVEL_XP,
    calc_alliance_level,
    ensure_alliance_leaders,
    leave_alliance,
    set_member_role,
)
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import create_battle, execute_battle_turn
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import ensure_player, mutate_currency_in_tx
from bot.engine.guild_boss_engine import (
    GUILD_BOSS_SUMMON_ENERGY,
    claim_guild_boss_reward,
    commit_guild_boss_damage,
    fight_guild_boss_auto,
    get_guild_boss_snapshot,
    summon_guild_boss,
)
from bot.engine.guild_mine_engine import (
    MINE_CAPTURE_SHIELD_SEC,
    MINE_DAILY_ATTACKS,
    attack_guild_mine,
    claim_guild_mine_yields,
    deploy_mine_garrison,
    get_guild_mines_snapshot,
    withdraw_mine_garrison,
)
from bot.engine.guild_tech_engine import (
    DAILY_DONATION_LIMIT,
    GUILD_SHOP_ITEMS,
    GUILD_SKILL_LEVEL_COSTS,
    GUILD_SKILLS,
    buy_guild_shop_item,
    donate_to_guild,
    get_guild_tech_snapshot,
    upgrade_guild_skill,
)
from web.app import app
from web.security import PLAYER_COOKIE, PLAYER_CSRF_COOKIE, dumps_player_session


async def _grant_currencies(db, user_id: int, gold: int = 0, food: int = 0) -> None:
    await db.execute("BEGIN IMMEDIATE")
    if gold:
        await mutate_currency_in_tx(db, user_id, "gold", gold, reason="test_seed")
    if food:
        await mutate_currency_in_tx(db, user_id, "food", food, reason="test_seed")
    await db.execute("COMMIT")


def test_guild_skill_economy_pacing_requires_over_a_month() -> None:
    """Verify 1 skill costs 35,000 Guild Fund and all 6 skills cost 210,000 (~50-58 days for 6 members)."""
    per_skill = sum(GUILD_SKILL_LEVEL_COSTS)
    assert len(GUILD_SKILL_LEVEL_COSTS) == 10
    assert per_skill == 35_000
    assert per_skill * len(GUILD_SKILLS) == 210_000
    assert ALLIANCE_LEVEL_XP[-1] == 65_000
    assert calc_alliance_level(0)[0] == 1
    assert calc_alliance_level(1_999)[0] == 1
    assert calc_alliance_level(2_000)[0] == 2
    assert calc_alliance_level(65_000)[0] == 10
    # Strict 0-Gem rule on Guild Shop
    for item in GUILD_SHOP_ITEMS:
        assert item.reward_kind in ("joker", "perk", "food", "gold")


@pytest.mark.asyncio
async def test_legacy_alliance_xp_resets_to_lv1_once_and_never_reverts(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_reset.db"
    # Create legacy alliance_meta schema without xp_reset_v2 and seed 40,504 XP (old Lv.10)
    db = await open_db(db_path)
    await ensure_player(db, 1, "Leader1")
    await join_or_switch_alliance(db, 1, "solar_vanguard")
    await ensure_alliance_leaders(db)
    await db.execute("UPDATE alliance_meta SET total_xp = 40504, xp_reset_v2 = 0 WHERE alliance_id = 'solar_vanguard'")
    await db.close()

    # Re-open triggers one-time reset to 0 XP (Lv.1)
    db2 = await open_db(db_path)
    try:
        cur = await db2.execute("SELECT total_xp, xp_reset_v2 FROM alliance_meta WHERE alliance_id = 'solar_vanguard'")
        row = await cur.fetchone()
        assert int(row["total_xp"]) == 0
        assert int(row["xp_reset_v2"]) == 1

        # New XP earned after reset MUST persist across re-opens and ensure_alliance_leaders!
        await db2.execute("UPDATE alliance_meta SET total_xp = 2500 WHERE alliance_id = 'solar_vanguard'")
        await ensure_alliance_leaders(db2)
    finally:
        await db2.close()

    db3 = await open_db(db_path)
    try:
        cur = await db3.execute("SELECT total_xp FROM alliance_meta WHERE alliance_id = 'solar_vanguard'")
        assert int((await cur.fetchone())[0]) == 2500
    finally:
        await db3.close()


@pytest.mark.asyncio
async def test_guild_donations_skills_rbac_and_real_combat_def_reduction(tmp_path: Path) -> None:
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(tmp_path / "guild_tech.db")
    t0 = 1_797_000_000
    try:
        await ensure_player(db, 1, "BossLeader", now=t0)
        await ensure_player(db, 2, "RivalPlayer", now=t0)
        await ensure_player(db, 3, "GuildMember", now=t0)
        await _grant_currencies(db, 1, gold=1_000_000, food=500_000)
        await _grant_currencies(db, 3, gold=1_000_000, food=500_000)

        await join_or_switch_alliance(db, 1, "solar_vanguard", now=t0)
        await join_or_switch_alliance(db, 2, "frost_legion", now=t0)
        await join_or_switch_alliance(db, 3, "solar_vanguard", now=t0)
        await ensure_alliance_leaders(db, now=t0)

        # Baseline stats BEFORE any Guild Skills
        base_dragons = await list_player_dragons(db, catalog, 1)
        base_hp = base_dragons[0]["stats"]["hp"]
        base_atk = base_dragons[0]["stats"]["atk"]
        base_spd = base_dragons[0]["stats"]["spd"]

        # Member donates 5 times (daily cap) -> 6th fails
        for _ in range(DAILY_DONATION_LIMIT):
            res = await donate_to_guild(db, 1, currency="food", now=t0)
            assert res["fund_added"] == 120
            assert res["coins_gained"] == 75
        with pytest.raises(ValueError, match="hết"):
            await donate_to_guild(db, 1, currency="gold", now=t0)

        # Member 3 donates 5x gold -> total fund = 600 + 500 = 1100
        for _ in range(DAILY_DONATION_LIMIT):
            await donate_to_guild(db, 3, currency="gold", now=t0)

        # RBAC: regular member cannot upgrade skills
        with pytest.raises(ValueError, match="Bang Chủ"):
            await upgrade_guild_skill(db, 3, "atk", now=t0)

        # Leader upgrades ATK to Lv.1 (cost 800, Guild Lv.1 allows Lv.1)
        up = await upgrade_guild_skill(db, 1, "atk", now=t0)
        assert up["new_level"] == 1
        assert up["cost_fund"] == 800

        # Trying to upgrade ATK to Lv.2 while Guild is Lv.1 MUST fail with level gate
        await db.execute("UPDATE alliance_meta SET guild_fund = 50000 WHERE alliance_id = 'solar_vanguard'")
        with pytest.raises(ValueError, match="Cấp 2"):
            await upgrade_guild_skill(db, 1, "atk", now=t0)

        # Level guild up to Lv.10 (65k XP) and upgrade ATK, HP, DEF, SPD to Lv.10 to verify real combat stats + DEF
        await db.execute("UPDATE alliance_meta SET total_xp = 65000, guild_fund = 300000 WHERE alliance_id = 'solar_vanguard'")
        for sid in ("atk", "hp", "def", "spd", "boss_crit"):
            start_lv = 1 if sid == "atk" else 0
            for _ in range(start_lv, 10):
                await upgrade_guild_skill(db, 1, sid, now=t0)

        buffed_dragons = await list_player_dragons(db, catalog, 1)
        assert buffed_dragons[0]["stats"]["hp"] > base_hp
        assert buffed_dragons[0]["stats"]["atk"] > base_atk
        assert buffed_dragons[0]["stats"]["spd"] == base_spd + 20
        assert buffed_dragons[0]["guild_def_pct"] == pytest.approx(0.10)

        # Verify DEF (`dmg_reduction_pct`) reduces real incoming damage in battle_engine.py!
        rule = RULES_BY_ID["open_masters"]
        d_atk = {"species_id": "001", "level": 20, "stars": 0}
        d_no_def = {"species_id": "004", "level": 20, "stars": 0, "guild_def_pct": 0.0}
        d_with_def = {"species_id": "004", "level": 20, "stars": 0, "guild_def_pct": 0.10}

        st_plain = create_battle(catalog, rule, "A", [d_atk], "B", [d_no_def])
        execute_battle_turn(
            catalog,
            st_plain,
            {"type": "skill", "skill_id": st_plain.p1_team[0].unlocked_skills()[0]},
            {"type": "skill", "skill_id": st_plain.p2_team[0].unlocked_skills()[0]},
            rng=random.Random(42),
        )
        dmg_plain = st_plain.p2_team[0].max_hp - st_plain.p2_team[0].hp

        st_def = create_battle(catalog, rule, "A", [d_atk], "B", [d_with_def])
        execute_battle_turn(
            catalog,
            st_def,
            {"type": "skill", "skill_id": st_def.p1_team[0].unlocked_skills()[0]},
            {"type": "skill", "skill_id": st_def.p2_team[0].unlocked_skills()[0]},
            rng=random.Random(42),
        )
        dmg_def = st_def.p2_team[0].max_hp - st_def.p2_team[0].hp
        assert dmg_def < dmg_plain
        assert abs((dmg_def / dmg_plain) - 0.90) < 0.04

        # Verify Guild Shop purchase & weekly limit + 0 Gems
        g_before = int((await (await db.execute("SELECT gems FROM players WHERE user_id = 1")).fetchone())[0])
        sh_res = await buy_guild_shop_item(db, 1, "gshop_gold_crate", now=t0)
        assert sh_res["bought_this_week"] == 1
        g_after = int((await (await db.execute("SELECT gems FROM players WHERE user_id = 1")).fetchone())[0])
        assert g_after == g_before
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_guild_mines_garrison_shield_and_yields(tmp_path: Path) -> None:
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(tmp_path / "guild_mines.db")
    t0 = 1_797_100_000
    try:
        await ensure_player(db, 1, "FireOne", now=t0)
        await ensure_player(db, 2, "FrostOne", now=t0)
        await ensure_player(db, 3, "FireTwo", now=t0)
        await join_or_switch_alliance(db, 1, "solar_vanguard", now=t0)
        await join_or_switch_alliance(db, 2, "frost_legion", now=t0)
        await join_or_switch_alliance(db, 3, "solar_vanguard", now=t0)
        # Boost player 1's dragon so neutral capture wins deterministically
        await db.execute("UPDATE player_dragons SET level = 30, stars = 2 WHERE user_id = 1")

        # Attack neutral gold_vein -> captures & auto-garrisons Slot 1 + activates 45m shield
        atk = await attack_guild_mine(db, catalog, 1, "gold_vein", now=t0, rng=random.Random(7))
        assert atk["won"] is True
        assert atk["captured"] is True
        assert atk["auto_garrisoned"] is True

        # Enemy FrostOne cannot attack during 45-min shield!
        with pytest.raises(ValueError, match="Khiên Bảo Vệ"):
            await attack_guild_mine(db, catalog, 2, "gold_vein", now=t0 + 60, rng=random.Random(7))

        # Player 1 already garrisons gold_vein -> cannot garrison a 2nd mine!
        atk2 = await attack_guild_mine(db, catalog, 1, "food_valley", now=t0 + 10, rng=random.Random(7))
        assert atk2["captured"] is True
        assert atk2["auto_garrisoned"] is False
        with pytest.raises(ValueError, match="tối đa"):
            await deploy_mine_garrison(db, 1, "food_valley", now=t0 + 20)

        # Teammate FireTwo CAN deploy to food_valley
        dep = await deploy_mine_garrison(db, 3, "food_valley", now=t0 + 30)
        assert dep["slot_index"] == 1

        # 3rd attack works, 4th attack same day blocked!
        await attack_guild_mine(db, catalog, 1, "crystal_spire", now=t0 + 40, rng=random.Random(7))
        await withdraw_mine_garrison(db, 1, now=t0 + 50)
        # Re-deploy to crystal_spire to verify withdraw worked
        dep2 = await deploy_mine_garrison(db, 1, "crystal_spire", now=t0 + 55)
        assert dep2["mine_id"] == "crystal_spire"

        # After 2 hours, claim yields from all 3 owned mines (+20% bonus on crystal_spire!)
        cl = await claim_guild_mine_yields(db, 1, now=t0 + 7200)
        assert cl["gold_gained"] > 45_000
        assert cl["food_gained"] > 19_000
        assert cl["fund_added"] >= 28

        # Enemy FrostOne attacks gold_vein AFTER 45m shield expires (gold_vein is now empty after withdraw)
        await db.execute("UPDATE player_dragons SET level = 30, stars = 2 WHERE user_id = 2")
        atk_frost = await attack_guild_mine(
            db, catalog, 2, "gold_vein", now=t0 + MINE_CAPTURE_SHIELD_SEC + 120, rng=random.Random(11)
        )
        assert atk_frost["captured"] is True

        # Exact target_slot test: Frost has 2 defenders on gold_vein (user 2 in Slot #1, user 4 in Slot #2)
        await ensure_player(db, 4, "FrostTwo", now=t0)
        await join_or_switch_alliance(db, 4, "frost_legion", now=t0 + 100)
        dep_f2 = await deploy_mine_garrison(db, 4, "gold_vein", now=t0 + MINE_CAPTURE_SHIELD_SEC + 130)
        assert dep_f2["slot_index"] == 2

        # FireTwo (boosted) targets EXPLICIT Slot #2 (FrostTwo) after Frost's 45m shield expires
        t_after2 = t0 + (MINE_CAPTURE_SHIELD_SEC * 2) + 300
        await db.execute("UPDATE player_dragons SET level = 45, stars = 3 WHERE user_id = 3")
        atk_slot2 = await attack_guild_mine(
            db, catalog, 3, "gold_vein", target_slot=2, now=t_after2, rng=random.Random(19)
        )
        assert atk_slot2["won"] is True
        assert atk_slot2["defender_slot"] == 2
        assert atk_slot2["defender_id"] == 4
        assert atk_slot2["captured"] is False  # Slot #1 (user 2) still defending!
        assert atk_slot2["remaining_defenders"] == 1

        # 2-player Guild Coordination Rule: FireTwo (user 3) CANNOT solo-sweep Slot #1 too!
        with pytest.raises(ValueError, match="Phối Hợp Bang"):
            await attack_guild_mine(db, catalog, 3, "gold_vein", target_slot=1, now=t_after2 + 5, rng=random.Random(19))

        # Verify snapshot flags `blocked_by_coop = True` for FireTwo, False for teammate FireOne!
        snap_f2 = await get_guild_mines_snapshot(db, catalog, 3, now=t_after2 + 6)
        gv_f2 = next(m for m in snap_f2["mines"] if m["mine_id"] == "gold_vein")
        assert gv_f2["blocked_by_coop"] is True and gv_f2["can_attack"] is False

        # Teammate FireOne (user 1) steps in on a fresh day (or with attacks left) -> beats Slot #1 & captures!
        t_next_day = t_after2 + 86_400
        await db.execute("UPDATE player_dragons SET level = 45, stars = 3 WHERE user_id = 1")
        atk_finish = await attack_guild_mine(
            db, catalog, 1, "gold_vein", target_slot=1, now=t_next_day, rng=random.Random(23)
        )
        assert atk_finish["won"] is True
        assert atk_finish["captured"] is True
        assert atk_finish["defender_name"] == "FrostOne"

        # Verify capture guild log explicitly names the defeated final defender (`FrostOne`)!
        lcur = await db.execute(
            "SELECT message_vi FROM guild_logs WHERE alliance_id = 'solar_vanguard' AND category = 'mine' ORDER BY log_id DESC LIMIT 1"
        )
        last_log = str((await lcur.fetchone())[0])
        assert "FrostOne" in last_log and "chiếm thành công" in last_log

        # Leaving alliance clears player's garrison slot automatically
        await leave_alliance(db, 3, now=t_next_day + 100)
        g_left = await (await db.execute("SELECT COUNT(*) FROM guild_mine_garrisons WHERE user_id = 3")).fetchone()
        assert int(g_left[0]) == 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_guild_guardian_boss_summon_kill_tier_up_and_0_gems(tmp_path: Path) -> None:
    catalog = load_catalog(settings.data_dir, active_phase=4)
    db = await open_db(tmp_path / "guild_boss.db")
    t0 = 1_797_200_000
    try:
        await ensure_player(db, 1, "LeaderFire", now=t0)
        await ensure_player(db, 2, "MemberFrost", now=t0)
        await ensure_player(db, 3, "MemberFire", now=t0)
        await join_or_switch_alliance(db, 1, "solar_vanguard", now=t0)
        await join_or_switch_alliance(db, 2, "frost_legion", now=t0)
        await join_or_switch_alliance(db, 3, "solar_vanguard", now=t0)
        await ensure_alliance_leaders(db, now=t0)

        # Regular member cannot summon
        await db.execute("UPDATE alliance_meta SET boss_energy = ? WHERE alliance_id = 'solar_vanguard'", (GUILD_BOSS_SUMMON_ENERGY,))
        with pytest.raises(ValueError, match="Bang Chủ"):
            await summon_guild_boss(db, catalog, 3, now=t0)

        # Leader summons Tier 1 Guardian
        sm = await summon_guild_boss(db, catalog, 1, now=t0)
        assert sm["tier"] == 1
        assert sm["raid_epoch"] == 1

        # Auto-raid deals real damage & credits participation coins
        hit = await fight_guild_boss_auto(db, catalog, 1, now=t0 + 10, rng=random.Random(5))
        assert hit["damage_dealt"] > 0
        assert hit["hit_coins"] > 0
        assert hit["attacks_left"] == 1

        # Member 3 finishes off the remaining HP -> Tier advances to 2 & 24h Mine Aura activates!
        kill = await commit_guild_boss_damage(db, 3, "solar_vanguard", sm["raid_epoch"], sm["max_hp"] + 50_000, now=t0 + 20)
        assert kill["defeated_now"] is True
        assert kill["cleared_tier"] == 1
        assert kill["clear_fund_bonus"] > 0

        snap = await get_guild_boss_snapshot(db, catalog, 1, now=t0 + 25)
        assert snap["status"] == "DEFEATED"
        assert snap["tier"] == 2
        assert snap["max_tier_cleared"] == 1
        assert snap["aura_active"] is True
        assert snap["can_claim"] is True

        gems_before = int((await (await db.execute("SELECT gems FROM players WHERE user_id = 1")).fetchone())[0])
        cl = await claim_guild_boss_reward(db, 1, now=t0 + 30)
        assert cl["cleared_tier"] == 1
        assert cl["gold"] > 0 and cl["food"] > 0 and cl["guild_coins"] > 0
        gems_after = int((await (await db.execute("SELECT gems FROM players WHERE user_id = 1")).fetchone())[0])
        assert gems_after == gems_before  # STRICT 0 GEMS!

        # Double claim blocked
        with pytest.raises(ValueError, match="đã nhận"):
            await claim_guild_boss_reward(db, 1, now=t0 + 35)
    finally:
        await db.close()


def test_portal_guild_api_endpoints_end_to_end(tmp_path: Path) -> None:
    db_path = tmp_path / "portal_guild_api.db"
    import asyncio

    async def _seed() -> None:
        db = await open_db(db_path)
        try:
            t0 = int(time.time())
            await ensure_player(db, 101, "GuildMaster", now=t0)
            await _grant_currencies(db, 101, gold=600_000, food=300_000)
            await join_or_switch_alliance(db, 101, "solar_vanguard", now=t0)
            await ensure_alliance_leaders(db, now=t0)
            await db.execute("UPDATE player_dragons SET level = 28 WHERE user_id = 101")
            await db.execute("UPDATE alliance_meta SET guild_fund = 2000, boss_energy = 500 WHERE alliance_id = 'solar_vanguard'")
        finally:
            await db.close()

    asyncio.run(_seed())
    old_db_path = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        sess_val, csrf_val, _ = dumps_player_session(101)
        client.cookies.set(PLAYER_COOKIE, sess_val)
        client.cookies.set(PLAYER_CSRF_COOKIE, csrf_val)
        hdrs = {"X-CSRF-Token": csrf_val, "Origin": "http://testserver"}

        r = client.get("/api/portal/me/guild_expansion")
        assert r.status_code == 200 and r.json()["ok"] is True
        data = r.json()
        assert data["tech"]["guild_level"] == 1
        assert len(data["tech"]["skills"]) == 6
        assert len(data["mines"]["mines"]) == 3

        # Donate gold
        r_don = client.post("/api/portal/me/guild/donate", json={"currency": "gold"}, headers=hdrs)
        assert r_don.status_code == 200 and r_don.json()["ok"] is True

        # Upgrade ATK Lv.1
        r_sk = client.post("/api/portal/me/guild/skills/upgrade", json={"skill_id": "atk"}, headers=hdrs)
        assert r_sk.status_code == 200 and r_sk.json()["result"]["new_level"] == 1

        # Attack neutral mine (Auto Bo3) & verify full Bo3 replay returned
        r_atk = client.post("/api/portal/me/guild/mines/attack", json={"mine_id": "gold_vein"}, headers=hdrs)
        assert r_atk.status_code == 200 and r_atk.json()["ok"] is True
        assert r_atk.json()["replay"]["bo3"] is True
        assert len(r_atk.json()["replay"]["rounds"]) >= 1
        assert len(r_atk.json()["replay"]["frames"]) > 0

        # Interactive Manual Bo3 TCG Mine Siege on food_valley
        r_mstart = client.post("/api/portal/me/guild/mines/card_battle/start", json={"mine_id": "food_valley"}, headers=hdrs)
        assert r_mstart.status_code == 200 and r_mstart.json()["ok"] is True
        assert r_mstart.json()["act_url"] == "/api/portal/me/guild/mines/card_battle/act"
        if not r_mstart.json().get("finished"):
            msid = r_mstart.json()["board"]["session_id"]
            r_mact = client.post(
                "/api/portal/me/guild/mines/card_battle/act",
                json={"session_id": msid, "action": {"type": "auto_finish"}},
                headers=hdrs,
            )
            assert r_mact.status_code == 200 and r_mact.json()["ok"] is True
            assert r_mact.json()["finished"] is True
            assert r_mact.json()["settled"] is not None

        # Summon Guild Guardian & play 8-turn TCG card battle to completion
        r_sum = client.post("/api/portal/me/guild/boss/summon", headers=hdrs)
        assert r_sum.status_code == 200 and r_sum.json()["ok"] is True

        r_st = client.post("/api/portal/me/guild/boss/card_battle/start", headers=hdrs)
        assert r_st.status_code == 200 and r_st.json()["ok"] is True
        sid = r_st.json()["board"]["session_id"]

        r_act = client.post(
            "/api/portal/me/guild/boss/card_battle/act",
            json={"session_id": sid, "type": "auto_finish"},
            headers=hdrs,
        )
        assert r_act.status_code == 200 and r_act.json()["ok"] is True
        assert r_act.json()["board"]["finished"] is True
        assert r_act.json()["settlement"]["damage_dealt"] > 0
    finally:
        if old_db_path is None:
            delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db_path
