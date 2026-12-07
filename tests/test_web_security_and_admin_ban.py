from __future__ import annotations

import random
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import apply_currency_delta, ensure_player
from bot.engine.harvest_guard import (
    admin_update_harvest_guard,
    check_and_record_harvest_action,
    get_harvest_suspects,
)
from bot.engine.web_companion_engine import issue_web_login_code
from bot.engine.wild_spawn import attempt_catch_wild, spawn_wild_dragon
from web.app import app
from web.security import (
    PLAYER_COOKIE,
    PLAYER_CSRF_COOKIE,
    PLAYER_SESSION_TTL_SEC,
    dumps_player_session,
    reset_rate_limits,
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_main_web_security_origin_csrf_ttl_and_rate_limit(tmp_path: Path):
    reset_rate_limits()
    db_path = tmp_path / "main_sec.db"
    db = await open_db(db_path)
    u1, u2 = 920001, 920002
    try:
        await ensure_player(db, u1, "LegitUser")
        await ensure_player(db, u2, "OtherUser")
        await apply_currency_delta(db, u1, "gems", 500, "seed")
        otp1 = await issue_web_login_code(db, u1)
        otp2 = await issue_web_login_code(db, u2)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        c1 = TestClient(app)
        c2 = TestClient(app)

        # Reject Electron file:// Origin even at login
        assert c1.post("/api/portal/auth/otp", json={"code": otp1["code"]}, headers={"Origin": "file://"}).status_code == 403

        r1 = c1.post("/api/portal/auth/otp", json={"code": otp1["code"]}, headers={"Origin": "http://testserver"})
        assert r1.status_code == 200
        csrf1 = r1.json()["csrf_token"]
        assert csrf1 and c1.cookies.get(PLAYER_CSRF_COOKIE) == csrf1

        r2 = c2.post("/api/portal/auth/otp", json={"code": otp2["code"]}, headers={"Origin": "http://testserver"})
        assert r2.status_code == 200
        csrf2 = r2.json()["csrf_token"]
        assert csrf2 != csrf1

        # Missing Origin / Electron Origin / cross-site -> 403 FORBIDDEN_ORIGIN
        assert c1.post("/api/portal/me/team", json={}, headers={"X-CSRF-Token": csrf1}).status_code == 403
        for bad_origin in ("file://", "app://bot", "null", "https://evil.example"):
            r_bad = c1.post("/api/portal/me/team", json={}, headers={"Origin": bad_origin, "X-CSRF-Token": csrf1})
            assert r_bad.status_code == 403 and r_bad.json()["code"] == "FORBIDDEN_ORIGIN"

        # Missing or wrong CSRF token -> 403 INVALID_CSRF
        assert c1.post("/api/portal/me/team", json={}, headers={"Origin": "http://testserver"}).status_code == 403
        assert c1.post("/api/portal/me/team", json={}, headers={"Origin": "http://testserver", "X-CSRF-Token": csrf2}).status_code == 403

        # Valid Origin + session-bound CSRF (including Nginx X-Forwarded-Host) -> 200 OK
        r_ok = c1.post(
            "/api/portal/me/team",
            json={"slot_1": "", "slot_2": "", "slot_3": ""},
            headers={
                "Host": "127.0.0.1:8088",
                "X-Forwarded-Host": "dragon.vn",
                "Origin": "https://dragon.vn",
                "X-CSRF-Token": csrf1,
            },
        )
        assert r_ok.status_code == 200

        # Expired (> 24h) session cookie rejected as 401
        old_ts = int(time.time()) - (PLAYER_SESSION_TTL_SEC + 3600)
        old_sess, old_csrf, _ = dumps_player_session(u1, ts=old_ts)
        c_old = TestClient(app)
        c_old.cookies.set(PLAYER_COOKIE, old_sess)
        assert c_old.post("/api/portal/me/team", json={}, headers={"Origin": "http://testserver", "X-CSRF-Token": old_csrf}).status_code == 401

        # Burst rate limit (>15 mutations in 3s -> 429 RATE_LIMITED)
        reset_rate_limits()
        got_429 = False
        for _ in range(18):
            rr = c2.post("/api/portal/me/team", json={}, headers={"Origin": "http://testserver", "X-CSRF-Token": csrf2})
            if rr.status_code == 429:
                got_429 = True
                assert rr.json()["code"] == "RATE_LIMITED"
                break
        assert got_429 is True
    finally:
        reset_rate_limits()
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db


@pytest.mark.asyncio
async def test_admin_top_suspects_ranking_and_flexible_duration_ban(tmp_path: Path):
    reset_rate_limits()
    catalog = load_catalog(ROOT / "data", active_phase=1)
    db_path = tmp_path / "admin_ban.db"
    db = await open_db(db_path)
    u_wild, u_harvest = 930001, 930002
    ts = int(time.time())
    try:
        await ensure_player(db, u_wild, "WildBotter")
        await ensure_player(db, u_harvest, "HarvestBotter")

        # Seed wild_catch_audit flags for u_wild (2 bot flags -> risk_score >= 30)
        for i in range(2):
            await db.execute(
                """
                INSERT INTO wild_catch_audit (
                    spawn_id, user_id, username, species_id, rarity, outcome,
                    button_click_ms, typing_ms, reaction_ms, flagged_bot, created_at
                ) VALUES (?, ?, 'WildBotter', '001', 'C', 'FAST_BOT', 120, 100, 220, 1, ?)
                """,
                (i + 1, u_wild, ts - 10 + i),
            )
        await db.commit()

        # Seed fast-click harvest suspicion for u_harvest (suspicion=35 + 1 harvest flag -> risk=45)
        await check_and_record_harvest_action(
            db,
            u_harvest,
            action="harvest_food",
            username="HarvestBotter",
            source="web_electron",
            view_created_ms=ts * 1000 - 150,
            now_ms=ts * 1000,
        )

        suspects = await get_harvest_suspects(db, limit=10, now=ts)
        uids = [s["user_id"] for s in suspects]
        assert u_harvest in uids and u_wild in uids
        # Highest risk_score (u_harvest=45) ranks #1 before u_wild (30)
        assert uids[0] == u_harvest
        assert suspects[0]["last_source"] == "web_electron"
        assert suspects[1]["wild_flags"] == 2
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    old_pw = getattr(app.state, "admin_password", None)
    app.state.db_path = db_path
    app.state.admin_password = "admin-pw-test"
    try:
        client = TestClient(app)
        assert client.post("/login", data={"password": "mật khẩu tiếng việt"}, follow_redirects=False).status_code == 401
        assert client.post("/login", data={"password": "admin-pw-test"}, follow_redirects=False).status_code == 303
        client.headers.update({"Origin": "http://testserver"})

        # Admin page displays both suspects + duration ban options (30 phút, 1 tiếng, 2 tiếng...)
        page = client.get("/admin")
        assert page.status_code == 200
        assert "WildBotter" in page.text
        assert "HarvestBotter" in page.text
        assert "30 phút" in page.text and "2 tiếng" in page.text and "24 tiếng" in page.text

        # Ban WildBotter for 120 minutes (2 tiếng) via /admin/harvest-guard/action
        r_ban = client.post(
            "/admin/harvest-guard/action",
            data={"user_id": str(u_wild), "mode": "lock_custom", "duration_minutes": "120"},
            follow_redirects=False,
        )
        assert r_ban.status_code == 303

        # Verify WildBotter is locked in BOTH harvest_guard AND wild_spawn!
        db = await open_db(db_path)
        try:
            sus_after = await get_harvest_suspects(db, limit=10)
            w_row = next(s for s in sus_after if s["user_id"] == u_wild)
            assert w_row["is_locked"] is True
            assert 118 <= w_row["lock_remaining_min"] <= 120
            assert "2 giờ" in w_row["lock_remaining_text"]

            hg_res = await check_and_record_harvest_action(db, u_wild, action="collect_gold", username="WildBotter")
            assert hg_res["status"] == "LOCKED_OUT"

            sp = await spawn_wild_dragon(db, catalog, channel_id=777, rng=random.Random(42))
            wc_res = await attempt_catch_wild(
                db,
                catalog,
                u_wild,
                sp["spawn_id"],
                sp["answer_element"],
                captcha_input=sp["captcha_code"],
                enforce_antibot=True,
                now=int(time.time()) + 5,
            )
            assert wc_res["status"] == "LOCKED_OUT"

            # Also test 30m preset
            res_30m = await admin_update_harvest_guard(db, u_harvest, "lock_30m")
            assert res_30m["duration_minutes"] == 30
            assert res_30m["duration_label"] == "30 phút"

            # Unlock via reset -> player can harvest again
            await admin_update_harvest_guard(db, u_wild, "reset")
            hg_ok = await check_and_record_harvest_action(db, u_wild, action="collect_gold", username="WildBotter")
            assert hg_ok["status"] == "ALLOW"
        finally:
            await db.close()
    finally:
        reset_rate_limits()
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
