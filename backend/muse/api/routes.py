"""HTTP routes. Each is a thin layer over the application container."""

from __future__ import annotations

import asyncio
import io
import json
import mimetypes
import os
import subprocess
import time
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from PIL import Image
from pydantic import BaseModel, Field

from .. import __version__, secrets
from ..agent.planner import make_plan
from ..ai.ollama import Ollama
from ..core import Muse
from ..db import loads
from ..library.store import iso
from ..licensing import UNKNOWN, normalise
from ..textutil import clean

router = APIRouter()
UPLOAD_LIMIT = 200 * 1024 * 1024


class NotFound(LookupError):
    pass


def _muse(request: Request) -> Muse:
    return request.app.state.muse


App = Annotated[Muse, Depends(_muse)]


def _need(value: Any, what: str) -> Any:
    if value is None or (isinstance(value, dict) and not value):
        raise NotFound(f"That {what} no longer exists")
    return value


# -- overview -------------------------------------------------------------------------------
@router.get("/ping")
def ping() -> dict:
    return {"app": "muse", "version": __version__}


@router.get("/state")
def state(app: App) -> dict:
    db = app.db
    count = lambda sql: db.scalar(sql) or 0  # noqa: E731
    return {
        "version": __version__, "library": str(app.library.root), "usage": app.library.usage(), "storage_problem": app.storage_problem(),
        "counts": {"images": count("SELECT COUNT(*) FROM assets WHERE trashed_at IS NULL"), "review": count("SELECT COUNT(*) FROM assets WHERE needs_review=1 AND trashed_at IS NULL"),
                   "favourites": count("SELECT COUNT(*) FROM assets WHERE favourite=1 AND trashed_at IS NULL"), "trash": count("SELECT COUNT(*) FROM assets WHERE trashed_at IS NOT NULL"),
                   "duplicates": count("SELECT COUNT(*) FROM duplicates"), "references": count("SELECT COUNT(*) FROM restricted_refs"),
                   "artists": count("SELECT COUNT(DISTINCT artist) FROM assets WHERE trashed_at IS NULL")},
        "jobs": [app.jobs.summary(r["id"]) for r in db.all("SELECT id FROM jobs WHERE status IN ('queued','running','paused') OR id IN "
                                                                 "(SELECT id FROM jobs ORDER BY created_at DESC LIMIT 3) ORDER BY created_at")],
        "model": {"installed": app.model.installed, "download": app.model_download}, "sync": app.sync.status(), "browser": app.browser.snapshot(),
        "source_names": {"import": "Added by you", "extension": "Browser extension", **{n: s.label for n, s in app.sources().items()}},
        "settings": app.settings.model_dump()}


@router.get("/events")
async def events(app: App) -> StreamingResponse:
    async def stream():
        yield "retry: 2000\n\n"
        async for e in app.events.listen():
            yield f"data: {json.dumps(e, default=str)}\n\n" if e else ": keep-alive\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/log")
def log(app: App, job_id: str | None = None, before: int | None = None, level: str | None = None, limit: int = Query(200, ge=1, le=1000)) -> list[dict]:
    where, args = ["1=1"], []
    for sql, value in (("job_id=?", job_id), ("id<?", before), ("level=?", level)):
        if value is not None:
            where.append(sql)
            args.append(value)
    rows = app.db.all(f"SELECT * FROM events WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", [*args, limit])
    return [{**r, "data": loads(r["data"], {})} for r in rows]


# -- images ----------------------------------------------------------------------------------
def _filters(category_id: int | None = None, collection_id: int | None = None, job_id: str | None = None, source: str | None = None, format: str | None = None,
             license: str | None = None, favourite: bool = False, needs_review: bool = False, unclassified: bool = False, trashed: bool = False,
             tags: Annotated[list[str] | None, Query()] = None, colors: Annotated[list[str] | None, Query()] = None) -> dict:
    return {k: v for k, v in locals().items() if v}


Filters = Annotated[dict, Depends(_filters)]


@router.get("/assets")
def list_assets(app: App, filters: Filters, sort: str = "newest", offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)) -> dict:
    if cid := filters.get("collection_id"):
        saved = _need(app.db.one("SELECT query FROM collections WHERE id=?", (cid,)), "collection")
        if rule := loads(saved["query"], None):  # a smart collection is evaluated every time it is opened
            rest = {k: v for k, v in filters.items() if k != "collection_id"} | (rule.get("filters") or {})
            if rule.get("q"):
                found = app.search.search(rule["q"], rest, limit=500)
                return {"total": found["total"], "items": found["items"][offset:offset + limit]}
            return app.search.browse(rest, sort=sort, offset=offset, limit=limit)
    return app.search.browse(filters, sort=sort, offset=offset, limit=limit)


