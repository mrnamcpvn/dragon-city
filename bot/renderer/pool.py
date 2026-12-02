from __future__ import annotations

import asyncio
import base64
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

from playwright.async_api import Browser, BrowserContext, CDPSession, Page, Playwright, async_playwright

ImageFormat = Literal["png", "webp", "jpeg"]
VALID_FORMATS = {"png", "webp", "jpeg"}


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


@dataclass
class _PooledPage:
    page: Page
    cdp: CDPSession
    viewport_w: int = 1280
    viewport_h: int = 800


class RenderPool:
    """Persistent Playwright Chromium + CDP headless pool for fast HTML -> WebP/JPEG/PNG rendering."""

    def __init__(
        self,
        max_pages: int = 2,
        *,
        default_format: ImageFormat = "png",
        quality: int = 86,
        device_scale_factor: float = 1.0,
    ) -> None:
        fmt = str(default_format).lower().strip()
        if fmt == "jpg":
            fmt = "jpeg"
        if fmt not in VALID_FORMATS:
            raise ValueError(f"Unsupported render format: {default_format}")
        self._max_pages = max(1, int(max_pages))
        self.default_format: ImageFormat = fmt  # type: ignore[assignment]
        self.quality = max(40, min(100, int(quality)))
        self.device_scale_factor = max(0.75, min(2.0, float(device_scale_factor)))
        self._pw: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._pages: asyncio.Queue[_PooledPage] = asyncio.Queue()
        self._started = False
        self._start_lock = asyncio.Lock()

    async def _create_pooled_page(self) -> _PooledPage:
        assert self._context is not None
        page = await self._context.new_page()
        cdp = await self._context.new_cdp_session(page)
        # Preserve transparent corners outside border-radius for both WebP and PNG
        await cdp.send(
            "Emulation.setDefaultBackgroundColorOverride",
            {"color": {"r": 0, "g": 0, "b": 0, "a": 0}},
        )
        return _PooledPage(page=page, cdp=cdp, viewport_w=1280, viewport_h=800)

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
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-default-apps",
                "--disable-sync",
                "--mute-audio",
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
                device_scale_factor=self.device_scale_factor,
            )
            for _ in range(self._max_pages):
                pooled = await self._create_pooled_page()
                await self._pages.put(pooled)
            self._started = True

    async def warmup(self) -> None:
        """Warm up Chromium font/raster pipeline once at boot so first user command is fast."""
        if not self._started:
            await self.start()
        html = (
            '<!doctype html><html><body style="margin:0;width:64px;height:64px;background:#0d1226;'
            'color:#fff;font-family:\'Segoe UI\',system-ui,sans-serif;">🐉</body></html>'
        )
        await self.render_html(html, width=64, height=64)

    async def close(self) -> None:
        async with self._start_lock:
            if not self._started:
                return
            while not self._pages.empty():
                pooled = self._pages.get_nowait()
                try:
                    await pooled.cdp.detach()
                except Exception:
                    pass
                try:
                    await pooled.page.close()
                except Exception:
                    pass
            if self._context:
                await self._context.close()
            if self._browser:
                await self._browser.close()
            if self._pw:
                await self._pw.stop()
            self._started = False

    async def render_html(
        self,
        html: str,
        width: int,
        height: int,
        selector: str = "#canvas",
        *,
        image_format: Optional[ImageFormat] = None,
        quality: Optional[int] = None,
    ) -> bytes:
        if not self._started:
            await self.start()
        fmt = (image_format or self.default_format).lower()
        if fmt == "jpg":
            fmt = "jpeg"
        q = self.quality if quality is None else max(40, min(100, int(quality)))

        pooled = await self._pages.get()
        try:
            # Only grow viewport if needed — avoids expensive layout thrash on every call
            if width > pooled.viewport_w or height > pooled.viewport_h:
                new_w = max(pooled.viewport_w, width)
                new_h = max(pooled.viewport_h, height)
                await pooled.page.set_viewport_size({"width": new_w, "height": new_h})
                pooled.viewport_w = new_w
                pooled.viewport_h = new_h

            # All assets are local data URIs; domcontentloaded is complete & much faster than load
            await pooled.page.set_content(html, wait_until="domcontentloaded")
            params: dict = {
                "format": fmt,
                "clip": {
                    "x": 0,
                    "y": 0,
                    "width": width,
                    "height": height,
                    "scale": self.device_scale_factor,
                },
                "fromSurface": True,
            }
            if fmt in ("webp", "jpeg"):
                params["quality"] = q
            result = await pooled.cdp.send("Page.captureScreenshot", params)
            return base64.b64decode(result["data"])
        except Exception:
            # Auto-heal broken/closed page so the pool never leaks capacity
            try:
                if not pooled.page.is_closed():
                    await pooled.page.close()
            except Exception:
                pass
            if self._context is not None:
                pooled = await self._create_pooled_page()
            raise
        finally:
            await self._pages.put(pooled)

    async def render_html_to_png(
        self,
        html: str,
        width: int,
        height: int,
        selector: str = "#canvas",
    ) -> bytes:
        """Backwards-compatible PNG render entry point."""
        return await self.render_html(html, width=width, height=height, selector=selector, image_format="png")
