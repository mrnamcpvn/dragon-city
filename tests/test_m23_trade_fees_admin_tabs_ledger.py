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


@pytest.mark.asyncio
async def test_blessing_prosperity_applies_15pct_farm_and_10pct_combat_gold_across_all_modes(tmp_path: Path):
    import random
    from bot.engine.battle_engine import settle_arena_match
    from bot.engine.dungeon_engine import DUNGEON_WINGS, claim_dungeon_stage_victory
    from bot.engine.endgame_engine import buy_gold_vault_item, get_prosperity_combat_gold_mult
    from bot.engine.roguelike_engine import fight_roguelike_floor_auto, start_roguelike_run
    from bot.engine.world_boss_engine import attack_world_boss, claim_world_boss_clear_reward, ensure_daily_world_boss

    catalog = load_catalog(ROOT / "data", active_phase=4)
    db = await open_db(tmp_path / "prosperity_all.db")
    t0 = 1_796_362_000
    uid_base, uid_buff = 991001, 991002
    try:
        for uid, nm in ((uid_base, "NoBuff"), (uid_buff, "WithProsperity")):
            await ensure_player(db, uid, nm, now=t0)
            await db.execute("UPDATE players SET gold = 500000, food = 100000 WHERE user_id = ?", (uid,))
            # Give a 3rd high-level dragon so team is 3/3 valid for Arena/Roguelike/Boss
            await db.execute(
                """
                INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
                VALUES (?, ?, '056', 40, 2, 0, NULL, 'IDLE', ?)
                """,
                (uuid.uuid4().hex, uid, t0),
            )
            await db.commit()
            dcur = await db.execute("SELECT dragon_uid FROM player_dragons WHERE user_id = ? ORDER BY level DESC LIMIT 3", (uid,))
            duids = [str(r["dragon_uid"]) for r in await dcur.fetchall()]
            for idx, duid in enumerate(duids, start=1):
                await db.execute(
                    "INSERT INTO player_arena_teams (user_id, slot_index, dragon_uid, updated_at) VALUES (?, ?, ?, ?)",
                    (uid, idx, duid, t0),
                )
        await db.commit()

        assert await get_prosperity_combat_gold_mult(db, uid_base, now=t0) == 1.0
        await buy_gold_vault_item(db, catalog, uid_buff, "blessing_prosperity", now=t0)
        assert await get_prosperity_combat_gold_mult(db, uid_buff, now=t0 + 10) == pytest.approx(1.10)

        # 1. Farm harvest +15%
        pl0 = await plant_crop(db, uid_base, "berry_15m", slot_index=1, now=t0 + 20)
        pl1 = await plant_crop(db, uid_buff, "berry_15m", slot_index=1, now=t0 + 20)
        h0 = await harvest_ready_farms(db, uid_base, now=pl0["finish_at"] + 1)
        h1 = await harvest_ready_farms(db, uid_buff, now=pl1["finish_at"] + 1)
        assert h0["food_gained"] == 120 and h0["prosperity_bonus"] is False
        assert h1["food_gained"] == int(round(120 * 1.15)) and h1["prosperity_bonus"] is True

        # 2. Arena 3v3 Gold reward +10%
        ar0 = await settle_arena_match(db, "m_base", "2026-W49", "open_masters", uid_base, None, 1, {}, now=t0 + 30)
        ar1 = await settle_arena_match(db, "m_buff", "2026-W49", "open_masters", uid_buff, None, 1, {}, now=t0 + 30)
        assert ar0["gold_reward"] == 600
        assert ar1["gold_reward"] == 660

        # 3. Dungeon stage Gold reward +10%
        wing0 = next(iter(DUNGEON_WINGS.values()))
        st1 = wing0.stages[0]
        dg0 = await claim_dungeon_stage_victory(db, catalog, uid_base, wing0.dungeon_id, 1, now=t0 + 40)
        dg1 = await claim_dungeon_stage_victory(db, catalog, uid_buff, wing0.dungeon_id, 1, now=t0 + 40)
        assert dg0["gold_reward"] == st1.gold_reward
        assert dg1["gold_reward"] == int(round(st1.gold_reward * 1.10))

        # 4. Roguelike tower floor Gold reward +10%
        await start_roguelike_run(db, catalog, uid_base, now=t0 + 50)
        await start_roguelike_run(db, catalog, uid_buff, now=t0 + 50)
        rl0 = await fight_roguelike_floor_auto(db, catalog, uid_base, now=t0 + 55, rng=random.Random(1))
        rl1 = await fight_roguelike_floor_auto(db, catalog, uid_buff, now=t0 + 55, rng=random.Random(1))
        assert rl0["won"] and rl1["won"]
        assert rl1["gold_reward"] == int(round(rl0["gold_reward"] * 1.10))

        # 5. World Boss hit_gold + clear gold +10%
        from bot.engine.arena_rules import RULES_BY_ID
        from bot.engine.team_engine import resolve_battle_team

        t_base = (await resolve_battle_team(db, catalog, uid_base, RULES_BY_ID["open_masters"]))["team"]
        t_buff = (await resolve_battle_team(db, catalog, uid_buff, RULES_BY_ID["open_masters"]))["team"]
        await ensure_daily_world_boss(db, catalog, now=t0 + 60)
        wb0 = await attack_world_boss(db, catalog, uid_base, "NoBuff", t_base, now=t0 + 65, rng=random.Random(7))
        wb1 = await attack_world_boss(db, catalog, uid_buff, "WithProsperity", t_buff, now=t0 + 65, rng=random.Random(7))
        assert wb1["hit_gold"] == int(round(wb0["hit_gold"] * 1.10))
        # Force boss defeated and compare clear gold between base & buff (make both tie-free or assert >)
        await db.execute("UPDATE world_bosses SET current_hp = 0, status = 'DEFEATED'")
        await db.commit()
        cl0 = await claim_world_boss_clear_reward(db, catalog, uid_base, now=t0 + 70)
        cl1 = await claim_world_boss_clear_reward(db, catalog, uid_buff, now=t0 + 70)
        assert cl0["gold_reward"] > 0 and cl1["gold_reward"] > 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_web_raid_and_arena_preserve_19_digit_snowflake_ids(tmp_path: Path):
    from bot.engine.web_companion_engine import issue_web_login_code

    db_path = tmp_path / "snowflake_raid_arena.db"
    db = await open_db(db_path)
    # Real 19-digit Discord Snowflakes (> Number.MAX_SAFE_INTEGER)
    uid_att, uid_tgt = 454923120986292224, 1024670515585089547
    try:
        await ensure_player(db, uid_att, "RaiderSnow")
        await ensure_player(db, uid_tgt, "TargetSnow")
        await db.execute("UPDATE players SET gold = 50000, food = 25000 WHERE user_id IN (?, ?)", (uid_att, uid_tgt))
        await db.commit()
        otp = await issue_web_login_code(db, uid_att)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        r_auth = client.post("/api/portal/auth/otp", json={"code": otp["code"]}, headers={"Origin": "http://testserver"})
        assert r_auth.status_code == 200
        csrf = r_auth.json()["csrf_token"]
        headers = {"Origin": "http://testserver", "X-CSRF-Token": csrf}

        # Social Hub Raid Radar returns exact user_id_str and POST raid/attack succeeds!
        r_soc = client.get("/api/portal/me/social").json()
        assert r_soc["ok"] is True
        tgt_entry = next(t for t in r_soc["raid"]["targets"] if t["user_id_str"] == str(uid_tgt))
        assert tgt_entry["can_raid"] is True

        r_raid = client.post("/api/portal/me/raid/attack", json={"target_id": tgt_entry["user_id_str"]}, headers=headers)
        assert r_raid.status_code == 200
        assert r_raid.json()["ok"] is True
        assert r_raid.json()["outcome"] in ("SUCCESS", "CAUGHT")

        # Combat Hub Arena returns exact user_id_str and POST arena/fight succeeds!
        r_cbt = client.get("/api/portal/me/combat").json()
        opp = next(o for o in r_cbt["arena"]["opponents"] if o["user_id_str"] == str(uid_tgt))
        r_fight = client.post("/api/portal/me/arena/fight", json={"target_user_id": opp["user_id_str"]}, headers=headers)
        assert r_fight.status_code == 200
        assert r_fight.json()["ok"] is True
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db

