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
from bot.engine.economy import ensure_player, get_balances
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
        for uid, name in ((1, "A1"), (2, "A2"), (3, "A3"), (4, "B1")):
            await ensure_player(db, uid, name, now=t0)

        cyc = await ensure_alliances_and_cycle(db, now=t0)
        theme_id = cyc["theme"].theme_id

        # Player 1 & 2 join Solar Vanguard (2 vs 0 -> allowed because 2 - 0 = 2 <= 2)
        await join_or_switch_alliance(db, 1, "solar_vanguard", now=t0)
        await join_or_switch_alliance(db, 2, "solar_vanguard", now=t0)

        # Player 3 trying to make it 3 vs 0 must be blocked by 2-alliance balance guard!
        with pytest.raises(ValueError, match="Cân Bằng 2 Bang Hội"):
            await join_or_switch_alliance(db, 3, "solar_vanguard", now=t0)

        # Player 3 & 4 join Frost Legion -> balanced 2 vs 2!
        await join_or_switch_alliance(db, 3, "frost_legion", now=t0)
        await join_or_switch_alliance(db, 4, "frost_legion", now=t0)

        # Switching right away is blocked by 7-day anti-hopping cooldown!
        with pytest.raises(ValueError, match="Chống nhảy kèo"):
            await join_or_switch_alliance(db, 1, "frost_legion", now=t0 + 3600)

        # Score points in the current 3-day cycle: Solar gets >= 50 pts (wins!), Frost gets 15 pts, Player 2 gets 0 pts (leech)
        r_a = await record_alliance_action(db, 1, theme_id, amount=5, now=t0 + 100)
        assert r_a["credited"] is True and r_a["points_added"] > 0
        await record_alliance_action(db, 1, theme_id, amount=10, now=t0 + 200)  # push comfortably above Tier 1 (40 pts)
        await record_alliance_action(db, 3, theme_id, amount=3, now=t0 + 300)

        # Advance past 3-day cycle end -> auto-settles!
        t_next = cyc["ends_at"] + 60
        snap1 = await get_alliance_hub_snapshot(db, 1, now=t_next)
        assert snap1["factions"]["solar_vanguard"]["wins"] == 1
        assert snap1["factions"]["frost_legion"]["wins"] == 0
        assert snap1["claimable_cycle"] is not None
        assert snap1["claimable_cycle"]["won_rivalry"] is True

        # Player 1 claims chest + Victory Bonus (ZERO Gems!)
        bal_before = await get_balances(db, 1)
        claimed = await claim_alliance_chest(db, 1, now=t_next)
        assert claimed["won_rivalry"] is True
        assert claimed["tier"] >= 1
        bal_after = await get_balances(db, 1)
        assert bal_after["gold"] == bal_before["gold"] + claimed["gold_reward"]
        assert bal_after["food"] == bal_before["food"] + claimed["food_reward"]
        assert bal_after["gems"] == bal_before["gems"]  # STRICT: 0 Gems!
        assert (await get_player_perks(db, 1))["phoenix"] >= 1
        assert (await get_player_joker_orbs(db, 1)).get("L", 0) >= 15

        # Double claim rejected
        with pytest.raises(ValueError):
            await claim_alliance_chest(db, 1, cycle_id=cyc["cycle_id"], now=t_next + 10)

        # Player 2 (0 pts contributed) cannot leech chest!
        with pytest.raises(ValueError):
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
