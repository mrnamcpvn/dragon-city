from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from bot.engine.empower_engine import create_trade_offer, get_player_orbs, grant_orbs_in_tx
from bot.engine.market_engine import list_dragon_for_sale, list_food_for_sale
from bot.engine.web_companion_engine import issue_web_login_code
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_admin_realtime_trade_sse_quick_buy_and_admin_override_cancel(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=4)
    db_path = tmp_path / "m18_admin_trades.db"
    db = await open_db(db_path)
    seller_id, buyer_id = 701, 702
    try:
        await ensure_player(db, seller_id, "SellerNam")
        await ensure_player(db, buyer_id, "BuyerAdmin")
        await apply_currency_delta(db, seller_id, "food", 10_000, "seed_food")
        await apply_currency_delta(db, seller_id, "gold", 20_000, "seed_gold_s")
        await apply_currency_delta(db, buyer_id, "gold", 50_000, "seed_gold_b")
        await db.execute("BEGIN IMMEDIATE")
        await grant_orbs_in_tx(db, seller_id, "001", 30)
        await grant_orbs_in_tx(db, buyer_id, "002", 30)
        await db.execute("COMMIT")

        cur = await db.execute("SELECT dragon_uid FROM player_dragons WHERE user_id = ? ORDER BY species_id", (seller_id,))
        seller_duid = str((await cur.fetchone())["dragon_uid"])

        l_dragon = await list_dragon_for_sale(db, catalog, seller_id, seller_duid, "gold", 4_000)
        l_food = await list_food_for_sale(db, seller_id, 5_000, "gold", 8_000)
        t_orb = await create_trade_offer(db, catalog, seller_id, "001", "002", 20)
        seller_food_after_escrow = (await get_balances(db, seller_id))["food"]
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    old_pw = getattr(app.state, "admin_password", None)
    app.state.db_path = db_path
    app.state.admin_password = "test-secret-pw"
    try:
        client = TestClient(app)

        # 1. Strict Auth Gate: unauthenticated admin trade APIs & SSE return 401
        assert client.get("/admin/api/trades").status_code == 401
        assert client.get("/admin/trades/stream?once=1").status_code == 401
        assert client.post(f"/admin/api/trades/market/{l_food['listing_id']}/cancel").status_code == 401

        # 2. Login as Admin -> /admin HTML exposes SSE & Chrome Notification controls
        r_login = client.post("/login", data={"password": "test-secret-pw"}, follow_redirects=False)
        assert r_login.status_code == 303
        html = client.get("/admin").text
        assert "/admin/trades/stream" in html
        assert "Notification.requestPermission" in html

        # 3. SSE endpoint streams valid snapshot frame with all 3 open trade types
        r_sse = client.get("/admin/trades/stream?once=1")
        assert r_sse.status_code == 200
        assert "text/event-stream" in r_sse.headers["content-type"]
        assert r_sse.headers.get("x-accel-buffering") == "no"
        assert "event: snapshot" in r_sse.text
        data_line = next(line[6:] for line in r_sse.text.splitlines() if line.startswith("data: "))
        snap = json.loads(data_line)
        assert snap["open_dragon_count"] == 1
        assert snap["open_food_count"] == 1
        assert snap["open_orb_count"] == 1

        # 4. Admin quick 1-click Buy Dragon as BuyerAdmin
        r_buy = client.post(
            f"/admin/api/trades/market/{l_dragon['listing_id']}/buy",
            json={"buyer_id": buyer_id},
        )
        assert r_buy.status_code == 200
        assert r_buy.json()["ok"] is True
        assert r_buy.json()["snapshot"]["open_dragon_count"] == 0

        # 5. Admin Override Cancel Food listing -> atomically refunds 5,000 Food to seller!
        r_c_food = client.post(f"/admin/api/trades/market/{l_food['listing_id']}/cancel")
        assert r_c_food.status_code == 200
        assert r_c_food.json()["result"]["refunded_food"] == 5_000

        # 6. Admin Override Cancel Orb offer -> atomically refunds 20x #001 Orbs to seller!
        r_c_orb = client.post(f"/admin/api/trades/orb/{t_orb['trade_id']}/cancel")
        assert r_c_orb.status_code == 200
        assert r_c_orb.json()["result"]["refunded_amount"] == 20

        # Verify DB state after all 3 quick actions
        db2 = await open_db(db_path)
        try:
            assert (await get_balances(db2, seller_id))["food"] == seller_food_after_escrow + 5_000
            assert (await get_player_orbs(db2, seller_id)).get("001") == 30
            d_owner = await db2.execute("SELECT user_id FROM player_dragons WHERE dragon_uid = ?", (seller_duid,))
            assert int((await d_owner.fetchone())["user_id"]) == buyer_id
        finally:
            await db2.close()
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db
        if old_pw is None:
            if hasattr(app.state, "admin_password"):
                delattr(app.state, "admin_password")
        else:
            app.state.admin_password = old_pw


