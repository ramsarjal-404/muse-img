"""Chromium against pages on this computer: reading sites, respecting refusals, surviving crashes."""

from __future__ import annotations

import asyncio

import pytest
from test_agent import finished, until

from conftest import picture
from muse.config import CustomSite
from muse.net import AccessRestricted
from site_server import HTML, Site

pytestmark = pytest.mark.browser

PROJECT = """<!doctype html><html><head><title>{title} | Studio</title><meta property="og:title" content="{title}"><meta name="author" content="{artist}">{licence}</head>
<body><header><img class="logo" src="/ui/logo.png" width="300" height="80"><img class="avatar" src="/ui/avatar.jpg" width="96" height="96"></header>
<main><figure><img src="{small}" srcset="{small} 400w, {large} 1200w" width="600" alt="{alt}"></figure>
<div style="height:2600px"></div><img data-src="{lazy}" width="600" height="450" alt="Second plate" class="lazy"></main>
<div class="ad-slot"><img src="/ads/banner.jpg" width="728" height="300"></div>
<script>new IntersectionObserver((es, o) => es.forEach(e => {{ if (e.isIntersecting) {{ e.target.src = e.target.dataset.src; o.unobserve(e.target) }} }})).observe(document.querySelector('.lazy'))</script></body></html>"""


@pytest.fixture
def studio():
    """A portfolio with three projects: one normal, one refused by robots.txt, one behind a bot check."""
    s = Site()
    s.put("/robots.txt", "User-agent: *\nDisallow: /private/\n", "text/plain")
    for n in (1, 2, 3, 4):
        s.photo(n)
        s.put(f"/img/{n}-small.jpg", picture(n, size=(400, 300)))
    s.put("/ui/logo.png", picture(90, size=(300, 80), fmt="PNG"), "image/png")
    s.put("/ui/avatar.jpg", picture(91, size=(96, 96)))
    s.put("/ads/banner.jpg", picture(92, size=(1200, 500)))
    s.put("/work/one", PROJECT.format(title="Harvest", artist="Ines Prado", small="/img/1-small.jpg", large="/img/1.jpg", lazy="/img/2.jpg", alt="Harvest, gouache",
                                      licence='<link rel="license" href="https://creativecommons.org/licenses/by/4.0/">'), HTML)
    s.put("/work/two", PROJECT.format(title="Night bus", artist="", small="/img/3-small.jpg", large="/img/3.jpg", lazy="/img/4.jpg", alt="Night bus", licence=""), HTML)
    s.put("/private/three", "<h1>private</h1>", HTML)
    s.put("/work/check", "<title>Just a moment...</title><p>Verify you are human</p>", HTML, 403)
    s.put("/", """<!doctype html><title>Studio</title><nav><a href="/login"><img src="/ui/logo.png"></a></nav><main>
      <a href="/work/one"><img src="/img/1-small.jpg" width="400"></a><a href="/work/two"><img src="/img/3-small.jpg" width="400"></a>
      <a href="/private/three"><img src="/img/2-small.jpg" width="400"></a><a href="/work/check"><img src="/img/4-small.jpg" width="400"></a></main>""", HTML)
    yield s
    s.close()


@pytest.fixture
async def desk(app, studio, monkeypatch):
    monkeypatch.setattr(app.analyzer, "relevance", lambda *a, **k: 0.9)
    monkeypatch.setattr(app.analyzer, "watermark", lambda *a, **k: 0.0)
    app.events.bind(asyncio.get_running_loop())
    app.store.update({"limits": {"host_interval_s": 0.05}, "quality": {"min_relevance": 0.0},
                      "sources": {n: {"enabled": False} for n in app.sources()}})
    yield app
    await app.jobs.shutdown()
    await app.browser.aclose()


def site(url: str, **kw) -> dict:
    return CustomSite(**({"id": "studio", "name": "Studio", "url": url, "mode": "download", "allow_local": True, "permission_note": "test"} | kw)).model_dump()


async def test_a_website_is_read_and_its_images_saved(desk, studio):
    desk.store.update({"custom_sites": [site(studio.url)]})
    job = await finished(desk, desk.jobs.create("Collect 10 editorial illustrations")["id"], 60)
    rows = {r["image_url"].removeprefix(studio.url): r for r in desk.db.all("SELECT * FROM assets")}
    assert set(rows) == {f"/img/{n}.jpg" for n in (1, 2, 3, 4)}, (rows.keys(), job)  # large and lazy versions, never the logo, avatar or advert
    for n in (1, 2, 3, 4):
        assert desk.library.resolve(rows[f"/img/{n}.jpg"]["local_path"]).read_bytes() == picture(n)
    one, two = rows["/img/1.jpg"], rows["/img/3.jpg"]
    assert (one["artist"], one["license"], one["github_sync_allowed"]) == ("Ines Prado", "CC BY 4.0", 1)
    assert (two["artist"], two["license"], two["github_sync_allowed"]) == (None, "Unknown", 0)
    assert one["source_url"] == f"{studio.url}/work/one"
    refused = {r["page_url"].removeprefix(studio.url) for r in desk.db.all("SELECT page_url FROM restricted_refs")}
    assert refused == {"/private/three", "/work/check"}
    assert "/private/three" not in studio.hits and not any(h.startswith("/login") for h in studio.hits)
    assert job["status"] == "partial" and job["stored"] == 4
    assert studio.hits.count("/") == 1 and studio.hits.count("/work/one") == 1  # a site is read once per job, not once per search
    assert desk.browser.last.frame[:3] == b"\xff\xd8\xff"  # the live view shows a real picture of the page


async def test_a_site_without_permission_only_gives_links(desk, studio):
    desk.store.update({"custom_sites": [site(studio.url + "/", mode="reference")]})
    studio.put("/work/one", studio.pages["/work/two"][2], HTML)  # no licence stated anywhere
    job = await finished(desk, desk.jobs.create("Collect 5 editorial illustrations")["id"], 60)
    assert job["stored"] == 0 and job["restricted"] >= 3
    assert desk.db.scalar("SELECT COUNT(*) FROM candidates") == 0


async def test_the_browser_restarts_after_a_crash(desk, studio):
    desk.store.update({"custom_sites": [site(studio.url)]})
    async with desk.browser.visit(studio.url + "/work/one", scrolls=0) as v:
        assert (await v.extract()).title == "Harvest"
    await desk.browser._ctx.close()  # what a crashed browser looks like from here
    async with desk.browser.visit(studio.url + "/work/two", scrolls=0) as v:
        assert (await v.extract()).title == "Night bus"


async def test_refusals_are_accepted(desk, studio):
    desk.store.update({"custom_sites": [site(studio.url)]})
    for path in ("/private/three", "/work/check"):
        with pytest.raises(AccessRestricted):
            async with desk.browser.visit(studio.url + path):
                pass
    assert studio.hits.count("/work/check") == 1  # asked once, not hammered


async def test_live_view_is_reported(desk, studio):
    desk.store.update({"custom_sites": [site(studio.url)]})
    async with desk.browser.visit(studio.url + "/work/one", scrolls=1):
        shot = desk.browser.snapshot()
        assert shot["active"] == 1 and shot["pages"][0]["url"].endswith("/work/one") and shot["pages"][0]["has_frame"]
    await until(lambda: desk.browser.snapshot()["active"] == 0)
