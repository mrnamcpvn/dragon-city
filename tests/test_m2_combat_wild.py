from __future__ import annotations

import asyncio
import random
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.arena_rules import RULES_BY_ID, WEEKLY_RULES, calc_elo_change, validate_team_for_rule
from bot.engine.battle_engine import (
    create_battle,
    execute_battle_turn,
    run_auto_battle,
    settle_arena_match,
)
from bot.engine.catalog import load_catalog
from bot.engine.economy import ensure_player, get_balances
from bot.engine.wild_spawn import attempt_catch_wild, spawn_wild_dragon
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_wild_spawn_10_way_race_condition_atomic_claim(tmp_path: Path):
    """10 players click the exact same wild dragon concurrently -> EXACTLY 1 catches, 9 get ALREADY_CLAIMED."""
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db_path = tmp_path / "wild.db"
    t0 = 1_700_000_000

    db = await open_db(db_path)
    try:
        for uid in range(3001, 3011):
            await ensure_player(db, uid, f"Player{uid}", now=t0)
            await db.execute("UPDATE players SET golden_nets = 1 WHERE user_id = ?", (uid,))

        sp = await spawn_wild_dragon(db, catalog, channel_id=999, now=t0, rng=random.Random(7))
        assert len(sp["choices"]) == 4
        assert sp["answer_element"] in sp["choices"]

        # Wrong element check first (must NOT consume golden net or claim)
        wrong_el = next(e for e in sp["choices"] if e != sp["answer_element"])
        bad = await attempt_catch_wild(db, catalog, 3001, sp["spawn_id"], wrong_el, use_golden_net=True, now=t0 + 1)
        assert bad["status"] == "WRONG_ELEMENT"
        cur = await db.execute("SELECT golden_nets FROM players WHERE user_id = 3001")
        assert (await cur.fetchone())[0] == 1
    finally:
        await db.close()

    # Open 10 independent connections to test true SQLite WAL concurrency
    async def try_catch(uid: int) -> dict:
        c = await open_db(db_path)
        try:
            return await attempt_catch_wild(
                c, catalog, uid, sp["spawn_id"], sp["answer_element"], use_golden_net=True, now=t0 + 2
            )
        finally:
            await c.close()

    results = await asyncio.gather(*(try_catch(uid) for uid in range(3001, 3011)))
    caught = [r for r in results if r["status"] == "CAUGHT"]
    claimed = [r for r in results if r["status"] == "ALREADY_CLAIMED"]
    assert len(caught) == 1, f"Expected exactly 1 winner, got {len(caught)}: {results}"
    assert len(claimed) == 9