@router.get("/assets/{asset_id}")
def get_asset(app: App, asset_id: str) -> dict:
    a = _need(app.library.get(asset_id), "image")
    return a | {"file": str(app.library.resolve(a["local_path"]))}


class AssetPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    artist: str | None = Field(None, max_length=200)
    note: str | None = Field(None, max_length=5000)
    favourite: bool | None = None
    category_id: int | None = None
    sync_override: bool | None = None


@router.patch("/assets/{asset_id}")
def patch_asset(app: App, asset_id: str, patch: AssetPatch) -> dict:
    _need(app.db.one("SELECT id FROM assets WHERE id=?", (asset_id,)), "image")
    given = patch.model_dump(exclude_unset=True)
    if "category_id" in given:
        app.library.assign([asset_id], given.pop("category_id"))
    if given:
        if "artist" in given:
            given["artist"] = given["artist"] or None
        app.db.update("assets", asset_id, **given, updated_at=time.time())
        app.library._index_text(asset_id)
        app.library._index_dirty = True
        app.library.write_sidecar(asset_id)
    app.events.push("asset", id=asset_id)
    return get_asset(app, asset_id)


class Batch(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=5000)
    action: Literal["favourite", "unfavourite", "move", "trash", "restore", "purge", "approve", "allow_sync", "deny_sync", "auto_sync", "reanalyse", "collect", "uncollect"]
    category_id: int | None = None
    collection_id: int | None = None


@router.post("/assets/batch")
async def batch(app: App, b: Batch) -> dict:
    lib, db, now = app.library, app.db, time.time()
    fields = {"favourite": {"favourite": 1}, "unfavourite": {"favourite": 0}, "approve": {"needs_review": 0, "review_reason": None},
              "allow_sync": {"sync_override": 1}, "deny_sync": {"sync_override": 0}, "auto_sync": {"sync_override": None}}

    def work() -> int:
        if b.action in fields:
            with db.transaction():
                for i in b.ids:
                    db.update("assets", i, **fields[b.action], updated_at=now)
            lib._index_dirty = True
            for i in b.ids:
                lib.write_sidecar(i)
        elif b.action == "move":
            if b.category_id is not None:
                lib.categories.get(b.category_id)
            lib.assign(b.ids, b.category_id)
        elif b.action in ("trash", "restore"):
            getattr(lib, b.action)(b.ids)
        elif b.action == "purge":
            return lib.purge(b.ids)
        elif b.action in ("collect", "uncollect"):
            col = _need(db.one("SELECT id, query FROM collections WHERE id=?", (b.collection_id,)), "collection")
            if col["query"]:
                raise ValueError("A smart collection fills itself; add images to an ordinary collection")
            with db.transaction():
                for i in b.ids:
                    if b.action == "collect":
                        db.execute("INSERT OR IGNORE INTO collection_assets VALUES (?,?,?)", (b.collection_id, i, now))
                    else:
                        db.execute("DELETE FROM collection_assets WHERE collection_id=? AND asset_id=?", (b.collection_id, i))
        return len(b.ids)

    if b.action == "reanalyse":
        for i in b.ids:
            async with app.vision:
                await asyncio.to_thread(lib.reanalyse, i, app.settings.ai.review_threshold)
        done = len(b.ids)
    else:
        done = await asyncio.to_thread(work)
    app.events.push("library", action=b.action, count=done)
    return {"done": done}


@router.get("/assets/{asset_id}/thumb")
def thumb(app: App, asset_id: str) -> FileResponse:
    row = _need(app.db.one("SELECT thumb_path FROM assets WHERE id=?", (asset_id,)), "image")
    path = app.library.resolve(row["thumb_path"])
    _need(path.exists() or None, "thumbnail")
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "private, max-age=604800"})


@router.get("/assets/{asset_id}/file")
def original(app: App, asset_id: str, download: bool = False) -> FileResponse:
    row = _need(app.db.one("SELECT local_path FROM assets WHERE id=?", (asset_id,)), "image")
    path = app.library.resolve(row["local_path"])
    if not path.exists():
        raise NotFound("The file is no longer in the library folder")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream", filename=path.name,
                        content_disposition_type="attachment" if download else "inline",
                        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"})


