"""The image library on disk.

One canonical file per image, in the folder of its primary category.  Other
fitting categories are recorded as metadata.  Files are moved into place and
rows written together, so an interruption leaves either a complete asset or
nothing.  Every asset also has a JSON sidecar in ``Metadata/`` and the whole
library is summarised in ``Library-Index.json``.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from ..acquire.dedupe import DuplicateIndex
from ..acquire.validate import ValidImage, validate
from ..ai.analyzer import Analysis, Analyzer
from ..config import QualitySettings
from ..db import Database, loads
from ..licensing import License
from ..textutil import slugify
from .categories import Categories

THUMB_EDGE = 720


class Library:
    def __init__(self, root: Path, db: Database, analyzer: Analyzer):
        self.root, self.db, self.analyzer = root, db, analyzer
        self.lock = threading.RLock()
        for d in ("Metadata", "Thumbnails", ".incoming", ".trash"):
            (root / d).mkdir(parents=True, exist_ok=True)
        self.categories = Categories(db)
        self.index = DuplicateIndex(db)
        self._index_dirty = True
        self.categories_changed()

    @property
    def incoming(self) -> Path:
        return self.root / ".incoming"

    def categories_changed(self) -> None:
        self.analyzer.set_categories(self.categories.nodes())
        self._index_dirty = True

    def resolve(self, relative: str) -> Path:
        """Absolute path for a stored relative path, refusing anything outside the library."""
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError("Path is outside the library")
        return path

    def folder(self, category_id: int | None) -> Path:
        return self.root.joinpath(*self.categories.path(category_id))

    # -- adding ---------------------------------------------------------------------
    def add(self, file: Path, valid: ValidImage, analysis: Analysis, *, sha256: str, phash: str, dhash: str, title: str,
            artist: str | None, artist_url: str | None, source: str, source_url: str | None, image_url: str | None,
            license_: License, license_source: str | None, attribution: str | None, tags: list[str], relevance: float | None,
            job_id: str | None, query: str | None, candidate_id: int | None = None) -> str:
        asset_id = secrets.token_hex(8)
        now = time.time()
        thumb_rel = f"Thumbnails/{asset_id}.webp"
        thumb = self.root / thumb_rel
        small = valid.preview.copy()
        small.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.Resampling.LANCZOS)
        small.save(thumb, "WEBP", quality=80, method=4)
        with self.lock:
            dest = self._destination(analysis.category_id, title, asset_id, valid.ext)
            shutil.move(file, dest)
            try:
                with self.db.transaction():
                    m = analysis.measured
                    self.db.insert(
                        "assets", id=asset_id, title=title or "Untitled", artist=artist, artist_url=artist_url, source_platform=source,
                        source_url=source_url, image_url=image_url, category_id=analysis.category_id, description=analysis.description,
                        description_source="vision", attributes=json.dumps({**m, "metrics": valid.metrics, "frames": valid.frames,
                                                                            "watermark": analysis.watermark}),
                        license=license_.name, license_url=license_.url or None, license_source=license_source, attribution=attribution,
                        github_sync_allowed=int(license_.redistributable), local_path=dest.relative_to(self.root).as_posix(),
                        thumb_path=thumb_rel, sha256=sha256, phash=phash, dhash=dhash, width=valid.width, height=valid.height,
                        format=valid.format, file_size=dest.stat().st_size, quality=valid.quality, relevance=relevance,
                        classification_confidence=analysis.confidence, needs_review=int(bool(analysis.review_reason)),
                        review_reason=analysis.review_reason, job_id=job_id, query=query, collected_at=now, updated_at=now)
                    self._write_analysis(asset_id, analysis)
                    self.db.many("INSERT OR IGNORE INTO asset_tags(asset_id, kind, value, score, origin) VALUES (?, 'source', ?, NULL, 'source')",
                                 [(asset_id, t) for t in dict.fromkeys(tags) if t][:30])
                    self.db.insert("embeddings", asset_id=asset_id, model=self.analyzer.model.name, vec=analysis.vector.astype(np.float32).tobytes())
                    self._index_text(asset_id)
                    if candidate_id is not None:  # counted in the same step, so a job's figures always match its images
                        self.db.update("candidates", candidate_id, status="stored", reason=None, asset_id=asset_id, updated_at=now)
            except BaseException:
                dest.unlink(missing_ok=True)
                thumb.unlink(missing_ok=True)
                raise
            self.index.add(asset_id, sha256, phash, dhash, analysis.vector)
            self._index_dirty = True
        self.write_sidecar(asset_id)
        return asset_id

    def _write_analysis(self, asset_id: str, a: Analysis) -> None:
        self.db.execute("DELETE FROM asset_tags WHERE asset_id=? AND origin IN ('vision','measured')", (asset_id,))
        self.db.many("INSERT OR IGNORE INTO asset_tags(asset_id, kind, value, score, origin) VALUES (?,?,?,?,?)",
                     [(asset_id, t.kind, t.value, t.score, t.origin) for t in a.tags])
        self.db.execute("DELETE FROM asset_colors WHERE asset_id=?", (asset_id,))
        self.db.many("INSERT INTO asset_colors VALUES (?,?,?,?,?,?,?)",
                     [(asset_id, i, c.hex, c.share, *c.lab) for i, c in enumerate(a.colours)])
        self.db.execute("DELETE FROM asset_categories WHERE asset_id=? AND origin='vision'", (asset_id,))
        self.db.many("INSERT OR IGNORE INTO asset_categories(asset_id, category_id, score) VALUES (?,?,?)",
                     [(asset_id, cid, score) for cid, score in a.alternatives])

    def _index_text(self, asset_id: str) -> None:
        row = self.db.one("SELECT title, artist, description, category_id FROM assets WHERE id=?", (asset_id,))
        if not row:
            return
        tags = " ".join(r["value"] for r in self.db.all("SELECT value FROM asset_tags WHERE asset_id=?", (asset_id,)))
        tags += " " + " ".join(self.categories.path(row["category_id"])).replace("-", " ")
        self.db.execute("DELETE FROM assets_fts WHERE asset_id=?", (asset_id,))
        self.db.execute("INSERT INTO assets_fts(asset_id, title, artist, description, tags) VALUES (?,?,?,?,?)",
                        (asset_id, row["title"], row["artist"] or "", row["description"] or "", tags))

    def _destination(self, category_id: int | None, title: str, asset_id: str, ext: str) -> Path:
        folder = self.folder(category_id)
        folder.mkdir(parents=True, exist_ok=True)
        # Windows limits whole paths to 260 characters unless configured otherwise.
        room = max(8, min(60, 235 - len(str(folder)) - len(ext)))
        return folder / f"{slugify(title, room) or 'untitled'}-{asset_id[:6]}.{ext}"

    def import_file(self, file: Path, quality: QualitySettings, *, title: str, **details: Any) -> tuple[str, bool]:
        """Add a file the user supplied (extension, drag and drop). Returns (id, is_new)."""
        import hashlib

        from ..acquire.dedupe import hashes

        with file.open("rb") as fh:
            sha = hashlib.file_digest(fh, "sha256").hexdigest()
        if hit := self.index.exact(sha):
            file.unlink(missing_ok=True)
            return hit.asset_id, False
        valid = validate(file, quality, allow_small=True)
        ph, dh = hashes(valid.preview)
        analysis = self.analyzer.analyse(valid.preview, text=title.lower(), frames=valid.frames)
        return self.add(file, valid, analysis, sha256=sha, phash=ph, dhash=dh, title=title, relevance=None, job_id=None, query=None,
                        **details), True

    # -- organising -------------------------------------------------------------------
    def assign(self, asset_ids: list[str], category_id: int | None, *, lock: bool = True) -> None:
        """Move images to a category. ``lock`` marks it as the user's own decision."""
        with self.lock:
            for asset_id in asset_ids:
                fields: dict[str, Any] = {"category_id": category_id, "updated_at": time.time()}
                if lock:
                    fields.update(category_locked=1, needs_review=0, review_reason=None)
                self.db.update("assets", asset_id, **fields)
                if category_id is not None:
                    self.db.execute("DELETE FROM asset_categories WHERE asset_id=? AND category_id=?", (asset_id, category_id))
            self.refile(asset_ids)

    def refile(self, asset_ids: list[str]) -> None:
        """Bring file locations in line with the category tree."""
        emptied: set[Path] = set()
        with self.lock:
            for asset_id in asset_ids:
                row = self.db.one("SELECT local_path, category_id, title, trashed_at FROM assets WHERE id=?", (asset_id,))
                if not row or row["trashed_at"]:
                    continue
                source = self.resolve(row["local_path"])
                folder = self.folder(row["category_id"])
                if source.parent != folder.resolve() and source.exists():
                    folder.mkdir(parents=True, exist_ok=True)
                    dest = folder / source.name
                    if dest.exists():
                        dest = folder / f"{source.stem}-{asset_id[-4:]}{source.suffix}"
                    os.replace(source, dest)
                    try:
                        self.db.update("assets", asset_id, local_path=dest.relative_to(self.root).as_posix())
                    except BaseException:
                        os.replace(dest, source)
                        raise
                    emptied.add(source.parent)
                self._index_text(asset_id)
                self.write_sidecar(asset_id)
            for folder in emptied:
                self._prune(folder)
            self._index_dirty = True

    def _prune(self, folder: Path) -> None:
        """Remove folders that Muse emptied, never one that still holds anything."""
        root = self.root.resolve()
        folder = folder.resolve()
        while folder != root and folder.is_relative_to(root):
            try:
                folder.rmdir()
            except OSError:
                return
            folder = folder.parent

    def reanalyse(self, asset_id: str, review_threshold: float) -> None:
        row = self.db.one("SELECT * FROM assets WHERE id=?", (asset_id,))
        if not row:
            return
        valid = validate(self.resolve(row["local_path"]), QualitySettings(), allow_small=True)
        tags = [r["value"] for r in self.db.all("SELECT value FROM asset_tags WHERE asset_id=? AND kind='source'", (asset_id,))]
        a = self.analyzer.analyse(valid.preview, vector=self.index.vector(asset_id), text=" ".join([row["title"], *tags]).lower(),
                                  frames=valid.frames, review_threshold=review_threshold)
        with self.db.transaction():
            fields: dict[str, Any] = {"classification_confidence": a.confidence, "updated_at": time.time()}
            if not row["enriched"]:
                fields["description"] = a.description
            if not row["category_locked"]:
                fields.update(category_id=a.category_id, needs_review=int(bool(a.review_reason)), review_reason=a.review_reason)
            self.db.update("assets", asset_id, **fields)
            self._write_analysis(asset_id, a)
        self.refile([asset_id])

    # -- removing ---------------------------------------------------------------------
    def trash(self, asset_ids: list[str]) -> None:
        """Move files to the library's own .trash folder. Reversible with restore()."""
        with self.lock:
            for asset_id in asset_ids:
                row = self.db.one("SELECT local_path, trashed_at FROM assets WHERE id=?", (asset_id,))
                if not row or row["trashed_at"]:
                    continue
                source = self.resolve(row["local_path"])
                dest = self.root / ".trash" / source.name
                if source.exists():
                    os.replace(source, dest)
                    self._prune(source.parent)
                self.db.update("assets", asset_id, trashed_at=time.time(), local_path=dest.relative_to(self.root).as_posix())
                (self.root / "Metadata" / f"{asset_id}.json").unlink(missing_ok=True)
            self._index_dirty = True

    def restore(self, asset_ids: list[str]) -> None:
        with self.lock:
            for asset_id in asset_ids:
                self.db.update("assets", asset_id, trashed_at=None)
            self.refile(asset_ids)

    def purge(self, asset_ids: list[str]) -> int:
        """Permanently delete images that are already in the trash."""
        done = 0
        with self.lock:
            for asset_id in asset_ids:
                row = self.db.one("SELECT local_path, thumb_path FROM assets WHERE id=? AND trashed_at IS NOT NULL", (asset_id,))
                if not row:
                    continue
                self.resolve(row["local_path"]).unlink(missing_ok=True)
                if row["thumb_path"]:
                    self.resolve(row["thumb_path"]).unlink(missing_ok=True)
                self.db.execute("DELETE FROM assets_fts WHERE asset_id=?", (asset_id,))
                self.db.execute("DELETE FROM assets WHERE id=?", (asset_id,))
                done += 1
            self.index.reload()
            self._index_dirty = True
        return done

    # -- reading ----------------------------------------------------------------------
    def assets(self, ids: list[str], *, full: bool = False) -> list[dict]:
        """Asset records in the order given."""
        if not ids:
            return []
        found: dict[str, dict] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            for r in self.db.all(f"SELECT * FROM assets WHERE id IN ({marks})", chunk):
                found[r["id"]] = r
            for r in found.values():
                r.setdefault("colors", [])
                r.setdefault("tags", {})
            for c in self.db.all(f"SELECT asset_id, hex, share FROM asset_colors WHERE asset_id IN ({marks}) ORDER BY position", chunk):
                found[c["asset_id"]]["colors"].append({"hex": c["hex"], "share": c["share"]})
            for t in self.db.all(f"SELECT asset_id, kind, value FROM asset_tags WHERE asset_id IN ({marks}) ORDER BY score DESC", chunk):
                found[t["asset_id"]]["tags"].setdefault(t["kind"], []).append(t["value"])
        return [self._public(found[i], full) for i in ids if i in found]

    def _public(self, r: dict, full: bool) -> dict:
        path = self.categories.path(r["category_id"])
        attrs = loads(r["attributes"], {})
        tags = r["tags"]
        out = {
            "id": r["id"], "title": r["title"], "artist": r["artist"], "artist_url": r["artist_url"],
            "source_platform": r["source_platform"], "source_url": r["source_url"],
            "category": path[0], "subcategory": path[1] if len(path) > 1 else None, "category_id": r["category_id"],
            "styles": tags.get("style", []), "colors": [c["hex"] for c in r["colors"]], "description": r["description"],
            "composition": attrs.get("composition"), "texture": (tags.get("texture") or [None])[0], "mood": (tags.get("mood") or [None])[0],
            "width": r["width"], "height": r["height"], "format": r["format"], "file_size": r["file_size"],
            "license": r["license"], "license_url": r["license_url"], "license_source": r["license_source"],
            "github_sync_allowed": self.sync_allowed(r), "local_path": r["local_path"], "sha256": r["sha256"],
            "classification_confidence": r["classification_confidence"], "needs_review": bool(r["needs_review"]),
            "review_reason": r["review_reason"], "favourite": bool(r["favourite"]), "relevance": r["relevance"], "quality": r["quality"],
            "job_id": r["job_id"], "trashed": bool(r["trashed_at"]), "collected_at": iso(r["collected_at"]),
        }
        if full:
            others = self.db.all("SELECT category_id AS id, score FROM asset_categories WHERE asset_id=? ORDER BY score DESC", (r["id"],))
            out |= {"image_url": r["image_url"], "attribution": r["attribution"], "description_source": r["description_source"],
                    "tags": tags, "palette": r["colors"], "measurements": attrs, "note": r["note"], "query": r["query"],
                    "sync_override": None if r["sync_override"] is None else bool(r["sync_override"]),
                    "also_in": [{"id": o["id"], "path": "/".join(self.categories.path(o["id"])), "score": o["score"]} for o in others],
                    "collections": self.db.all("SELECT c.id, c.name FROM collections c JOIN collection_assets ca ON ca.collection_id=c.id "
                                               "WHERE ca.asset_id=?", (r["id"],))}
        return out

    @staticmethod
    def sync_allowed(row: dict) -> bool:
        """The user's explicit choice wins; otherwise the licence decides."""
        return bool(row["github_sync_allowed"] if row["sync_override"] is None else row["sync_override"])

    def get(self, asset_id: str) -> dict | None:
        return next(iter(self.assets([asset_id], full=True)), None)

    # -- portable exports ---------------------------------------------------------------
    def write_sidecar(self, asset_id: str) -> None:
        record = self.get(asset_id)
        if record and not record["trashed"]:
            _write_json(self.root / "Metadata" / f"{asset_id}.json", record)

    def write_index(self, force: bool = False) -> bool:
        """Rewrite Library-Index.json if anything changed since the last time."""
        with self.lock:
            if not (self._index_dirty or force):
                return False
            self._index_dirty = False
            ids = [r["id"] for r in self.db.all("SELECT id FROM assets WHERE trashed_at IS NULL ORDER BY collected_at")]
            tree = [{"name": n["name"], "images": n["total"], "subcategories": [{"name": c["name"], "images": c["count"]}
                                                                             for c in n["children"] if c["count"]]}
                    for n in self.categories.tree() if n["total"]]
            _write_json(self.root / "Library-Index.json", {"generator": "Muse", "generated_at": iso(time.time()), "images": len(ids),
                                                           "categories": tree, "assets": self.assets(ids)})
            return True

    def usage(self) -> dict:
        row = self.db.one("SELECT COUNT(*) AS images, COALESCE(SUM(file_size),0) AS bytes FROM assets WHERE trashed_at IS NULL") or {}
        disk = shutil.disk_usage(self.root)
        return {**row, "free_bytes": disk.free, "total_bytes": disk.total}

    # -- repair ---------------------------------------------------------------------------
    def reconcile(self) -> dict:
        """After an unexpected exit: note files that vanished and clear stale partials."""
        missing = [r["id"] for r in self.db.all("SELECT id, local_path FROM assets WHERE trashed_at IS NULL")
                   if not self.resolve(r["local_path"]).exists()]
        stale = 0
        week = time.time() - 7 * 86400
        for f in self.incoming.iterdir():
            if f.is_file() and (f.suffix == ".bin" or f.stat().st_mtime < week):
                f.unlink(missing_ok=True)
                stale += 1
        return {"missing": missing, "cleared_partials": stale}


def iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds") if ts else None


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, path)
