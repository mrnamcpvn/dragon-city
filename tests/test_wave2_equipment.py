from __future__ import annotations

import asyncio
import json
import random
from pathlib import Path

import aiosqlite
import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.arena_rules import RULES_BY_ID
from bot.engine.battle_engine import build_combat_unit
from bot.engine.catalog import load_catalog
from bot.engine.dragon_engine import list_player_dragons
from bot.engine.economy import ensure_player
from bot.engine.empower_engine import recall_dragon
from bot.engine.equipment_engine import (
    dismantle_equipment,
    enhance_equipment,
    equip_item,
    forge_equipment,
    get_equipment_inventory,
    grant_equipment_in_tx,
    grant_equipment_materials_in_tx,
    merge_equipment,
    reroll_equipment_substats,
)
from bot.engine.market_engine import buy_market_listing, list_dragon_for_sale, list_equipment_for_sale
from web.app import app

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


@pytest.mark.asyncio
async def test_schema_migration_legacy_market_listings_to_equipment(tmp_path: Path):
    db_path = tmp_path / "legacy_mkt.db"
    raw = await aiosqlite.connect(db_path)
    await raw.executescript(
        """
        CREATE TABLE players (
            user_id INTEGER PRIMARY KEY,
            username TEXT NOT NULL,
            gold INTEGER NOT NULL DEFAULT 0,
            food INTEGER NOT NULL DEFAULT 0,
            gems INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE market_listings (
            listing_id INTEGER PRIMARY KEY AUTOINCREMENT,
            seller_id INTEGER NOT NULL,
            item_type TEXT NOT NULL CHECK(item_type IN ('DRAGON','FOOD')),
            dragon_uid TEXT,
            food_amount INTEGER NOT NULL DEFAULT 0,
            price_currency TEXT NOT NULL CHECK(price_currency IN ('gold','gems')),
            price_amount INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN','COMPLETED','CANCELLED')),
            buyer_id INTEGER,
            version INTEGER NOT NULL DEFAULT 1,
            created_at INTEGER NOT NULL,
            sold_at INTEGER
        );
        INSERT INTO players (user_id, username, gold, food, gems, created_at) VALUES (1, 'A', 1000, 100, 10, 100);
        INSERT INTO market_listings (seller_id, item_type, food_amount, price_currency, price_amount, status, created_at)
        VALUES (1, 'FOOD', 500, 'gold', 1000, 'OPEN', 100);
        """
    )
    await raw.commit()
    await raw.close()

    db = await open_db(db_path)
    try:
        await db.execute(
            """
            INSERT INTO player_equipment
                (equip_uid, user_id, slot_type, rarity, enhance_level, substats_json, equipped_dragon_uid, trade_count, created_at)
            VALUES ('eq_test_1', 1, 'CLAW', 'BLUE', 0, '[]', NULL, 0, 150)
            """
        )
        await db.execute(
            """
            INSERT INTO market_listings (
                seller_id, item_type, equipment_uid, price_currency, price_amount, status, created_at
            ) VALUES (1, 'EQUIPMENT', 'eq_test_1', 'gems', 100, 'OPEN', 200)
            """
        )
        await db.commit()
        cur = await db.execute("SELECT COUNT(*) FROM market_listings WHERE item_type = 'EQUIPMENT'")
        row = await cur.fetchone()
        assert int(row[0]) == 1
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_equipment_slots_stats_and_combat_integration(tmp_path: Path):
    db = await open_db(tmp_path / "eq_combat.db")
    catalog = load_catalog(DATA_DIR)
    t0 = 1_797_400_000
    try:
        await ensure_player(db, 2001, "EquipHero", now=t0)
        dragons_before = await list_player_dragons(db, catalog, 2001)
        duid = dragons_before[0]["dragon_uid"]
        base_hp = dragons_before[0]["stats"]["hp"]
        base_atk = dragons_before[0]["stats"]["atk"]
        base_spd = dragons_before[0]["stats"]["spd"]

        await db.execute("BEGIN IMMEDIATE")
        eq_uids = []
        sub_json = json.dumps([
            {"type": "crit_pct", "value": 4},
            {"type": "armor_pen_pct", "value": 6},
            {"type": "dmg_red_pct", "value": 5},
        ])
        for slot in ("CLAW", "ARMOR", "WING", "SEAL"):
            it = await grant_equipment_in_tx(db, 2001, slot, "GOLD", enhance_level=10, now=t0)
            await db.execute(
                "UPDATE player_equipment SET substats_json = ? WHERE equip_uid = ?",
                (sub_json, it["equip_uid"]),
            )
            eq_uids.append(it["equip_uid"])
        await db.execute("COMMIT")

        for uid in eq_uids:
            await equip_item(db, 2001, uid, duid)

        dragons_after = await list_player_dragons(db, catalog, 2001)
        d = next(x for x in dragons_after if x["dragon_uid"] == duid)
        assert len(d["equipment"]) == 4
        assert d["stats"]["hp"] > base_hp
        assert d["stats"]["atk"] > base_atk
        assert d["stats"]["spd"] > base_spd
        assert d["equipment_bonuses"]["armor_pen_pct"] > 0
        assert d["equipment_bonuses"]["dmg_red_pct"] > 0

        unit = build_combat_unit(catalog, next(iter(RULES_BY_ID.values())), d)
        assert unit.armor_pen_pct > 0
        assert unit.dmg_reduction_pct > 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_enhance_equipment_and_protection_stone(tmp_path: Path):
    db = await open_db(tmp_path / "eq_enh.db")
    t0 = 1_797_400_000
    try:
        await ensure_player(db, 2002, "Blacksmith", now=t0)
        await db.execute("UPDATE players SET gold = 5000000 WHERE user_id = 2002")
        await db.execute("BEGIN IMMEDIATE")
        it = await grant_equipment_in_tx(db, 2002, "CLAW", "ORANGE", enhance_level=9, now=t0)
        await grant_equipment_materials_in_tx(db, 2002, enhance_stones=500, protect_stones=5, now=t0)
        await db.execute("COMMIT")

        # +9 -> +10 with guaranteed success rng
        class _WinRng(random.Random):
            def random(self) -> float:
                return 0.0

        res10 = await enhance_equipment(db, 2002, it["equip_uid"], rng=_WinRng())
        assert res10["success"] is True
        assert res10["new_level"] == 10

        # Deterministic rng that always returns 0.9999 -> fails +10 -> +11 -> drops to +9
        class _FailRng(random.Random):
            def random(self) -> float:
                return 0.9999

        res_fail_drop = await enhance_equipment(db, 2002, it["equip_uid"], use_protect=False, rng=_FailRng())
        assert res_fail_drop["success"] is False
        assert res_fail_drop["new_level"] == 9

        # Back to +10, then fail +10 -> +11 WITH protection stone -> stays at +10
        await enhance_equipment(db, 2002, it["equip_uid"], rng=_WinRng())
        res_fail_prot = await enhance_equipment(db, 2002, it["equip_uid"], use_protect=True, rng=_FailRng())
        assert res_fail_prot["success"] is False
        assert res_fail_prot["protect_used"] is True
        assert res_fail_prot["new_level"] == 10
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_merge_equipment_retains_max_enhance_and_inherits_trade_lock(tmp_path: Path):
    db = await open_db(tmp_path / "eq_merge.db")
    t0 = 1_797_400_000
    try:
        await ensure_player(db, 2003, "Merger", now=t0)
        await db.execute("UPDATE players SET gold = 5000000 WHERE user_id = 2003")
        await db.execute("BEGIN IMMEDIATE")
        u1 = await grant_equipment_in_tx(db, 2003, "CLAW", "BLUE", enhance_level=2, trade_count=0, now=t0)
        u2 = await grant_equipment_in_tx(db, 2003, "CLAW", "BLUE", enhance_level=7, trade_count=0, now=t0)
        u3 = await grant_equipment_in_tx(db, 2003, "CLAW", "BLUE", enhance_level=4, trade_count=0, now=t0)

        p1 = await grant_equipment_in_tx(db, 2003, "ARMOR", "PURPLE", enhance_level=1, trade_count=0, now=t0)
        p2 = await grant_equipment_in_tx(db, 2003, "ARMOR", "PURPLE", enhance_level=5, trade_count=1, now=t0)
        p3 = await grant_equipment_in_tx(db, 2003, "ARMOR", "PURPLE", enhance_level=3, trade_count=0, now=t0)

        g1 = await grant_equipment_in_tx(db, 2003, "SEAL", "GOLD", enhance_level=10, trade_count=0, now=t0)
        g2 = await grant_equipment_in_tx(db, 2003, "SEAL", "GOLD", enhance_level=0, trade_count=0, now=t0)
        g3 = await grant_equipment_in_tx(db, 2003, "SEAL", "GOLD", enhance_level=0, trade_count=0, now=t0)
        await db.execute("COMMIT")

        res_unlocked = await merge_equipment(db, 2003, [u1["equip_uid"], u2["equip_uid"], u3["equip_uid"]])
        assert res_unlocked["equipment"]["rarity"] == "PURPLE"
        assert res_unlocked["equipment"]["enhance_level"] == 7
        assert res_unlocked["equipment"]["trade_locked"] is False
        assert res_unlocked["inherited_lock"] is False

        res_locked = await merge_equipment(db, 2003, [p1["equip_uid"], p2["equip_uid"], p3["equip_uid"]])
        assert res_locked["equipment"]["rarity"] == "ORANGE"
        assert res_locked["equipment"]["enhance_level"] == 5
        assert res_locked["equipment"]["trade_locked"] is True
        assert res_locked["inherited_lock"] is True

        with pytest.raises(ValueError, match="Hồn Thạch 7 Màu"):
            await merge_equipment(db, 2003, [g1["equip_uid"], g2["equip_uid"], g3["equip_uid"]])

        await db.execute("BEGIN IMMEDIATE")
        await grant_equipment_materials_in_tx(db, 2003, prismatic_cores=1, now=t0)
        await db.execute("COMMIT")

        res_prism = await merge_equipment(db, 2003, [g1["equip_uid"], g2["equip_uid"], g3["equip_uid"]])
        assert res_prism["equipment"]["rarity"] == "PRISMATIC"
        assert res_prism["equipment"]["enhance_level"] == 10
        assert res_prism["equipment"]["trade_locked"] is False
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_reroll_substats_and_forge_pity(tmp_path: Path):
    db = await open_db(tmp_path / "eq_forge.db")
    t0 = 1_797_400_000
    try:
        await ensure_player(db, 2004, "Forger", now=t0)
        await db.execute("UPDATE players SET gold = 500000, gems = 5000 WHERE user_id = 2004")
        await db.execute("BEGIN IMMEDIATE")
        it = await grant_equipment_in_tx(db, 2004, "WING", "ORANGE", rng=random.Random(42), now=t0)
        await grant_equipment_materials_in_tx(db, 2004, lock_stones=2, now=t0)
        await db.execute("COMMIT")

        orig_sub0 = it["substats"][0]
        rer = await reroll_equipment_substats(db, 2004, it["equip_uid"], locked_indices=[0])
        assert rer["equipment"]["substats"][0] == orig_sub0
        assert len(rer["equipment"]["substats"]) == len(it["substats"])

        inv_before = await get_equipment_inventory(db, 2004, now=t0)
        assert inv_before["forge"]["free_available"] is True
        f_free = await forge_equipment(db, 2004, count=1, use_free=True, now=t0)
        assert f_free["gems_spent"] == 0
        assert len(f_free["items"]) == 1

        f10 = await forge_equipment(db, 2004, count=10, now=t0)
        assert f10["gems_spent"] == 450
        assert len(f10["items"]) == 10
        assert any(x["rarity"] in ("PURPLE", "ORANGE", "GOLD") for x in f10["items"])

        dism = await dismantle_equipment(db, 2004, f_free["items"][0]["equip_uid"])
        assert dism["stones_gained"] > 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_market_equipment_trade_once_then_locked_and_dragon_auto_unequip(tmp_path: Path):
    db = await open_db(tmp_path / "eq_mkt.db")
    catalog = load_catalog(DATA_DIR)
    t0 = 1_797_400_000
    try:
        await ensure_player(db, 3001, "Seller", now=t0)
        await ensure_player(db, 3002, "Buyer", now=t0)
        await db.execute("UPDATE players SET gold = 500000, gems = 500 WHERE user_id IN (3001, 3002)")
        await db.execute("BEGIN IMMEDIATE")
        it = await grant_equipment_in_tx(db, 3001, "CLAW", "GOLD", enhance_level=5, trade_count=0, now=t0)
        await db.execute("COMMIT")

        lst = await list_equipment_for_sale(db, 3001, it["equip_uid"], "gold", 10000, now=t0)
        assert lst["listing_id"] > 0

        d_seller = (await list_player_dragons(db, catalog, 3001))[0]["dragon_uid"]
        with pytest.raises(ValueError, match="treo bán"):
            await equip_item(db, 3001, it["equip_uid"], d_seller)

        buy = await buy_market_listing(db, catalog, lst["listing_id"], 3002, now=t0 + 10)
        assert buy["item_type"] == "EQUIPMENT"

        inv_buyer = await get_equipment_inventory(db, 3002)
        bought = next(x for x in inv_buyer["items"] if x["equip_uid"] == it["equip_uid"])
        assert bought["trade_count"] == 1
        assert bought["trade_locked"] is True

        with pytest.raises(ValueError, match="Khóa Giao Dịch"):
            await list_equipment_for_sale(db, 3002, it["equip_uid"], "gold", 20000, now=t0 + 20)

        d_buyer_list = await list_player_dragons(db, catalog, 3002)
        if len(d_buyer_list) < 3:
            await db.execute(
                """
                INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, status, created_at)
                VALUES ('extra_dr_3002_a', 3002, '001', 1, 0, 0, 'IDLE', ?),
                       ('extra_dr_3002_b', 3002, '001', 1, 0, 0, 'IDLE', ?)
                """,
                (t0, t0 + 1),
            )
            await db.commit()
            d_buyer_list = await list_player_dragons(db, catalog, 3002)

        d_buyer = d_buyer_list[0]["dragon_uid"]
        await equip_item(db, 3002, it["equip_uid"], d_buyer)
        dlst = await list_dragon_for_sale(db, catalog, 3002, d_buyer, "gold", 5000, now=t0 + 30)
        await buy_market_listing(db, catalog, dlst["listing_id"], 3001, now=t0 + 35)
        inv_after_list = await get_equipment_inventory(db, 3002)
        item_after = next(x for x in inv_after_list["items"] if x["equip_uid"] == it["equip_uid"])
        assert item_after["equipped_dragon_uid"] is None

        d_rem = next(x["dragon_uid"] for x in d_buyer_list if x["dragon_uid"] != d_buyer)
        await equip_item(db, 3002, it["equip_uid"], d_rem)
        await recall_dragon(db, catalog, 3002, d_rem, now=t0 + 40)
        inv_after_recall = await get_equipment_inventory(db, 3002)
        item_after_recall = next(x for x in inv_after_recall["items"] if x["equip_uid"] == it["equip_uid"])
        assert item_after_recall["equipped_dragon_uid"] is None
    finally:
        await db.close()


