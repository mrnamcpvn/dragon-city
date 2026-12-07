from __future__ import annotations

import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.auction_engine import create_server_auction
from bot.engine.catalog import load_catalog
from bot.engine.collection_engine import get_player_collections_status
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.joker_engine import grant_joker_orbs_in_tx
from bot.engine.web_companion_engine import issue_web_login_code
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_phase2_catalog_recipes_collections_integrity(tmp_path: Path):
    load_catalog.cache_clear()
    c1 = load_catalog(ROOT / "data", active_phase=1)
    c2 = load_catalog(ROOT / "data", active_phase=2)
    c3 = load_catalog(ROOT / "data", active_phase=3)
    c4 = load_catalog(ROOT / "data", active_phase=4)

    assert len(c1.dragons) == 62 and len(c1.recipes) == 50 and c1.validate_integrity() == []
    assert len(c2.dragons) == 84 and len(c2.recipes) == 67 and c2.validate_integrity() == []
    assert len(c3.dragons) == 106 and len(c3.recipes) == 67 and c3.validate_integrity() == []
    assert len(c4.dragons) == 126 and len(c4.recipes) == 67 and c4.validate_integrity() == []

    # Every breedable Phase 2 dragon (#057..#073) must appear as an outcome in Phase 2 recipes
    p2_recipe_outcomes = {o.species_id for r in c2.recipes for o in r.outcomes}
    for num in range(57, 74):
        assert f"{num:03d}" in p2_recipe_outcomes

    # Phase 2 collections stay hidden in Phase 1 and automatically unlock in Phase 2 (0 Gems rule)
    db = await open_db(tmp_path / "p2_collections.db")
    try:
        uid = 900001
        await ensure_player(db, uid, "Phase2Tester")
        s1 = await get_player_collections_status(db, c1, uid)
        s2 = await get_player_collections_status(db, c2, uid)
        ids_1 = {item["collection_id"] for item in s1["collections"]}
        ids_2 = {item["collection_id"] for item in s2["collections"]}
        assert "p2_legendary_lords" not in ids_1
        assert {
            "p2_tropical_tempest",
            "p2_epic_legion",
            "p2_legendary_lords",
            "p2_titans_and_vampire",
            "p2_solar_umbra_duality",
        }.issubset(ids_2)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_portal_world_island_farm_and_hub_flows(tmp_path: Path):
    db_path = tmp_path / "portal_world.db"
    db = await open_db(db_path)
    uid = 500001
    try:
        await ensure_player(db, uid, "IslandMaster")
        await apply_currency_delta(db, uid, "gold", 150_000, "seed_gold")
        await apply_currency_delta(db, uid, "gems", 200, "seed_gems")
        # Backdate habitat last_collected_at by 1 hour so collect_gold yields > 0
        past = int(time.time()) - 3600
        await db.execute("UPDATE habitats SET last_collected_at = ? WHERE user_id = ?", (past, uid))
        await db.commit()
        otp = await issue_web_login_code(db, uid)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)

        # Static V2 assets must be served cleanly
        assert client.get("/static/css/portal-v2.css").status_code == 200
        assert client.get("/static/js/portal_fx.js").status_code == 200
        assert client.get("/static/js/portal_world.js").status_code == 200
        assert client.get("/static/js/portal_auction.js").status_code == 200

        # Auth gate
        assert client.get("/api/portal/me/world").status_code == 401
        assert client.post("/api/portal/me/hub/collect").status_code == 401

        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        w0 = client.get("/api/portal/me/world").json()
        assert w0["ok"] is True
        assert w0["total_collectable_gold"] > 0
        assert len(w0["islands"]) == 1
        assert len(w0["farms"]) >= 1

        # Build habitat on grid_slot 4, upgrade it, and unlock island 2
        b_res = client.post("/api/portal/me/habitat/build", json={"island_slot": 1, "grid_slot": 4, "element": "FL"}).json()
        assert b_res["ok"] is True
        hab_id = b_res["habitat_id"]
        u_res = client.post(f"/api/portal/me/habitat/{hab_id}/upgrade").json()
        assert u_res["ok"] is True and u_res["new_level"] == 2

        iu_res = client.post("/api/portal/me/island/unlock").json()
        assert iu_res["ok"] is True and iu_res["island_slot"] == 2

        # Plant berry crop, speed up with Gems, then collect ALL via 1-Click Hub
        p_res = client.post("/api/portal/me/farm/plant", json={"crop_type": "berry_15m", "slot_index": 1}).json()
        assert p_res["ok"] is True
        sp_res = client.post("/api/portal/me/farm/speedup").json()
        assert sp_res["ok"] is True and sp_res["gems_spent"] >= 1
        fu_res = client.post("/api/portal/me/farm/unlock", json={"currency": "gold"}).json()
        assert fu_res["ok"] is True and fu_res["slot_index"] == 2

        hub_res = client.post("/api/portal/me/hub/collect").json()
        assert hub_res["ok"] is True
        assert hub_res["collected_gold"] > 0
        assert hub_res["harvested_food"] >= 120
    finally:
        app.state.db_path = old_db