@router.get("/assets/{asset_id}/similar")
def similar(app: App, asset_id: str, limit: int = Query(24, ge=1, le=200)) -> list[dict]:
    vec = _need(app.library.index.vector(asset_id), "image")
    return app.search.similar(vec, exclude=asset_id, limit=limit)


@router.post("/assets/{asset_id}/show")
def show(app: App, asset_id: str, how: Literal["folder", "open"] = "folder") -> dict:
    row = _need(app.db.one("SELECT local_path FROM assets WHERE id=?", (asset_id,)), "image")
    path = app.library.resolve(row["local_path"])
    if not path.exists():
        raise NotFound("The file is no longer in the library folder")
    if os.name == "nt":
        if how == "folder":
            subprocess.Popen(f'explorer /select,"{path}"')  # explorer needs its own quoting; the path is ours
        else:
            os.startfile(path)  # noqa: S606
    else:
        import sys

        if sys.platform == "darwin":
            subprocess.Popen(["open", *(["-R"] if how == "folder" else []), str(path)])  # -R selects it in the Finder
        else:
            subprocess.Popen(["xdg-open", str(path.parent if how == "folder" else path)])
    return {"ok": True}


async def _receive(app: Muse, upload: UploadFile) -> Path:
    dest = app.library.incoming / f"upload-{time.time_ns()}.bin"
    size = 0
    with dest.open("wb") as fh:
        while chunk := await upload.read(1 << 20):
            size += len(chunk)
            if size > UPLOAD_LIMIT:
                fh.close()
                dest.unlink()
                raise ValueError("That file is larger than 200 MB")
            fh.write(chunk)
    return dest


async def _import(app: Muse, upload: UploadFile, *, title: str, artist: str | None, source: str, page_url: str | None, image_url: str | None, license_: str | None,
                  license_source: str | None) -> dict:
    file = await _receive(app, upload)
    try:
        async with app.vision:
            asset_id, new = await asyncio.to_thread(
                lambda: app.library.import_file(file, app.settings.quality, title=title, artist=artist or None, artist_url=None, source=source, source_url=page_url,
                                                image_url=image_url, license_=normalise(license_) if license_ else UNKNOWN, license_source=license_source,
                                                attribution=None, tags=[]))
    finally:
        file.unlink(missing_ok=True)
    asset = app.library.get(asset_id)
    app.events.log("import" if new else "duplicate", f"Added “{title}” to {asset['category']}" if new else f"“{title}” is already in the library", asset_id=asset_id)  # type: ignore[index]
    app.events.push("library", action="import", count=int(new))
    return {"id": asset_id, "new": new, "asset": asset}


@router.post("/import")
async def import_files(app: App, files: Annotated[list[UploadFile], File()]) -> list[dict]:
    out = []
    for f in files:
        name = clean(Path(f.filename or "Untitled").stem.replace("_", " "), 200) or "Untitled"
        try:
            out.append(await _import(app, f, title=name, artist=None, source="import", page_url=None, image_url=None, license_=None, license_source="Added by you"))
        except Exception as exc:
            out.append({"error": str(exc), "name": f.filename})
    return out


@router.post("/capture")
async def capture(app: App, file: Annotated[UploadFile, File()], page_url: Annotated[str, Form()] = "", image_url: Annotated[str, Form()] = "",
                  title: Annotated[str, Form()] = "", artist: Annotated[str, Form()] = "", license: Annotated[str, Form()] = "") -> dict:
    """An image the user saved by hand with the browser extension."""
    http = lambda u: u if u.startswith(("http://", "https://")) else None  # noqa: E731
    return await _import(app, file, title=clean(title, 200) or "Untitled", artist=clean(artist, 160), source="extension", page_url=http(page_url), image_url=http(image_url),
                         license_=clean(license, 200), license_source="Stated on the page" if license else None)


# -- search -----------------------------------------------------------------------------------
@router.get("/search")
def search(app: App, filters: Filters, q: str = Query(min_length=1, max_length=400), limit: int = Query(80, ge=1, le=300)) -> dict:
    return app.search.search(q, filters, limit=limit)


