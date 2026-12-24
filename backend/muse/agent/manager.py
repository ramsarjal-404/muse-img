"""Queueing, concurrency, pause/stop/resume/cancel and recurring jobs."""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from typing import TYPE_CHECKING

from ..db import loads
from ..library.store import iso
from .planner import CONTINUOUS, parse_target
from .runner import ACTIVE, ResearchJob

if TYPE_CHECKING:
    from ..core import Muse

OPEN = ("queued", "running", "paused", "interrupted")
RESUMABLE = ("paused", "stopped", "partial", "failed", "interrupted")


class JobError(ValueError):
    pass


class JobManager:
    def __init__(self, app: "Muse"):
        self.app, self.db = app, app.db
        self.live: dict[str, ResearchJob] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._closing = False

    # -- life cycle ---------------------------------------------------------------------
    def recover(self) -> None:
        """Jobs that were running when the app last closed continue by themselves."""
        self.db.execute("UPDATE jobs SET status='queued' WHERE status IN ('running','interrupted')")
        self.pump()

    def pump(self) -> None:
        """Start queued jobs while there is room."""
        if self._closing:
            return
        running = sum(1 for j in self.live.values() if j.gate.is_set())
        room = self.app.settings.limits.concurrent_jobs - running
        for row in self.db.all("SELECT id FROM jobs WHERE status='queued' ORDER BY created_at LIMIT ?", (max(0, room),)):
            if row["id"] in self.live:
                continue
            job = ResearchJob(self.app, row["id"])
            self.live[row["id"]] = job
            self._tasks[row["id"]] = asyncio.create_task(self._run(job), name=f"job-{row['id']}")

    async def _run(self, job: ResearchJob) -> None:
        try:
            await job.run()
        except Exception as exc:
            self.db.update("jobs", job.id, status="failed", error=str(exc)[:500], finished_at=time.time())
            self.app.events.log("error", f"Job ended unexpectedly: {exc}", job_id=job.id, level="error")
        finally:
            self.live.pop(job.id, None)
            self._tasks.pop(job.id, None)
            self.app.events.push("progress", job=self.summary(job.id))
            self.pump()

    async def shutdown(self) -> None:
        self._closing = True
        tasks = list(self._tasks.values())
        for job in list(self.live.values()):
            job.stop("interrupted")
        if tasks:
            _, late = await asyncio.wait(tasks, timeout=12)
            for t in late:
                t.cancel()
        self.db.execute("UPDATE jobs SET status='interrupted' WHERE status='running'")

    # -- commands -------------------------------------------------------------------------
    def create(self, objective: str, *, target: int | None = None, options: dict | None = None, repeat_minutes: int | None = None) -> dict:
        objective = " ".join(objective.split())[:500]
        if len(objective) < 3:
            raise JobError("Describe what you want to collect")
        default = self.app.settings.limits.default_target
        count = target or parse_target(objective, default)[0]
        if not 1 <= count <= 5000:
            raise JobError("The target must be between 1 and 5,000 images")
        job_id = secrets.token_hex(6)
        self.db.insert("jobs", id=job_id, objective=objective, status="queued", target=count, options=json.dumps(options or {}), created_at=time.time())
        self.app.events.log("job", f"Research started: {objective}", job_id=job_id)
        if repeat_minutes is None and CONTINUOUS.search(objective) and not (options or {}).get("scheduled"):
            repeat_minutes = 24 * 60
        if repeat_minutes:
            self.schedule(objective, repeat_minutes, {**(options or {}), "target": count}, last_job=job_id)
        self.pump()
        return self.summary(job_id)

    def pause(self, job_id: str) -> None:
        job = self._need(job_id)
        job.gate.clear()
        self.db.update("jobs", job_id, status="paused", elapsed_s=job.elapsed)
        job.log("job", "Paused. Downloads already under way will finish.")
        job.push(True)
        self.pump()

    def resume(self, job_id: str) -> None:
        if job := self.live.get(job_id):
            job._tick = time.monotonic()
            self.db.update("jobs", job_id, status="running")
            job.gate.set()
            job.log("job", "Resumed")
            job.push(True)
            return
        row = self.db.one("SELECT status FROM jobs WHERE id=?", (job_id,))
        if not row:
            raise JobError("That job no longer exists")
        if row["status"] not in RESUMABLE:
            raise JobError(f"A {row['status']} job cannot be resumed")
        # Give a finished-short job a fresh time allowance and another look at its searches.
        self.db.update("jobs", job_id, status="queued", elapsed_s=0, error=None)
        self.db.execute("UPDATE job_queries SET status='pending' WHERE job_id=? AND (status='failed' OR (status='done' AND cursor IS NOT NULL))", (job_id,))
        self.app.events.log("job", "Resumed", job_id=job_id)
        self.pump()

    def stop(self, job_id: str) -> None:
        """Finish now and keep everything; can be resumed later."""
        self._end(job_id, "stopped", "Stopped by you")

    def cancel(self, job_id: str) -> None:
        """Finish now for good. Images already saved stay in the library."""
        self._end(job_id, "cancelled", "Cancelled by you")

    def _end(self, job_id: str, status: str, why: str) -> None:
        if job := self.live.get(job_id):
            job.stop(status, why)
            return
        row = self.db.one("SELECT status FROM jobs WHERE id=?", (job_id,))
        if not row:
            raise JobError("That job no longer exists")
        if row["status"] in OPEN or status == "cancelled":
            self.db.update("jobs", job_id, status=status, error=why, finished_at=time.time())

    def delete(self, job_id: str) -> None:
        if job_id in self.live:
            raise JobError("Stop the job before removing it from history")
        self.db.execute("DELETE FROM events WHERE job_id=?", (job_id,))
        self.db.execute("DELETE FROM jobs WHERE id=?", (job_id,))

    def _need(self, job_id: str) -> ResearchJob:
        if job := self.live.get(job_id):
            return job
        raise JobError("That job is not running")

    # -- reading ----------------------------------------------------------------------------
    def summary(self, job_id: str) -> dict:
        row = self.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not row:
            return {}
        counts = {r["status"]: r["n"] for r in self.db.all("SELECT status, COUNT(*) AS n FROM candidates WHERE job_id=? GROUP BY status", (job_id,))}
        q = self.db.one("SELECT COALESCE(SUM(projects),0) AS projects, COUNT(*) AS searches FROM job_queries WHERE job_id=? AND pages>0", (job_id,)) or {}
        size = self.db.scalar("SELECT COALESCE(SUM(file_size),0) FROM assets WHERE job_id=?", (job_id,))
        job = self.live.get(job_id)
        stored = counts.get("stored", 0)
        return {
            "id": job_id, "objective": row["objective"], "status": row["status"], "target": row["target"], "stored": stored,
            "progress": round(min(1.0, stored / row["target"]), 4), "counts": counts, "discovered": sum(counts.values()),
            "waiting": counts.get("queued", 0), "active": sum(counts.get(s, 0) for s in ACTIVE[1:]),
            "restricted": self.db.scalar("SELECT COUNT(*) FROM restricted_refs WHERE job_id=?", (job_id,)), "projects": q.get("projects", 0),
            "searches": q.get("searches", 0), "bytes": size, "elapsed_s": round(job.elapsed if job else row["elapsed_s"]),
            "now": job.now if job and row["status"] == "running" else {"source": None, "query": None}, "message": row["error"],
            "resting": job._resting if job else {}, "options": loads(row["options"], {}), "created_at": iso(row["created_at"]),
            "finished_at": iso(row["finished_at"]), "summary": (loads(row["report"], {}) or {}).get("summary")}

    def all(self, limit: int = 200) -> list[dict]:
        return [self.summary(r["id"]) for r in self.db.all("SELECT id FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))]

    # -- recurring jobs -----------------------------------------------------------------------
    def schedule(self, objective: str, interval_minutes: int, options: dict | None = None, last_job: str | None = None) -> int:
        if interval_minutes < 15:
            raise JobError("Recurring research can run at most every 15 minutes")
        sid = self.db.insert("schedules", objective=objective, options=json.dumps(options or {}), interval_minutes=interval_minutes,
                             next_run=time.time() + interval_minutes * 60, last_job_id=last_job, created_at=time.time())
        self.app.events.log("schedule", f"“{objective}” will repeat every {_span(interval_minutes)} while Muse is open")
        return sid

    def run_due(self) -> None:
        now = time.time()
        for s in self.db.all("SELECT * FROM schedules WHERE enabled=1 AND next_run<=?", (now,)):
            self.db.update("schedules", s["id"], next_run=now + s["interval_minutes"] * 60)
            previous = self.db.one("SELECT status FROM jobs WHERE id=?", (s["last_job_id"],)) if s["last_job_id"] else None
            if previous and previous["status"] in OPEN:
                continue  # the last round is still going
            options = loads(s["options"], {})
            job = self.create(s["objective"], target=options.pop("target", None), options={**options, "scheduled": s["id"]})
            self.db.update("schedules", s["id"], last_job_id=job["id"])


def _span(minutes: int) -> str:
    if minutes % 1440 == 0:
        return "day" if minutes == 1440 else f"{minutes // 1440} days"
    if minutes % 60 == 0:
        return "hour" if minutes == 60 else f"{minutes // 60} hours"
    return f"{minutes} minutes"
