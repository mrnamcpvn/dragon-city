from __future__ import annotations

import random
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.battle_engine import run_auto_battle
from bot.engine.catalog import load_catalog
from bot.engine.dungeon_engine import (
    DUNGEON_WINGS,
    build_dungeon_battle,
    claim_dungeon_stage_victory,
    get_dungeon_overview,
)
from bot.engine.economy import ensure_player, get_balances
from bot.engine.empower_engine import get_player_orbs
from bot.engine.world_boss_engine import (
    BOSS_ROTATION,
    CLEAR_REWARD_FOOD,
    CLEAR_REWARD_GEMS,
    CLEAR_REWARD_GOLD,
    CLEAR_REWARD_ORBS,
    RANK_BONUSES,
    WORLD_BOSS_COOLDOWN_SEC,
    WORLD_BOSS_DAILY_ATTEMPTS,
    attack_world_boss,
    claim_world_boss_clear_reward,
    compute_dynamic_boss_scaling,
    ensure_daily_world_boss,
    get_world_boss_snapshot,
)
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool
from bot.views.pve_views import (
    build_dungeon_embed,
    build_world_boss_embed,
    format_dungeon_reward_summary,
    get_boss_sprite_path,
)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ASSETS_DIR = ROOT / "assets"


@pytest.mark.asyncio
async def test_dungeon_progression_rewards_idempotency_and_weekly_reset(tmp_path: Path):
    # Verify all Dungeon enemies & orb rewards exist even in active_phase=1 (live VPS default!)
    catalog = load_catalog(DATA_DIR, active_phase=1)
    for wing in DUNGEON_WINGS.values():
        for st in wing.stages:
            for sid, _, _ in st.enemies:
                assert sid in catalog.dragons, f"Missing enemy species {sid} in phase 1"
            if st.orb_species_id:
                assert st.orb_species_id in catalog.dragons, f"Missing orb species {st.orb_species_id}"

    db = await open_db(tmp_path / "dungeon.db")
    t0 = 1_796_010_000  # Week A
    try:
        await ensure_player(db, 7001, "DungeonHero", now=t0)
        ov0 = await get_dungeon_overview(db, 7001, now=t0)
        assert len(ov0["wings"]) == 3
        assert all(w["cleared_stage"] == 0 for w in ov0["wings"])

        # Cannot skip Stage 2 before clearing Stage 1
        with pytest.raises(ValueError, match="vượt qua Ải 1"):
            await claim_dungeon_stage_victory(db, catalog, 7001, "orb_tower", 2, now=t0)

        # Build & run a genuine 3v3 battle against Stage 1
        strong_team = [
            {"species_id": "049", "level": 35, "stars": 2},
            {"species_id": "050", "level": 35, "stars": 2},
            {"species_id": "052", "level": 35, "stars": 2},
        ]
        state, stage1 = build_dungeon_battle(catalog, "DungeonHero", strong_team, "orb_tower", 1)
        run_auto_battle(catalog, state, rng=random.Random(42))
        assert state.winner_side == 1

        # Clear all 6 stages of orb_tower and check exact rewards
        bal_before = await get_balances(db, 7001)
        total_gold = total_food = total_gems = 0
        for s_no in range(1, 7):
            res = await claim_dungeon_stage_victory(db, catalog, 7001, "orb_tower", s_no, now=t0 + s_no)
            assert res["already_cleared"] is False
            total_gold += res["gold_reward"]
            total_food += res["food_reward"]
            total_gems += res["gems_reward"]
            assert (s_no == 6) == res["wing_completed"]
            summary = format_dungeon_reward_summary(res)
            assert "VƯỢT ẢI THÀNH CÔNG" in summary

        bal_after = await get_balances(db, 7001)
        assert bal_after["gold"] == bal_before["gold"] + total_gold
        assert bal_after["food"] == bal_before["food"] + total_food
        assert bal_after["gems"] == bal_before["gems"]  # Strict zero-Gem rule for PvE!
        assert total_gems == 0

        # Zero Golden Nets / Breed Stones in PvE (strictly Donate-shop items!)
        cur_items = await db.execute("SELECT golden_nets, breed_stones FROM players WHERE user_id = 7001")
        irow = await cur_items.fetchone()
        assert int(irow["golden_nets"]) == 0 and int(irow["breed_stones"]) == 0

        orbs = await get_player_orbs(db, 7001)
        assert orbs["009"] == 15
        assert orbs["053"] == 25

        # Idempotent double-claim on Stage 6 -> no duplicate payout
        dup = await claim_dungeon_stage_victory(db, catalog, 7001, "orb_tower", 6, now=t0 + 20)
        assert dup["already_cleared"] is True
        assert (await get_balances(db, 7001))["gold"] == bal_after["gold"]

        # Clear all 6 stages of gold_vault -> pure Gold/Food (0 breed_stones, 0 gems!)
        for s_no in range(1, 7):
            await claim_dungeon_stage_victory(db, catalog, 7001, "gold_vault", s_no, now=t0 + 30 + s_no)
        cur2 = await db.execute("SELECT breed_stones, golden_nets FROM players WHERE user_id = 7001")
        row2 = await cur2.fetchone()
        assert int(row2["breed_stones"]) == 0 and int(row2["golden_nets"]) == 0

        # Embed renders cleanly for both completed and incomplete wings
        ov1 = await get_dungeon_overview(db, 7001, now=t0 + 50)
        emb_done = build_dungeon_embed(catalog, "DungeonHero", ov1, "orb_tower")
        assert "ĐÃ HOÀN THÀNH" in emb_done.fields[0].name
        emb_next = build_dungeon_embed(catalog, "DungeonHero", ov1, "food_trial")
        assert "Ải Kế Tiếp" in emb_next.fields[0].name

        # Next week (+7 days) resets all wings back to 0/6!
        ov_next_week = await get_dungeon_overview(db, 7001, now=t0 + 7 * 86_400)
        assert ov_next_week["week_id"] != ov1["week_id"]
        assert all(w["cleared_stage"] == 0 for w in ov_next_week["wings"])
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_world_boss_coop_shared_hp_last_hit_and_mvp_rewards(tmp_path: Path):
    catalog = load_catalog(DATA_DIR, active_phase=1)
    for sid, _ in BOSS_ROTATION:
        assert sid in catalog.dragons, f"Boss species {sid} missing from phase 1"

    db = await open_db(tmp_path / "boss.db")
    t0 = 1_796_010_000  # fixed VN morning
    try:
        for uid, name in ((8001, "CarryA"), (8002, "AllyB"), (8003, "SniperC"), (8004, "LeecherD")):
            await ensure_player(db, uid, name, now=t0)
        # Give CarryA Lv.38 3* dragons in DB so dynamic Boss scaling sizes Boss HP appropriately!
        await db.execute(
            "UPDATE player_dragons SET species_id = '049', level = 38, stars = 3 WHERE user_id = 8001"
        )

        team_strong = [
            {"species_id": "049", "level": 38, "stars": 3},
            {"species_id": "052", "level": 38, "stars": 3},
            {"species_id": "053", "level": 38, "stars": 3},
        ]
        team_mid = [
            {"species_id": "001", "level": 12, "stars": 0},
            {"species_id": "002", "level": 12, "stars": 0},
        ]

        boss = await ensure_daily_world_boss(db, catalog, now=t0)
        assert boss["status"] == "ACTIVE"
        boss_id = int(boss["boss_id"])
        boss_sid = str(boss["species_id"])
        max_hp = int(boss["max_hp"])

        # Player A attacks #1
        r1 = await attack_world_boss(db, catalog, 8001, "CarryA", team_strong, now=t0, rng=random.Random(1))
        assert r1["damage_dealt"] > 0
        assert r1["hp_after"] == max_hp - r1["damage_dealt"]
        assert r1["attacks_left"] == WORLD_BOSS_DAILY_ATTEMPTS - 1
        assert r1["killed"] is False

        # Cooldown blocks immediate second hit
        with pytest.raises(ValueError, match="hồi sức"):
            await attack_world_boss(db, catalog, 8001, "CarryA", team_strong, now=t0 + 10, rng=random.Random(2))

        # Player A uses hits #2 and #3 after cooldown
        r2 = await attack_world_boss(db, catalog, 8001, "CarryA", team_strong, now=t0 + WORLD_BOSS_COOLDOWN_SEC + 1, rng=random.Random(3))
        r3 = await attack_world_boss(db, catalog, 8001, "CarryA", team_strong, now=t0 + 2 * WORLD_BOSS_COOLDOWN_SEC + 2, rng=random.Random(4))
        assert r3["attacks_left"] == 0

        # 4th attempt same day rejected
        with pytest.raises(ValueError, match="dùng hết"):
            await attack_world_boss(db, catalog, 8001, "CarryA", team_strong, now=t0 + 3 * WORLD_BOSS_COOLDOWN_SEC + 5, rng=random.Random(5))

        # Player B contributes co-op damage
        rb = await attack_world_boss(db, catalog, 8002, "AllyB", team_mid, now=t0 + 20, rng=random.Random(6))
        assert rb["damage_dealt"] > 0
        assert rb["hp_before"] == r3["hp_after"] or rb["hp_after"] < rb["hp_before"]

        # Cannot claim clear reward while Boss is still ACTIVE
        with pytest.raises(ValueError, match="chưa bị hạ gục"):
            await claim_world_boss_clear_reward(db, catalog, 8001, now=t0 + 200)

        # Active embed renders cleanly
        snap_active = await get_world_boss_snapshot(db, catalog, 8001, now=t0 + 200)
        emb_active = build_world_boss_embed(catalog, "CarryA", snap_active, has_thumbnail=False)
        assert "HP Chung Toàn Server" in emb_active.description

        # Simulate Boss Bar #1 down to 250 HP -> Player C breaks Bar #1 (NO Last-Hit bonus!) and spawns Bar #2!
        await db.execute("UPDATE world_bosses SET current_hp = 250 WHERE boss_id = ?", (boss_id,))
        c_bal_before = await get_balances(db, 8003)
        rc = await attack_world_boss(db, catalog, 8003, "SniperC", team_mid, now=t0 + 210, rng=random.Random(7))
        assert rc["killed"] is True
        assert rc["bars_broken_this_hit"] >= 1
        assert rc["current_bar"] >= 2
        assert rc["hp_after"] > 0
        assert rc["last_hit_gems"] == 0
        assert rc["last_hit_orbs"] == 0
        assert rc["last_hit_gold"] == 0
        assert rc["last_hit_golden_nets"] == 0

        c_bal_after = await get_balances(db, 8003)
        assert c_bal_after["gems"] == c_bal_before["gems"]
        assert c_bal_after["gold"] == c_bal_before["gold"] + rc["hit_gold"]  # Only normal hit gold, 0 KS bonus!
        assert (await get_player_orbs(db, 8003)).get(boss_sid, 0) == 0

        # Non-participant LeecherD still cannot claim Clear Reward before attacking
        with pytest.raises(ValueError, match="chưa tham gia"):
            await claim_world_boss_clear_reward(db, catalog, 8004, now=t0 + 220)

        # Rank 2 participant AllyB gets Co-op Clear + Rank 2 bonus!
        b_bal_before = await get_balances(db, 8002)
        claim_b = await claim_world_boss_clear_reward(db, catalog, 8002, now=t0 + 225)
        assert claim_b["rank"] in (2, 3) and claim_b["is_mvp"] is False
        assert claim_b["gems_reward"] == 0
        assert claim_b["gold_reward"] == CLEAR_REWARD_GOLD + RANK_BONUSES[claim_b["rank"]]["gold"]
        assert claim_b["orbs_reward"] == CLEAR_REWARD_ORBS + RANK_BONUSES[claim_b["rank"]]["orbs"]
        assert claim_b["food_reward"] == CLEAR_REWARD_FOOD + RANK_BONUSES[claim_b["rank"]]["food"]
        assert (await get_balances(db, 8002))["gems"] == b_bal_before["gems"]
        assert (await get_balances(db, 8002))["gold"] == b_bal_before["gold"] + claim_b["gold_reward"]

        # Rank 3 participant SniperC gets Co-op Clear + Rank 2/3 bonus!
        claim_c = await claim_world_boss_clear_reward(db, catalog, 8003, now=t0 + 228)
        assert claim_c["rank"] in (2, 3) and claim_c["is_mvp"] is False
        assert claim_c["orbs_reward"] == CLEAR_REWARD_ORBS + RANK_BONUSES[claim_c["rank"]]["orbs"]

        # Multi-Bar Endless Boss: LeecherD CAN still attack Bar #2+ instead of being locked out!
        rd = await attack_world_boss(db, catalog, 8004, "LeecherD", team_mid, now=t0 + 229, rng=random.Random(8))
        assert rd["damage_dealt"] > 0

        # Top-1 Damage CarryA gets Co-op Clear + Rank 1 bonus (0 Gems, 0 Breed Stones)!
        a_bal_before = await get_balances(db, 8001)
        claim_a = await claim_world_boss_clear_reward(db, catalog, 8001, now=t0 + 230)
        assert claim_a["rank"] == 1 and claim_a["is_mvp"] is True
        assert claim_a["gems_reward"] == 0
        assert claim_a["breed_stones_reward"] == 0
        assert claim_a["orbs_reward"] == CLEAR_REWARD_ORBS + RANK_BONUSES[1]["orbs"]
        assert claim_a["gold_reward"] == CLEAR_REWARD_GOLD + RANK_BONUSES[1]["gold"]
        assert claim_a["food_reward"] == CLEAR_REWARD_FOOD + RANK_BONUSES[1]["food"]
        assert (await get_balances(db, 8001))["gems"] == a_bal_before["gems"]
        assert (await get_balances(db, 8001))["gold"] == a_bal_before["gold"] + claim_a["gold_reward"]

        # Double claim rejected
        with pytest.raises(ValueError, match="đã nhận quà"):
            await claim_world_boss_clear_reward(db, catalog, 8001, now=t0 + 235)

        # Snapshot & sprite path check
        snap_done = await get_world_boss_snapshot(db, catalog, 8001, now=t0 + 240)
        assert snap_done["killer_name"] == "SniperC"
        assert snap_done["bars_broken"] >= 1
        sprite = get_boss_sprite_path(ASSETS_DIR, catalog, boss_sid)
        assert sprite is not None and sprite.exists()
        emb_done = build_world_boss_embed(catalog, "CarryA", snap_done, has_thumbnail=True)
        assert emb_done.description
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_world_boss_3v1_and_dungeon_battle_png_render(tmp_path: Path):
    """Real Playwright E2E render check for 3v1 World Boss & 3v3 Dungeon Battle PNGs."""
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "render_pve.db")
    pool = RenderPool(max_pages=1)
    await pool.start()
    try:
        renderer = CardRenderer(pool, catalog, ASSETS_DIR, tmp_path / "cache")
        await ensure_player(db, 8101, "Tester", now=1_796_010_000)
        team = [
            {"species_id": "049", "level": 30, "stars": 1},
            {"species_id": "050", "level": 28, "stars": 1},
            {"species_id": "052", "level": 26, "stars": 0},
        ]

        # 1. Dungeon 3v3 battle PNG
        d_state, stage = build_dungeon_battle(catalog, "Tester", team, "orb_tower", 1)
        run_auto_battle(catalog, d_state, rng=random.Random(11))
        d_png = await renderer.render_battle_3v3(d_state, f"🔮 {stage.title_vi}")
        assert d_png[:8] == b"\x89PNG\r\n\x1a\n" and len(d_png) > 20_000

        # 2. World Boss 3v1 battle PNG (p2_bench is empty!)
        wb_res = await attack_world_boss(
            db, catalog, 8101, "Tester", team, now=1_796_010_000, rng=random.Random(22)
        )
        wb_png = await renderer.render_battle_3v3(wb_res["battle_state"], wb_res["boss_name"])
        assert wb_png[:8] == b"\x89PNG\r\n\x1a\n" and len(wb_png) > 20_000
    finally:
        await pool.close()
        await db.close()


