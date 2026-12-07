from __future__ import annotations

import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from bot.engine.perk_rank_engine import grant_perk_in_tx
from bot.engine.web_companion_engine import issue_web_login_code
from web.app import app


@pytest.mark.asyncio
async def test_portal_armory_perks_and_skill_training_flows(tmp_path: Path):
    db_path = tmp_path / "ch2_armory.db"
    db = await open_db(db_path)
    uid = 810001
    try:
        await ensure_player(db, uid, "ArmoryKnight")
        await apply_currency_delta(db, uid, "gold", 500_000, "seed_gold")
        await apply_currency_delta(db, uid, "gems", 300, "seed_gems")
        await db.execute("BEGIN IMMEDIATE")
        await grant_perk_in_tx(db, uid, "phoenix", 3)
        await grant_perk_in_tx(db, uid, "damage", 2)
        await db.execute("COMMIT")
        otp = await issue_web_login_code(db, uid)
        cur = await db.execute(
            "SELECT dragon_uid FROM player_dragons WHERE user_id = ? AND species_id = '001' LIMIT 1",
            (uid,),
        )
        duid = str((await cur.fetchone())["dragon_uid"])
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.get("/static/js/portal_progression.js").status_code == 200
        assert client.get(f"/api/portal/me/dragons/{duid}/inspect").status_code == 401

        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        insp = client.get(f"/api/portal/me/dragons/{duid}/inspect").json()
        assert insp["ok"] is True
        assert len(insp["skills"]) == 4

        # Equip Phoenix Perk Lv.1, then upgrade Lv.2, then unequip slot 1
        eq1 = client.post(f"/api/portal/me/dragons/{duid}/perk/equip", json={"perk_type": "phoenix"}).json()
        assert eq1["ok"] is True and eq1["action"] == "EQUIP" and eq1["new_level"] == 1 and eq1["cost_gold"] == 100_000
        eq2 = client.post(f"/api/portal/me/dragons/{duid}/perk/equip", json={"perk_type": "phoenix"}).json()
        assert eq2["ok"] is True and eq2["action"] == "UPGRADE" and eq2["new_level"] == 2 and eq2["cost_gold"] == 250_000
        uq = client.post(f"/api/portal/me/dragons/{duid}/perk/unequip", json={"slot_index": 1}).json()
        assert uq["ok"] is True and uq["refunded_stones"] == 1 and uq["cost_gold"] == 50_000

        # Swap skill slot 0 if eligible swap options exist
        slot0 = insp["skills"][0]
        if slot0["swap_options"]:
            target_sk = slot0["swap_options"][0]["skill_id"]
            sw = client.post(
                f"/api/portal/me/dragons/{duid}/skill/swap",
                json={"slot_index": 0, "new_skill_id": target_sk},
            ).json()
            assert sw["ok"] is True and sw["new_skill_id"] == target_sk

        # Train skill slot 0 -> Lv.2, speedup with Gems, claim completed training
        tr = client.post(f"/api/portal/me/dragons/{duid}/skill/train", json={"slot_index": 0}).json()
        assert tr["ok"] is True and tr["target_level"] == 2

        sp = client.post("/api/portal/me/training/speedup").json()
        assert sp["ok"] is True and sp["gems_spent"] >= 1

        cl = client.post("/api/portal/me/training/claim").json()
        assert cl["ok"] is True and cl["new_level"] == 2 and cl["new_power"] > cl["old_power"]
    finally:
        app.state.db_path = old_db


@pytest.mark.asyncio
async def test_portal_collections_bag_shop_vip_and_lookup(tmp_path: Path):
    db_path = tmp_path / "ch2_progression.db"
    db = await open_db(db_path)
    uid = 810002
    ts = int(time.time())
    try:
        await ensure_player(db, uid, "CollectorPro")
        await apply_currency_delta(db, uid, "gems", 500, "seed_gems")
        # Complete starter_elements collection ('001','002','003','004') — player starts with '001' & '004'
        await db.execute("BEGIN IMMEDIATE")
        for sid in ("002", "003"):
            await db.execute(
                """
                INSERT INTO player_dragons (dragon_uid, user_id, species_id, level, stars, is_shiny, habitat_id, status, created_at)
                VALUES (?, ?, ?, 1, 0, 0, NULL, 'IDLE', ?)
                """,
                (uuid.uuid4().hex, uid, sid, ts),
            )
        await db.execute("COMMIT")
        otp = await issue_web_login_code(db, uid)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        assert client.get("/api/portal/me/progression").status_code == 401

        # Public lookup works without login for both Phase 1 & Phase 2 dragons
        lk9 = client.get("/api/portal/lookup/009").json()
        assert lk9["ok"] is True and len(lk9["signature_recipes"]) >= 1
        lk70 = client.get("/api/portal/lookup/070").json()
        assert lk70["ok"] is True and len(lk70["signature_recipes"]) >= 1
        assert client.get("/api/portal/lookup/999").status_code == 404

        assert client.post("/api/portal/auth/otp", json={"code": otp["code"]}).status_code == 200
        client.headers.update({"Origin": "http://testserver", "X-CSRF-Token": client.cookies.get("dr_csrf", "")})

        prog = client.get("/api/portal/me/progression").json()
        assert prog["ok"] is True
        assert prog["collections"]["claimable_count"] >= 1
        assert len(prog["vip"]["tiers"]) == 7

        # Claim starter_elements collection
        c_res = client.post("/api/portal/me/collections/starter_elements/claim").json()
        assert c_res["ok"] is True and c_res["gold_reward"] == 3_000

        # Buy breed_slot_2 and perk_phoenix in Gem Shop
        b1 = client.post("/api/portal/me/shop/buy", json={"item_id": "breed_slot_2"}).json()
        assert b1["ok"] is True
        b_dup = client.post("/api/portal/me/shop/buy", json={"item_id": "breed_slot_2"}).json()
        assert b_dup["ok"] is False

        b2 = client.post("/api/portal/me/shop/buy", json={"item_id": "perk_phoenix"}).json()
        assert b2["ok"] is True and b2["perk_type"] == "phoenix"

        prog2 = client.get("/api/portal/me/progression").json()
        assert prog2["player"]["max_breed_slots"] == 2
        ph_bag = next(x for x in prog2["inventory"]["perks"] if x["perk_type"] == "phoenix")
        assert ph_bag["amount"] >= 1
    finally:
        app.state.db_path = old_db


def test_portal_js_drfx_imports_complete():
    """Every portal_*.js calling a window.DRFX helper must destructure it at the top of its IIFE."""
    import re

    js_dir = Path(__file__).resolve().parents[1] / "web" / "static" / "js"
    exports = ("esc", "fmtNum", "fmtCompact", "fmtCountdown", "toast", "burst", "apiJson", "showCelebModal")
    for p in sorted(js_dir.glob("portal_*.js")):
        if p.name == "portal_fx.js":
            continue
        txt = p.read_text(encoding="utf-8")
        m = re.search(r"const\s*\{([^}]+)\}\s*=\s*window\.DRFX", txt)
        if not m:
            continue
        imported = {x.strip() for x in m.group(1).split(",")}
        missing = [e for e in exports if re.search(r"(?<!\.)\b" + e + r"\s*\(", txt) and e not in imported]
        assert not missing, f"{p.name} calls {missing} without importing from window.DRFX"
