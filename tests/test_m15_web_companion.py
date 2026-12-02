from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import apply_currency_delta, ensure_player, get_balances
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_web_otp_single_use_and_smart_breeding_planner(tmp_path: Path):
    from bot.engine.web_companion_engine import (
        compute_smart_breeding_plan,
        consume_web_login_code,
        issue_web_login_code,
    )

    catalog = load_catalog(ROOT / "data", active_phase=4)
    db = await open_db(tmp_path / "m15_companion.db")
    try:
        uid = 501
        t0 = 1_796_200_000
        await ensure_player(db, uid, "WebPlayer", now=t0)

        # Issue 6-char OTP code -> valid once, fails on replay or expiry
        otp = await issue_web_login_code(db, uid, now=t0)
        assert len(otp["code"]) == 6

        expired_uid = await consume_web_login_code(db, otp["code"], now=t0 + 9999)
        assert expired_uid is None

        otp2 = await issue_web_login_code(db, uid, now=t0)
        ok_uid = await consume_web_login_code(db, otp2["code"], now=t0 + 60)
        assert ok_uid == uid
        replay_uid = await consume_web_login_code(db, otp2["code"], now=t0 + 65)
        assert replay_uid is None

        # Starter player owns #001 (FL, Lv4) and #004 (TE, Lv4) -> planner must recommend missing FL+TE hybrids!
        plan = await compute_smart_breeding_plan(db, catalog, uid)
        assert plan["owned_unique_count"] == 2
        assert plan["eligible_parents_count"] == 2
        assert len(plan["recommendations"]) >= 1
        rec0 = plan["recommendations"][0]
        assert rec0["target_id"] not in ("001", "004")
        assert {rec0["parent1_id"], rec0["parent2_id"]} == {"001", "004"}
        assert rec0["chance_pct"] > 0
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_web_portal_player_session_team_and_real_gacha_endpoints(tmp_path: Path):
    from bot.engine.web_companion_engine import issue_web_login_code

    db_path = tmp_path / "m15_web.db"
    db = await open_db(db_path)
    uid = 602
    try:
        await ensure_player(db, uid, "PortalTester")
        await apply_currency_delta(db, uid, "gems", 100, "test_seed")
        otp = await issue_web_login_code(db, uid)
        cur = await db.execute("SELECT dragon_uid FROM player_dragons WHERE user_id = ? ORDER BY species_id", (uid,))
        duids = [str(r["dragon_uid"]) for r in await cur.fetchall()]
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)

        # Unauthenticated /api/portal/me returns logged_in=False
        r0 = client.get("/api/portal/me")
        assert r0.status_code == 200
        assert r0.json()["logged_in"] is False

        # Login with OTP code -> sets dr_player_session cookie
        r_login = client.post("/api/portal/auth/otp", json={"code": otp["code"]})
        assert r_login.status_code == 200
        assert r_login.json()["ok"] is True

        # Authenticated /api/portal/me returns profile, dragons, breeding plan & team
        r_me = client.get("/api/portal/me")
        assert r_me.status_code == 200
        me = r_me.json()
        assert me["logged_in"] is True
        assert me["player"]["user_id"] == uid
        assert len(me["owned_species_ids"]) == 2
        assert len(me["breeding_plan"]["recommendations"]) >= 1

        # Update 3v3 team Slot 1 directly from Web
        r_team = client.post("/api/portal/me/team", json={"slot_1": duids[0], "slot_2": duids[1], "slot_3": ""})
        assert r_team.status_code == 200
        assert r_team.json()["ok"] is True

        # Real Mythic Chest Gacha deducts 80 Gems atomically & persists in DB
        r_gacha = client.post("/api/portal/me/real_gacha")
        assert r_gacha.status_code == 200
        gdata = r_gacha.json()
        assert gdata["ok"] is True
        assert gdata["gems_after"] == 50  # 30 starter + 100 seed - 80 cost

        # Verify DB balance matches
        db2 = await open_db(db_path)
        try:
            bal = await get_balances(db2, uid)
            assert bal["gems"] == 50
        finally:
            await db2.close()

        # Logout clears player cookie
        r_out = client.post("/api/portal/auth/logout")
        assert r_out.status_code == 200
        assert client.get("/api/portal/me").json()["logged_in"] is False
    finally:
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db


def test_progression_cog_registers_web_command():
    from bot.cogs.combat_wild import CombatWildCog
    from bot.cogs.core_loop import CoreLoopCog
    from bot.cogs.exploration import ExplorationCog
    from bot.cogs.progression import ProgressionCog
    from bot.cogs.social_events import SocialEventsCog

    cmds = {c.name for c in ProgressionCog.__cog_app_commands__}
    assert "web" in cmds

    # Discord slash sync strictly rejects any command or parameter description > 100 chars
    for cog_cls in (CoreLoopCog, CombatWildCog, SocialEventsCog, ExplorationCog, ProgressionCog):
        for cmd in cog_cls.__cog_app_commands__:
            assert len(cmd.description) <= 100, f"/{cmd.name} description too long ({len(cmd.description)})"
            for param in cmd.parameters:
                assert len(param.description) <= 100, f"/{cmd.name}({param.name}) param description too long ({len(param.description)})"