def test_all_8_phase1_passives_execute_in_combat():
    """Mandatory Passive Execution Audit: every single passive in passives.yaml MUST visibly execute in battle!"""
    catalog = load_catalog(ROOT / "data", active_phase=1)
    open_rule = RULES_BY_ID["open_masters"]

    # 1. P_TITAN_FLAME (#054): blocks 100% of first hit + reflects 15% ATK
    st_titan = create_battle(
        catalog, open_rule, "P1", [{"species_id": "054", "level": 40}], "P2", [{"species_id": "001", "level": 40}]
    )
    assert st_titan.active_unit(1).titan_shield_active is True
    execute_battle_turn(catalog, st_titan, {"type": "skill", "skill_id": "FL1"}, {"type": "skill", "skill_id": "FL4"}, rng=random.Random(1))
    assert st_titan.active_unit(1).titan_shield_active is False
    assert st_titan.active_unit(1).hp == st_titan.active_unit(1).max_hp  # 0 dmg taken!
    assert any("Khiên Titan" in l for l in st_titan.logs)
    assert any("phản ngược" in l for l in st_titan.logs)

    # 2. P_VAMP_BASE (#055): passive lifesteal 18% on attack
    st_vamp = create_battle(
        catalog, open_rule, "P1", [{"species_id": "055", "level": 40}], "P2", [{"species_id": "004", "level": 40}]
    )
    st_vamp.active_unit(1).hp = 5000
    execute_battle_turn(catalog, st_vamp, {"type": "skill", "skill_id": "DA1"}, {"type": "skill", "skill_id": "TE1"}, rng=random.Random(2))
    assert any("Huyết Tộc" in l for l in st_vamp.logs)

    # 3. P_HEROIC_CHRONOS (#056): rewinds HP to 50% when dropping <= 20%
    st_chr = create_battle(
        catalog, open_rule, "P1", [{"species_id": "056", "level": 40}], "P2", [{"species_id": "008", "level": 40}]
    )
    u_chr = st_chr.active_unit(1)
    u_chr.hp = int(u_chr.max_hp * 0.25)
    execute_battle_turn(catalog, st_chr, {"type": "skill", "skill_id": "TI1"}, {"type": "skill", "skill_id": "DA4"}, rng=random.Random(3))
    assert u_chr.passive_triggers == 1
    assert u_chr.hp >= int(u_chr.max_hp * 0.45)
    assert any("Nghịch Đảo Thời Gian" in l for l in st_chr.logs)

    # 4. P_049_REBIRTH (#049): heals 25% HP + cleanses when <30%
    st_phx = create_battle(
        catalog, open_rule, "P1", [{"species_id": "049", "level": 40}], "P2", [{"species_id": "002", "level": 40}]
    )
    u_phx = st_phx.active_unit(1)
    u_phx.hp = int(u_phx.max_hp * 0.35)
    execute_battle_turn(catalog, st_phx, {"type": "skill", "skill_id": "FL1"}, {"type": "skill", "skill_id": "SE1"}, rng=random.Random(4))
    assert u_phx.passive_triggers == 1
    assert any("Tái Sinh Tro Tàn" in l for l in st_phx.logs)

    # 5. P_050_OCEAN_ARMOR (#050): 15% DR on non-crit hits
    st_pos = create_battle(
        catalog, open_rule, "P1", [{"species_id": "050", "level": 40}], "P2", [{"species_id": "001", "level": 40}]
    )
    st_plain = create_battle(
        catalog, open_rule, "P1", [{"species_id": "002", "level": 40}], "P2", [{"species_id": "001", "level": 40}]
    )
    execute_battle_turn(catalog, st_pos, {"type": "skill", "skill_id": "SE1"}, {"type": "skill", "skill_id": "FL1"}, rng=random.Random(5))
    execute_battle_turn(catalog, st_plain, {"type": "skill", "skill_id": "SE1"}, {"type": "skill", "skill_id": "FL1"}, rng=random.Random(5))
    dmg_pos = st_pos.active_unit(1).max_hp - st_pos.active_unit(1).hp
    dmg_plain = st_plain.active_unit(1).max_hp - st_plain.active_unit(1).hp
    assert dmg_pos < dmg_plain

    # 6. P_051_CORRODE (#051): +20% damage vs poisoned/burned target
    st_cor1 = create_battle(
        catalog, open_rule, "P1", [{"species_id": "051", "level": 40}], "P2", [{"species_id": "004", "level": 40}]
    )
    st_cor2 = create_battle(
        catalog, open_rule, "P1", [{"species_id": "051", "level": 40}], "P2", [{"species_id": "004", "level": 40}]
    )
    st_cor2.active_unit(2).statuses["poison"] = {"pct": 0.08, "turns": 2}
    execute_battle_turn(catalog, st_cor1, {"type": "skill", "skill_id": "DA1"}, {"type": "skill", "skill_id": "TE1"}, rng=random.Random(6))
    execute_battle_turn(catalog, st_cor2, {"type": "skill", "skill_id": "DA1"}, {"type": "skill", "skill_id": "TE1"}, rng=random.Random(6))
    dmg_no_dot = st_cor1.active_unit(2).max_hp - st_cor1.active_unit(2).hp
    dmg_with_dot = st_cor2.active_unit(2).max_hp - st_cor2.active_unit(2).hp
    assert dmg_with_dot > dmg_no_dot

    # 7. P_052_LIGHTNING_SPEED (#052): +40 SPD & +15% ATK on turn 1 -> goes BEFORE faster Heroic #056!
    st_spd = create_battle(
        catalog, open_rule, "P1", [{"species_id": "052", "level": 40}], "P2", [{"species_id": "056", "level": 40}]
    )
    execute_battle_turn(catalog, st_spd, {"type": "skill", "skill_id": "EL1"}, {"type": "skill", "skill_id": "TI1"}, rng=random.Random(7))
    assert "Thiên Lôi Chiến Thần" in st_spd.logs[1]

    # 8. P_053_ASTRAL_BALANCE (#053): -1 CD on elemental crit (LI hits DA x2.0!)
    st_ast = create_battle(
        catalog, open_rule, "P1", [{"species_id": "053", "level": 40}], "P2", [{"species_id": "008", "level": 40}]
    )
    st_ast.active_unit(1).cooldowns["SIG_053_S4"] = 3
    execute_battle_turn(catalog, st_ast, {"type": "skill", "skill_id": "LI1"}, {"type": "skill", "skill_id": "DA1"}, rng=random.Random(8))
    assert any("Hào Quang Cân Bằng" in l for l in st_ast.logs)
    assert st_ast.active_unit(1).cooldowns["SIG_053_S4"] == 1  # -1 passive + -1 end-of-turn!


