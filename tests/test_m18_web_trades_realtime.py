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
    # Use real 19-digit Discord 64-bit Snowflakes (> JS Number.MAX_SAFE_INTEGER) to guard precision!
    seller_id, buyer_id = 454923120986292224, 1024670515585089547
    try:
        await ensure_player(db, seller_id, "SellerNam")
        await ensure_player(db, buyer_id, "BuyerAdmin")
        await apply_currency_delta(db, seller_id, "food", 10_000, "seed_food")
        await apply_currency_delta(db, seller_id, "gold", 40_000, "seed_gold_s")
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

        # 2. Login as Admin -> /admin HTML exposes live Web Worker poller & Chrome Notification controls
        r_login = client.post("/login", data={"password": "test-secret-pw"}, follow_redirects=False)
        client.headers.update({"Origin": "http://testserver"})
        assert r_login.status_code == 303
        html = client.get("/admin").text
        assert "/admin/api/trades" in html
        assert "startAdminLivePoller" in html
        assert "Notification.requestPermission" in html

        # /admin/api/trades returns no-store header so Nginx/Chrome never caches stale trades
        r_api = client.get("/admin/api/trades")
        assert r_api.status_code == 200
        assert "no-store" in r_api.headers.get("cache-control", "")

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

        # 4. Admin quick 1-click Buy Dragon as BuyerAdmin (sending 19-digit Snowflake as exact string!)
        r_buy = client.post(
            f"/admin/api/trades/market/{l_dragon['listing_id']}/buy",
            json={"buyer_id": str(buyer_id)},
        )
        assert r_buy.status_code == 200
        assert r_buy.json()["ok"] is True
        assert r_buy.json()["snapshot"]["open_dragon_count"] == 0
        assert r_buy.json()["snapshot"]["market_listings"][0]["seller_id_str"] == str(seller_id)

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
        await apply_currency_delta(db, uid_a, "gold", 30_000, "seed_gold_a")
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
        client_a.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client_a.cookies.get("dr_csrf", "")})
        r_sell = client_a.post(
            "/api/portal/trades/market/sell_food",
            json={"food_amount": 2_000, "currency": "gold", "price": 5_000},
        )
        assert r_sell.status_code == 200
        lid = r_sell.json()["result"]["listing_id"]

        # Player B logs in -> cannot cancel Player A's listing, CAN buy Food & accept Orb swap!
        client_b = TestClient(app)
        assert client_b.post("/api/portal/auth/otp", json={"code": otp_b["code"]}).status_code == 200
        client_b.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client_b.cookies.get("dr_csrf", "")})
        assert client_b.post(f"/api/portal/trades/market/{lid}/cancel").status_code == 400

        r_buy = client_b.post(f"/api/portal/trades/market/{lid}/buy")
        assert r_buy.status_code == 200
        assert r_buy.json()["ok"] is True

        r_orb = client_b.post(f"/api/portal/trades/orb/{t_orb['trade_id']}/accept")
        assert r_orb.status_code == 200
        assert r_orb.json()["ok"] is True
        assert r_orb.json()["result"]["proposer_name"] == "PlayerA"
        assert r_orb.json()["result"]["acceptor_name"] == "PlayerB"
        assert r_orb.json()["result"]["acceptor_tax"] == 2

        # Verify balances & orbs after trades (15 orbs with 10% floor tax -> 13 net each)
        db2 = await open_db(db_path)
        try:
            assert (await get_player_orbs(db2, uid_b)).get("001") == 13
            assert (await get_player_orbs(db2, uid_a)).get("004") == 13
        finally:
            await db2.close()
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db


