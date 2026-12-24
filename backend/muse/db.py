"""SQLite storage. One connection, WAL mode, guarded by a re-entrant lock."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL,
  parent_id INTEGER REFERENCES categories(id) ON DELETE CASCADE,
  prompts TEXT NOT NULL DEFAULT '[]', terms TEXT NOT NULL DEFAULT '[]',
  origin TEXT NOT NULL DEFAULT 'seed', created_at REAL NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS ux_category_slug ON categories(COALESCE(parent_id,0), slug);

CREATE TABLE IF NOT EXISTS assets(
  id TEXT PRIMARY KEY, title TEXT NOT NULL, artist TEXT, artist_url TEXT,
  source_platform TEXT NOT NULL, source_url TEXT, image_url TEXT,
  category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  description TEXT, description_source TEXT, attributes TEXT NOT NULL DEFAULT '{}',
  license TEXT NOT NULL DEFAULT 'Unknown', license_url TEXT, license_source TEXT, attribution TEXT,
  github_sync_allowed INTEGER NOT NULL DEFAULT 0, sync_override INTEGER,
  local_path TEXT NOT NULL, thumb_path TEXT,
  sha256 TEXT NOT NULL UNIQUE, phash TEXT, dhash TEXT,
  width INTEGER NOT NULL, height INTEGER NOT NULL, format TEXT NOT NULL, file_size INTEGER NOT NULL,
  quality REAL, relevance REAL, classification_confidence REAL,
  needs_review INTEGER NOT NULL DEFAULT 0, review_reason TEXT,
  favourite INTEGER NOT NULL DEFAULT 0, note TEXT,
  category_locked INTEGER NOT NULL DEFAULT 0, enriched INTEGER NOT NULL DEFAULT 0,
  job_id TEXT, query TEXT, collected_at REAL NOT NULL, updated_at REAL NOT NULL,
  trashed_at REAL);
CREATE INDEX IF NOT EXISTS ix_assets_category ON assets(category_id);
CREATE INDEX IF NOT EXISTS ix_assets_collected ON assets(collected_at DESC);
CREATE INDEX IF NOT EXISTS ix_assets_job ON assets(job_id);

CREATE TABLE IF NOT EXISTS asset_tags(
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, value TEXT NOT NULL, score REAL, origin TEXT NOT NULL DEFAULT 'vision',
  PRIMARY KEY(asset_id, kind, value)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_tags_value ON asset_tags(kind, value);

CREATE TABLE IF NOT EXISTS asset_colors(
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  position INTEGER NOT NULL, hex TEXT NOT NULL, share REAL NOT NULL, l REAL, a REAL, b REAL,
  PRIMARY KEY(asset_id, position)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS embeddings(
  asset_id TEXT PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE, model TEXT NOT NULL, vec BLOB NOT NULL);

CREATE TABLE IF NOT EXISTS asset_categories(
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  score REAL, origin TEXT NOT NULL DEFAULT 'vision', PRIMARY KEY(asset_id, category_id)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS collections(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT, query TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS collection_assets(
  collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  added_at REAL NOT NULL, PRIMARY KEY(collection_id, asset_id)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, objective TEXT NOT NULL, plan TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL, target INTEGER NOT NULL, options TEXT NOT NULL DEFAULT '{}',
  report TEXT, elapsed_s REAL NOT NULL DEFAULT 0, error TEXT,
  created_at REAL NOT NULL, started_at REAL, finished_at REAL);

CREATE TABLE IF NOT EXISTS job_queries(
  id INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  source TEXT NOT NULL, query TEXT NOT NULL, cursor TEXT, status TEXT NOT NULL DEFAULT 'pending',
  origin TEXT NOT NULL DEFAULT 'plan', pages INTEGER NOT NULL DEFAULT 0, projects INTEGER NOT NULL DEFAULT 0,
  discovered INTEGER NOT NULL DEFAULT 0, accepted INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL DEFAULT 0,
  UNIQUE(job_id, source, query));

CREATE TABLE IF NOT EXISTS candidates(
  id INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  query_id INTEGER, source TEXT NOT NULL, image_url TEXT NOT NULL, alt_urls TEXT NOT NULL DEFAULT '[]',
  page_url TEXT, title TEXT, artist TEXT, artist_url TEXT,
  license TEXT, license_url TEXT, license_source TEXT, attribution TEXT,
  tags TEXT NOT NULL DEFAULT '[]', width INTEGER, height INTEGER, via_browser INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'queued', reason TEXT, attempts INTEGER NOT NULL DEFAULT 0,
  bytes INTEGER, asset_id TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL,
  UNIQUE(job_id, image_url));
CREATE INDEX IF NOT EXISTS ix_candidates_status ON candidates(job_id, status);

CREATE TABLE IF NOT EXISTS restricted_refs(
  id INTEGER PRIMARY KEY, job_id TEXT, source TEXT NOT NULL, page_url TEXT NOT NULL UNIQUE,
  title TEXT, artist TEXT, artist_url TEXT, preview_url TEXT, license TEXT, reason TEXT, created_at REAL NOT NULL);

CREATE TABLE IF NOT EXISTS duplicates(
  id INTEGER PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  other_asset_id TEXT REFERENCES assets(id) ON DELETE CASCADE,
  image_url TEXT, page_url TEXT, title TEXT, kind TEXT NOT NULL, similarity REAL,
  job_id TEXT, status TEXT NOT NULL DEFAULT 'rejected', created_at REAL NOT NULL);

CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, job_id TEXT, level TEXT NOT NULL, kind TEXT NOT NULL,
  message TEXT NOT NULL, data TEXT);
CREATE INDEX IF NOT EXISTS ix_events_job ON events(job_id, id);

CREATE TABLE IF NOT EXISTS sync_history(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL, commit_sha TEXT,
  message TEXT, files INTEGER NOT NULL DEFAULT 0, images INTEGER NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0, repo_bytes INTEGER, error TEXT);

CREATE TABLE IF NOT EXISTS stored_objects(
  asset_id TEXT PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE,
  store TEXT NOT NULL, object_key TEXT NOT NULL, uploaded_at REAL NOT NULL);

CREATE TABLE IF NOT EXISTS schedules(
  id INTEGER PRIMARY KEY, objective TEXT NOT NULL, options TEXT NOT NULL DEFAULT '{}',
  interval_minutes INTEGER NOT NULL, next_run REAL NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
  last_job_id TEXT, created_at REAL NOT NULL);

CREATE VIRTUAL TABLE IF NOT EXISTS assets_fts USING fts5(
  asset_id UNINDEXED, title, artist, description, tags, tokenize='porter unicode61');
"""