def test_weekly_arena_rules_and_3v3_auto_battle():
    catalog = load_catalog(ROOT / "data", active_phase=1)
    assert len(WEEKLY_RULES) == 8

    ok, _ = validate_team_for_rule(catalog, RULES_BY_ID["underdog_cup"], ["001", "009", "039"])
    assert ok is True
    ok_bad, _ = validate_team_for_rule(catalog, RULES_BY_ID["underdog_cup"], ["001", "009", "056"])
    assert ok_bad is False

    ok_fi, _ = validate_team_for_rule(catalog, RULES_BY_ID["fire_ice_fury"], ["001", "002", "006"])
    assert ok_fi is False  # Sea banned

    # Full 3v3 auto-battle finishes cleanly with valid winner
    st = create_battle(
        catalog,
        RULES_BY_ID["open_masters"],
        "TeamA",
        [{"species_id": "056", "level": 40, "stars": 5}, {"species_id": "054", "level": 35}, {"species_id": "001", "level": 30}],
        "TeamB",
        [{"species_id": "055", "level": 40, "stars": 5}, {"species_id": "051", "level": 35}, {"species_id": "045", "level": 35}],
    )
    run_auto_battle(catalog, st, rng=random.Random(123))
    assert st.winner_side in (1, 2)
    assert st.turn >= 2