@router.post("/search/image")
async def search_image(app: App, file: Annotated[UploadFile, File()], limit: int = 60) -> dict:
    data = await file.read(60 * 1024 * 1024 + 1)
    if len(data) > 60 * 1024 * 1024:
        raise ValueError("Use an image under 60 MB")

    def work() -> list[dict]:
        try:
            with Image.open(io.BytesIO(data)) as im:
                im.draft("RGB", (1600, 1600))
                rgb = im.convert("RGB")
        except Exception:
            raise ValueError("That file is not an image Muse can read") from None
        return app.search.by_image(rgb, limit)

    items = await asyncio.to_thread(work)
    return {"total": len(items), "items": items, "understood": [{"kind": "reference", "value": file.filename or "your image"}]}


@router.get("/facets")
def facets(app: App, category_id: int | None = None) -> dict:
    where, args = app.search.filter_sql({"category_id": category_id} if category_id else {})
    out: dict[str, Any] = {}
    for r in app.db.all(f"SELECT t.kind, t.value, COUNT(*) AS n FROM asset_tags t JOIN assets a ON a.id=t.asset_id WHERE {where} AND t.kind NOT IN ('source','described') "
                        "GROUP BY t.kind, t.value ORDER BY n DESC", args):
        out.setdefault(r["kind"], []).append({"value": r["value"], "count": r["n"]})
    for key, col in (("source", "source_platform"), ("format", "format"), ("license", "license")):
        out[key] = [{"value": r["v"], "count": r["n"]} for r in app.db.all(
            f"SELECT a.{col} AS v, COUNT(*) AS n FROM assets a WHERE {where} GROUP BY a.{col} ORDER BY n DESC", args)]
    return out


# -- categories -------------------------------------------------------------------------------
@router.get("/categories")
def categories(app: App) -> list[dict]:
    tree = app.library.categories.tree()
    covers: dict[Any, list[str]] = {}
    # A folder's own images come first, then images that also fit it.
    for r in app.db.all("SELECT id, category_id, 0 AS also, favourite, quality FROM assets WHERE trashed_at IS NULL UNION ALL "
                        "SELECT a.id, ac.category_id, 1, a.favourite, a.quality FROM asset_categories ac JOIN assets a ON a.id=ac.asset_id "
                        "WHERE a.trashed_at IS NULL ORDER BY also, favourite DESC, quality DESC"):
        got = covers.setdefault(r["category_id"], [])
        if len(got) < 4:
            got.append(r["id"])
    for root in tree:
        root["covers"] = list(covers.get(root["id"], []))
        for c in root["children"]:
            c["covers"] = covers.get(c["id"], [])
        for i in range(4):  # a parent shows a little of each child
            root["covers"] += [c["covers"][i] for c in root["children"] if len(c["covers"]) > i]
        root["covers"] = root["covers"][:4]
    return tree


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    parent_id: int | None = None


class CategoryPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=60)
    parent_id: int | None = None


@router.post("/categories")
def create_category(app: App, c: CategoryIn) -> dict:
    cid = app.library.categories.create(c.name, c.parent_id)
    app.library.categories_changed()
    app.library.folder(cid).mkdir(parents=True, exist_ok=True)
    app.events.push("library", action="category")
    return {"id": cid}


@router.patch("/categories/{category_id}")
def patch_category(app: App, category_id: int, c: CategoryPatch) -> dict:
    cats, given = app.library.categories, c.model_dump(exclude_unset=True)
    if "parent_id" in given:
        cats.move(app.library, category_id, given["parent_id"])
    if given.get("name"):
        cats.rename(app.library, category_id, given["name"])
    app.events.push("library", action="category")
    return {"id": category_id}


@router.post("/categories/{category_id}/merge")
def merge_category(app: App, category_id: int, into: int) -> dict:
    app.library.categories.merge(app.library, category_id, into)
    app.events.push("library", action="category")
    return {"id": into}


@router.delete("/categories/{category_id}")
def delete_category(app: App, category_id: int) -> dict:
    moved = app.library.categories.delete(app.library, category_id)
    app.events.push("library", action="category")
    return {"moved": moved}


# -- collections ------------------------------------------------------------------------------
class Rule(BaseModel):
    q: str = ""
    filters: dict[str, Any] = {}


class CollectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str | None = Field(None, max_length=500)
    rule: Rule | None = None


