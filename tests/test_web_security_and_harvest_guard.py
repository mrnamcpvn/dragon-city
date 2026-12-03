from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bot.db.schema import open_db
from bot.engine.economy import apply_currency_delta, ensure_player
from bot.engine.harvest_guard import (
    admin_update_harvest_guard,
    get_harvest_audit_logs,
)
from bot.engine.web_companion_engine import issue_web_login_code
from web.app import app
from web.security import (
    PLAYER_COOKIE,
    PLAYER_CSRF_COOKIE,
    PLAYER_SESSION_TTL_SEC,
    dumps_player_session,
    reset_rate_limits,
)


@pytest.mark.asyncio
async def test_web_portal_origin_csrf_ttl_and_rate_limit(tmp_path: Path):
    reset_rate_limits()
    db_path = tmp_path / "sec_portal.db"
    db = await open_db(db_path)
    u1, u2 = 910001, 910002
    try:
        await ensure_player(db, u1, "LegitPlayer")
        await ensure_player(db, u2, "VictimPlayer")
        await apply_currency_delta(db, u1, "gold", 50_000, "seed")
        await apply_currency_delta(db, u2, "gold", 50_000, "seed")
        otp1 = await issue_web_login_code(db, u1)
        otp2 = await issue_web_login_code(db, u2)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        c1 = TestClient(app)
        c2 = TestClient(app)

        # Bad Origin on OTP login itself (Electron file:// or cross-site) is rejected immediately
        r_bad_otp = c1.post(
            "/api/portal/auth/otp",
            json={"code": otp1["code"]},
            headers={"Origin": "file://"},
        )
        assert r_bad_otp.status_code == 403
        assert r_bad_otp.json()["code"] == "FORBIDDEN_ORIGIN"

        # Legitimate login issues both HttpOnly session cookie and session-bound dr_csrf token
        r_login1 = c1.post("/api/portal/auth/otp", json={"code": otp1["code"]}, headers={"Origin": "http://testserver"})
        assert r_login1.status_code == 200
        csrf1 = r_login1.json()["csrf_token"]
        assert csrf1 and c1.cookies.get(PLAYER_CSRF_COOKIE) == csrf1

        r_login2 = c2.post("/api/portal/auth/otp", json={"code": otp2["code"]}, headers={"Origin": "http://testserver"})
        assert r_login2.status_code == 200
        csrf2 = r_login2.json()["csrf_token"]
        assert csrf2 != csrf1

        # 1. Script call with stolen cookie but NO Origin/Referer -> 403 FORBIDDEN_ORIGIN
        r_no_origin = c1.post("/api/portal/me/hub/collect", headers={"X-CSRF-Token": csrf1})
        assert r_no_origin.status_code == 403
        assert r_no_origin.json()["code"] == "FORBIDDEN_ORIGIN"

        # 2. Electron app://, file://, null, or foreign Origin -> 403 FORBIDDEN_ORIGIN
        for bad_origin in ("file://", "app://dragon-bot", "null", "https://evil.example", "chrome-extension://abc"):
            r_bad = c1.post(
                "/api/portal/me/hub/collect",
                headers={"Origin": bad_origin, "X-CSRF-Token": csrf1},
            )
            assert r_bad.status_code == 403, f"Expected 403 for {bad_origin}"
            assert r_bad.json()["code"] == "FORBIDDEN_ORIGIN"

        # 3. Sec-Fetch-Site: cross-site -> 403 FORBIDDEN_ORIGIN
        r_sfs = c1.post(
            "/api/portal/me/hub/collect",
            headers={"Origin": "http://testserver", "Sec-Fetch-Site": "cross-site", "X-CSRF-Token": csrf1},
        )
        assert r_sfs.status_code == 403

        # 4. Valid Origin but missing or forged X-CSRF-Token -> 403 INVALID_CSRF
        r_no_csrf = c1.post("/api/portal/me/hub/collect", headers={"Origin": "http://testserver"})
        assert r_no_csrf.status_code == 403
        assert r_no_csrf.json()["code"] == "INVALID_CSRF"

        # 5. Cross-session CSRF replay (u2's CSRF token sent with u1's session cookie) -> 403 INVALID_CSRF
        r_replay = c1.post(
            "/api/portal/me/hub/collect",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf2},
        )
        assert r_replay.status_code == 403
        assert r_replay.json()["code"] == "INVALID_CSRF"

        # 6. Valid Origin + session-bound CSRF (including Nginx X-Forwarded-Host) -> 200 OK
        r_ok = c1.post(
            "/api/portal/me/hub/collect",
            headers={"Origin": "http://testserver", "X-CSRF-Token": csrf1},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["ok"] is True

        r_proxy_ok = c1.post(
            "/api/portal/me/hub/collect",
            headers={
                "Host": "127.0.0.1:8088",
                "X-Forwarded-Host": "dragon.example.vn",
                "Origin": "https://dragon.example.vn",
                "X-CSRF-Token": csrf1,
            },
        )
        assert r_proxy_ok.status_code == 200

        # 7. Session TTL capped at 24h (25h-old cookie is rejected as unauthenticated 401!)
        old_ts = int(time.time()) - (PLAYER_SESSION_TTL_SEC + 3600)
        old_sess, old_csrf, _ = dumps_player_session(u1, ts=old_ts)
        c_old = TestClient(app)
        c_old.cookies.set(PLAYER_COOKIE, old_sess)
        r_expired = c_old.post(
            "/api/portal/me/hub/collect",
            headers={"Origin": "http://testserver", "X-CSRF-Token": old_csrf},
        )
        assert r_expired.status_code == 401

        # 8. Burst rate limiting (>15 mutations in 3s -> 429 RATE_LIMITED)
        reset_rate_limits()
        hit_429 = False
        for _ in range(18):
            rr = c2.post(
                "/api/portal/me/hub/collect",
                headers={"Origin": "http://testserver", "X-CSRF-Token": csrf2},
            )
            if rr.status_code == 429:
                hit_429 = True
                assert rr.json()["code"] == "RATE_LIMITED"
                break
        assert hit_429 is True
    finally:
        reset_rate_limits()
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db


@pytest.mark.asyncio
async def test_web_portal_harvest_guard_captcha_and_electron_audit(tmp_path: Path):
    reset_rate_limits()
    db_path = tmp_path / "sec_harvest_guard.db"
    db = await open_db(db_path)
    uid = 910099
    try:
        await ensure_player(db, uid, "ElectronFarmer")
        await apply_currency_delta(db, uid, "gold", 20_000, "seed")
        otp = await issue_web_login_code(db, uid)
    finally:
        await db.close()

    old_db = getattr(app.state, "db_path", None)
    app.state.db_path = db_path
    try:
        client = TestClient(app)
        r_login = client.post(
            "/api/portal/auth/otp",
            json={"code": otp["code"]},
            headers={"Origin": "http://testserver"},
        )
        assert r_login.status_code == 200
        csrf = r_login.json()["csrf_token"]
        electron_headers = {
            "Origin": "http://testserver",
            "X-CSRF-Token": csrf,
            "User-Agent": "Mozilla/5.0 DragonBot/1.0 Electron/31.2.0 Chrome/126.0.0.0",
        }

        # Normal collect with Electron UA succeeds first, but records source="web_electron" in audit!
        r1 = client.post("/api/portal/me/island/collect_gold", headers=electron_headers)
        assert r1.status_code == 200

        db = await open_db(db_path)
        try:
            logs = await get_harvest_audit_logs(db, limit=5)
            assert any(l["user_id"] == uid and l["source"] == "web_electron" for l in logs)

            # Admin forces CAPTCHA on this suspect (shared across Discord & Web!)
            await admin_update_harvest_guard(db, uid, "force_captcha")
        finally:
            await db.close()

        # Web Portal collect is now gated by adaptive Pillow CAPTCHA (403 NEED_CAPTCHA)
        r_gate = client.post("/api/portal/me/hub/collect", headers=electron_headers)
        assert r_gate.status_code == 403
        body = r_gate.json()
        assert body["code"] == "NEED_CAPTCHA"
        assert body["captcha"]["image_uri"].startswith("data:image/png;base64,")
        assert "answer" not in body["captcha"]

        # Read pending answer from DB & backdate pending_sent_ms by 2s to simulate human typing speed
        db = await open_db(db_path)
        try:
            cur = await db.execute(
                "SELECT pending_code, pending_sent_ms FROM harvest_guard_state WHERE user_id = ?",
                (uid,),
            )
            row = await cur.fetchone()
            pending_code = str(row["pending_code"])
            assert pending_code

            # Fast submit (< 900ms) is caught as FAST_SUBMIT
            r_fast = client.post(
                "/api/portal/me/harvest_guard/verify",
                json={"answer": pending_code},
                headers=electron_headers,
            )
            assert r_fast.status_code == 400
            assert r_fast.json()["status"] == "FAST_SUBMIT"

            # Re-trigger fresh challenge and simulate human 2.5s solve time
            r_gate2 = client.post("/api/portal/me/farm/harvest", headers=electron_headers)
            assert r_gate2.status_code == 403
            cur2 = await db.execute("SELECT pending_code FROM harvest_guard_state WHERE user_id = ?", (uid,))
            code2 = str((await cur2.fetchone())["pending_code"])
            await db.execute(
                "UPDATE harvest_guard_state SET pending_sent_ms = pending_sent_ms - 2500 WHERE user_id = ?",
                (uid,),
            )
            await db.commit()
        finally:
            await db.close()

        # Human solve passes -> subsequent collect succeeds!
        r_pass = client.post(
            "/api/portal/me/harvest_guard/verify",
            json={"answer": code2},
            headers=electron_headers,
        )
        assert r_pass.status_code == 200
        assert r_pass.json()["status"] == "PASS"

        r_after = client.post("/api/portal/me/hub/collect", headers=electron_headers)
        assert r_after.status_code == 200
        assert r_after.json()["ok"] is True
    finally:
        reset_rate_limits()
        if old_db is None:
            if hasattr(app.state, "db_path"):
                delattr(app.state, "db_path")
        else:
            app.state.db_path = old_db