@pytest.mark.asyncio
async def test_dragon_soulbound_after_one_trade_and_legacy_backfill(tmp_path: Path):
    import aiosqlite
    from bot.engine.dragon_engine import list_player_dragons
    from bot.engine.market_engine import buy_market_listing

    catalog = load_catalog(ROOT / "data", active_phase=4)
    db_path = tmp_path / "m18_soulbound.db"
    db = await open_db(db_path)
    uid_a, uid_b = 851, 852
    try:
        await ensure_player(db, uid_a, "OwnerA")
        await ensure_player(db, uid_b, "BuyerB")
        await apply_currency_delta(db, uid_a, "gold", 10_000, "seed_gold_a")
        await apply_currency_delta(db, uid_b, "gold", 20_000, "seed_gold_b")

        dragons_a = await list_player_dragons(db, catalog, uid_a)
        target = dragons_a[0]
        assert target["trade_count"] == 0
        assert target["trade_locked"] is False

        # 1st trade A -> B succeeds and locks the dragon permanently (trade_count = 1)
        l1 = await list_dragon_for_sale(db, catalog, uid_a, target["dragon_uid"], "gold", 1_000)
        res = await buy_market_listing(db, catalog, l1["listing_id"], uid_b)
        assert res["trade_locked"] is True

        dragons_b = await list_player_dragons(db, catalog, uid_b)
        bought = next(d for d in dragons_b if d["dragon_uid"] == target["dragon_uid"])
        assert bought["trade_count"] == 1
        assert bought["trade_locked"] is True

        # 2nd trade attempt B -> A MUST be rejected (Soulbound!)
        with pytest.raises(ValueError, match="Khóa Trade"):
            await list_dragon_for_sale(db, catalog, uid_b, bought["dragon_uid"], "gold", 1_000)
    finally:
        await db.close()

    # Legacy DB migration backfill check: create a pre-migration player_dragons table without trade_count
    legacy_path = tmp_path / "m18_legacy.db"
    raw = await aiosqlite.connect(str(legacy_path))
    try:
        await raw.executescript(
            """
            CREATE TABLE players (
                user_id INTEGER PRIMARY KEY, username TEXT NOT NULL DEFAULT '',
                gold INTEGER NOT NULL DEFAULT 0, food INTEGER NOT NULL DEFAULT 0,
                gems INTEGER NOT NULL DEFAULT 0, max_islands INTEGER NOT NULL DEFAULT 1,
                max_breed_slots INTEGER NOT NULL DEFAULT 1, max_hatch_slots INTEGER NOT NULL DEFAULT 2,
                pity_breed INTEGER NOT NULL DEFAULT 0, pity_gacha INTEGER NOT NULL DEFAULT 0,
                arena_elo INTEGER NOT NULL DEFAULT 1000, arena_stamina INTEGER NOT NULL DEFAULT 6,
                arena_stamina_updated_at INTEGER NOT NULL DEFAULT 0, golden_nets INTEGER NOT NULL DEFAULT 0,
                breed_stones INTEGER NOT NULL DEFAULT 0, monthly_pass_until INTEGER NOT NULL DEFAULT 0,
                last_pass_claim_day TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE habitats (
                habitat_id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                island_slot INTEGER NOT NULL, grid_slot INTEGER NOT NULL, element TEXT NOT NULL,
                level INTEGER NOT NULL DEFAULT 1, stored_gold INTEGER NOT NULL DEFAULT 0,
                last_collected_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE player_dragons (
                dragon_uid TEXT PRIMARY KEY, user_id INTEGER NOT NULL, species_id TEXT NOT NULL,
                nickname TEXT, level INTEGER NOT NULL DEFAULT 1, stars INTEGER NOT NULL DEFAULT 0,
                is_shiny INTEGER NOT NULL DEFAULT 0, habitat_id INTEGER,
                status TEXT NOT NULL DEFAULT 'IDLE', created_at INTEGER NOT NULL
            );
            CREATE TABLE market_listings (
                listing_id INTEGER PRIMARY KEY AUTOINCREMENT, seller_id INTEGER NOT NULL,
                buyer_id INTEGER, item_type TEXT NOT NULL, dragon_uid TEXT,
                food_amount INTEGER NOT NULL DEFAULT 0, price_currency TEXT NOT NULL,
                price_amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'OPEN',
                version INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL, sold_at INTEGER
            );
            INSERT INTO players (user_id, username) VALUES (1, 'P1'), (2, 'P2');
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at)
            VALUES ('d_traded', 2, '001', 10, 0, 0, 'IDLE', 100), ('d_fresh', 2, '004', 10, 0, 0, 'IDLE', 101);
            INSERT INTO market_listings (seller_id, buyer_id, item_type, dragon_uid, food_amount, price_currency, price_amount, status, version, created_at, sold_at)
            VALUES (1, 2, 'DRAGON', 'd_traded', 0, 'gold', 500, 'COMPLETED', 2, 102, 103);
            """
        )
        await raw.commit()
    finally:
        await raw.close()

    migrated = await open_db(legacy_path)
    try:
        cur = await migrated.execute("SELECT dragon_uid, trade_count FROM player_dragons ORDER BY dragon_uid")
        rows = {str(r["dragon_uid"]): int(r["trade_count"]) for r in await cur.fetchall()}
        assert rows["d_traded"] == 1
        assert rows["d_fresh"] == 0
    finally:
        await migrated.close()
