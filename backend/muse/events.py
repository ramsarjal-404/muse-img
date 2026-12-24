"""Event bus: every number and log line in the interface originates here.

Events are written to the database first and then fanned out to live listeners,
so the activity log survives restarts and never shows anything that did not
actually happen.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .db import Database


class EventBus:
    def __init__(self, db: "Database"):
        self._db = db
        self._listeners: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def log(self, kind: str, message: str, *, job_id: str | None = None, level: str = "info", **data: Any) -> None:
        """Record something that happened and tell the interface."""
        ts = time.time()
        row = self._db.execute(
            "INSERT INTO events(ts, job_id, level, kind, message, data) VALUES (?,?,?,?,?,?)",
            (ts, job_id, level, kind, message, json.dumps(data, default=str) if data else None),
        )
        self._send({"type": "event", "id": row.lastrowid, "ts": ts, "job_id": job_id, "level": level,
                    "kind": kind, "message": message, "data": data})

    def push(self, type_: str, **data: Any) -> None:
        """Live-only update (progress counters); not written to the log."""
        self._send({"type": type_, **data})

    def _send(self, payload: dict) -> None:
        if not self._listeners or self._loop is None or self._loop.is_closed():
            return
        self._loop.call_soon_threadsafe(self._fan_out, payload)

    def _fan_out(self, payload: dict) -> None:
        for q in list(self._listeners):
            if q.full():
                q.get_nowait()  # slow listener: drop its oldest message
            q.put_nowait(payload)

    async def listen(self) -> AsyncIterator[dict | None]:
        """Yield events, or None every 15 s as a keep-alive."""
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._listeners.add(q)
        try:
            while True:
                try:
                    yield await asyncio.wait_for(q.get(), 15)
                except TimeoutError:
                    yield None
        finally:
            self._listeners.discard(q)