def test_world_boss_never_heals_or_shields_below_45_pct_hp():
    """Regression test: All 8 rotating Bosses at <40% HP (especially #052 with LI3 heal_self) never heal 26k+ HP."""
    from bot.engine.world_boss_engine import _simulate_boss_raid_battle

    catalog = load_catalog(DATA_DIR, active_phase=1)
    # Exact team from live report: #046 Lv.13 1*, #041 Lv.13 1*, #015 Lv.13 0*
    counter_team = [
        {"species_id": "046", "level": 13, "stars": 1},
        {"species_id": "041", "level": 13, "stars": 1},
        {"species_id": "015", "level": 13, "stars": 0},
    ]
    for sid, title in BOSS_ROTATION:
        boss_row = {
            "boss_id": 99,
            "species_id": sid,
            "boss_name": title,
            "max_hp": 220_000,
            "current_hp": 80_000,  # < 40% HP -> previously triggered AI heal_self priority!
            "boss_level": 28,
        }
        state, dmg = _simulate_boss_raid_battle(catalog, "BossTester", counter_team, boss_row, random.Random(42))
        assert dmg >= 1_500, f"Boss #{sid} ({title}) only took {dmg} dmg — heal/shield leak!"
        assert state.p2_team[0].hp == 80_000 - dmg
        assert state.p2_team[0].shield == 0


