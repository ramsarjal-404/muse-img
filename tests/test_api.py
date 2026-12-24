"""The local API: browsing, organising, uploads and its protection against other websites."""

import io

import httpx
import pytest
from conftest import picture

from muse.api.server import create_app, extension_token


@pytest.fixture
async def client(app):
    api = create_app(app, resume_jobs=False)
    async with api.router.lifespan_context(api):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://127.0.0.1:8765") as c:
            yield c
    # The fixture's own close is harmless after this one.


async def test_state_and_gallery(client, add):
    a, b = add(1), add(2, category=("Photography", "Cinematic"))
    s = (await client.get("/api/state")).json()
    assert s["counts"]["images"] == 2 and s["usage"]["bytes"] > 0 and s["sync"]["configured"] is False
    page = (await client.get("/api/assets", params={"limit": 1})).json()
    assert page["total"] == 2 and len(page["items"]) == 1
    tree = (await client.get("/api/categories")).json()
    photo = next(n for n in tree if n["name"] == "Photography")
    assert photo["total"] == 1 and photo["covers"] == [b]
    only = (await client.get("/api/assets", params={"category_id": photo["id"]})).json()
    assert b in [i["id"] for i in only["items"]]
    thumb = await client.get(f"/api/assets/{a}/thumb")
    assert thumb.headers["content-type"] == "image/webp"
    file = await client.get(f"/api/assets/{a}/file")
    assert file.content[:3] == b"\xff\xd8\xff" and "sandbox" in file.headers["content-security-policy"]


async def test_edit_move_trash_restore(client, add, app):
    a = add(1)
    r = (await client.patch(f"/api/assets/{a}", json={"favourite": True, "note": "Nice light"})).json()
    assert r["favourite"] and r["note"] == "Nice light"
    vintage = app.library.categories.find("Vintage", app.library.categories.find("Illustrations"))
    await client.post("/api/assets/batch", json={"ids": [a], "action": "move", "category_id": vintage})
    path = app.library.resolve(app.library.get(a)["local_path"])
    assert path.parent.name == "Vintage" and path.exists()
    await client.post("/api/assets/batch", json={"ids": [a], "action": "trash"})
    assert not path.exists() and (await client.get("/api/assets")).json()["total"] == 0
    await client.post("/api/assets/batch", json={"ids": [a], "action": "restore"})
    assert path.exists()
    assert (await client.post("/api/assets/batch", json={"ids": [a], "action": "purge"})).json()["done"] == 0  # only trash can be purged


async def test_collections(client, add):
    a, b = add(1), add(2)
    plain = (await client.post("/api/collections", json={"name": "Brand"})).json()["id"]
    await client.post("/api/assets/batch", json={"ids": [a], "action": "collect", "collection_id": plain})
    smart = (await client.post("/api/collections", json={"name": "Loved", "rule": {"q": "", "filters": {"favourite": True}}})).json()["id"]
    await client.patch(f"/api/assets/{b}", json={"favourite": True})
    got = {c["name"]: c for c in (await client.get("/api/collections")).json()}
    assert got["Brand"]["count"] == 1 and got["Loved"]["count"] == 1 and got["Loved"]["covers"] == [b]
    assert [i["id"] for i in (await client.get("/api/assets", params={"collection_id": smart})).json()["items"]] == [b]
    assert (await client.post("/api/assets/batch", json={"ids": [a], "action": "collect", "collection_id": smart})).status_code == 400


async def test_upload_and_reference_search(client, add):
    a = add(1)
    r = await client.post("/api/import", files=[("files", ("my_photo.jpg", picture(7), "image/jpeg")), ("files", ("bad.jpg", b"<html>no", "image/jpeg"))])
    good, bad = r.json()
    assert good["new"] and good["asset"]["title"] == "my photo" and good["asset"]["github_sync_allowed"] is False and "error" in bad
    again = (await client.post("/api/import", files=[("files", ("x.jpg", picture(7), "image/jpeg"))])).json()[0]
    assert again["new"] is False and again["id"] == good["id"]
    found = (await client.post("/api/search/image", files={"file": ("q.jpg", picture(1), "image/jpeg")})).json()
    assert found["items"][0]["id"] == a and found["items"][0]["score"] > 0.99


