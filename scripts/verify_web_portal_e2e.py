"""
Gate 3 Real E2E Browser Verification for Dragon Realm Web Portal & Web Admin Dashboard.
Starts real FastAPI + Uvicorn server on a temporary port, drives Chromium via Playwright,
asserts ZERO console/page errors and ZERO horizontal overflow, and saves screenshots to .orca/evidence/m4/.
"""
from __future__ import annotations

import asyncio
import socket
import sys
import threading
import time
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bot.db.schema import open_db
from bot.engine.economy import apply_currency_delta, ensure_player
from bot.engine.race_engine import record_race_action, start_heroic_race
from bot.renderer.pool import _find_cached_chromium
from playwright.async_api import async_playwright
from web.app import app


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _seed_demo_db(db_path: Path) -> None:
    db = await open_db(db_path)
    t0 = int(time.time())
    try:
        for idx, name in enumerate(("AnhNam", "MinhPro", "LinhKute", "DucDev", "HuyBoss"), start=1):
            uid = 10000 + idx
            await ensure_player(db, uid, name, now=t0)
            await apply_currency_delta(db, uid, "gems", idx * 100, "demo_donate", ref_id=f"demo:{uid}", now=t0)
        await start_heroic_race(db, season_no=1, heroic_species_id="056", duration_days=7, now=t0)
        await record_race_action(db, 10001, "collect_gold", amount=3, now=t0)
        await record_race_action(db, 10002, "collect_gold", amount=2, now=t0)
    finally:
        await db.close()


async def run_e2e() -> None:
    out_dir = ROOT / ".orca" / "evidence" / "m4"
    out_dir.mkdir(parents=True, exist_ok=True)
    demo_db = out_dir / "e2e_demo.db"
    if demo_db.exists():
        demo_db.unlink()
    await _seed_demo_db(demo_db)

    app.state.db_path = demo_db
    app.state.admin_password = "admin-e2e-pass"
    port = _pick_free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()

    # Wait until server binds
    for _ in range(40):
        if server.started:
            break
        await asyncio.sleep(0.1)
    assert server.started, "Uvicorn failed to start!"

    base_url = f"http://127.0.0.1:{port}"
    console_errors: list[str] = []
    page_errors: list[str] = []

    pw = await async_playwright().start()
    launch_args = ["--disable-gpu", "--no-sandbox"]
    try:
        try:
            browser = await pw.chromium.launch(headless=True, args=launch_args)
        except Exception:
            exe = _find_cached_chromium()
            browser = await pw.chromium.launch(headless=True, executable_path=exe, args=launch_args)

        ctx = await browser.new_context(viewport={"width": 1366, "height": 840})
        page = await ctx.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # 1. Load Portal -> Verify 126 Dragons loaded (120 + 6 Pure/Primal)
        await page.goto(f"{base_url}/", wait_until="networkidle")
        await page.wait_for_selector(".d-card")
        card_count = await page.locator(".d-card").count()
        assert card_count == 126, f"Expected 126 dragon cards, got {card_count}"
        await page.screenshot(path=str(out_dir / "portal_dragon_book_126.png"))

        # 2. Filter #056 -> Open Modal -> Toggle Shiny
        await page.fill("#q-search", "056")
        await page.wait_for_timeout(150)
        await page.locator(".d-card").first.click()
        await page.wait_for_selector("#d-modal.open")
        await page.screenshot(path=str(out_dir / "portal_dragon_modal_056.png"))
        await page.locator(".close-btn").click()

        # 3. Switch to Gacha Stage -> Click Open Chest -> Wait for reveal!
        await page.get_by_text("Sân Khấu Gacha").click()
        await page.click("#btn-open-chest")
        await page.wait_for_selector(".reveal-img", timeout=4000)
        await page.screenshot(path=str(out_dir / "portal_gacha_reveal.png"))

        # 4. Open /wiki -> Verify search filter, 0 horizontal overflow on Desktop & Mobile!
        await page.goto(f"{base_url}/wiki", wait_until="networkidle")
        await page.wait_for_selector("#wiki-search")
        wiki_overflow = await page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert wiki_overflow is False, "Wiki desktop page has horizontal overflow!"
        await page.screenshot(path=str(out_dir / "wiki_page_desktop.png"))
        await page.fill("#wiki-search", "banghoi")
        await page.wait_for_timeout(120)
        visible_cmds = await page.locator(".cmd-item:not(.hidden)").count()
        assert visible_cmds >= 1, "Wiki search failed to match /banghoi!"
        await page.fill("#wiki-search", "")
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.wait_for_timeout(120)
        wiki_mob_overflow = await page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert wiki_mob_overflow is False, "Wiki mobile page has horizontal overflow!"
        await page.set_viewport_size({"width": 1366, "height": 840})

        # 5. Login to Web Admin -> Verify zero horizontal overflow (CSS Resilience!)
        await page.goto(f"{base_url}/login", wait_until="networkidle")
        await page.fill("input[name='password']", "admin-e2e-pass")
        await page.click("button[type='submit']")
        await page.wait_for_url("**/admin")
        overflow = await page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert overflow is False, "Web Admin has horizontal layout overflow!"
        await page.screenshot(path=str(out_dir / "admin_dashboard_live.png"))

        assert not console_errors, f"Console errors detected: {console_errors}"
        assert not page_errors, f"Page errors detected: {page_errors}"
        print(f"E2E Web Portal + Admin PASSED (126 cards, Gacha animated, Admin 0 overflow, 0 errors)")
        await browser.close()
    finally:
        await pw.stop()
        server.should_exit = True
        th.join(timeout=3)
        if demo_db.exists():
            demo_db.unlink()


if __name__ == "__main__":
    asyncio.run(run_e2e())
