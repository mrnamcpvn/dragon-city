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


@pytest.mark.asyncio
async def test_monthly_donate_leaderboard_reset_no_double_count_discord_and_web(tmp_path: Path):
    """Verify Monthly Donate Leaderboard tracks per-VN-month donations, excludes promo_bonus, merges ledger without double-count, and works on Discord + Web."""
    import datetime
    from types import SimpleNamespace
    from fastapi.testclient import TestClient

    from bot.cogs.social_events import LeaderboardView, SocialEventsCog, _build_donate_bxh_embed
    from bot.engine.vip_engine import VN_TZ, get_monthly_donate_leaderboard
    from web.app import app

    db_path = tmp_path / "monthly_donate.db"
    db = await open_db(db_path)
    t_nov = int(datetime.datetime(2026, 11, 20, 12, 0, tzinfo=VN_TZ).timestamp())
    t_dec1 = int(datetime.datetime(2026, 12, 5, 10, 0, tzinfo=VN_TZ).timestamp())
    t_dec2 = int(datetime.datetime(2026, 12, 10, 14, 0, tzinfo=VN_TZ).timestamp())
    try:
        for uid, name in ((9701, "KimChuA"), (9702, "HoPhapB"), (9703, "ThuongQuanC")):
            await ensure_player(db, uid, name, now=t_nov)

        # November donation (should appear ONLY in prev_month, NOT in December!)
        await record_vip_donation(db, 9703, 900, now=t_nov)

        # December: KimChuA has a ledger donate row + record_vip_donation of SAME 500 -> must NOT double-count (stays 500!)
        await apply_currency_delta(db, 9701, "gems", 500, reason="admin_donate", ref_id="DEC-1", now=t_dec1)
        await record_vip_donation(db, 9701, 500, now=t_dec1)
        # Promo bonus & Vietnamese promo/gift reasons must NEVER count toward monthly donate!
        await apply_currency_delta(db, 9701, "gems", 250, reason="promo_bonus", ref_id="DEC-1:bonus", now=t_dec1)
        await apply_currency_delta(db, 9701, "gems", 200, reason="admin_khuyen_mai", ref_id="DEC-1:km", now=t_dec1)
        await apply_currency_delta(db, 9701, "gems", 150, reason="admin_gift_no_vip", ref_id="DEC-1:gift", now=t_dec1)

        # December: HoPhapB donated 800 via ledger ONLY (historical pre-deploy) -> MUST show up!
        await apply_currency_delta(db, 9702, "gems", 800, reason="admin_donate_approved", ref_id="DEC-2", now=t_dec2)

        # December: ThuongQuanC donated 300 via record_vip_donation
        await record_vip_donation(db, 9703, 300, now=t_dec2 + 10)

        dec_lb = await get_monthly_donate_leaderboard(db, now=t_dec2 + 60)
        assert dec_lb["month_key"] == "2026-12"
        assert dec_lb["month_label"] == "12/2026"
        assert dec_lb["total_gems"] == 800 + 500 + 300
        assert dec_lb["donor_count"] == 3
        assert [(r["rank"], r["username"], r["donated_gems"]) for r in dec_lb["leaderboard"]] == [
            (1, "HoPhapB", 800),
            (2, "KimChuA", 500),
            (3, "ThuongQuanC", 300),
        ]
        # Previous month (2026-11) honors preserved cleanly
        assert dec_lb["prev_month"] is not None
        assert dec_lb["prev_month"]["month_key"] == "2026-11"
        assert dec_lb["prev_month"]["top3"][0]["username"] == "ThuongQuanC"
        assert dec_lb["prev_month"]["top3"][0]["donated_gems"] == 900

        # Admin account 454923120986292224 is excluded from Monthly Donate Leaderboard even if present in ledger + table
        admin_uid = 454923120986292224
        await ensure_player(db, admin_uid, "AdminHidden", now=t_dec1)
        await apply_currency_delta(db, admin_uid, "gems", 5000, reason="admin_donate_approved", ref_id="ADM-1", now=t_dec1)
        await record_vip_donation(db, admin_uid, 5000, now=t_dec1)

        # Manual correction in monthly_vip_donations overrides inflated historical ledger (e.g. 800 -> 600)
        await db.execute(
            "INSERT OR REPLACE INTO monthly_vip_donations (month_key, user_id, donated_gems, updated_at) VALUES ('2026-12', 9702, 600, ?)",
            (t_dec2,),
        )
        await db.commit()
        dec_corr = await get_monthly_donate_leaderboard(db, now=t_dec2 + 60)
        assert all(r["user_id"] != admin_uid for r in dec_corr["leaderboard"])
        assert [(r["username"], r["donated_gems"]) for r in dec_corr["leaderboard"]] == [
            ("HoPhapB", 600),
            ("KimChuA", 500),
            ("ThuongQuanC", 300),
        ]

        # January 2027 resets automatically to 0 donors while Dec 2026 becomes prev_month!
        t_jan = int(datetime.datetime(2027, 1, 2, 9, 0, tzinfo=VN_TZ).timestamp())
        jan_lb = await get_monthly_donate_leaderboard(db, now=t_jan)
        assert jan_lb["month_key"] == "2027-01"
        assert jan_lb["leaderboard"] == []
        assert jan_lb["prev_month"]["month_key"] == "2026-12"
        assert jan_lb["prev_month"]["top3"][0]["username"] == "HoPhapB"

        # Discord embed, LeaderboardView (4 buttons incl. Top Donate Tháng), and /topdonate command metadata
        emb = _build_donate_bxh_embed(dec_lb)
        assert "12/2026" in emb.title
        assert "HoPhapB" in emb.description and "800" in emb.description
        assert any("Quà Vinh Danh" in f.name for f in emb.fields)
        view = LeaderboardView(bot=None)  # type: ignore[arg-type]
        assert len(view.children) == 4
        cog = SocialEventsCog(SimpleNamespace(db=db, catalog=None))  # type: ignore[arg-type]
        assert cog.cmd_top_donate.name == "topdonate"
        assert len(cog.cmd_top_donate.description) <= 100
        assert len(cog.cmd_leaderboard.description) <= 100
    finally:
        await db.close()

    # Web Portal GET /api/portal/live exposes monthly_donate payload
    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        resp = client.get("/api/portal/live")
        assert resp.status_code == 200
        payload = resp.json()
        assert "monthly_donate" in payload
        md = payload["monthly_donate"]
        assert "month_key" in md and "leaderboard" in md and "rewards_preview" in md
        assert len(md["rewards_preview"]) == 3
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db