async def test_other_websites_are_refused(client, add):
    add(1)
    evil = {"origin": "https://evil.example"}
    assert (await client.post("/api/jobs", json={"objective": "Collect cats"}, headers=evil)).status_code == 403
    assert (await client.get("/api/assets", headers={"sec-fetch-site": "cross-site"})).status_code == 403
    assert (await client.get("/api/state", headers={"host": "evil.example"})).status_code == 403
    assert (await client.get("/api/state", headers={"origin": "http://127.0.0.1:8765", "sec-fetch-site": "same-origin"})).status_code == 200


async def test_extension_needs_the_code(client):
    ext = {"origin": "chrome-extension://abcdefghijklmnop"}
    form = {"files": {"file": ("i.jpg", picture(9), "image/jpeg")}, "data": {"title": "Saved", "page_url": "javascript:alert(1)", "image_url": "https://x.org/i.jpg"}}
    assert (await client.post("/api/capture", headers=ext, **form)).status_code == 403
    ok = {**ext, "x-muse-token": extension_token()}
    r = (await client.post("/api/capture", headers=ok, **form)).json()
    assert r["new"] and r["asset"]["source_url"] is None and r["asset"]["license"] == "Unknown"
    assert (await client.get("/api/state", headers=ok)).status_code == 403  # the code opens two paths only


async def test_settings_and_credentials_stay_private(client):
    r = await client.patch("/api/settings", json={"limits": {"downloads_per_job": 3}})
    assert r.json()["settings"]["limits"]["downloads_per_job"] == 3 and r.json()["restart_needed"] is False
    assert (await client.patch("/api/settings", json={"limits": {"downloads_per_job": 99}})).status_code == 400
    assert (await client.patch("/api/settings", json={"github": {"remote_url": "ext::sh -c calc"}})).status_code == 400
    r = await client.put("/api/credentials/pexels_key", json={"value": "super-secret"})
    assert r.json()["pexels_key"] is True
    assert "super-secret" not in (await client.get("/api/settings")).text + (await client.get("/api/state")).text


async def test_errors_are_readable(client):
    assert (await client.get("/api/assets/nope")).status_code == 404
    assert "error" in (await client.post("/api/jobs/nope/resume")).json()
    assert (await client.get("/api/nothing")).status_code == 404
    assert (await client.get("/../config.json")).status_code in (200, 404, 503)


async def test_categories_can_be_changed(client, add, app):
    a = add(1)
    ill = app.library.categories.find("Illustrations")
    new = (await client.post("/api/categories", json={"name": "Zine Art", "parent_id": ill})).json()["id"]
    assert (app.library.root / "Illustrations" / "Zine-Art").is_dir()
    editorial = app.library.categories.find("Editorial", ill)
    await client.post(f"/api/categories/{editorial}/merge", params={"into": new})
    assert app.library.get(a)["local_path"].startswith("Illustrations/Zine-Art/")
    await client.patch(f"/api/categories/{new}", json={"name": "Zines"})
    assert app.library.get(a)["local_path"].startswith("Illustrations/Zines/")
    assert (await client.delete(f"/api/categories/{new}")).json()["moved"] == 1
    assert app.library.resolve(app.library.get(a)["local_path"]).exists()


def test_reads_images_in_many_formats(app, tmp_path):
    from PIL import Image

    from muse.acquire import validate

    src = Image.open(io.BytesIO(picture(3)))
    for fmt, ext in (("PNG", "png"), ("WEBP", "webp"), ("AVIF", "avif"), ("TIFF", "tif"), ("GIF", "gif"), ("JPEG", "jpg")):
        f = tmp_path / f"x.{ext}"
        src.save(f, fmt)
        assert validate(f, app.settings.quality).width == 1200, fmt
