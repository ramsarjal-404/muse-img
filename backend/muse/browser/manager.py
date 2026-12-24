"""Playwright browser with one dedicated, persistent profile.

The profile lives in ~/.muse/browser-profile and is separate from the user's
own browser. Sign-ins happen in a visible window the user operates; Muse never
reads, exports or logs cookies.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..config import SettingsStore, muse_home
from ..net import AccessRestricted, Net
from ..netguard import check_url
from ..textutil import clean
from .artwork import Snapshot

EXTRACT_JS = resources.files("muse.browser").joinpath("extract.js").read_text("utf-8")
# Muse keeps its own copy of Chromium. Playwright's default place under AppData is
# private to the program that installed it when that program is a packaged app.
BROWSERS = Path.home() / ".muse" / "browsers"
CHALLENGE_TITLES = ("just a moment", "attention required", "access denied", "are you a robot", "security check",
                    "verify you are human", "captcha", "pardon our interruption")
Log = Callable[..., None]


@dataclass
class LivePage:
    """What the Live Browser screen shows for one open page."""

    id: int
    url: str
    title: str = ""
    action: str = "Opening"
    started: float = field(default_factory=time.time)
    frame: bytes | None = None
    frame_at: float = 0.0


class Visit:
    def __init__(self, manager: "BrowserManager", page: Any, live: LivePage, log: Log):
        self._m, self.page, self.live, self._log = manager, page, live, log

    async def scroll(self, limit: int) -> None:
        """Scroll like a reader until the page stops growing."""
        last = 0
        for i in range(limit):
            self.live.action = f"Scrolling ({i + 1})"
            height = await self.page.evaluate(
                "() => { scrollBy(0, innerHeight * 0.9); return Math.round(scrollY + innerHeight) }")
            await self.page.wait_for_timeout(450)
            await self._m.capture(self)
            total = await self.page.evaluate("() => document.documentElement.scrollHeight")
            if height >= total - 4 and total == last:
                break
            last = total
        await self.settle()

    async def settle(self, timeout_ms: int = 4000) -> None:
        """Give lazy images that are on screen a moment to finish loading."""
        try:
            await self.page.wait_for_function(
                """() => [...document.images].filter(i => { const r = i.getBoundingClientRect();
                     return r.top < innerHeight && r.bottom > 0 }).every(i => i.complete)""", timeout=timeout_ms)
        except Exception:
            pass

    async def extract(self) -> Snapshot:
        self.live.action = "Reading images"
        snap = Snapshot.from_raw(await self.page.evaluate(EXTRACT_JS))
        self._log("browser.extract", f"Found {len(snap.images)} images and {len(snap.links)} links on "
                                     f"{urlsplit(snap.url).netloc}", url=snap.url)
        return snap


class BrowserManager:
    MAX_PAGES = 3

    def __init__(self, store: SettingsStore, net: Net, log: Log):
        self.store, self.net, self._log = store, net, log
        self._pw: Any = None
        self._ctx: Any = None
        self._headless: bool | None = None
        self._lock = asyncio.Lock()
        self._slots = asyncio.Semaphore(self.MAX_PAGES)
        self._login_open = False
        self._ids = 0
        self.live: dict[int, LivePage] = {}
        self.last: LivePage | None = None

    @property
    def running(self) -> bool:
        return self._ctx is not None

    async def _context(self, headless: bool | None = None) -> Any:
        cfg = self.store.get().browser
        want = cfg.headless if headless is None else headless
        async with self._lock:
            if self._ctx is not None and self._headless != want and not self.live:
                await self._close_context()
            if self._ctx is None:
                from playwright.async_api import async_playwright

                if self._pw is None:
                    # Playwright's own requests run in Node, which needs telling to
                    # use the operating system's certificates as Chromium does.
                    if "--use-system-ca" not in os.environ.get("NODE_OPTIONS", ""):
                        os.environ["NODE_OPTIONS"] = (os.environ.get("NODE_OPTIONS", "") + " --use-system-ca").strip()
                    if BROWSERS.exists():
                        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BROWSERS))
                    self._pw = await async_playwright().start()
                profile = muse_home() / "browser-profile"
                profile.mkdir(parents=True, exist_ok=True)
                self._ctx = await self._launch(profile, want, cfg.channel)
                self._headless = want
                self._ctx.set_default_timeout(cfg.page_timeout_s * 1000)
                self._ctx.on("close", self._on_close)
                self._log("browser.start", f"Browser started ({'headless' if want else 'visible'})")
            return self._ctx

    async def _launch(self, profile: Any, headless: bool, preferred: str) -> Any:
        """Use the configured browser, or whichever supported one is installed."""
        problem: Exception | None = None
        for channel in dict.fromkeys([preferred, "chromium", "msedge", "chrome"]):
            try:
                # Browsers cannot share a profile folder, so each keeps its own.
                folder = profile if channel == "chromium" else profile.with_name(f"browser-profile-{channel}")
                ctx = await self._pw.chromium.launch_persistent_context(
                    str(folder), headless=headless, viewport={"width": 1360, "height": 900},
                    channel=None if channel == "chromium" else channel, accept_downloads=True)
            except Exception as exc:
                if not any(t in str(exc) for t in ("Executable doesn't exist", "is not found", "spawn ")):
                    raise
                problem = exc
                continue
            if channel != preferred:
                self._log("browser.channel", f"{preferred} is not installed; using {channel}", level="warning")
            return ctx
        raise RuntimeError("No supported browser is installed. Install Microsoft Edge or Chrome, or run: muse browser") from problem

    def _on_close(self, *_: Any) -> None:
        # Fires for a crash as well as a normal close; the next visit relaunches.
        self._ctx = None
        self._login_open = False
        self.live.clear()

    async def _close_context(self) -> None:
        ctx, self._ctx = self._ctx, None
        if ctx is not None:
            try:
                await ctx.close()
            except Exception:
                pass

    async def _new_page(self) -> Any:
        for attempt in (0, 1):
            ctx = await self._context()
            try:
                return await ctx.new_page()
            except Exception:
                if attempt:
                    raise
                self._log("browser.restart", "Browser closed unexpectedly; restarting it", level="warning")
                self._ctx = None
        raise RuntimeError("unreachable")

    @asynccontextmanager
    async def visit(self, url: str, *, log: Log | None = None, scrolls: int | None = None,
                    respect_robots: bool = True, wait_for: str | None = None) -> AsyncIterator[Visit]:
        """Open a page, wait for its images, and hand it over for reading."""
        log = log or self._log
        cfg = self.store.get().browser
        await check_url(url, self.net.local_hosts())
        delay = 0.0
        if respect_robots:
            if not await self.net.robots.allowed(url):
                raise AccessRestricted(f"{urlsplit(url).netloc} asks automated visitors not to open this page (robots.txt)")
            delay = await self.net.robots.crawl_delay(url)
        async with self._slots:
            await self.net.pacer.wait(url, delay)
            page = await self._new_page()
            self._ids += 1
            live = LivePage(self._ids, url)
            self.live[live.id] = live
            visit = Visit(self, page, live, log)
            try:
                log("browser.open", f"Opening {url[:160]}", url=url)
                response = await page.goto(url, wait_until="domcontentloaded")
                live.title = clean(await page.title(), 160)
                status = response.status if response else 200
                if status in (401, 402, 403, 407, 429, 451) or any(t in live.title.lower() for t in CHALLENGE_TITLES):
                    raise AccessRestricted(f"{urlsplit(url).netloc} declined automated access (HTTP {status})")
                if status >= 400:
                    raise RuntimeError(f"{url} returned HTTP {status}")
                if wait_for:
                    try:
                        await page.wait_for_selector(wait_for, timeout=12000)
                    except Exception:
                        log("browser.layout", f"Expected content did not appear on {urlsplit(url).netloc}; "
                                              "reading the page generically", level="warning")
                await visit.settle()
                await self.capture(visit, force=True)
                await visit.scroll(cfg.max_scrolls if scrolls is None else scrolls)
                yield visit
            finally:
                await self.capture(visit, force=True)
                self.last = live
                self.live.pop(live.id, None)
                try:
                    await page.close()
                except Exception:
                    pass

    async def capture(self, visit: Visit, force: bool = False) -> None:
        """Real screenshot for the Live Browser screen, at most one per second."""
        live = visit.live
        if not self.store.get().browser.live_frames or (not force and time.time() - live.frame_at < 1):
            return
        try:
            live.frame = await visit.page.screenshot(type="jpeg", quality=45, timeout=4000)
            live.frame_at = time.time()
        except Exception:
            pass

    async def fetch(self, url: str, referer: str, timeout_s: int) -> tuple[int, dict[str, str], bytes]:
        """Method C: request an image from the same session that displayed it."""
        await check_url(url, self.net.local_hosts())
        await self.net.pacer.wait(url)
        ctx = await self._context()
        response = await ctx.request.get(url, headers={"Referer": referer} if referer else {},
                                         timeout=timeout_s * 1000, max_redirects=5)
        try:
            await check_url(response.url, self.net.local_hosts())
            return response.status, dict(response.headers), await response.body()
        finally:
            await response.dispose()

    async def open_login(self, url: str) -> None:
        """Show a window where the user signs in by hand. Jobs pause browsing until it closes."""
        await check_url(url, self.net.local_hosts())
        if self.live:
            raise RuntimeError("The browser is busy with a research job. Pause it, then sign in.")
        await self._close_context()
        ctx = await self._context(headless=False)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        self._login_open = True
        self._log("browser.login", f"Sign-in window opened for {urlsplit(url).netloc}")
        await page.goto(url, wait_until="commit")

    def snapshot(self) -> dict:
        pages = list(self.live.values()) or ([self.last] if self.last else [])
        return {"running": self.running, "headless": self._headless, "login_open": self._login_open,
                "active": len(self.live),
                "pages": [{"id": p.id, "url": p.url, "title": p.title, "action": p.action if p.id in self.live else "Closed",
                           "started": p.started, "frame_at": p.frame_at, "has_frame": bool(p.frame)} for p in pages]}

    def frame(self, page_id: int) -> bytes | None:
        page = self.live.get(page_id) or (self.last if self.last and self.last.id == page_id else None)
        return page.frame if page else None

    async def aclose(self) -> None:
        await self._close_context()
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None
