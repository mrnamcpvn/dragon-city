from __future__ import annotations

import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.economy import apply_currency_delta, ensure_player
from bot.engine.empower_engine import grant_orbs_in_tx
from bot.engine.web_companion_engine import issue_web_login_code
from web.app import app


@pytest.mark.asyncio
async def test_portal_ch4_orb_trade_history_rename_gacha_live(tmp_path: Path):
    db_path = tmp_path / "ch4_portal.db"
    db = await open_db(db_path)
    u1, u2 = 840001, 840002
    ts = int(time.time())
    try:
        await ensure_player(db, u1, "TradeMaster")
        await ensure_player(db, u2, "OrbPartner")
        await apply_currency_delta(db, u1, "gold", 200_000, "seed_gold")
        await apply_currency_delta(db, u1, "gems", 300, "seed_gems")
        await apply_currency_delta(db, u2, "gold", 100_000, "seed_gold_u2")
        await grant_orbs_in_tx(db, u1, "001", 40)
        await grant_orbs_in_tx(db, u2, "002", 40)
        await db.commit()

        # Grab a dragon owned by u1 and u2
        cur1 = await db.execute("SELECT dragon_uid FROM player_dragons WHERE user_id = ? LIMIT 1", (u1,))
        u1_dragon = str((await cur1.fetchone())["dragon_uid"])
        cur2 = await db.execute("SELECT dragon_uid FROM player_dragons WHERE user_id = ? LIMIT 1", (u2,))
        u2_dragon = str((await cur2.fetchone())["dragon_uid"])

        otp1 = await issue_web_login_code(db, u1)
        otp2 = await issue_web_login_code(db, u2)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        c1 = TestClient(app)
        c2 = TestClient(app)

        # Static asset & unauth checks
        assert c1.get("/static/js/portal_trade.js").status_code == 200
        assert c1.post("/api/portal/trades/orb/create", json={"give_species_id": "001", "want_species_id": "002", "amount": 5}).status_code == 401
        assert c1.post(f"/api/portal/me/dragons/{u1_dragon}/rename", json={"nickname": "Test"}).status_code == 401

        # Login u1 & u2
        assert c1.post("/api/portal/auth/otp", json={"code": otp1["code"]}).status_code == 200
        c1.headers.update({"Origin": "http://testserver", "X-CSRF-Token": c1.cookies.get("dr_csrf", "")})
        assert c2.post("/api/portal/auth/otp", json={"code": otp2["code"]}).status_code == 200
        c2.headers.update({"Origin": "http://testserver", "X-CSRF-Token": c2.cookies.get("dr_csrf", "")})

        # 1. /api/portal/me exposes food, pity_gacha, vip_badge, quest_summary
        me1 = c1.get("/api/portal/me").json()
        assert me1["logged_in"] is True
        assert "food" in me1["player"]
        assert "pity_gacha" in me1["player"]
        assert "vip_badge" in me1["player"]
        assert "total_claimable" in me1["quest_summary"]

        # 2. /api/portal/trades returns my_orbs, other_players, species_choices
        tr0 = c1.get("/api/portal/trades").json()
        assert tr0["ok"] is True
        assert tr0["include_history"] is False
        assert any(o["species_id"] == "001" and o["amount"] == 40 for o in tr0["my_orbs"])
        assert any(pl["user_id_str"] == str(u2) for pl in tr0["other_players"])
        assert len(tr0["species_choices"]) >= 10

        # Self-target validation
        bad_self = c1.post(
            "/api/portal/trades/orb/create",
            json={"give_species_id": "001", "want_species_id": "002", "amount": 5, "target_id": str(u1)},
        )
        assert bad_self.status_code == 400

        # Create public orb trade & cancel it -> visible in history
        cr1 = c1.post(
            "/api/portal/trades/orb/create",
            json={"give_species_id": "001", "want_species_id": "002", "amount": 10},
        ).json()
        assert cr1["ok"] is True
        tid1 = cr1["result"]["trade_id"]
        cn1 = c1.post(f"/api/portal/trades/orb/{tid1}/cancel").json()
        assert cn1["ok"] is True

        # Create targeted orb trade for u2 -> u2 accepts -> COMPLETED in history
        cr2 = c1.post(
            "/api/portal/trades/orb/create",
            json={"give_species_id": "001", "want_species_id": "002", "amount": 15, "target_id": str(u2)},
        ).json()
        assert cr2["ok"] is True
        tid2 = cr2["result"]["trade_id"]
        ac2 = c2.post(f"/api/portal/trades/orb/{tid2}/accept").json()
        assert ac2["ok"] is True

        tr_hist = c1.get("/api/portal/trades?include_history=1").json()
        assert tr_hist["ok"] is True
        assert tr_hist["include_history"] is True
        statuses = {o["trade_id"]: o["status"] for o in tr_hist["orb_trades"]}
        assert statuses[tid1] == "CANCELLED"
        assert statuses[tid2] == "COMPLETED"

        # 3. Dragon Rename endpoint (validation, ownership, set & clear)
        assert c1.post(f"/api/portal/me/dragons/{u1_dragon}/rename", json={"nickname": "A" * 25}).status_code == 400
        assert c1.post(f"/api/portal/me/dragons/{u2_dragon}/rename", json={"nickname": "Stolen"}).status_code == 404

        rn1 = c1.post(f"/api/portal/me/dragons/{u1_dragon}/rename", json={"nickname": "Hỏa Thần"}).json()
        assert rn1["ok"] is True and rn1["nickname"] == "Hỏa Thần" and rn1["name_display"] == "Hỏa Thần"

        df1 = c1.get("/api/portal/me/dragons_full").json()
        renamed = next(d for d in df1["dragons"] if d["dragon_uid"] == u1_dragon)
        assert renamed["name_display"] == "Hỏa Thần"

        rn_clr = c1.post(f"/api/portal/me/dragons/{u1_dragon}/rename", json={"nickname": ""}).json()
        assert rn_clr["ok"] is True and rn_clr["nickname"] is None

        # 4. Gacha demo & real endpoints include elements metadata
        dg = c1.post("/api/portal/demo_gacha").json()
        assert isinstance(dg["elements"], list) and len(dg["elements"]) >= 1
        assert {"code", "emoji", "name_vi", "color"}.issubset(dg["elements"][0].keys())

        rg = c1.post("/api/portal/me/real_gacha").json()
        assert rg["ok"] is True
        assert isinstance(rg["elements"], list) and len(rg["elements"]) >= 1
        assert rg["pity_after"] >= 0

        # 5. Live BXH includes alliance snapshot + top_teams + top_dragons + top_collectors
        live = c1.get("/api/portal/live").json()
        assert "alliance" in live and live["alliance"] is not None
        assert len(live["alliance"]["factions"]) == 2
        assert isinstance(live["top_teams"], list)
        assert isinstance(live["top_dragons"], list)
        assert isinstance(live["top_collectors"], list)

        # 6. 3D Models auto-discovery API & dragons payload
        m3d = c1.get("/api/portal/models_3d").json()
        assert m3d["ok"] is True and isinstance(m3d["models"], dict)
        dr_cat = c1.get("/api/portal/dragons").json()
        assert "models_3d" in dr_cat and "model_3d" in dr_cat["dragons"][0]
    finally:
        app.state.db_path = old_db