@pytest.mark.asyncio
async def test_portal_dragons_feed_empower_recall_summon_and_habitat_flows(tmp_path: Path):
    db_path = tmp_path / "portal_dragons.db"
    db = await open_db(db_path)
    uid = 500002
    ts = int(time.time())
    try:
        await ensure_player(db, uid, "DragonBreeder")
        await apply_currency_delta(db, uid, "gold", 200_000, "seed_gold")
        await apply_currency_delta(db, uid, "food", 200_000, "seed_food")
        await db.execute("BEGIN IMMEDIATE")
        await grant_orbs_in_tx(db, uid, "001", 80)  # Enough for 1★ (120? wait: check EMPOWER_ORB_COSTS[1] + summon C=40!)
        await grant_joker_orbs_in_tx(db, uid, "C", 40)
        # Spawn a duplicate #001 in storage for recall test
        dup_uid = uuid.uuid4().hex
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
            VALUES (?, ?, '001', 1, 0, 0, NULL, 'IDLE', ?)
            """,
            (dup_uid, uid, ts),
        )
        await db.execute("COMMIT")
        otp = await issue_web_login_code(db, uid)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        df = client.get("/api/portal/me/dragons_full").json()
        assert df["ok"] is True
        assert df["player"]["max_storage_slots"] == 50
        assert df["player"]["storage_used"] == 1
        d_main = next(d for d in df["dragons"] if d["species_id"] == "001" and d["habitat_id"] is not None)

        # Feed main #001 +9 levels (Lv.1 -> Lv.10 triggers Warrior evolution!)
        f_res = client.post(f"/api/portal/me/dragons/{d_main['dragon_uid']}/feed", json={"levels": 9}).json()
        assert f_res["ok"] is True, f_res
        assert f_res["new_level"] == d_main["level"] + 9
        assert f_res["evolved"] is True and f_res["new_stage"] == "warrior"

        # Empower main #001 to 1★ (cost 80 orbs -> 80 real orbs leaving 0 real)
        e_res = client.post(f"/api/portal/me/dragons/{d_main['dragon_uid']}/empower").json()
        assert e_res["ok"] is True and e_res["new_stars"] == 1

        # Build another FL habitat & move duplicate there, then unassign & recall it
        b_res = client.post("/api/portal/me/habitat/build", json={"island_slot": 1, "grid_slot": 4, "element": "FL"}).json()
        assert b_res["ok"] is True
        m_res = client.post(f"/api/portal/me/dragons/{dup_uid}/habitat", json={"habitat_id": b_res["habitat_id"]}).json()
        assert m_res["ok"] is True
        u_res = client.post(f"/api/portal/me/dragons/{dup_uid}/habitat", json={"habitat_id": None}).json()
        assert u_res["ok"] is True

        # Auto place brings duplicate back into habitat
        ap_res = client.post("/api/portal/me/dragons/auto_place").json()
        assert ap_res["ok"] is True and len(ap_res["placed"]) == 1

        # Recall duplicate gives +40 #001 orbs (20 + 40 = 60 >= summon cost 40!)
        r_res = client.post(f"/api/portal/me/dragons/{dup_uid}/recall").json()
        assert r_res["ok"] is True and r_res["orbs_gained"] == 40

        # Summon #001 egg into Hatchery
        s_res = client.post("/api/portal/me/dragons/summon", json={"species_id": "001"}).json()
        assert s_res["ok"] is True and s_res["species_id"] == "001"

        # Gold Shop Dragon endpoint & list removed
        assert "gold_shop" not in df
        bg_res = client.post("/api/portal/me/dragons/buy_gold", json={"species_id": "002"})
        assert bg_res.status_code == 404
    finally:
        app.state.db_path = old_db


@pytest.mark.asyncio
async def test_portal_live_auction_bid_antisnipe_outbid_and_settle(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db_path = tmp_path / "portal_auction.db"
    db = await open_db(db_path)
    u1, u2 = 600001, 600002
    try:
        await ensure_player(db, u1, "BidderOne")
        await ensure_player(db, u2, "BidderTwo")
        await apply_currency_delta(db, u1, "gold", 30_000, "seed_u1")
        await apply_currency_delta(db, u2, "gold", 50_000, "seed_u2")
        # Auction ending in 20s -> triggers +30s Anti-Snipe on bid!
        auc = await create_server_auction(
            db,
            catalog,
            created_by=u1,
            reward_type="dragon_shiny",
            reward_code="001",
            reward_amount=1,
            start_price=5_000,
            min_increment=1_000,
            duration_sec=120,
        )
        auc_id = int(auc["auction_id"])
        # Force ends_at to now + 20s for anti-snipe verification
        now_ts = int(time.time())
        await db.execute("UPDATE server_auctions SET ends_at = ? WHERE auction_id = ?", (now_ts + 20, auc_id))
        await db.commit()
        otp1 = await issue_web_login_code(db, u1)
        otp2 = await issue_web_login_code(db, u2)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        c1 = TestClient(app)
        c2 = TestClient(app)
        assert c1.post("/api/portal/auth/otp", json={"code": otp1["code"]}).status_code == 200
        c1.headers.update({"Origin": "http://testserver", "X-CSRF-Token": c1.cookies.get("dr_csrf", "")})
        assert c2.post("/api/portal/auth/otp", json={"code": otp2["code"]}).status_code == 200
        c2.headers.update({"Origin": "http://testserver", "X-CSRF-Token": c2.cookies.get("dr_csrf", "")})

        # Public listing works cleanly
        lst = c1.get("/api/portal/auctions").json()
        assert lst["ok"] is True and len(lst["active"]) == 1
        assert lst["active"][0]["is_shiny"] is True

        # Player 1 bids 5,000 -> Anti-Snipe extends!
        b1 = c1.post(f"/api/portal/auctions/{auc_id}/bid", json={"bid_amount": 5_000}).json()
        assert b1["ok"] is True and b1["anti_snipe_extended"] is True

        # Player 2 outbids 8,000 -> Player 1 gets 5,000 refunded!
        b2 = c2.post(f"/api/portal/auctions/{auc_id}/bid", json={"bid_amount": 8_000}).json()
        assert b2["ok"] is True and b2["refunded_gold"] == 5_000

        # Check Player 1's Gold balance restored
        db_chk = await open_db(db_path)
        try:
            u1_bal = (await get_balances(db_chk, u1))["gold"]
            assert u1_bal >= 30_000
            # Expire auction time so Player 2 can settle via web endpoint
            await db_chk.execute("UPDATE server_auctions SET ends_at = ? WHERE auction_id = ?", (int(time.time()) - 5, auc_id))
            await db_chk.commit()
        finally:
            await db_chk.close()

        st = c2.post(f"/api/portal/auctions/{auc_id}/settle").json()
        assert st["ok"] is True and st["status"] == "SETTLED" and st["winner_user_id"] == u2

        # Verify Player 2 now owns the Shiny #001 prize
        db_chk2 = await open_db(db_path)
        try:
            cnt = await db_chk2.execute(
                "SELECT COUNT(*) FROM player_dragons WHERE user_id = ? AND species_id = '001' AND is_shiny = 1",
                (u2,),
            )
            assert int((await cnt.fetchone())[0]) == 1
        finally:
            await db_chk2.close()
    finally:
        app.state.db_path = old_db