@pytest.mark.asyncio
async def test_arena_settlement_idempotent_and_elo_bounds(tmp_path: Path):
    w_new, l_new = calc_elo_change(1000, 1000)
    assert 1008 <= w_new <= 1040 and 960 <= l_new <= 992

    db = await open_db(tmp_path / "arena.db")
    try:
        await ensure_player(db, 4001, "Winner", now=1_700_000_000)
        g_before = (await get_balances(db, 4001))["gold"]

        res1 = await settle_arena_match(
            db, "m-001", "2026-W48", "open_masters", 4001, None, 1, {"turns": 5}, now=1_700_000_100
        )
        assert res1["already_settled"] is False
        assert res1["is_pvp"] is False
        assert res1["p1_elo_after"] == 1000 and res1["p1_elo_before"] == 1000
        assert (await get_balances(db, 4001))["gold"] == g_before + 600

        # Calling settle a second time MUST NOT double-reward!
        res2 = await settle_arena_match(
            db, "m-001", "2026-W48", "open_masters", 4001, None, 1, {"turns": 5}, now=1_700_000_105
        )
        assert res2["already_settled"] is True
        assert (await get_balances(db, 4001))["gold"] == g_before + 600

        # Real PvP match (p2_id != None) DOES update both players' ELO!
        await ensure_player(db, 4002, "Loser", now=1_700_000_000)
        res_pvp = await settle_arena_match(
            db, "m-pvp-001", "2026-W48", "open_masters", 4001, 4002, 1, {"turns": 5}, now=1_700_000_200
        )
        assert res_pvp["is_pvp"] is True
        assert res_pvp["p1_elo_after"] > 1000
        assert res_pvp["p2_elo_after"] < 1000
        cur_e = await db.execute("SELECT user_id, arena_elo FROM players WHERE user_id IN (4001, 4002)")
        elos = {int(r["user_id"]): int(r["arena_elo"]) for r in await cur_e.fetchall()}
        assert elos[4001] == res_pvp["p1_elo_after"] and elos[4002] == res_pvp["p2_elo_after"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_render_battle_3v3_and_wild_spawn(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=1)
    await pool.start()
    try:
        renderer = CardRenderer(pool, catalog, ROOT / "assets", tmp_path / "cache")
        wild_png = await renderer.render_wild_spawn("056", is_shiny=True, party_buff_active=True)
        assert wild_png[:8] == b"\x89PNG\r\n\x1a\n" and len(wild_png) > 20_000

        st = create_battle(
            catalog,
            RULES_BY_ID["open_masters"],
            "AnhNam",
            [{"species_id": "056", "level": 40, "stars": 5}, {"species_id": "001", "level": 30}, {"species_id": "054", "level": 35}],
            "MinhPro",
            [{"species_id": "001", "level": 32, "stars": 3}, {"species_id": "055", "level": 38}, {"species_id": "049", "level": 35}],
        )
        execute_battle_turn(catalog, st, {"type": "skill", "skill_id": "SIG_056_S4"}, {"type": "skill", "skill_id": "FL4"}, rng=random.Random(10))
        battle_png = await renderer.render_battle_3v3(st, RULES_BY_ID["open_masters"].name_vi)
        assert battle_png[:8] == b"\x89PNG\r\n\x1a\n" and len(battle_png) > 35_000
    finally:
        await pool.close()


def test_ronglac_command_requires_administrator_permission():
    from bot.cogs.combat_wild import CombatWildCog

    cmd = CombatWildCog.cmd_spawn_wild
    assert cmd.default_permissions is not None
    assert cmd.default_permissions.administrator is True


@pytest.mark.asyncio
async def test_admin_spawn_wild_forced_rarity_choices(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "forced_wild.db")
    try:
        for r in ("C", "R", "VR", "E", "L"):
            sp = await spawn_wild_dragon(db, catalog, channel_id=1, forced_rarity=r, now=1_700_000_000)
            assert sp["rarity"] == r
            assert catalog.dragons[sp["species_id"]].rarity == r
            assert sp["name_vi"] == catalog.dragons[sp["species_id"]].name_vi

        with pytest.raises(ValueError, match="Độ hiếm không hợp lệ"):
            await spawn_wild_dragon(db, catalog, channel_id=1, forced_rarity="H", now=1_700_000_001)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_wild_spawn_rarity_tier_distribution(tmp_path: Path):
    """Rarity tier must be picked BEFORE species so C (~35%) >= R (~32%) > VR (~18%) > E (~11%) > L (~4%)."""
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "dist.db")
    rng = random.Random(2026)
    counts = {"C": 0, "R": 0, "VR": 0, "E": 0, "L": 0}
    try:
        for i in range(400):
            sp = await spawn_wild_dragon(db, catalog, channel_id=1, now=1_700_000_000 + i, rng=rng)
            counts[sp["rarity"]] += 1
    finally:
        await db.close()
    assert counts["C"] > counts["VR"] > counts["E"] > counts["L"]
    assert 100 <= counts["C"] <= 180
    assert 90 <= counts["R"] <= 165