@pytest.mark.asyncio
async def test_monthly_donate_payouts_and_admin_gift_tools(tmp_path: Path):
    """Verify Top 1-2-3 Monthly Donate reward settlement, idempotency, rarity guard, trade-lock dragon, and Admin Gift endpoints."""
    import datetime
    from fastapi.testclient import TestClient

    from bot.config import settings
    from bot.engine.vip_engine import (
        VN_TZ,
        admin_grant_item_package,
        get_monthly_donate_payouts,
        get_party_buff_until,
        grant_monthly_donate_rank_reward,
    )
    from web.app import app

    catalog = load_catalog(DATA_DIR, active_phase=settings.active_phase)
    heroic_id = next(d.id for d in catalog.dragons.values() if d.rarity == "H")
    mythic_id = next(d.id for d in catalog.dragons.values() if d.rarity == "M")
    legendary_id = next(d.id for d in catalog.dragons.values() if d.rarity == "L")

    db_path = tmp_path / "donate_payouts.db"
    db = await open_db(db_path)
    t_dec = int(datetime.datetime(2026, 12, 15, 12, 0, tzinfo=VN_TZ).timestamp())
    try:
        for uid, name, gems in (
            (9801, "TopOne", 900),
            (9802, "TopTwo", 600),
            (9803, "TopThree", 300),
            (9804, "GiftTarget", 0),
        ):
            await ensure_player(db, uid, name, now=t_dec)
            if gems > 0:
                await record_vip_donation(db, uid, gems, now=t_dec)

        # Wrong rarity rejected (Top 1 requires H, not M)
        with pytest.raises(ValueError, match="bậc H"):
            await grant_monthly_donate_rank_reward(db, catalog, "2026-12", 1, mythic_id, now=t_dec + 10)

        # Top 2 payout via engine
        r2 = await grant_monthly_donate_rank_reward(db, catalog, "2026-12", 2, mythic_id, now=t_dec + 20)
        assert r2["user_id"] == 9802 and r2["dragon_species_id"] == mythic_id
        d2 = await (await db.execute("SELECT species_id, is_shiny, trade_count FROM player_dragons WHERE dragon_uid = ?", (r2["dragon_uid"],))).fetchone()
        assert dict(d2) == {"species_id": mythic_id, "is_shiny": 1, "trade_count": 1}
        j2_h = await (await db.execute("SELECT amount FROM player_joker_orbs WHERE user_id = 9802 AND rarity = 'H'")).fetchone()
        j2_m = await (await db.execute("SELECT amount FROM player_joker_orbs WHERE user_id = 9802 AND rarity = 'M'")).fetchone()
        pk2 = await (await db.execute("SELECT amount FROM player_perks WHERE user_id = 9802 AND perk_type = 'phoenix'")).fetchone()
        gn2 = await (await db.execute("SELECT golden_nets FROM players WHERE user_id = 9802")).fetchone()
        assert int(j2_h["amount"]) == 25 and int(j2_m["amount"]) == 30
        assert int(pk2["amount"]) == 1 and int(gn2["golden_nets"]) == 3

        # Duplicate Top 2 rejected
        with pytest.raises(ValueError, match="đã được trao"):
            await grant_monthly_donate_rank_reward(db, catalog, "2026-12", 2, mythic_id, now=t_dec + 25)

        # Top 3 payout via engine
        r3 = await grant_monthly_donate_rank_reward(
            db, catalog, "2026-12", 3, legendary_id, now=t_dec + 30, rng=random.Random(7)
        )
        assert r3["user_id"] == 9803
        d3 = await (await db.execute("SELECT species_id, is_shiny, trade_count FROM player_dragons WHERE dragon_uid = ?", (r3["dragon_uid"],))).fetchone()
        assert dict(d3) == {"species_id": legendary_id, "is_shiny": 1, "trade_count": 1}
        j3_h = await (await db.execute("SELECT amount FROM player_joker_orbs WHERE user_id = 9803 AND rarity = 'H'")).fetchone()
        j3_m = await (await db.execute("SELECT amount FROM player_joker_orbs WHERE user_id = 9803 AND rarity = 'M'")).fetchone()
        pk3_sum = await (await db.execute("SELECT SUM(amount) AS total FROM player_perks WHERE user_id = 9803")).fetchone()
        gn3 = await (await db.execute("SELECT golden_nets FROM players WHERE user_id = 9803")).fetchone()
        assert int(j3_h["amount"]) == 15 and int(j3_m["amount"]) == 20
        assert int(pk3_sum["total"]) == 1 and int(gn3["golden_nets"]) == 2

        # Admin gift helper covers items + monthly pass + party fireworks
        g_joker = await admin_grant_item_package(db, 9804, "joker_H", 12, now=t_dec + 40)
        g_perk = await admin_grant_item_package(db, 9804, "perk_phoenix", 2, now=t_dec + 41)
        g_stone = await admin_grant_item_package(db, 9804, "breed_stones", 3, now=t_dec + 42)
        g_pass = await admin_grant_item_package(db, 9804, "monthly_pass_30d", 1, now=t_dec + 43)
        assert "+12" in g_joker["summary_vi"] and "+2" in g_perk["summary_vi"]
        assert "+3" in g_stone["summary_vi"] and "+30 ngày" in g_pass["summary_vi"]
        p4 = await (await db.execute("SELECT breed_stones, monthly_pass_until FROM players WHERE user_id = 9804")).fetchone()
        assert int(p4["breed_stones"]) == 3
        assert int(p4["monthly_pass_until"]) == (t_dec + 43) + 30 * 86400
    finally:
        await db.close()

    # End-to-end Web Admin routes via TestClient
    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        login = client.post("/login", data={"password": settings.web_admin_password}, follow_redirects=False)
        assert login.status_code == 303

        # 1. GET /admin?tab=events&donate_month=2026-12 renders settlement + gift cards
        page = client.get("/admin?tab=events&donate_month=2026-12")
        assert page.status_code == 200
        assert "Chốt Sổ &amp; Trao Thưởng Top 1–2–3 Donate Tháng" in page.text
        assert "Cấp Tặng Vật Phẩm" in page.text
        assert "TopOne" in page.text

        # 2. POST /admin/donate/grant_reward for Top 1 with fireworks enabled
        grant1 = client.post(
            "/admin/donate/grant_reward",
            data={
                "month_key": "2026-12",
                "rank": "1",
                "dragon_species_id": heroic_id,
                "activate_fireworks": "1",
            },
            follow_redirects=False,
        )
        assert grant1.status_code == 303
        assert "msg=" in grant1.headers["location"] and "err=" not in grant1.headers["location"]

        # Duplicate POST redirects with err=
        dup1 = client.post(
            "/admin/donate/grant_reward",
            data={
                "month_key": "2026-12",
                "rank": "1",
                "dragon_species_id": heroic_id,
                "activate_fireworks": "1",
            },
            follow_redirects=False,
        )
        assert dup1.status_code == 303 and "err=" in dup1.headers["location"]

        # 3. POST /admin/grant_dragon with trade_locked=1
        gd = client.post(
            "/admin/grant_dragon",
            data={
                "custom_user_id": "9804",
                "species_id": heroic_id,
                "level": "1",
                "stars": "0",
                "is_shiny": "1",
                "trade_locked": "1",
            },
            follow_redirects=False,
        )
        assert gd.status_code == 303 and "msg=" in gd.headers["location"]

        # 4. POST /admin/grant_item (golden_nets + party_fireworks)
        gi = client.post(
            "/admin/grant_item",
            data={"custom_user_id": "9804", "item_type": "golden_nets", "amount": "5"},
            follow_redirects=False,
        )
        assert gi.status_code == 303 and "msg=" in gi.headers["location"]
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db

    # Verify DB state after HTTP calls
    db2 = await open_db(db_path)
    try:
        payouts = await get_monthly_donate_payouts(db2, "2026-12")
        assert set(payouts.keys()) == {1, 2, 3}
        assert payouts[1]["user_id"] == 9801
        d1 = await (
            await db2.execute(
                "SELECT species_id, is_shiny, trade_count FROM player_dragons WHERE dragon_uid = ?",
                (payouts[1]["dragon_uid"],),
            )
        ).fetchone()
        assert dict(d1) == {"species_id": heroic_id, "is_shiny": 1, "trade_count": 1}
        p1 = await (await db2.execute("SELECT golden_nets, monthly_pass_until FROM players WHERE user_id = 9801")).fetchone()
        j1 = await (await db2.execute("SELECT amount FROM player_joker_orbs WHERE user_id = 9801 AND rarity = 'H'")).fetchone()
        pk1 = await (await db2.execute("SELECT amount FROM player_perks WHERE user_id = 9801 AND perk_type = 'phoenix'")).fetchone()
        assert int(p1["golden_nets"]) == 1 and int(p1["monthly_pass_until"]) > 0
        assert int(j1["amount"]) == 40 and int(pk1["amount"]) == 2
        assert await get_party_buff_until(db2) > 0

        d4 = await (
            await db2.execute(
                "SELECT species_id, is_shiny, trade_count FROM player_dragons WHERE user_id = 9804 AND species_id = ?",
                (heroic_id,),
            )
        ).fetchone()
        assert dict(d4) == {"species_id": heroic_id, "is_shiny": 1, "trade_count": 1}
        gn4 = await (await db2.execute("SELECT golden_nets FROM players WHERE user_id = 9804")).fetchone()
        assert int(gn4["golden_nets"]) == 5
    finally:
        await db2.close()



