from __future__ import annotations

import io
import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bot.config import settings
from bot.db.schema import open_db
from bot.engine.catalog import load_catalog
from bot.engine.economy import ensure_player
from bot.engine.harvest_guard import (
    LOCKOUT_DURATION_SEC,
    MAX_FAILED_STREAK,
    MIN_CAPTCHA_SUBMIT_MS,
    MIN_VIEW_CLICK_MS,
    PERIODIC_CAPTCHA_ACTIONS,
    admin_update_harvest_guard,
    check_and_record_harvest_action,
    get_harvest_audit_logs,
    get_harvest_suspects,
    verify_harvest_captcha,
)
from bot.renderer.card_renderer import CardRenderer
from bot.renderer.pool import RenderPool
from bot.views.harvest_guard_views import HarvestCaptchaModal
from web.app import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_human_casual_harvest_has_zero_friction(tmp_path: Path):
    db = await open_db(tmp_path / "m20_human.db")
    try:
        t0 = 1_800_000_000
        await ensure_player(db, 101, "CasualHuman", now=t0)

        for i in range(6):
            ts = t0 + i * 3600 + random.Random(i).randint(40, 400)
            view_ms = ts * 1000
            click_ms = view_ms + 1800
            res = await check_and_record_harvest_action(
                db,
                101,
                action="collect_gold",
                username="CasualHuman",
                view_created_ms=view_ms,
                now_ms=click_ms,
            )
            assert res["status"] == "ALLOW"
            assert res["suspicion_score"] == 0

        suspects = await get_harvest_suspects(db)
        assert suspects == []
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_fast_click_bot_triggers_captcha_and_audit_flag(tmp_path: Path):
    db = await open_db(tmp_path / "m20_fast_click.db")
    try:
        t0 = 1_800_000_000
        await ensure_player(db, 102, "ElectronFastBot", now=t0)

        view_ms = t0 * 1000
        # Click 180ms after message rendered (< MIN_VIEW_CLICK_MS = 500ms)
        res = await check_and_record_harvest_action(
            db,
            102,
            action="harvest_food",
            username="ElectronFastBot",
            view_created_ms=view_ms,
            now_ms=view_ms + 180,
        )
        assert res["status"] == "NEED_CAPTCHA"
        assert "FAST_CLICK" in res["reasons"]
        assert res["challenge"]["answer"]

        logs = await get_harvest_audit_logs(db, limit=10)
        assert len(logs) == 1
        assert logs[0]["outcome"] == "CAPTCHA_PROMPT"
        assert logs[0]["flagged_bot"] == 1
        assert logs[0]["reaction_ms"] == 180
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_robotic_interval_loop_triggers_captcha(tmp_path: Path):
    db = await open_db(tmp_path / "m20_robotic.db")
    try:
        t0 = 1_800_000_000
        await ensure_player(db, 103, "Timer900Bot", now=t0)

        # Simulate 6 harvests spaced almost identically at 900s (+/- 2s)
        offsets = [0, 900, 1801, 2700, 3602, 4501]
        results = []
        for off in offsets:
            ts_ms = (t0 + off) * 1000
            res = await check_and_record_harvest_action(
                db,
                103,
                action="harvest_food",
                username="Timer900Bot",
                view_created_ms=ts_ms - 1500,
                now_ms=ts_ms,
            )
            results.append(res)

        assert results[-1]["status"] == "NEED_CAPTCHA"
        assert any(r["status"] == "NEED_CAPTCHA" and "ROBOTIC_INTERVAL" in r["reasons"] for r in results)
        suspects = await get_harvest_suspects(db)
        assert any(s["user_id"] == 103 and s["suspicion_score"] >= 40 for s in suspects)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_no_sleep_24h_pattern_triggers_captcha(tmp_path: Path):
    db = await open_db(tmp_path / "m20_nosleep.db")
    try:
        t0 = 1_800_000_000
        await ensure_player(db, 104, "Bot247", now=t0)

        # Spread 19 harvests across 19 distinct hours within 24h with irregular minutes so interval check doesn't fire first
        jitters = [120, 1950, 240, 2600, 180, 2100, 350, 2500, 90, 2200, 410, 2700, 160, 2000, 300, 2450, 140, 2300, 200]
        triggered = None
        for h, jitter in enumerate(jitters):
            ts_ms = (t0 + h * 3600 + jitter) * 1000
            res = await check_and_record_harvest_action(
                db,
                104,
                action="collect_gold",
                username="Bot247",
                view_created_ms=ts_ms - 2000,
                now_ms=ts_ms,
            )
            if res["status"] == "NEED_CAPTCHA":
                triggered = res
                break

        assert triggered is not None
        assert "NO_SLEEP_24H" in triggered["reasons"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_periodic_captcha_and_verify_lockout_and_grace_recovery(tmp_path: Path):
    db = await open_db(tmp_path / "m20_verify.db")
    try:
        t0 = 1_800_000_000
        await ensure_player(db, 105, "Grinder", now=t0)

        # Trigger fast click -> CAPTCHA prompt
        c_ms = t0 * 1000
        p1 = await check_and_record_harvest_action(
            db, 105, action="collect_hub", username="Grinder", view_created_ms=c_ms, now_ms=c_ms + 200
        )
        assert p1["status"] == "NEED_CAPTCHA"
        ans = p1["challenge"]["answer"]

        # 1. FAST_SUBMIT (< MIN_CAPTCHA_SUBMIT_MS) even with right code -> rejected!
        fast_sub = await verify_harvest_captcha(
            db, 105, ans, username="Grinder", now_ms=c_ms + 200 + (MIN_CAPTCHA_SUBMIT_MS - 300)
        )
        assert fast_sub["status"] == "FAST_SUBMIT"

        # 2. Prompt again, fail twice more -> LOCKED_OUT on 3rd strike
        p2 = await check_and_record_harvest_action(
            db, 105, action="collect_hub", username="Grinder", view_created_ms=c_ms + 5000, now_ms=c_ms + 7000
        )
        assert p2["status"] == "NEED_CAPTCHA"
        w1 = await verify_harvest_captcha(db, 105, "WRONG1", username="Grinder", now_ms=c_ms + 10000)
        assert w1["status"] == "WRONG_CAPTCHA"

        p3 = await check_and_record_harvest_action(
            db, 105, action="collect_hub", username="Grinder", view_created_ms=c_ms + 12000, now_ms=c_ms + 14000
        )
        assert p3["status"] == "NEED_CAPTCHA"
        w2 = await verify_harvest_captcha(db, 105, "WRONG2", username="Grinder", now_ms=c_ms + 17000)
        assert w2["status"] == "LOCKED_OUT"

        # While locked, harvest attempts are blocked
        blocked = await check_and_record_harvest_action(
            db, 105, action="collect_hub", username="Grinder", view_created_ms=c_ms + 20000, now_ms=c_ms + 22000
        )
        assert blocked["status"] == "LOCKED_OUT"

        # After lockout expires -> user gets challenge, solves at human speed -> PASS & next action ALLOWED!
        after_lock_ms = c_ms + (LOCKOUT_DURATION_SEC + 60) * 1000
        p4 = await check_and_record_harvest_action(
            db, 105, action="collect_hub", username="Grinder", view_created_ms=after_lock_ms, now_ms=after_lock_ms + 2000
        )
        assert p4["status"] == "NEED_CAPTCHA"
        ok = await verify_harvest_captcha(
            db, 105, p4["challenge"]["answer"].lower(), username="Grinder", now_ms=after_lock_ms + 5000
        )
        assert ok["status"] == "PASS"

        # Immediate next click at human speed should be ALLOW (grace after passing CAPTCHA)
        nxt = await check_and_record_harvest_action(
            db, 105, action="collect_hub", username="Grinder", view_created_ms=after_lock_ms + 7000, now_ms=after_lock_ms + 9000
        )
        assert nxt["status"] == "ALLOW"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_periodic_captcha_triggers_after_threshold(tmp_path: Path):
    db = await open_db(tmp_path / "m20_periodic.db")
    try:
        t0 = 1_800_000_000
        await ensure_player(db, 106, "HeavyFarmer", now=t0)

        ts_ms = t0 * 1000
        res = None
        for i in range(PERIODIC_CAPTCHA_ACTIONS):
            # Vary intervals & keep within 10 hours so neither robotic nor no-sleep fires
            ts_ms += (600 + (i % 5) * 210) * 1000
            res = await check_and_record_harvest_action(
                db,
                106,
                action="collect_gold" if i % 2 == 0 else "plant_crop",
                username="HeavyFarmer",
                view_created_ms=ts_ms - 2000,
                now_ms=ts_ms,
            )
            if i < PERIODIC_CAPTCHA_ACTIONS - 1:
                assert res["status"] == "ALLOW"

        assert res is not None and res["status"] == "NEED_CAPTCHA"
        assert "PERIODIC_CHECK" in res["reasons"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_render_antibot_challenge_png_and_admin_controls(tmp_path: Path):
    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=1, default_format="webp")
    # Pure Pillow PNG rendering works even without starting Playwright pool!
    renderer = CardRenderer(pool, catalog, ROOT / "assets", tmp_path / "cache")
    png_bytes = renderer.render_antibot_challenge_png(
        {"mode": "MATH", "answer": "21", "prompt_vi": "TÍNH NHẨM KẾT QUẢ", "display_text": "14 + 7 = ?"}
    )
    with Image.open(io.BytesIO(png_bytes)) as im:
        assert im.format == "PNG"
        assert im.size == (268, 92)

    # Admin dashboard & action route test
    db_path = tmp_path / "m20_admin.db"
    db = await open_db(db_path)
    try:
        t0 = 1_800_000_000
        await ensure_player(db, 777, "SuspectUser", now=t0)
        await check_and_record_harvest_action(
            db, 777, action="collect_gold", username="SuspectUser", view_created_ms=t0 * 1000, now_ms=t0 * 1000 + 100
        )
    finally:
        await db.close()

    app.state.db_path = db_path
    with TestClient(app) as client:
        login = client.post("/login", data={"password": settings.web_admin_password}, follow_redirects=False)
        assert login.status_code == 303
        dash = client.get("/admin")
        assert dash.status_code == 200
        assert "SuspectUser" in dash.text
        assert "Chống Tool Thu Hoạch" in dash.text

        act = client.post(
            "/admin/harvest-guard/action",
            data={"user_id": "777", "mode": "reset"},
            follow_redirects=False,
        )
        assert act.status_code == 303

    db2 = await open_db(db_path)
    try:
        suspects_after = await get_harvest_suspects(db2)
        assert suspects_after == []
    finally:
        await db2.close()


def test_harvest_captcha_modal_discord_limits():
    assert 1 <= len(HarvestCaptchaModal.code_input.label) <= 45
    assert 1 <= len(HarvestCaptchaModal.code_input.placeholder) <= 100


@pytest.mark.asyncio
async def test_discord_guard_view_prompt_and_modal_executes_callback(tmp_path: Path):
    import types
    import time
    from unittest.mock import AsyncMock
    from bot.views.harvest_guard_views import guard_harvest_interaction

    catalog = load_catalog(ROOT / "data", active_phase=1)
    pool = RenderPool(max_pages=1, default_format="webp")
    renderer = CardRenderer(pool, catalog, ROOT / "assets", tmp_path / "cache")
    db = await open_db(tmp_path / "m20_view.db")
    try:
        t0 = int(time.time())
        await ensure_player(db, 888, "ViewTester", now=t0)
        bot = types.SimpleNamespace(db=db, catalog=catalog, renderer=renderer)

        sent_msgs: list[dict] = []

        async def _send_msg(**kwargs):
            sent_msgs.append(kwargs)

        interaction = types.SimpleNamespace(
            user=types.SimpleNamespace(id=888, display_name="ViewTester"),
            response=types.SimpleNamespace(send_message=_send_msg, defer=AsyncMock()),
        )

        # 1. Human reaction (>= 1s ago) -> allowed immediately
        ok = await guard_harvest_interaction(
            bot,
            interaction,
            owner_id=888,
            action="collect_gold",
            view_created_ms=int(time.time() * 1000) - 2000,
            on_verified=AsyncMock(return_value="should not run"),
        )
        assert ok is True
        assert sent_msgs == []

        # 2. Fast click (< 500ms ago) -> blocks and sends ephemeral CAPTCHA PNG + prompt view
        executed = []

        async def _on_verified():
            executed.append("ran")
            return "💰 Đã thu hoạch 500 Gold!"

        blocked = await guard_harvest_interaction(
            bot,
            interaction,
            owner_id=888,
            action="collect_gold",
            view_created_ms=int(time.time() * 1000) - 50,
            on_verified=_on_verified,
        )
        assert blocked is False
        assert len(sent_msgs) == 1
        assert sent_msgs[0]["ephemeral"] is True
        assert sent_msgs[0]["file"].filename == "harvest_captcha.png"
        assert executed == []
    finally:
        await db.close()

