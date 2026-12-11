from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from bot.db.schema import open_db
from bot.engine.alliance_engine import (
    CYCLE_SECONDS,
    VN_TZ,
    claim_alliance_chest,
    ensure_alliances_and_cycle,
    get_alliance_hub_snapshot,
    join_or_switch_alliance,
    record_alliance_action,
)
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from bot.engine.empower_engine import empower_dragon, grant_orbs_in_tx, summon_dragon_from_orbs
from bot.engine.joker_engine import (
    calc_max_joker_usable,
    get_player_joker_orbs,
    grant_joker_orbs_in_tx,
    is_happy_hour,
)
from bot.engine.perk_rank_engine import get_player_perks
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_two_alliance_rivalry_balance_settlement_and_chest_zero_gems(tmp_path: Path):
    db = await open_db(tmp_path / "m11_ally.db")
    try:
        t0 = int(datetime.datetime(2026, 6, 1, 10, 0, 0, tzinfo=VN_TZ).timestamp())
        for uid, name in ((1, "A1"), (2, "A2"), (3, "A3"), (4, "B1"), (5, "A5"), (6, "B2")):
            await ensure_player(db, uid, name, now=t0)

        cyc = await ensure_alliances_and_cycle(db, now=t0)
        theme_id = cyc["theme"].theme_id

        # Player 1 joins Solar Vanguard (1 vs 0 -> allowed, becomes Bang Chủ!)
        j1 = await join_or_switch_alliance(db, 1, "solar_vanguard", now=t0)
        assert j1["assigned_role"] == "leader"

        # Player 2 trying to make it 2 vs 0 must be blocked by strict 1-member balance guard!
        with pytest.raises(ValueError, match="Cân Bằng 2 Bang Hội"):
            await join_or_switch_alliance(db, 2, "solar_vanguard", now=t0)

        # Balanced 3 vs 3 joins: Solar (1, 2, 5) vs Frost (3, 4, 6)
        await join_or_switch_alliance(db, 3, "frost_legion", now=t0)
        await join_or_switch_alliance(db, 2, "solar_vanguard", now=t0)
        await join_or_switch_alliance(db, 4, "frost_legion", now=t0)
        await join_or_switch_alliance(db, 5, "solar_vanguard", now=t0)
        await join_or_switch_alliance(db, 6, "frost_legion", now=t0)

        # Switching right away is blocked by 7-day anti-hopping cooldown!
        with pytest.raises(ValueError, match="Chống nhảy kèo"):
            await join_or_switch_alliance(db, 1, "frost_legion", now=t0 + 3600)

        # Score points in the current 3-day cycle (using enough actions to clear 300-pt anti-leech gate on any theme!)
        per_action = cyc["theme"].points_per_action
        amt_for_300 = (300 + per_action - 1) // per_action
        solar_opp = 3 if theme_id == "arena_win" else None
        frost_opp = 1 if theme_id == "arena_win" else None
        r_a = await record_alliance_action(db, 1, theme_id, amount=amt_for_300 + 20, opponent_user_id=solar_opp, now=t0 + 100)  # MVP Top 1 in Solar
        assert r_a["credited"] is True and r_a["points_added"] >= 300
        await record_alliance_action(db, 5, theme_id, amount=amt_for_300, opponent_user_id=solar_opp, now=t0 + 150)            # Qualifying non-MVP in Solar
        await record_alliance_action(db, 2, theme_id, amount=max(1, amt_for_300 // 3), opponent_user_id=solar_opp, now=t0 + 180)  # < 300 pts (leech!)
        await record_alliance_action(db, 3, theme_id, amount=amt_for_300, opponent_user_id=frost_opp, now=t0 + 300)            # Qualifying Frost member (loses)

        # Advance past 3-day cycle end -> auto-settles!
        t_next = cyc["ends_at"] + 60
        snap1 = await get_alliance_hub_snapshot(db, 1, now=t_next)
        assert snap1["factions"]["solar_vanguard"]["wins"] == 1
        assert snap1["factions"]["frost_legion"]["wins"] == 0
        assert snap1["claimable_cycle"] is not None
        assert snap1["claimable_cycle"]["won_rivalry"] is True
        assert snap1["claimable_cycle"]["is_mvp"] is True

        # Player 1 (MVP of winning alliance) claims Chest + x10 Victory Bonus + MVP Bonus (ZERO Gems / Shop items!)
        bal_before = await get_balances(db, 1)
        cur_items_pre = await db.execute("SELECT golden_nets, breed_stones FROM players WHERE user_id = 1")
        items_pre = dict(await cur_items_pre.fetchone())
        claimed = await claim_alliance_chest(db, 1, now=t_next)
        assert claimed["won_rivalry"] is True
        assert claimed["is_mvp"] is True
        assert claimed["tier"] == 6
        assert claimed["gold_reward"] == 40_000 + 500_000 + 25_000
        assert claimed["food_reward"] == 20_000 + 50_000 + 15_000
        bal_after = await get_balances(db, 1)
        assert bal_after["gold"] == bal_before["gold"] + claimed["gold_reward"]
        assert bal_after["food"] == bal_before["food"] + claimed["food_reward"]
        assert bal_after["gems"] == bal_before["gems"]  # STRICT: 0 Gems!
        cur_items_post = await db.execute("SELECT golden_nets, breed_stones FROM players WHERE user_id = 1")
        assert dict(await cur_items_post.fetchone()) == items_pre  # STRICT: 0 Golden Nets / 0 Breed Stones!
        assert (await get_player_perks(db, 1))["phoenix"] == 2  # 1 (Tier 6) + 1 (Victory)
        assert (await get_player_perks(db, 1))["damage"] == 2   # 1 (Tier 6) + 1 (Victory)
        j1_orbs = await get_player_joker_orbs(db, 1)
        assert j1_orbs["L"] == 35 + 25
        assert j1_orbs["M"] == 20 + 10 + 10
        assert j1_orbs["H"] == 5 + 5

        # Player 5 (qualifying >= 300 pts, non-MVP in winning alliance) gets Chest + Victory Bonus ONLY (no MVP bonus)
        claimed5 = await claim_alliance_chest(db, 5, now=t_next + 5)
        assert claimed5["won_rivalry"] is True
        assert claimed5["is_mvp"] is False
        assert claimed5["gold_reward"] == 40_000 + 500_000
        assert claimed5["food_reward"] == 20_000 + 50_000
        assert (await get_player_joker_orbs(db, 5))["H"] == 5

        # Double claim rejected
        with pytest.raises(ValueError):
            await claim_alliance_chest(db, 1, cycle_id=cyc["cycle_id"], now=t_next + 10)

        # Player 2 (< 300 pts contributed) cannot leech chest!
        with pytest.raises(ValueError, match="300 điểm"):
            await claim_alliance_chest(db, 2, cycle_id=cyc["cycle_id"], now=t_next + 10)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_joker_orbs_weekday_vs_weekend_happy_hour(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "m11_joker.db")
    try:
        # Wednesday (weekday=2) vs Saturday (weekday=5) in UTC+7
        wed_ts = int(datetime.datetime(2026, 6, 3, 12, 0, 0, tzinfo=VN_TZ).timestamp())
        sat_ts = int(datetime.datetime(2026, 6, 6, 12, 0, 0, tzinfo=VN_TZ).timestamp())
        assert is_happy_hour(wed_ts) is False
        assert is_happy_hour(sat_ts) is True

        assert calc_max_joker_usable(80, 0, True) == 0       # Must have >= 1 real orb!
        assert calc_max_joker_usable(80, 10, False) == 16    # 20% cap on weekdays
        assert calc_max_joker_usable(120, 21, True) == 99    # 99 cap on Happy Hour!

        await ensure_player(db, 3001, "JokerUser", now=wed_ts)
        await apply_currency_delta(db, 3001, "gold", 250_000, "test_joker_gold", now=wed_ts)
        d0 = (await list_player_dragons(db, catalog, 3001))[0]  # Common (#001 or #004), 1* costs 80 orbs

        await db.execute("BEGIN IMMEDIATE")
        await grant_orbs_in_tx(db, 3001, d0["species_id"], 64)
        await grant_joker_orbs_in_tx(db, 3001, "C", 50)
        await grant_orbs_in_tx(db, 3001, "121", 25)           # Pure Dragon (L): summon costs 120
        await grant_joker_orbs_in_tx(db, 3001, "L", 95)
        await db.execute("COMMIT")

        # Weekday: 64 real + 16 joker (=20% of 80) succeeds for 1* empower!
        emp = await empower_dragon(db, catalog, 3001, d0["dragon_uid"], now=wed_ts)
        assert emp["new_stars"] == 1
        assert emp["real_orbs_spent"] == 64
        assert emp["joker_orbs_used"] == 16

        # Weekday: 25 real + 95 joker for Pure Dragon (120) MUST fail (weekday cap is 24 joker!)
        with pytest.raises(ValueError, match="Happy Hour"):
            await summon_dragon_from_orbs(db, catalog, 3001, "121", now=wed_ts)

        # Weekend Happy Hour: 25 real + 95 joker (= 120, <= 99 joker cap!) SUCCEEDS!
        summ = await summon_dragon_from_orbs(db, catalog, 3001, "121", now=sat_ts)
        assert summ["species_id"] == "121"
        assert summ["real_orbs_spent"] == 25
        assert summ["joker_orbs_used"] == 95
        assert summ["happy_hour"] is True
        assert summ["cost_gold"] == 85_000
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_pure_primal_elements_assets_and_ranked_card_render(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    # 12-element symmetry check
    assert catalog.get_element_multiplier("PU", "DA") == 2.0
    assert catalog.get_element_multiplier("PU", "TI") == 2.0
    assert catalog.get_element_multiplier("PR", "PU") == 2.0
    assert catalog.get_element_multiplier("PR", "CH") == 2.0
    assert catalog.get_element_multiplier("PU", "PU") == 0.5

    for sid in ("121", "122", "123", "124", "125", "126"):
        assert sid in catalog.dragons

    pool = RenderPool(max_pages=1)
    await pool.start()
    try:
        renderer = CardRenderer(pool=pool, catalog=catalog, assets_dir=ROOT / "assets", cache_dir=tmp_path / "cache")
        png = await renderer.render_dragon_card(
            "121",
            level=40,
            stars=3,
            is_shiny=False,
            kills=55,
            perks=[{"perk_type": "phoenix", "perk_level": 2}, {"perk_type": "damage", "perk_level": 3}],
            use_cache=False,
        )
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(png) > 25_000
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_gem_shop_perks_and_joker_packs(tmp_path: Path):
    import random
    from bot.engine.economy import apply_currency_delta
    from bot.engine.shop_engine import buy_gem_shop_item

    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "m11_shop.db")
    try:
        await ensure_player(db, 4001, "Shopper", now=1700000000)
        await apply_currency_delta(db, 4001, "gems", 500, "test_topup", ref_id="top:1", now=1700000001)

        r1 = await buy_gem_shop_item(db, catalog, 4001, "perk_chest", now=1700000010, rng=random.Random(1))
        assert r1["cost_gems"] == 40
        assert r1["perk_total"] == 1

        r2 = await buy_gem_shop_item(db, catalog, 4001, "perk_phoenix", now=1700000011)
        assert r2["cost_gems"] == 65
        assert r2["perk_type"] == "phoenix"

        r3 = await buy_gem_shop_item(db, catalog, 4001, "joker_l_pack", now=1700000012)
        assert r3["cost_gems"] == 50 and r3["joker_total"] == 25

        r4 = await buy_gem_shop_item(db, catalog, 4001, "joker_m_pack", now=1700000013)
        assert r4["cost_gems"] == 75 and r4["joker_total"] == 20

        bal = await get_balances(db, 4001)
        assert bal["gems"] == 30 + 500 - (40 + 65 + 50 + 75)
        jokers = await get_player_joker_orbs(db, 4001)
        assert jokers == {"L": 25, "M": 20}
        perks = await get_player_perks(db, 4001)
        assert sum(perks.values()) == 2
        assert perks["phoenix"] >= 1
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_alliance_roles_hierarchy_rbac_notice_and_succession(tmp_path: Path):
    from bot.engine.alliance_roles import (
        ensure_alliance_leaders,
        get_alliance_room_snapshot,
        get_member_role,
        kick_alliance_member,
        leave_alliance,
        set_member_role,
        update_alliance_notice,
    )

    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "m11_roles.db")
    try:
        t0 = 1700000000
        for uid, name in ((1, "Kang"), (2, "Hao"), (3, "Don"), (4, "Quat"), (5, "Dat"), (6, "Phuoc"), (7, "Linh")):
            await ensure_player(db, uid, name, now=t0)

        # Alternate joins so balance guard stays within 1 member
        await join_or_switch_alliance(db, 1, "solar_vanguard", now=t0 + 1)
        await join_or_switch_alliance(db, 5, "frost_legion", now=t0 + 2)
        await join_or_switch_alliance(db, 2, "solar_vanguard", now=t0 + 3)
        await join_or_switch_alliance(db, 6, "frost_legion", now=t0 + 4)
        await join_or_switch_alliance(db, 3, "solar_vanguard", now=t0 + 5)
        await join_or_switch_alliance(db, 7, "frost_legion", now=t0 + 6)
        await join_or_switch_alliance(db, 4, "solar_vanguard", now=t0 + 7)
        await ensure_alliance_leaders(db, now=t0 + 10)

        assert (await get_member_role(db, 1)) == ("solar_vanguard", "leader")
        assert (await get_member_role(db, 5)) == ("frost_legion", "leader")
        assert (await get_member_role(db, 2)) == ("solar_vanguard", "member")

        # Member (2) cannot edit notice or promote
        with pytest.raises(ValueError, match="Bang Chủ"):
            await update_alliance_notice(db, 2, "Hack notice", now=t0 + 11)
        with pytest.raises(ValueError, match="Bang Chủ"):
            await set_member_role(db, 2, 3, "elder", now=t0 + 12)

        # Leader (1) promotes (2) -> co_leader, edits notice
        await set_member_role(db, 1, 2, "co_leader", now=t0 + 13)
        nres = await update_alliance_notice(db, 1, "Anh em đua Rương Cấp 6 tuần này!", now=t0 + 14)
        assert "Rương Cấp 6" in nres["notice_vi"]

        # Co-leader (2) can promote (3) -> elder & edit notice, CANNOT promote (4) -> co_leader!
        await set_member_role(db, 2, 3, "elder", now=t0 + 15)
        with pytest.raises(ValueError, match="Bang Phó"):
            await set_member_role(db, 2, 4, "co_leader", now=t0 + 16)

        # Room snapshot shows structured hierarchy & Guild CP
        room = await get_alliance_room_snapshot(db, catalog, "solar_vanguard", viewer_id=1, now=t0 + 20)
        assert room["can_manage"] is True
        assert room["total_guild_cp"] > 0
        assert [m["role"] for m in room["members"]] == ["leader", "co_leader", "elder", "member"]
        assert room["notice_vi"] == "Anh em đua Rương Cấp 6 tuần này!"

        # Leader (1) kicks (4) with reason -> 24h rejoin block on solar_vanguard!
        kres = await kick_alliance_member(db, 1, 4, reason="AFK 7 ngày", now=t0 + 21)
        assert kres["reason"] == "AFK 7 ngày"
        assert kres["rejoin_cooldown_hours"] == 24
        assert (await get_member_role(db, 4))[0] is None

        # Kicked member (4) cannot spam-rejoin solar_vanguard within 24 hours
        with pytest.raises(ValueError, match="vừa bị kick"):
            await join_or_switch_alliance(db, 4, "solar_vanguard", now=t0 + 3600)

        # After 24h cooldown expires, (4) can rejoin solar_vanguard cleanly (and co_leader (2) can kick Elder/Member!)
        await join_or_switch_alliance(db, 4, "solar_vanguard", now=t0 + 21 + 24 * 3600)
        assert (await get_member_role(db, 4))[0] == "solar_vanguard"
        await kick_alliance_member(db, 2, 4, now=t0 + 21 + 24 * 3600 + 10)
        assert (await get_member_role(db, 4))[0] is None

        # Leader (1) leaves -> Co-leader (2) auto-succeeds as Bang Chủ!
        lv = await leave_alliance(db, 1, now=t0 + 22)
        assert lv["was_leader"] is True
        assert (await get_member_role(db, 2)) == ("solar_vanguard", "leader")

        # New leader (2) transfers leadership to Elder (3) -> (2) becomes co_leader, (3) becomes leader!
        tr = await set_member_role(db, 2, 3, "leader", now=t0 + 25)
        assert tr["transferred_leadership"] is True
        assert (await get_member_role(db, 3)) == ("solar_vanguard", "leader")
        assert (await get_member_role(db, 2)) == ("solar_vanguard", "co_leader")

        # Admin override: can add kicked player (4) right back into solar_vanguard (bypassing 24h kick block & balance!),
        # promote to leader (auto-demoting old leader (3) to co_leader), move to frost_legion, and remove cleanly!
        from bot.engine.alliance_roles import admin_assign_alliance_member

        r_add = await admin_assign_alliance_member(db, 4, "solar_vanguard", role="leader", now=t0 + 21 + 24 * 3600 + 20)
        assert r_add["action"] == "added" and r_add["role"] == "leader"
        assert (await get_member_role(db, 4)) == ("solar_vanguard", "leader")
        assert (await get_member_role(db, 3)) == ("solar_vanguard", "co_leader")

        r_move = await admin_assign_alliance_member(db, 4, "frost_legion", role="elder", now=t0 + 21 + 24 * 3600 + 30)
        assert r_move["action"] == "moved" and r_move["alliance_id"] == "frost_legion"
        assert (await get_member_role(db, 4))[0] == "frost_legion"

        r_rem = await admin_assign_alliance_member(db, 4, "none", now=t0 + 21 + 24 * 3600 + 40)
        assert r_rem["action"] == "removed"
        assert (await get_member_role(db, 4))[0] is None
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_same_alliance_arena_spar_gives_zero_alliance_points_and_rival_gives_bonus(tmp_path: Path):
    db = await open_db(tmp_path / "m11_spar.db")
    try:
        # Pick a timestamp whose 3-day cycle theme is `arena_win`
        base = datetime.datetime(2026, 6, 1, 10, 0, 0, tzinfo=VN_TZ)
        arena_ts = None
        for d in range(15):
            cand = int((base + datetime.timedelta(days=d)).timestamp())
            cyc = await ensure_alliances_and_cycle(db, now=cand)
            if cyc["theme"].theme_id == "arena_win":
                arena_ts = cand
                break
        assert arena_ts is not None

        for uid, name in ((10, "S1"), (11, "S2"), (12, "F1")):
            await ensure_player(db, uid, name, now=arena_ts)
        await join_or_switch_alliance(db, 10, "solar_vanguard", now=arena_ts)
        await join_or_switch_alliance(db, 12, "frost_legion", now=arena_ts)
        await join_or_switch_alliance(db, 11, "solar_vanguard", now=arena_ts)

        # 1. Same-alliance PvP spar -> ZERO alliance points!
        r_same = await record_alliance_action(db, 10, "arena_win", amount=1, opponent_user_id=11, now=arena_ts + 10)
        assert r_same["credited"] is False
        assert r_same["points_added"] == 0
        assert r_same.get("same_alliance_spar") is True

        # 2. Bot Arena win -> ZERO alliance points! (Only rival-guild PvP counts!)
        r_bot = await record_alliance_action(db, 10, "arena_win", amount=1, opponent_user_id=None, now=arena_ts + 20)
        assert r_bot["credited"] is False and r_bot["points_added"] == 0
        assert r_bot.get("non_rival_arena") is True

        # 3. Rival-alliance PvP win -> +18 pts!
        r_rival = await record_alliance_action(db, 10, "arena_win", amount=1, opponent_user_id=12, now=arena_ts + 30)
        assert r_rival["credited"] is True and r_rival["points_added"] == 18
        assert r_rival.get("rival_bonus") is True
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_player_inventory_snapshot_and_four_tabs(tmp_path: Path):
    from bot.engine.inventory_engine import get_player_inventory_snapshot
    from bot.engine.perk_rank_engine import equip_or_upgrade_perk, grant_perk_in_tx
    from bot.views.inventory_views import build_inventory_embed

    catalog = load_catalog(ROOT / "data", active_phase=1)
    db = await open_db(tmp_path / "m11_inv.db")
    try:
        sat_ts = int(datetime.datetime(2026, 6, 6, 12, 0, 0, tzinfo=VN_TZ).timestamp())
        await ensure_player(db, 5001, "Quat", now=sat_ts)
        await apply_currency_delta(db, 5001, "gold", 150_000, "test_inv_gold", now=sat_ts)
        await join_or_switch_alliance(db, 5001, "solar_vanguard", now=sat_ts)
        d0 = (await list_player_dragons(db, catalog, 5001))[0]

        await db.execute("BEGIN IMMEDIATE")
        await db.execute("UPDATE players SET golden_nets = 2, breed_stones = 3 WHERE user_id = 5001")
        await grant_perk_in_tx(db, 5001, "phoenix", 2)
        await grant_perk_in_tx(db, 5001, "damage", 1)
        await grant_joker_orbs_in_tx(db, 5001, "L", 95)
        await grant_orbs_in_tx(db, 5001, "121", 25)   # Pure Dragon (L): 25 + 95 Joker = 120 -> Summonable on Happy Hour!
        for sid in ("001", "002", "003", "004", "005", "006", "007", "008", "009", "010", "011"):
            await grant_orbs_in_tx(db, 5001, sid, 15)
        await db.execute("COMMIT")

        await equip_or_upgrade_perk(db, catalog, 5001, d0["dragon_uid"], "phoenix", now=sat_ts)

        snap = await get_player_inventory_snapshot(db, catalog, 5001, now=sat_ts)
        assert snap["items"]["golden_nets"] == 2
        assert snap["items"]["breed_stones"] == 3
        assert snap["perks"]["bag"]["phoenix"] == 1
        assert snap["perks"]["equipped"]["phoenix"] == 1
        assert snap["joker_orbs"]["L"] == 95
        assert snap["happy_hour"] is True
        assert snap["summonable_count"] >= 1
        assert snap["alliance"]["role_name"] == "Bang Chủ"

        # Render all 4 tabs cleanly + verify Orbs pagination (12 species -> 2 pages of 10)
        for tab in ("overview", "orbs", "perks", "profile"):
            emb, safe_p, tot_p, summ = build_inventory_embed(snap, tab=tab, orbs_page=1)
            assert emb.title
            if tab == "orbs":
                assert tot_p == 2
                assert len(summ) >= 1
                emb2, safe_p2, _, _ = build_inventory_embed(snap, tab="orbs", orbs_page=2)
                assert safe_p2 == 2 and emb2.description
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_alliance_arena_win_only_credits_rival_guild_pvp(tmp_path: Path):
    """During the `arena_win` Alliance cycle, ONLY real PvP wins vs a rival-guild member award +18đ (Bot, freelance, same-guild = 0đ)."""
    from bot.engine.alliance_engine import format_alliance_credit_note

    db = await open_db(tmp_path / "m11_arena_rival_only.db")
    try:
        # Find a deterministic timestamp whose active 3-day cycle theme is `arena_win`
        base_ts = int(datetime.datetime(2026, 12, 11, 12, 0, 0, tzinfo=VN_TZ).timestamp())
        t_arena = base_ts
        for step in range(4):
            cand = base_ts + step * CYCLE_SECONDS
            cyc = await ensure_alliances_and_cycle(db, now=cand)
            if cyc["theme"].theme_id == "arena_win":
                t_arena = cand
                break
        assert (await ensure_alliances_and_cycle(db, now=t_arena))["theme"].theme_id == "arena_win"

        for uid, name in ((101, "SolarA"), (102, "FrostB"), (103, "SolarMate"), (104, "Freelancer")):
            await ensure_player(db, uid, name, now=t_arena)
        await join_or_switch_alliance(db, 101, "solar_vanguard", now=t_arena)
        await join_or_switch_alliance(db, 102, "frost_legion", now=t_arena)
        await join_or_switch_alliance(db, 103, "solar_vanguard", now=t_arena)
        # User 104 stays freelance (no alliance)

        # 1. Bot Arena (opponent_user_id=None) -> 0 pts
        r_bot = await record_alliance_action(db, 101, "arena_win", amount=1, opponent_user_id=None, now=t_arena + 10)
        assert r_bot["credited"] is False and r_bot["points_added"] == 0 and r_bot.get("non_rival_arena") is True
        assert "Bang đối thủ" in format_alliance_credit_note(r_bot)

        # 2. Freelance / no-alliance real player -> 0 pts
        r_free = await record_alliance_action(db, 101, "arena_win", amount=1, opponent_user_id=104, now=t_arena + 20)
        assert r_free["credited"] is False and r_free["points_added"] == 0 and r_free.get("non_rival_arena") is True

        # 3. Same-alliance teammate -> 0 pts (same_alliance_spar)
        r_mate = await record_alliance_action(db, 101, "arena_win", amount=1, opponent_user_id=103, now=t_arena + 30)
        assert r_mate["credited"] is False and r_mate["points_added"] == 0 and r_mate.get("same_alliance_spar") is True
        assert "cùng Bang" in format_alliance_credit_note(r_mate)

        # 4. Rival-alliance real player -> +18đ!
        r_rival = await record_alliance_action(db, 101, "arena_win", amount=1, opponent_user_id=102, now=t_arena + 40)
        assert r_rival["credited"] is True
        assert r_rival["points_added"] == 18
        assert r_rival["rival_bonus"] is True
        note_rival = format_alliance_credit_note(r_rival)
        assert "+18đ" in note_rival and "Thắng Bang Đối Thủ" in note_rival

        # Confirm DB total for user 101 in this cycle is strictly 18 (not 18+12+12!)
        snap = await get_alliance_hub_snapshot(db, 101, now=t_arena + 50)
        solar = snap["factions"]["solar_vanguard"]
        assert solar["total_points"] == 18
        p101 = next(m for m in solar["members"] if int(m["user_id"]) == 101)
        assert int(p101["pts"]) == 18
    finally:
        await db.close()
