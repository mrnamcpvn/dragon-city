from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Optional

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright


def _find_cached_chromium() -> Optional[str]:
    """Locate an already-cached Playwright Chromium / system Chrome executable on disk."""
    roots = [
        Path(os.getenv("PLAYWRIGHT_BROWSERS_PATH", "")),
        Path(os.getenv("LOCALAPPDATA", "")) / "ms-playwright",
        Path.home() / ".cache" / "ms-playwright",
    ]
    patterns = (
        "chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe",
        "chromium-*/chrome-win64/chrome.exe",
        "chromium-*/chrome-win/chrome.exe",
        "chromium_headless_shell-*/chrome-linux/headless_shell",
        "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell",
        "chromium-*/chrome-linux/chrome",
    )
    for root in roots:
        if not root or not root.exists():
            continue
        for pat in patterns:
            matches = sorted(root.glob(pat), reverse=True)
            if matches:
                return str(matches[0])
    for sys_bin in (
        "/usr/bin/google-chrome",
        "/usr/local/bin/chromium",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if Path(sys_bin).exists():
            return sys_bin
    return None


class RenderPool:
    """Persistent Playwright Chromium headless pool for sub-250ms HTML -> PNG rendering."""

    def __init__(self, max_pages: int = 2) -> None:
        self._max_pages = max(1, max_pages)
        self._pw: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._pages: asyncio.Queue[Page] = asyncio.Queue()
        self._started = False
        self._start_lock = asyncio.Lock()

    async def start(self) -> None:
        async with self._start_lock:
            if self._started:
                return
            self._pw = await async_playwright().start()
            launch_args = [
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--font-render-hinting=none",
            ]
            try:
                self._browser = await self._pw.chromium.launch(headless=True, args=launch_args)
            except Exception:
                exe = _find_cached_chromium()
                if exe:
                    self._browser = await self._pw.chromium.launch(
                        headless=True, executable_path=exe, args=launch_args
                    )
                else:
                    self._browser = await self._pw.chromium.launch(
                        headless=True, channel="msedge", args=launch_args
                    )
            self._context = await self._browser.new_context(
                viewport={"width": 1280, "height": 800},
                device_scale_factor=1.5,
            )
            for _ in range(self._max_pages):
                page = await self._context.new_page()
                await self._pages.put(page)
            self._started = True

    async def close(self) -> None:
        async with self._start_lock:
            if not self._started:
                return
            while not self._pages.empty():
                page = self._pages.get_nowait()
                await page.close()
            if self._context:
                await self._context.close()
            if self._browser:
                await self._browser.close()
            if self._pw:
                await self._pw.stop()
            self._started = False

    async def render_html_to_png(
        self,
        html: str,
        width: int,
        height: int,
        selector: str = "#canvas",
    ) -> bytes:
        if not self._started:
            await self.start()
        page = await self._pages.get()
        try:
            await page.set_viewport_size({"width": width, "height": height})
            await page.set_content(html, wait_until="load")
            loc = page.locator(selector)
            if await loc.count() > 0:
                return await loc.first.screenshot(type="png")
            return await page.screenshot(type="png", full_page=False)
        finally:
            await self._pages.put(page)