@router.get("/collections")
def collections(app: App) -> list[dict]:
    out = []
    for c in app.db.all("SELECT * FROM collections ORDER BY name COLLATE NOCASE"):
        rule = loads(c["query"], None)
        if rule:
            found = app.search.search(rule["q"], rule.get("filters"), limit=500) if rule.get("q") else app.search.browse(rule.get("filters") or {}, limit=4)
            total, covers = found["total"], [i["id"] for i in found["items"][:4]]
        else:
            covers = [r["asset_id"] for r in app.db.all("SELECT ca.asset_id FROM collection_assets ca JOIN assets a ON a.id=ca.asset_id WHERE ca.collection_id=? AND "
                                                       "a.trashed_at IS NULL ORDER BY ca.added_at DESC LIMIT 4", (c["id"],))]
            total = app.db.scalar("SELECT COUNT(*) FROM collection_assets ca JOIN assets a ON a.id=ca.asset_id WHERE ca.collection_id=? AND a.trashed_at IS NULL", (c["id"],))
        out.append({"id": c["id"], "name": c["name"], "description": c["description"], "rule": rule, "count": total, "covers": covers, "created_at": iso(c["created_at"])})
    return out


@router.post("/collections")
def create_collection(app: App, c: CollectionIn) -> dict:
    cid = app.db.insert("collections", name=c.name.strip(), description=c.description, query=c.rule.model_dump_json() if c.rule else None, created_at=time.time())
    app.events.push("library", action="collection")
    return {"id": cid}


@router.patch("/collections/{collection_id}")
def patch_collection(app: App, collection_id: int, c: CollectionIn) -> dict:
    app.db.update("collections", collection_id, name=c.name.strip(), description=c.description, **({"query": c.rule.model_dump_json()} if c.rule else {}))
    app.events.push("library", action="collection")
    return {"id": collection_id}


@router.delete("/collections/{collection_id}")
def delete_collection(app: App, collection_id: int) -> dict:
    app.db.execute("DELETE FROM collections WHERE id=?", (collection_id,))
    app.events.push("library", action="collection")
    return {"ok": True}


# -- research ---------------------------------------------------------------------------------
class JobIn(BaseModel):
    objective: str = Field(min_length=3, max_length=500)
    target: int | None = Field(None, ge=1, le=5000)
    max_minutes: int | None = Field(None, ge=1, le=1440)
    sources: list[str] | None = None
    downloads: int | None = Field(None, ge=1, le=12)
    min_relevance: float | None = Field(None, ge=0, le=1)
    repeat_minutes: int | None = Field(None, ge=15)


@router.post("/plan")
async def plan(app: App, j: JobIn) -> dict:
    """What Muse would do, without starting."""
    ready = [n for n, s in app.sources().items() if s.availability()[0] and (not j.sources or n in j.sources)]
    p = make_plan(j.objective, app.library.categories.nodes(), ready, app.settings.limits.default_target, j.target)
    return p.to_dict() | {"target": p.target}


@router.get("/jobs")
def jobs(app: App, limit: int = 200) -> list[dict]:
    return app.jobs.all(limit)


@router.post("/jobs")
async def create_job(app: App, j: JobIn) -> dict:
    options = {k: v for k, v in j.model_dump(include={"max_minutes", "sources", "downloads", "min_relevance"}).items() if v}
    return app.jobs.create(j.objective, target=j.target, options=options, repeat_minutes=j.repeat_minutes)


@router.get("/jobs/{job_id}")
def get_job(app: App, job_id: str) -> dict:
    out = _need(app.jobs.summary(job_id), "job")
    row = app.db.one("SELECT plan, report FROM jobs WHERE id=?", (job_id,)) or {}
    return out | {"plan": loads(row.get("plan"), None), "report": loads(row.get("report"), None),
                  "queries": app.db.all("SELECT source, query, origin, status, pages, projects, discovered, seen, accepted FROM job_queries WHERE job_id=? "
                                        "ORDER BY pages=0, accepted DESC, id", (job_id,))}


@router.post("/jobs/{job_id}/{action}")
async def job_action(app: App, job_id: str, action: Literal["pause", "resume", "stop", "cancel"]) -> dict:
    getattr(app.jobs, action)(job_id)
    return app.jobs.summary(job_id)


@router.delete("/jobs/{job_id}")
async def delete_job(app: App, job_id: str) -> dict:
    app.jobs.delete(job_id)
    return {"ok": True}