@pytest.mark.asyncio
async def test_arena_energy_cooldown_regen_pvp_guard_and_gem_refill(tmp_path: Path):
    """Anti-spam Arena Energy: 6 max, 20s cooldown, 30m regen, 30m same-target PvP lock, 15 Gems refill."""
    from bot.engine.battle_engine import (
        ARENA_MAX_ENERGY,
        ARENA_REFILL_GEMS,
        ARENA_REGEN_SEC,
        consume_arena_energy,
        get_arena_energy,
        refill_arena_energy_with_gems,
    )

    db = await open_db(tmp_path / "arena_energy.db")
    t0 = 1_700_000_000
    try:
        await ensure_player(db, 4101, "FighterA", now=t0)
        await ensure_player(db, 4102, "FighterB", now=t0)

        # Match 1 succeeds (6 -> 5)
        r1 = await consume_arena_energy(db, 4101, target_user_id=4102, now=t0)
        assert r1["ok"] is True and r1["energy_left"] == ARENA_MAX_ENERGY - 1

        # Immediate spam (5s later) blocked by 20s cooldown
        r_spam = await consume_arena_energy(db, 4101, now=t0 + 5)
        assert r_spam["ok"] is False and r_spam["reason"] == "COOLDOWN"

        # Settle PvP match against 4102, then verify same-target guard blocks rematch within 30m
        await settle_arena_match(db, "pvp-1", "2026-W48", "open_masters", 4101, 4102, 1, {}, now=t0 + 10)
        r_bully = await consume_arena_energy(db, 4101, target_user_id=4102, now=t0 + 30)
        assert r_bully["ok"] is False and r_bully["reason"] == "SAME_TARGET_COOLDOWN"

        # Burn remaining 5 energy (spaced 25s apart) -> 7th match blocked with NO_ENERGY
        for i in range(5):
            ri = await consume_arena_energy(db, 4101, now=t0 + 30 + i * 25)
            assert ri["ok"] is True
        r_empty = await consume_arena_energy(db, 4101, now=t0 + 200)
        assert r_empty["ok"] is False and r_empty["reason"] == "NO_ENERGY"

        # After 30 minutes, 1 energy regenerates automatically
        en_after = await get_arena_energy(db, 4101, now=t0 + ARENA_REGEN_SEC)
        assert en_after["energy"] == 1

        # Refill with 15 Gems restores 6/6 and deducts exact 15 Gems (State Delta Assertion)
        gems_before = (await get_balances(db, 4101))["gems"]
        ref = await refill_arena_energy_with_gems(db, 4101, now=t0 + 210)
        assert ref["energy"] == ARENA_MAX_ENERGY and ref["gems_spent"] == ARENA_REFILL_GEMS
        assert (await get_balances(db, 4101))["gems"] == gems_before - ARENA_REFILL_GEMS
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_wild_spawn_auto_tracker_100_msgs_and_random_30_to_60m_persistent(tmp_path: Path):
    """Auto-spawn requires BOTH >=100 msgs AND random 30m-60m cooldown, persisting across restarts."""
    from bot.engine.wild_spawn import (
        WILD_SPAWN_MAX_INTERVAL_SEC,
        WILD_SPAWN_MIN_INTERVAL_SEC,
        WILD_SPAWN_MSG_THRESHOLD,
        record_wild_spawn_activity,
    )

    db_path = tmp_path / "wild_tracker.db"
    ch_id = 1527174974736040108
    rng = random.Random(2026)
    t0 = 1_700_000_000

    db = await open_db(db_path)
    try:
        # First 99 messages must NOT trigger spawn
        for i in range(WILD_SPAWN_MSG_THRESHOLD - 1):
            r = await record_wild_spawn_activity(db, ch_id, now=t0 + i, rng=rng)
            assert r["should_spawn"] is False
            assert r["msg_count"] == i + 1
            assert WILD_SPAWN_MIN_INTERVAL_SEC <= r["next_interval_sec"] <= WILD_SPAWN_MAX_INTERVAL_SEC
    finally:
        await db.close()

    # Reopen DB (simulates bot restart!) -> 100th message triggers spawn cleanly
    db = await open_db(db_path)
    try:
        r100 = await record_wild_spawn_activity(db, ch_id, now=t0 + 100, rng=rng)
        assert r100["should_spawn"] is True
        assert r100["msg_count"] == 0
        next_cd = r100["next_interval_sec"]
        assert WILD_SPAWN_MIN_INTERVAL_SEC <= next_cd <= WILD_SPAWN_MAX_INTERVAL_SEC

        # Send 100 more messages rapidly within 10 minutes (< next_cd) -> must NOT spawn yet!
        for i in range(WILD_SPAWN_MSG_THRESHOLD):
            r_fast = await record_wild_spawn_activity(db, ch_id, now=t0 + 200 + i, rng=rng)
            assert r_fast["should_spawn"] is False
            assert r_fast["cooldown_left_sec"] > 0

        # Once the rolled random cooldown (30m..60m) has elapsed, next message triggers spawn!
        r_due = await record_wild_spawn_activity(db, ch_id, now=t0 + 100 + next_cd, rng=rng)
        assert r_due["should_spawn"] is True
        assert r_due["msg_count"] == 0
        assert WILD_SPAWN_MIN_INTERVAL_SEC <= r_due["next_interval_sec"] <= WILD_SPAWN_MAX_INTERVAL_SEC
    finally:
        await db.close()