SCHEMA_VERSION = 1


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._depth = 0
        self._con = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=30)
        self._con.row_factory = sqlite3.Row
        for pragma in ("journal_mode=WAL", "synchronous=NORMAL", "foreign_keys=ON", "busy_timeout=30000"):
            self._con.execute(f"PRAGMA {pragma}")
        version = self._con.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError("This library was created by a newer version of Muse")
        self._con.executescript(SCHEMA)
        self._con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._con.execute(sql, tuple(params))

    def many(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._lock:
            self._con.executemany(sql, rows)

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._con.execute(sql, tuple(params))]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self._lock:
            row = self._con.execute(sql, tuple(params)).fetchone()
            return dict(row) if row else None

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        with self._lock:
            row = self._con.execute(sql, tuple(params)).fetchone()
            return row[0] if row else None

    def insert(self, table: str, **values: Any) -> int:
        cols = ",".join(values)
        marks = ",".join("?" * len(values))
        return self.execute(f"INSERT INTO {table}({cols}) VALUES ({marks})", values.values()).lastrowid or 0

    def update(self, table: str, key: Any, *, key_col: str = "id", **values: Any) -> None:
        sets = ",".join(f"{c}=?" for c in values)
        self.execute(f"UPDATE {table} SET {sets} WHERE {key_col}=?", (*values.values(), key))

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Atomic block; nested blocks join the outer one."""
        with self._lock:
            outer = self._depth == 0
            if outer:
                self._con.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield
            except BaseException:
                self._depth -= 1
                if outer:
                    self._con.execute("ROLLBACK")
                raise
            self._depth -= 1
            if outer:
                self._con.execute("COMMIT")

    def close(self) -> None:
        with self._lock:
            self._con.close()


def loads(value: str | None, default: Any = None) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except ValueError:
        return default