@router.get("/queue")
def queue(app: App, job_id: str | None = None, status: str | None = None, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)) -> dict:
    where, args = ["1=1"], []
    if job_id:
        where.append("c.job_id=?")
        args.append(job_id)
    totals = {r["status"]: r["n"] for r in app.db.all(f"SELECT c.status, COUNT(*) AS n FROM candidates c WHERE {' AND '.join(where)} GROUP BY c.status", args)}
    if status == "active":
        where.append("c.status IN ('downloading','validating','analysing')")
    elif status:
        where.append("c.status=?")
        args.append(status)
    rows = app.db.all("SELECT c.id, c.job_id, c.source, c.title, c.artist, c.page_url, c.license, c.status, c.reason, c.attempts, c.bytes, c.asset_id, c.width, c.height, "
                      f"c.updated_at, j.objective FROM candidates c JOIN jobs j ON j.id=c.job_id WHERE {' AND '.join(where)} "
                      "ORDER BY c.status IN ('downloading','validating','analysing') DESC, c.updated_at DESC, c.id LIMIT ? OFFSET ?", [*args, limit, offset])
    return {"totals": totals, "items": [{**r, "updated_at": iso(r["updated_at"])} for r in rows]}


@router.post("/queue/retry")
async def retry_failed(app: App, job_id: str) -> dict:
    n = app.db.execute("UPDATE candidates SET status='queued', reason=NULL, attempts=0 WHERE job_id=? AND status='failed'", (job_id,)).rowcount
    if n and job_id not in app.jobs.live:
        app.jobs.resume(job_id)
    return {"retrying": n}


@router.get("/references")
def references(app: App, job_id: str | None = None, limit: int = Query(200, ge=1, le=1000)) -> list[dict]:
    where, args = ("WHERE job_id=?", [job_id]) if job_id else ("", [])
    return app.db.all(f"SELECT id, job_id, source, page_url, title, artist, artist_url, license, reason FROM restricted_refs {where} ORDER BY id DESC LIMIT ?", [*args, limit])


@router.get("/schedules")
def schedules(app: App) -> list[dict]:
    return [{**s, "options": loads(s["options"], {}), "next_run": iso(s["next_run"]), "enabled": bool(s["enabled"])} for s in app.db.all("SELECT * FROM schedules ORDER BY id DESC")]


