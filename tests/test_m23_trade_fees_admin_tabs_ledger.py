from __future__ import annotations

from pathlib import Path
import uuid

import aiosqlite
import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from bot.engine.empower_engine import (
    TRADE_FEE_GOLD,
    accept_trade_offer,
    calc_orb_trade_tax,
    create_trade_offer,
    get_player_orbs,
    grant_orbs_in_tx,
)
from bot.engine.island_engine import collect_all_gold, harvest_ready_farms, plant_crop
from bot.engine.ledger_labels import classify_ledger_reason
from bot.engine.market_engine import (
    MARKET_LISTING_FEE_GOLD,
    buy_market_listing,
    list_dragon_for_sale,
    list_food_for_sale,
)
from bot.engine.trade_hub_engine import get_unified_trades_snapshot
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_10k_listing_fee_orb_tax_vip_and_partner_history(tmp_path: Path):
    assert MARKET_LISTING_FEE_GOLD == 10_000
    assert TRADE_FEE_GOLD == 10_000
    assert calc_orb_trade_tax(1, vip_level=0) == 0
    assert calc_orb_trade_tax(20, vip_level=0) == 2
    assert calc_orb_trade_tax(20, vip_level=3) == 1

    catalog = load_catalog(ROOT / "data", active_phase=4)
    db_path = tmp_path / "m23_trade_fees.db"
    db = await open_db(db_path)
    t0 = 1_796_360_000
    u_vip, u_norm = 980001, 980002
    try:
        await ensure_player(db, u_vip, "VipProposer", now=t0)
        await ensure_player(db, u_norm, "NormalAcceptor", now=t0)
        await db.execute("UPDATE players SET gold = 100000, gems = 500, vip_level = 3 WHERE user_id = ?", (u_vip,))
        await db.execute("UPDATE players SET gold = 100000, gems = 500, vip_level = 0 WHERE user_id = ?", (u_norm,))
        await db.execute("BEGIN IMMEDIATE")
        await grant_orbs_in_tx(db, u_vip, "001", 40)
        await grant_orbs_in_tx(db, u_norm, "004", 40)
        await db.execute("COMMIT")

        # 1. Create orb offer -> deducts 10,000 Gold listing fee
        offer = await create_trade_offer(db, catalog, u_vip, "001", "004", 20, now=t0)
        assert offer["fee_gold"] == 10_000
        assert (await get_balances(db, u_vip))["gold"] == 90_000

        # 2. Accept orb offer -> VIP 3 proposer pays 5% (1 orb -> gets 19), Normal acceptor pays 10% (2 orbs -> gets 18)
        done = await accept_trade_offer(db, offer["trade_id"], u_norm, now=t0 + 15)
        assert done["proposer_name"] == "VipProposer"
        assert done["acceptor_name"] == "NormalAcceptor"
        assert done["proposer_tax"] == 1 and done["proposer_net"] == 19
        assert done["acceptor_tax"] == 2 and done["acceptor_net"] == 18

        assert (await get_player_orbs(db, u_vip))["004"] == 19
        assert (await get_player_orbs(db, u_norm))["001"] == 18

        # 3. Single-orb swap (amount=1) does NOT reduce received orb to 0
        offer1 = await create_trade_offer(db, catalog, u_vip, "001", "004", 1, now=t0 + 20)
        done1 = await accept_trade_offer(db, offer1["trade_id"], u_norm, now=t0 + 25)
        assert done1["proposer_tax"] == 0 and done1["acceptor_tax"] == 0
        assert done1["proposer_net"] == 1 and done1["acceptor_net"] == 1

        # 4. Unified trade history snapshot MUST explicitly record proposer <-> acceptor names & taxes
        snap = await get_unified_trades_snapshot(db, catalog, include_history=True, limit=20)
        hist_item = next(o for o in snap["orb_trades"] if o["trade_id"] == offer["trade_id"])
        assert hist_item["status"] == "COMPLETED"
        assert hist_item["proposer_name"] == "VipProposer"
        assert hist_item["acceptor_name"] == "NormalAcceptor"
        assert hist_item["proposer_tax"] == 1
        assert hist_item["acceptor_tax"] == 2
        assert hist_item["completed_at"] == t0 + 15

        # 5. Market Dragon & Food trades write clear buyer, seller, and separate floor tax ledger rows
        d_uid = uuid.uuid4().hex
        await db.execute(
            """
            INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
            VALUES (?, ?, '009', 10, 0, 0, NULL, 'IDLE', ?)
            """,
            (d_uid, u_norm, t0),
        )
        await db.commit()
        dl = await list_dragon_for_sale(db, catalog, u_norm, d_uid, "gems", 20, now=t0 + 30)
        await buy_market_listing(db, catalog, dl["listing_id"], u_vip, now=t0 + 35)

        await apply_currency_delta(db, u_norm, "food", 5_000, "seed_food", now=t0)
        fl = await list_food_for_sale(db, u_norm, 2_000, "gold", 10_000, now=t0 + 40)
        await buy_market_listing(db, catalog, fl["listing_id"], u_vip, now=t0 + 45)

        cur = await db.execute(
            "SELECT user_id, currency, delta, reason FROM currency_ledger WHERE reason LIKE '%Thuế sàn%' ORDER BY tx_id ASC"
        )
        tax_rows = [dict(r) for r in await cur.fetchall()]
        assert len(tax_rows) == 2
        assert tax_rows[0]["currency"] == "gems" and tax_rows[0]["delta"] == -2
        assert "Trade rồng" in tax_rows[0]["reason"]
        assert tax_rows[1]["currency"] == "gold" and tax_rows[1]["delta"] == -1000
        assert "Trade trái cây" in tax_rows[1]["reason"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_legacy_trade_offers_migration_and_admin_tabs_ledger_filtering(tmp_path: Path):
    # Legacy DB migration test: trade_offers without acceptor_id/completed_at columns
    legacy_path = tmp_path / "legacy_trade_offers.db"
    raw = await aiosqlite.connect(str(legacy_path))
    try:
        await raw.executescript(
            """
            CREATE TABLE players (
                user_id INTEGER PRIMARY KEY,
                username TEXT NOT NULL DEFAULT '',
                gold INTEGER NOT NULL DEFAULT 1500,
                food INTEGER NOT NULL DEFAULT 500,
                gems INTEGER NOT NULL DEFAULT 30,
                max_islands INTEGER NOT NULL DEFAULT 1,
                arena_elo INTEGER NOT NULL DEFAULT 1000,
                monthly_pass_until INTEGER NOT NULL DEFAULT 0,
                vip_level INTEGER NOT NULL DEFAULT 0,
                version INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE trade_offers (
                trade_id INTEGER PRIMARY KEY AUTOINCREMENT,
                proposer_id INTEGER NOT NULL,
                target_id INTEGER,
                give_species_id TEXT NOT NULL,
                want_species_id TEXT NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN',
                version INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            );
            """
        )
        await raw.commit()
    finally:
        await raw.close()

    mig_db = await open_db(legacy_path)
    try:
        cols_cur = await mig_db.execute("PRAGMA table_info(trade_offers)")
        col_names = {str(r["name"]) for r in await cols_cur.fetchall()}
        assert {"acceptor_id", "proposer_tax", "acceptor_tax", "completed_at"} <= col_names
    finally:
        await mig_db.close()

    # Admin tabs + Filtered Ledger API + Harvest/Trade clear Vietnamese reasons
    db_path = tmp_path / "m23_admin_ledger.db"
    db = await open_db(db_path)
    t0 = 1_796_361_000
    uid_a, uid_b = 990001, 990002
    try:
        await ensure_player(db, uid_a, "FarmerA", now=t0)
        await ensure_player(db, uid_b, "TraderB", now=t0)
        await db.execute("UPDATE players SET gold = 100000, gems = 200 WHERE user_id IN (?, ?)", (uid_a, uid_b))
        # Backdate habitat so collect_all_gold yields gold
        await db.execute("UPDATE habitats SET last_collected_at = ? WHERE user_id = ?", (t0 - 3600, uid_a))
        await db.commit()

        await collect_all_gold(db, load_catalog(ROOT / "data", active_phase=4), uid_a, now=t0)
        pl = await plant_crop(db, uid_a, "berry_15m", slot_index=1, now=t0)
        await harvest_ready_farms(db, uid_a, now=pl["finish_at"] + 1)

        await apply_currency_delta(db, uid_b, "gems", 50, "admin_donate_approved", now=t0)
        await apply_currency_delta(db, uid_b, "gold", 1_000, "market_list_fee_dragon", now=t0)  # legacy code check
        assert classify_ledger_reason("collect_habitats") == ("harvest", "Thu hoạch vàng chuồng rồng")
        assert classify_ledger_reason("market_list_fee_dragon") == ("fee_tax", "Phí đăng tin Trade rồng")
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    old_pw = getattr(app.state, "admin_password", None)
    app.state.db_path = db_path
    app.state.admin_password = "admin-pw-m23"
    try:
        client = TestClient(app)
        assert client.get("/admin/api/ledger").status_code == 401
        assert client.post("/login", data={"password": "admin-pw-m23"}, follow_redirects=False).status_code == 303

        admin_html = client.get("/admin").text
        for tab_id in ("tab-panel-trades", "tab-panel-ledger", "tab-panel-players", "tab-panel-security", "tab-panel-events"):
            assert tab_id in admin_html

        # Filter by player uid_a + category=harvest
        r_harv = client.get(f"/admin/api/ledger?user_id={uid_a}&category=harvest").json()
        assert r_harv["ok"] is True
        assert r_harv["total"] >= 2
        assert all(int(e["user_id"]) == uid_a and e["category"] == "harvest" for e in r_harv["entries"])
        assert any("Thu hoạch vàng" in e["reason_vi"] for e in r_harv["entries"])
        assert any("Thu hoạch trái cây" in e["reason_vi"] for e in r_harv["entries"])

        # Filter by currency=gems + user_id=uid_b
        r_gem = client.get(f"/admin/api/ledger?user_id={uid_b}&currency=gems").json()
        assert r_gem["ok"] is True
        assert all(e["currency"] == "gems" and int(e["user_id"]) == uid_b for e in r_gem["entries"])
        assert any("Admin duyệt Donate" in e["reason_vi"] for e in r_gem["entries"])

        # Filter by keyword "Phí đăng tin"
        r_fee = client.get("/admin/api/ledger?q=Phí+đăng+tin").json()
        assert r_fee["ok"] is True
        assert len(r_fee["entries"]) >= 1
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


def test_web_portal_habitat_renders_up_to_4_dragons():
    js_src = (ROOT / "web" / "static" / "js" / "portal_world.js").read_text(encoding="utf-8")
    assert "slice(0, 4)" in js_src
    assert "slice(0, 3)" not in js_src