def test_web_api_equipment_e2e(tmp_path: Path):
    from web.security import PLAYER_COOKIE, PLAYER_CSRF_COOKIE, dumps_player_session

    db_path = tmp_path / "eq_web.db"

    async def _seed():
        db = await open_db(db_path)
        t0 = 1_797_400_000
        try:
            await ensure_player(db, 4001, "WebHero", now=t0)
            await db.execute("UPDATE players SET gold = 500000, gems = 5000 WHERE user_id = 4001")
            await db.execute("BEGIN IMMEDIATE")
            await grant_equipment_materials_in_tx(db, 4001, enhance_stones=100, now=t0)
            it = await grant_equipment_in_tx(db, 4001, "CLAW", "BLUE", enhance_level=0, trade_count=0, now=t0)
            await db.commit()
            return it["equip_uid"]
        finally:
            await db.close()

    eq_uid = asyncio.run(_seed())
    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        sess_val, csrf_val, _ = dumps_player_session(4001)
        client.cookies.set(PLAYER_COOKIE, sess_val)
        client.cookies.set(PLAYER_CSRF_COOKIE, csrf_val)
        hdrs = {"X-CSRF-Token": csrf_val, "Origin": "http://testserver"}

        r_inv = client.get("/api/portal/me/equipment")
        assert r_inv.status_code == 200
        assert r_inv.json()["ok"] is True
        assert any(x["equip_uid"] == eq_uid for x in r_inv.json()["items"])

        r_enh = client.post(f"/api/portal/me/equipment/{eq_uid}/enhance", json={"use_protect": False}, headers=hdrs)
        assert r_enh.status_code == 200
        assert r_enh.json()["result"]["equipment"]["enhance_level"] == 1

        r_forge = client.post("/api/portal/me/equipment/forge", json={"count": 1, "use_free": True}, headers=hdrs)
        assert r_forge.status_code == 200
        assert len(r_forge.json()["result"]["items"]) == 1

        r_sell = client.post(
            "/api/portal/trades/market/sell_equipment",
            json={"equip_uid": eq_uid, "currency": "gold", "price": 5000},
            headers=hdrs,
        )
        assert r_sell.status_code == 200
        assert r_sell.json()["ok"] is True
    finally:
        app.state.db_path = old_db