@pytest.mark.asyncio
async def test_world_boss_dynamic_auto_scaling_prevents_solo(tmp_path: Path):
    """Verify Boss Level & HP auto-scale smoothly as the server levels up from Lv.8 to Lv.36+."""
    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "boss_scale.db")
    t0 = 1_796_020_000
    try:
        # Early server: 8 players with starter Lv.1-8 dragons
        for i in range(1, 9):
            await ensure_player(db, 8500 + i, f"P{i}", now=t0)
            await db.execute("UPDATE player_dragons SET level = 8 WHERE user_id = ?", (8500 + i,))
        lv_early, hp_early = await compute_dynamic_boss_scaling(db, catalog)
        assert 16 <= lv_early <= 20
        assert 140_000 <= hp_early <= 250_000

        # Late-game server: players upgrade to Lv.36 3* Legendaries
        for i in range(1, 9):
            await db.execute(
                "UPDATE player_dragons SET species_id = '049', level = 36, stars = 3 WHERE user_id = ?",
                (8500 + i,),
            )
        lv_late, hp_late = await compute_dynamic_boss_scaling(db, catalog)
        assert lv_late == 40
        assert hp_late > hp_early * 3  # Scales massively so 1 Lv.36 player cannot solo!
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_world_boss_multibar_discord_claim_button_and_embed_sync(tmp_path: Path):
    """Regression: breaking Bar #1 keeps status ACTIVE (Multi-Bar), so Discord btn_claim MUST unlock and embed MUST explain Thanh #2."""
    from bot.views.pve_views import WorldBossView
    from bot.engine.hub_engine import get_player_hub_snapshot
    from bot.views.hub_quest_views import build_hub_embed

    catalog = load_catalog(DATA_DIR, active_phase=1)
    db = await open_db(tmp_path / "boss_discord_ui.db")
    t0 = 1_796_030_000
    try:
        await ensure_player(db, 8801, "RaidLeader", now=t0)
        boss = await ensure_daily_world_boss(db, catalog, now=t0)
        boss_id = int(boss["boss_id"])

        # Before Bar #1 is broken: attack enabled, claim disabled
        snap_before = await get_world_boss_snapshot(db, catalog, 8801, now=t0)
        view_before = WorldBossView(bot=None, snap=snap_before)  # type: ignore[arg-type]
        assert view_before.btn_attack.disabled is False
        assert view_before.btn_claim.disabled is True

        # Reduce Bar #1 HP to 100 and break it -> rolls over to Bar #2 while status stays ACTIVE
        await db.execute("UPDATE world_bosses SET current_hp = 100 WHERE boss_id = ?", (boss_id,))
        await db.commit()
        team = [
            {"species_id": "049", "level": 35, "stars": 2},
            {"species_id": "052", "level": 35, "stars": 2},
        ]
        res = await attack_world_boss(db, catalog, 8801, "RaidLeader", team, now=t0 + 5, rng=random.Random(99))
        assert res["bars_broken_this_hit"] >= 1
        assert res["current_bar"] >= 2

        # After Bar #1 is broken: status is still ACTIVE, yet btn_claim MUST be enabled & embed MUST show Thanh #2!
        snap_after = await get_world_boss_snapshot(db, catalog, 8801, now=t0 + 10)
        assert snap_after["boss"]["status"] == "ACTIVE"
        assert snap_after["bars_broken"] >= 1
        assert snap_after["can_claim_clear"] is True

        view_after = WorldBossView(bot=None, snap=snap_after)  # type: ignore[arg-type]
        assert view_after.btn_attack.disabled is False
        assert view_after.btn_claim.disabled is False, "btn_claim remained disabled after Bar #1 was broken!"

        emb_after = build_world_boss_embed(catalog, "RaidLeader", snap_after, has_thumbnail=False)
        assert f"Thanh #{snap_after['current_bar']}" in emb_after.description
        assert "Nhận Quà Hạ Boss" in emb_after.description

        # Hub snapshot & embed also reflect Multi-Bar state accurately
        hub_snap = await get_player_hub_snapshot(db, catalog, 8801, now=t0 + 10)
        assert hub_snap["boss_bars_broken"] >= 1
        assert hub_snap["boss_current_bar"] >= 2
        assert hub_snap["boss_can_claim"] is True
        hub_emb = build_hub_embed(hub_snap)
        assert any("Nhận Quà" in f.value for f in hub_emb.fields)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_web_boss_attack_multibar_replay_and_tcg_quest_credit(tmp_path: Path):
    """Regression: Web quick-attack sets winner_side=1 & explains Bar rollover; Web TCG Boss credits attack_boss quest."""
    from fastapi.testclient import TestClient
    from bot.engine.quest_engine import get_quest_hub_state
    from web.app import app
    from web.security import PLAYER_COOKIE, PLAYER_CSRF_COOKIE, dumps_player_session

    db_path = tmp_path / "web_boss_fix.db"
    db = await open_db(db_path)
    uid = 88901
    try:
        await ensure_player(db, uid, "WebBossTester")
        await db.execute(
            "UPDATE player_dragons SET species_id = '049', level = 35, stars = 2 WHERE user_id = ?",
            (uid,),
        )
        await db.commit()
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

        # Ensure boss exists and set Bar #1 HP low so quick attack breaks Bar #1
        c0 = client.get("/api/portal/me/combat").json()
        assert c0["ok"] is True
        db2 = await open_db(db_path)
        try:
            await db2.execute("UPDATE world_bosses SET current_hp = 100")
            await db2.commit()
        finally:
            await db2.close()

        # 1. Quick attack breaks Bar #1 -> replay winner_side == 1, message mentions Thanh #2, claim_clear unlocked!
        atk = client.post("/api/portal/me/boss/attack", headers=hdrs).json()
        assert atk["ok"] is True
        assert atk["bars_broken_this_hit"] >= 1
        assert atk["current_bar"] >= 2
        assert atk["replay"]["winner_side"] == 1
        assert "Thanh #2" in atk["message"] or "THANH MÁU" in atk["message"].upper()

        c1 = client.get("/api/portal/me/combat").json()
        assert c1["world_boss"]["bars_broken"] >= 1
        assert c1["world_boss"]["can_claim_clear"] is True

        cl = client.post("/api/portal/me/boss/claim_clear", headers=hdrs).json()
        assert cl["ok"] is True and cl["orbs_reward"] > 0

        # 2. TCG Boss battle credits daily quest d_boss ('attack_boss')!
        db3 = await open_db(db_path)
        try:
            # Reset cooldown and daily quest progress to test TCG quest credit in isolation
            await db3.execute("UPDATE world_boss_attacks SET last_hit_at = 0 WHERE user_id = ?", (uid,))
            await db3.execute("DELETE FROM player_quest_progress WHERE user_id = ?", (uid,))
            await db3.commit()
        finally:
            await db3.close()

        st_res = client.post("/api/portal/me/boss/card_battle/start", headers=hdrs).json()
        assert st_res["ok"] is True
        act_res = client.post(
            "/api/portal/me/boss/card_battle/act",
            json={"session_id": st_res["board"]["session_id"], "type": "auto_finish"},
            headers=hdrs,
        ).json()
        assert act_res["ok"] is True and act_res["board"]["finished"] is True

        db4 = await open_db(db_path)
        try:
            qstate = await get_quest_hub_state(db4, uid)
            d_boss = next(q for q in qstate["daily"] if q["quest_id"] == "d_boss")
            assert d_boss["progress"] >= 1, "Web TCG World Boss battle failed to credit daily attack_boss quest!"
        finally:
            await db4.close()
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db