class SchedulePatch(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(None, ge=15)


@router.patch("/schedules/{schedule_id}")
def patch_schedule(app: App, schedule_id: int, s: SchedulePatch) -> dict:
    given = s.model_dump(exclude_none=True)
    if given:
        if given.get("interval_minutes"):
            given["next_run"] = time.time() + given["interval_minutes"] * 60
        app.db.update("schedules", schedule_id, **given)
    return {"ok": True}


@router.delete("/schedules/{schedule_id}")
def delete_schedule(app: App, schedule_id: int) -> dict:
    app.db.execute("DELETE FROM schedules WHERE id=?", (schedule_id,))
    return {"ok": True}


# -- duplicates --------------------------------------------------------------------------------
@router.get("/duplicates")
def duplicates(app: App, limit: int = Query(200, ge=1, le=1000)) -> dict:
    """Copies that were not saved, newest first."""
    rows = app.db.all("SELECT d.*, a.title AS kept_title FROM duplicates d JOIN assets a ON a.id=d.asset_id ORDER BY d.id DESC LIMIT ?", (limit,))
    kinds = {r["kind"]: r["n"] for r in app.db.all("SELECT kind, COUNT(*) AS n FROM duplicates GROUP BY kind")}
    return {"kinds": kinds, "items": [{**r, "created_at": iso(r["created_at"])} for r in rows]}


@router.get("/duplicates/similar")
def lookalikes(app: App, threshold: float = Query(0.93, ge=0.8, le=1)) -> list[dict]:
    """Pairs inside the library that look alike, so the user can decide."""
    live = {r["id"] for r in app.db.all("SELECT id FROM assets WHERE trashed_at IS NULL")}
    pairs = [(a, b, s) for a, b, s in app.library.index.similar_groups(threshold) if a in live and b in live][:100]
    found = {a["id"]: a for a in app.library.assets(list({i for p in pairs for i in p[:2]}))}
    return [{"a": found[a], "b": found[b], "similarity": round(s, 4)} for a, b, s in pairs]


# -- browser ------------------------------------------------------------------------------------
@router.get("/browser")
def browser(app: App) -> dict:
    return app.browser.snapshot()


@router.get("/browser/frame/{page_id}")
def frame(app: App, page_id: int) -> Response:
    data = app.browser.frame(page_id)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"}) if data else Response(status_code=204)


class Login(BaseModel):
    url: str = Field(pattern=r"^https?://")


@router.post("/browser/login")
async def login(app: App, body: Login) -> dict:
    try:
        await app.browser.open_login(body.url)
    except RuntimeError as exc:
        raise ValueError(str(exc)) from exc
    return {"ok": True}


# -- github ---------------------------------------------------------------------------------------
class Token(BaseModel):
    token: str = Field(min_length=10, max_length=400)


class RepoIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


@router.get("/github")
def github(app: App) -> dict:
    return app.sync.status() | {"history": app.sync.history(60)}


@router.get("/github/account")
async def github_account(app: App) -> dict:
    return await app.sync.api().user()


@router.post("/github/connect")
async def github_connect(app: App, body: Token) -> dict:
    return await app.sync.connect(body.token)


@router.delete("/github/connect")
async def github_disconnect(app: App) -> dict:
    await app.sync.disconnect()
    return {"ok": True}


@router.post("/github/device")
async def github_device(app: App) -> dict:
    return await app.sync.device_begin()


@router.post("/github/device/check")
async def github_device_check(app: App) -> dict:
    return {"user": await app.sync.device_check()}


@router.get("/github/repositories")
async def github_repositories(app: App) -> list[dict]:
    return await app.sync.api().repositories()


@router.post("/github/repositories")
async def github_create(app: App, body: RepoIn) -> dict:
    repo = await app.sync.api().create(body.name)
    app.store.update({"github": {"repository": repo["full_name"], "remote_url": "", "branch": repo["default_branch"]}})
    app.events.log("sync", f"Created the private repository {repo['full_name']}")
    return repo


@router.post("/github/sync")
async def github_sync(app: App, keep: Literal["mine", "remote"] | None = None) -> dict:
    app.spawn(app.sync.run(keep))
    await asyncio.sleep(0.05)
    return app.sync.status()


# -- settings ---------------------------------------------------------------------------------------
@router.get("/settings")
def get_settings(app: App) -> dict:
    from ..config import command, extension_folder
    from .server import extension_token

    return {"settings": app.settings.model_dump(), "credentials": secrets.status(), "extension_token": extension_token(),
            "extension_folder": str(extension_folder() or ""), "assistant": command("mcp")}


@router.patch("/settings")
def patch_settings(app: App, patch: dict[str, Any]) -> dict:
    before = app.settings.library_path
    if "library_path" in patch and not Path(str(patch["library_path"])).is_absolute():
        raise ValueError("Enter the full path of the library folder")
    if (patch.get("custom_sites") or []) and len({s.get("id") for s in patch["custom_sites"]}) != len(patch["custom_sites"]):
        raise ValueError("Each website needs its own id")
    settings = app.store.update(patch)
    app.events.push("settings")
    return {"settings": settings.model_dump(), "restart_needed": settings.library_path != before}


class Credential(BaseModel):
    value: str = Field(min_length=4, max_length=500)


@router.put("/credentials/{name}")
def put_credential(name: str, body: Credential) -> dict:
    if name not in secrets.KNOWN:
        raise NotFound("Unknown credential")
    secrets.set(name, body.value)
    return secrets.status()


@router.delete("/credentials/{name}")
def delete_credential(name: str) -> dict:
    if name not in secrets.KNOWN:
        raise NotFound("Unknown credential")
    secrets.delete(name)
    return secrets.status()


@router.get("/sources")
async def sources(app: App) -> list[dict]:
    hosts = {"openverse": "api.openverse.org"}
    out = []
    for name, s in app.sources().items():
        ready, why = s.availability()
        wait = app.net.resting.remaining(hosts.get(name, ""))
        out.append({"name": name, "label": s.label, "homepage": s.homepage, "kind": s.kind, "policy": s.policy, "needs_key": s.needs_key, "ready": ready, "status": why,
                    "mode": s.config.mode, "enabled": s.config.enabled, "resting_s": round(wait), "custom": name not in app.settings.sources,
                    "images": app.db.scalar("SELECT COUNT(*) FROM assets WHERE source_platform=? AND trashed_at IS NULL", (name,))})
    return out


@router.post("/model/download")
async def model_download(app: App) -> dict:
    if not app.model.installed:
        app.spawn(app.download_model())
    return {"ok": True}


@router.get("/ollama")
async def ollama(app: App) -> dict:
    return await Ollama(app.settings.ai.ollama_url, app.settings.ai.ollama_model).status()