@pytest.mark.asyncio
async def test_portal_public_trade_view_and_authenticated_trading_without_sse(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=4)
    db_path = tmp_path / "m18_portal_trades.db"
    db = await open_db(db_path)
    uid_a, uid_b = 801, 802
    try:
        await ensure_player(db, uid_a, "PlayerA")
        await ensure_player(db, uid_b, "PlayerB")
        await apply_currency_delta(db, uid_a, "food", 8_000, "seed_food_a")
        await apply_currency_delta(db, uid_a, "gold", 15_000, "seed_gold_a")
        await apply_currency_delta(db, uid_b, "gold", 30_000, "seed_gold_b")
        await db.execute("BEGIN IMMEDIATE")
        await grant_orbs_in_tx(db, uid_a, "001", 25)
        await grant_orbs_in_tx(db, uid_b, "004", 25)
        await db.execute("COMMIT")
        t_orb = await create_trade_offer(db, catalog, uid_a, "001", "004", 15)
        otp_a = await issue_web_login_code(db, uid_a)
        otp_b = await issue_web_login_code(db, uid_b)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client_pub = TestClient(app)

        # Portal HTML includes Trade tab and MUST NOT include realtime SSE / Chrome Notification
        portal_html = client_pub.get("/portal").text
        assert "tab-trade" in portal_html
        assert "/admin/trades/stream" not in portal_html
        assert "new Notification(" not in portal_html

        # Public GET /api/portal/trades works without auth; mutations require auth (401)
        r_pub = client_pub.get("/api/portal/trades")
        assert r_pub.status_code == 200
        assert r_pub.json()["open_orb_count"] == 1
        assert client_pub.post(f"/api/portal/trades/orb/{t_orb['trade_id']}/accept").status_code == 401

        # Player A logs in and lists 2,000 Food directly from /portal
        client_a = TestClient(app)
        assert client_a.post("/api/portal/auth/otp", json={"code": otp_a["code"]}).status_code == 200
        r_sell = client_a.post(
            "/api/portal/trades/market/sell_food",
            json={"food_amount": 2_000, "currency": "gold", "price": 5_000},
        )
        assert r_sell.status_code == 200
        lid = r_sell.json()["result"]["listing_id"]

        # Player B logs in -> cannot cancel Player A's listing, CAN buy Food & accept Orb swap!
        client_b = TestClient(app)
        assert client_b.post("/api/portal/auth/otp", json={"code": otp_b["code"]}).status_code == 200
        assert client_b.post(f"/api/portal/trades/market/{lid}/cancel").status_code == 400

        r_buy = client_b.post(f"/api/portal/trades/market/{lid}/buy")
        assert r_buy.status_code == 200
        assert r_buy.json()["ok"] is True

        r_orb = client_b.post(f"/api/portal/trades/orb/{t_orb['trade_id']}/accept")
        assert r_orb.status_code == 200
        assert r_orb.json()["ok"] is True

        # Verify balances & orbs after trades
        db2 = await open_db(db_path)
        try:
            assert (await get_player_orbs(db2, uid_b)).get("001") == 15
            assert (await get_player_orbs(db2, uid_a)).get("004") == 15
        finally:
            await db2.close()
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db
