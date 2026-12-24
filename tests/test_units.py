"""Rules that must hold regardless of what a website returns."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from conftest import picture
from muse.acquire import Rejected, hashes, validate
from muse.acquire.downloader import looks_like_markup
from muse.browser.artwork import best_urls, is_thumbnail_url, reject_reason
from muse.config import QualitySettings
from muse.licensing import normalise
from muse.netguard import BlockedAddress, check_url, match_rules, parse_robots

Q = QualitySettings()


# -- licences ---------------------------------------------------------------------------------
@pytest.mark.parametrize(("raw", "url", "name", "may_share"), [
    ("cc0", None, "CC0 1.0", True),
    ("Public domain", None, "Public Domain", True),
    ("by-sa", "https://creativecommons.org/licenses/by-sa/4.0/", "CC BY-SA 4.0", True),
    ("CC BY 2.0", None, "CC BY 2.0", True),
    ("by-nc", "https://creativecommons.org/licenses/by-nc/2.0/", "CC BY-NC 2.0", False),
    ("CC BY-NC-ND 4.0", None, "CC BY-NC-ND 4.0", False),
    ("by-nd", "https://creativecommons.org/licenses/by-nd/3.0/", "CC BY-ND 3.0", False),
    ("https://creativecommons.org/publicdomain/zero/1.0/", None, "CC0 1.0", True),
    ("https://creativecommons.org/licenses/by-nc-sa/4.0/deed.en", None, "CC BY-NC-SA 4.0", False),
    ("https://example.org/terms", None, "See licence link", False),
    ("Unsplash License", None, "Unsplash License", False),
    ("All rights reserved", None, None, False),
    ("", None, "Unknown", False),
    (None, None, "Unknown", False),
])
def test_only_open_licences_may_be_shared(raw, url, name, may_share):
    got = normalise(raw, url=url)
    assert got.redistributable is may_share
    if name:
        assert got.name == name


# -- where Muse may connect ----------------------------------------------------------------------
@pytest.mark.parametrize("url", ["http://127.0.0.1/x.jpg", "http://localhost:8765/api/state", "http://192.168.1.1/", "http://169.254.169.254/latest/meta-data",
                                 "http://[::1]/", "file:///C:/Windows/win.ini", "ftp://example.org/x", "http://10.0.0.5/a.png"])
async def test_pages_cannot_point_the_downloader_at_this_computer(url):
    with pytest.raises(BlockedAddress):
        await check_url(url)


async def test_a_local_site_works_only_when_the_user_allowed_that_exact_host():
    await check_url("http://127.0.0.1:9000/a.jpg", frozenset({"127.0.0.1:9000"}))
    with pytest.raises(BlockedAddress):
        await check_url("http://127.0.0.1:9001/a.jpg", frozenset({"127.0.0.1:9000"}))


def test_robots_rules():
    text = "User-agent: *\nDisallow: /private\nAllow: /private/art\nDisallow: /*.php$\nCrawl-delay: 3\n\nUser-agent: OtherBot\nDisallow: /"
    rules, delay = parse_robots(text, "MuseVisualAgent")
    assert delay == 3
    assert match_rules(rules, "/gallery")
    assert not match_rules(rules, "/private/x")
    assert match_rules(rules, "/private/art/1")
    assert not match_rules(rules, "/a/b.php")
    assert match_rules(rules, "/a/b.php?x=1")
    own, _ = parse_robots("User-agent: MuseVisualAgent\nDisallow: /\n\nUser-agent: *\nAllow: /", "MuseVisualAgent")
    assert not match_rules(own, "/anything")


# -- what counts as an image -----------------------------------------------------------------------
def write(tmp_path, data: bytes, name="x.bin"):
    p = tmp_path / name
    p.write_bytes(data)
    return p


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "TIFF", "GIF", "AVIF"])
def test_supported_formats(tmp_path, fmt):
    got = validate(write(tmp_path, picture(3, fmt=fmt)), Q)
    assert (got.width, got.height, got.format) == (1200, 900, fmt)
    assert max(got.preview.size) <= 1024 and got.preview.mode == "RGB"


def test_svg_is_rendered_and_scripts_are_refused(tmp_path):
    shapes = "".join(f'<circle cx="{i * 37 % 900}" cy="{i * 53 % 700}" r="{20 + i}" fill="rgb({i * 9 % 255},{i * 31 % 255},{i * 17 % 255})"/>' for i in range(60))
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="800" viewBox="0 0 1200 800">{shapes}</svg>'
    assert validate(write(tmp_path, svg.encode()), Q).format == "SVG"
    with pytest.raises(Rejected):
        validate(write(tmp_path, svg.replace("<circle", "<script>alert(1)</script><circle", 1).encode()), Q)


@pytest.mark.parametrize(("data", "code"), [
    (b"", "corrupt"),
    (b"<!doctype html><title>Sign in</title>", "corrupt"),
    (b"\xff\xd8\xff\xe0 not really a photo", "corrupt"),
    (picture(1)[:20000], "corrupt"),
    (picture(1, size=(400, 300)), "too_small"),
    (picture(1, size=(3000, 520)), "shape"),
])
def test_unusable_files_are_rejected(tmp_path, data, code):
    with pytest.raises(Rejected) as e:
        validate(write(tmp_path, data), Q)
    assert e.value.code == code


def test_pixels_and_placeholders_are_rejected(tmp_path):
    for size, code in (((1, 1), "tracking_pixel"), ((1200, 900), "blank")):
        out = io.BytesIO()
        Image.new("RGB", size, "#cccccc").save(out, "PNG")
        with pytest.raises(Rejected) as e:
            validate(write(tmp_path, out.getvalue()), Q)
        assert e.value.code == code


def test_a_web_page_is_never_mistaken_for_an_image():
    assert looks_like_markup(b"  <!DOCTYPE html><html>", "image/jpeg")
    assert looks_like_markup(b'{"error":"denied"}', "application/json")
    assert not looks_like_markup(picture(1)[:512], "image/jpeg")
    assert looks_like_markup(picture(1)[:512], "text/html; charset=utf-8")  # the server itself calls it a page


def test_resized_copies_have_nearly_the_same_fingerprint():
    a = Image.open(io.BytesIO(picture(5)))
    b = Image.open(io.BytesIO(picture(6)))
    small = a.resize((640, 480))
    distance = lambda x, y: bin(int(x, 16) ^ int(y, 16)).count("1")  # noqa: E731
    assert distance(hashes(a)[0], hashes(small)[0]) <= Q.phash_distance
    assert distance(hashes(a)[0], hashes(b)[0]) > 14


# -- telling artwork from page furniture -------------------------------------------------------------
def test_page_furniture_is_recognised():
    art = {"urls": ["https://e.org/art/poster.jpg"], "natural_width": 1600, "natural_height": 1200, "in_main": True}
    assert reject_reason(art) is None
    assert reject_reason(art | {"natural_width": 1, "natural_height": 1}) == "tracking pixel"
    assert reject_reason(art | {"names": "user-avatar", "natural_width": 96, "natural_height": 96}) == "avatar"
    assert reject_reason(art | {"urls": ["https://googleads.g.doubleclick.net/x.jpg"]}) == "advertisement"
    assert reject_reason(art | {"natural_width": 90, "natural_height": 90})


def test_the_largest_version_is_preferred():
    img = {"urls": ["https://e.org/a-300x200.jpg"], "link": "https://e.org/a.jpg"}
    assert best_urls(img)[0] == "https://e.org/a.jpg"
    assert is_thumbnail_url("https://e.org/thumbs/a.jpg") and is_thumbnail_url("https://e.org/a-300x200.jpg") and is_thumbnail_url("https://e.org/a.jpg?w=400")
    assert not is_thumbnail_url("https://e.org/full/a.jpg")


# -- understanding requests -----------------------------------------------------------------------------
@pytest.mark.parametrize(("text", "count", "nodes"), [
    ("Collect 50 editorial illustrations.", 50, ["Illustrations/Editorial"]),
    ("Collect 1,200 cinematic photographs", 1200, ["Photography/Cinematic"]),
    ("Find 300 premium SaaS dashboard designs", 300, ["UI-UX/Dashboards"]),
    ("Collect Japanese illustration styles", 50, ["Illustrations/Japanese"]),
    ("Collect posters from 1920", 50, ["Graphic-Design/Posters"]),
])
def test_requests_become_plans(app, text, count, nodes):
    from muse.agent.planner import make_plan

    plan = make_plan(text, app.library.categories.nodes(), ["met", "wikimedia", "cleveland"], 50)
    assert plan.target == count
    assert set(nodes) <= set(plan.nodes), plan.nodes
    assert {q["source"] for q in plan.queries} == {"met", "wikimedia", "cleveland"}


def test_open_ended_requests_are_varied_and_repeat(app):
    from muse.agent.planner import make_plan

    plan = make_plan("Continuously expand my visual design library", app.library.categories.nodes(), ["met"], 50)
    assert plan.continuous and plan.variety and len({n.split("/")[0] for n in plan.nodes}) >= 3
    styles = make_plan("Collect different types of photography and illustration styles", app.library.categories.nodes(), ["met"], 50)
    assert {"Photography", "Illustrations"} <= {n.split("/")[0] for n in styles.nodes} and len(styles.nodes) > 6


def test_search_words_are_understood(app):
    from muse.search.engine import parse

    names = [(n.name, "x" if n.parent_id else None) for n in app.library.categories.nodes()]
    p = parse("editorial illustrations with blue and orange, grainy", names)
    assert p.root == "Illustrations" and "Editorial" in p.subcategories and set(p.colour_names) == {"blue", "orange"}
    assert any(kind == "texture" for kind, _ in p.attributes)
    dark = parse("dark photography with dramatic lighting", names)
    assert dark.root == "Photography" and any(kind == "lighting" for kind, _ in dark.attributes)
    assert parse("vertical posters #ff0000", names).orientation == "Portrait"


def test_two_copies_of_muse_cannot_open_one_library(app):
    from muse.core import AlreadyRunning, Muse

    with pytest.raises(AlreadyRunning):
        Muse()


def test_a_specific_request_is_held_to_its_subject(app):
    from muse.agent.planner import make_plan

    nodes = app.library.categories.nodes()
    travel = make_plan("Collect 25 vintage travel posters", nodes, ["wikimedia"], 50)
    assert travel.as_objective().exact == ("vintage travel posters", "a vintage travel poster")
    assert make_plan("Please find me 20 photos of cats for inspiration", nodes, ["met"], 50).as_objective().exact == ("photos of cats", "a photo of cats")
    assert "Category:Travel posters" in [q["text"] for q in travel.queries][:3]
    assert make_plan("Collect 50 editorial illustrations", nodes, ["wikimedia"], 50).as_objective().exact == ()
    objective = travel.as_objective()
    match, other = app.model.texts(["vintage travel posters"])[0], app.model.texts(["a trade card"])[0]
    assert app.analyzer.on_subject(match, objective) and not app.analyzer.on_subject(other, objective)


def test_browser_install_command_matches_playwright(tmp_path, monkeypatch):
    import subprocess
    from pathlib import Path

    from muse.__main__ import _install_browser
    from muse.browser import manager

    ran = {}
    monkeypatch.setattr(manager, "BROWSERS", tmp_path / "browsers")
    monkeypatch.setattr(subprocess, "run", lambda cmd, env: ran.update(cmd=cmd, env=env) or subprocess.CompletedProcess(cmd, 0))
    assert _install_browser() == 0
    node, cli, *rest = ran["cmd"]
    assert Path(node).exists() and Path(cli).exists() and rest == ["install", "chromium"]
    assert ran["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "browsers")


def test_descriptions_use_the_right_article():
    from muse.ai.analyzer import _a

    assert [_a(w) for w in ("elegant", "calm", "Art Nouveau", "unsettling", "ui screen", "3D render")] == [
        "an elegant", "a calm", "an Art Nouveau", "an unsettling", "a ui screen", "a 3D render"]


def test_show_in_folder_uses_the_finder_on_a_mac(app, monkeypatch, tmp_path):
    import os
    import subprocess
    import sys
    from types import SimpleNamespace

    from muse.api import routes

    picture, ran = tmp_path / "a.jpg", []
    picture.write_bytes(b"x")
    fake = SimpleNamespace(db=SimpleNamespace(one=lambda *a: {"local_path": "a.jpg"}), library=SimpleNamespace(resolve=lambda p: picture))
    monkeypatch.setattr(routes, "os", SimpleNamespace(name="posix", environ=os.environ))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "Popen", lambda cmd: ran.append(cmd))
    routes.show(fake, "x", "folder")
    routes.show(fake, "x", "open")
    assert ran == [["open", "-R", str(picture)], ["open", str(picture)]]
