"""The Chrome extension in a real browser, saving from a page into a running Muse."""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
from pathlib import Path

import pytest
import uvicorn

from conftest import picture
from muse.api.server import create_app, extension_token
from site_server import HTML, Site

pytestmark = pytest.mark.browser
SOURCE = Path(__file__).parents[1] / "extension"


@pytest.fixture
async def server(app):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    web = uvicorn.Server(uvicorn.Config(create_app(app, resume_jobs=False), host="127.0.0.1", port=port, log_level="error"))
    task = asyncio.create_task(web.serve())
    while not web.started:
        await asyncio.sleep(0.05)
    yield port
    web.should_exit = True
    await task


@pytest.fixture
async def chrome(server, tmp_path, monkeypatch):
    """Chromium with the extension. Its own files are used; only the port and the site
    permission, which a person would grant in a browser prompt, are filled in."""
    from playwright.async_api import async_playwright

    from muse.browser.manager import BROWSERS

    if BROWSERS.exists():
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(BROWSERS))
    copy = tmp_path / "extension"
    shutil.copytree(SOURCE, copy)
    manifest = json.loads((copy / "manifest.json").read_text("utf-8"))
    manifest["host_permissions"] = ["http://127.0.0.1/*"]
    (copy / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    muse = (copy / "muse.js").read_text("utf-8")
    assert "127.0.0.1:8765" in muse
    (copy / "muse.js").write_text(muse.replace("127.0.0.1:8765", f"127.0.0.1:{server}"), "utf-8")
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(str(tmp_path / "profile"), channel="chromium", headless=True,
                                                         args=[f"--disable-extensions-except={copy}", f"--load-extension={copy}"])
        worker = ctx.service_workers[0] if ctx.service_workers else await ctx.wait_for_event("serviceworker", timeout=15000)
        yield ctx, worker
        await ctx.close()


@pytest.fixture
def page_with_art():
    s = Site()
    s.photo(1)
    s.photo(2)
    s.put("/img/icon.png", picture(3, size=(64, 64), fmt="PNG"), "image/png")
    s.put("/", """<!doctype html><title>Plates</title><meta name="author" content="Ines Prado"><link rel="license" href="https://creativecommons.org/publicdomain/zero/1.0/">
      <img src="/img/icon.png"><img src="/img/1.jpg" alt="First plate" width="500"><img src="/img/2.jpg" alt="Second plate" width="500">""", HTML)
    yield s
    s.close()


async def test_pair_choose_and_save(app, chrome, page_with_art):
    ctx, worker = chrome
    page = await ctx.new_page()
    await page.goto(page_with_art.url)
    tab = await worker.evaluate("async (u) => (await chrome.tabs.query({})).find(t => t.url?.startsWith(u)).id", page_with_art.url)
    popup = await ctx.new_page()
    # In a tab of its own the popup would look at itself, so point it at the page.
    await popup.add_init_script(f"chrome.tabs.query = async () => [{{ id: {tab} }}]")
    await popup.goto(f"chrome-extension://{worker.url.split('/')[2]}/popup.html")

    await popup.fill("#code", "wrong")
    await popup.click("#pair button")
    await popup.get_by_text("That code was not accepted").wait_for()
    await popup.fill("#code", extension_token())
    await popup.click("#pair button")
    await popup.get_by_text("2 images on this page").wait_for()
    assert await popup.locator("#grid button").count() == 2 and await popup.locator("#pair").is_hidden()

    await popup.get_by_role("button", name="First plate").click()
    await popup.get_by_role("button", name="Save 1 image").click()
    await popup.get_by_text("1 saved").wait_for()
    row = app.db.one("SELECT * FROM assets")
    assert (row["title"], row["artist"], row["license"], row["source_platform"]) == ("First plate", "Ines Prado", "CC0 1.0", "extension")
    assert app.library.resolve(row["local_path"]).read_bytes() == picture(1)

    await popup.click("#all")
    await popup.get_by_role("button", name="Save 2 images").click()
    await popup.get_by_text("1 saved. 1 already there").wait_for()
    assert app.db.scalar("SELECT COUNT(*) FROM assets") == 2


async def test_save_from_the_right_click_menu(app, chrome, page_with_art):
    ctx, worker = chrome
    page = await ctx.new_page()
    await page.goto(page_with_art.url)
    await worker.evaluate("(t) => chrome.storage.local.set({ token: t })", extension_token())
    # The menu itself belongs to the browser, so deliver the click it would send.
    await worker.evaluate("""async (u) => {
        chrome.permissions.request = async () => true;
        const tab = (await chrome.tabs.query({})).find(t => t.url?.startsWith(u));
        chrome.contextMenus.onClicked.dispatch({ menuItemId: 'save', srcUrl: u + '/img/2.jpg', pageUrl: u + '/' }, tab);
    }""", page_with_art.url)
    async with asyncio.timeout(15):
        while not (row := app.db.one("SELECT * FROM assets")):
            await asyncio.sleep(0.1)
    assert (row["title"], row["artist"]) == ("Second plate", "Ines Prado")


async def test_other_websites_cannot_reach_muse(chrome, server, page_with_art):
    ctx, _ = chrome
    page = await ctx.new_page()
    await page.goto(page_with_art.url)
    got = await page.evaluate("""async (port) => {
        const out = [];
        for (const [path, init] of [['state', {}], ['jobs', { method: 'POST', body: '{"objective":"x"}', headers: { 'Content-Type': 'text/plain' } }], ['capture', { method: 'POST', body: new FormData(), mode: 'no-cors' }]])
            out.push(await fetch(`http://127.0.0.1:${port}/api/${path}`, init).then(r => r.type + r.status, () => 'blocked'));
        return out;
    }""", server)
    assert got == ["blocked", "blocked", "opaque0"]
