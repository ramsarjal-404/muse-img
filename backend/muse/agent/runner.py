"""One research job, from plan to report.

Every candidate image is a database row whose status only moves forward when
the matching thing has really happened:

    queued -> downloading -> validating -> analysing -> stored
                                 \\-> duplicate | rejected | restricted | failed | surplus

Progress figures are counts of those rows, so they cannot drift from reality,
and a job killed at any point resumes by re-queuing whatever was in flight.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from typing import TYPE_CHECKING

import httpx

from ..acquire import Downloader, DownloadFailed, Rejected, StorageFull, hashes, validate
from ..ai.model import ModelMissing
from ..db import loads
from ..net import AccessRestricted, HostUnavailable, RateLimited
from ..netguard import BlockedAddress
from ..sources.base import Candidate, Query, ResultPage
from ..textutil import clean
from .planner import Plan, expand, make_plan
from .report import build_report

if TYPE_CHECKING:
    from ..core import Muse

ACTIVE = ("queued", "downloading", "validating", "analysing")
MAX_ROUNDS = 6
HOLDS = (20, 60, 150, 300)  # seconds a source rests after its server stops responding
MAX_DEFERRALS = 4


class JobStopped(Exception):
    def __init__(self, status: str, why: str = ""):
        super().__init__(why or status)
        self.status, self.why = status, why


class ResearchJob:
    def __init__(self, app: "Muse", job_id: str):
        self.app, self.id = app, job_id
        self.db = app.db
        row = self.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not row:
            raise KeyError(job_id)
        self.objective: str = row["objective"]
        self.target: int = row["target"]
        self.options: dict = loads(row["options"], {})
        self.elapsed: float = row["elapsed_s"]
        self.plan = Plan.from_dict(loads(row["plan"], {})) if loads(row["plan"], {}) else None
        self.gate = asyncio.Event()
        self.gate.set()
        self.halt: JobStopped | None = None
        self.now: dict = {"source": None, "query": None}
        self._store_lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._busy_sources: set[str] = set()
        self._resting: dict[str, str] = {}
        self._holds: dict[str, float] = {}  # source -> monotonic time it may be used again
        self._strikes: Counter[str] = Counter()
        self._rounds = 0
        self._tick = time.monotonic()
        self._pushed = 0.0
        self._timed = self.elapsed
        self._accepted_tags: Counter[str] = Counter()
        self._artists: Counter[str] = Counter()

    # -- small helpers ------------------------------------------------------------------
    def log(self, kind: str, message: str, *, level: str = "info", **data) -> None:
        self.app.events.log(kind, message, job_id=self.id, level=level, **data)

    def counts(self) -> dict[str, int]:
        rows = self.db.all("SELECT status, COUNT(*) AS n FROM candidates WHERE job_id=? GROUP BY status", (self.id,))
        return {r["status"]: r["n"] for r in rows}

    @property
    def stored(self) -> int:
        return self.db.scalar("SELECT COUNT(*) FROM candidates WHERE job_id=? AND status='stored'", (self.id,)) or 0

    def push(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._pushed > 0.4:
            self._pushed = now
            self.app.events.push("progress", job=self.app.jobs.summary(self.id))

    def _set(self, candidate_id: int, status: str, reason: str | None = None, **fields) -> None:
        self.db.update("candidates", candidate_id, status=status, reason=reason, updated_at=time.time(), **fields)
        self.push()

    def stop(self, status: str, why: str = "") -> None:
        if self.halt is None:
            self.halt = JobStopped(status, why)
        self.gate.set()
        self._wake.set()

    async def checkpoint(self) -> None:
        """Honour pause, stop and the configured limits between steps."""
        await self.gate.wait()
        if self.halt:
            raise self.halt
        now = time.monotonic()
        self.elapsed += min(now - self._tick, 30)
        self._tick = now
        if self.elapsed - self._timed > 5:  # so a crash does not lose the time already spent
            self._timed = self.elapsed
            self.db.update("jobs", self.id, elapsed_s=self.elapsed)
        limits = self.app.settings.limits
        minutes = self.options.get("max_minutes") or limits.max_runtime_minutes
        if self.elapsed > minutes * 60:
            self.stop("partial", f"Reached the {minutes}-minute time limit")
        elif problem := self.app.storage_problem():
            self.stop("partial", problem)
        if self.halt:
            raise self.halt

    # -- the loop -------------------------------------------------------------------------
    async def run(self) -> None:
        self._tick = time.monotonic()
        self.db.execute("UPDATE jobs SET status='running', started_at=COALESCE(started_at,?), error=NULL, finished_at=NULL WHERE id=?",
                        (time.time(), self.id))
        self._recover()
        sources = self._sources()
        if self.plan is None:
            self.plan = make_plan(self.objective, self.app.library.categories.nodes(), list(sources), self.target, self.target)
            fixed = [s for s in sources if not sources[s].searchable]  # read once, not once per search
            self.plan.queries = [q for q in self.plan.queries if q["source"] not in fixed] + [{"source": s, "text": "all pages"} for s in fixed]
            self.db.update("jobs", self.id, plan=json.dumps(self.plan.to_dict()))
            self._add_queries(self.plan.queries, "plan")
            where = ", ".join(p.replace("-", " ") for p in self.plan.nodes[:4]) or self.plan.topic
            self.log("plan", f"Looking for {self.target} images: {where}. {len(self.plan.queries)} searches across "
                             f"{', '.join(sources[s].label for s in sources) or 'no sources'}")
        outcome = JobStopped("completed")
        try:
            if not sources:
                raise JobStopped("failed", "No source is ready. Turn one on in Settings.")
            if not self.app.model.installed:
                raise JobStopped("failed", "The vision model is not installed. Download it in Settings, then resume.")
            workers = max(1, min(self.options.get("downloads") or self.app.settings.limits.downloads_per_job, 12))
            async with asyncio.TaskGroup() as tg:
                feeders = [tg.create_task(self._feed(name, src), name=f"feed-{name}") for name, src in sources.items()]
                for i in range(workers):
                    tg.create_task(self._work(feeders), name=f"work-{i}")
        except* JobStopped as group:
            outcome = next(e for e in _leaves(group) if isinstance(e, JobStopped))
        except* Exception as group:
            first = next(iter(_leaves(group)))
            outcome = JobStopped("failed", f"{type(first).__name__}: {clean(first, 300)}")
            self.log("error", outcome.why, level="error")
        await self._finish(outcome)

    def _recover(self) -> None:
        n = self.db.execute("UPDATE candidates SET status='queued' WHERE job_id=? AND status IN ('downloading','validating','analysing')",
                            (self.id,)).rowcount
        if n:
            self.log("resume", f"Picked up {n} interrupted downloads")
        self.db.execute("UPDATE candidates SET status='queued', reason=NULL WHERE job_id=? AND status='surplus'", (self.id,))
        for r in self.db.all("SELECT artist FROM assets WHERE job_id=? AND artist IS NOT NULL", (self.id,)):
            self._artists[r["artist"]] += 1

    def _sources(self) -> dict:
        wanted = self.options.get("sources")
        medium = self.plan.medium if self.plan else "any"
        out = {}
        for name, src in self.app.sources().items():
            if (wanted and name not in wanted) or not src.availability()[0] or (medium != "any" and medium not in src.mediums):
                continue
            out[name] = src
        return out

    def _add_queries(self, queries: list[dict], origin: str) -> int:
        added = 0
        for q in queries:
            added += self.db.execute("INSERT OR IGNORE INTO job_queries(job_id, source, query, origin) VALUES (?,?,?,?)",
                                     (self.id, q["source"], q["text"], origin)).rowcount
        return added

    # -- discovery ---------------------------------------------------------------------------
    def _next_query(self, source: str) -> dict | None:
        """Untried searches first, then whichever has been most productive."""
        rows = self.db.all("SELECT * FROM job_queries WHERE job_id=? AND source=? AND status='pending'", (self.id, source))
        if not rows:
            return None

        def rank(r: dict) -> tuple:
            if r["pages"] == 0:
                return (0, r["id"])
            rate = (r["accepted"] + 1) / (r["seen"] + 2)
            return (1, r["pages"] - 6 * rate)

        untried = [r for r in rows if r["pages"] == 0]
        best = min(rows, key=rank)
        tried = [r for r in rows if r["pages"]]
        # A search that is clearly working is worth a second page before a new idea.
        if untried and tried:
            star = max(tried, key=lambda r: (r["accepted"] + 1) / (r["seen"] + 2))
            if star["accepted"] >= 5 and star["accepted"] / max(1, star["seen"]) > 0.5 and star["pages"] < 3:
                best = star
        return best

    async def _feed(self, name: str, source) -> None:
        workers = self.app.settings.limits.downloads_per_job
        source.ctx = source.ctx.with_log(self.log)
        failures = 0
        while True:
            await self.checkpoint()
            if self.stored >= self.target or name in self._resting:
                return
            if (held := self._held(name)) > 0:
                await self._sleep(min(held, 5))
                continue
            backlog = self.db.scalar("SELECT COUNT(*) FROM candidates WHERE job_id=? AND source=? AND status='queued'", (self.id, name))
            if backlog >= max(workers * 2, 10):
                await self._sleep(1.0)
                continue
            query = self._next_query(name)
            if query is None:
                self._busy_sources.discard(name)
                if not source.searchable or not self._expand(name):
                    return
                continue
            if query["seen"] >= 15 and query["accepted"] < query["seen"] * 0.07:
                self.db.update("job_queries", query["id"], status="done", cursor=None)  # more of the same will not help
                continue
            self._busy_sources.add(name)
            self.now = {"source": source.label, "query": query["query"]}
            self.push(True)
            try:
                page = await source.search(Query(query["query"], self.plan.medium), query["cursor"])  # type: ignore[union-attr]
            except (RateLimited, AccessRestricted) as exc:
                self._busy_sources.discard(name)
                self._resting[name] = str(exc)
                self.log("source.restricted", f"{source.label}: {exc}", level="warning")
                return
            except (httpx.HTTPError, TimeoutError, RuntimeError, OSError, ValueError, KeyError) as exc:
                failures += 1
                self.log("source.error", f"{source.label} search “{query['query']}” failed: {clean(exc, 200) or type(exc).__name__}", level="warning")
                self.db.update("job_queries", query["id"], status="failed" if query["pages"] == 0 or failures > 2 else "pending",
                               pages=query["pages"] + 1)
                if failures >= 5:
                    self._busy_sources.discard(name)
                    self._resting[name] = "Stopped after repeated errors"
                    return
                continue
            except Exception as exc:  # browser and adapter faults must not end the whole job
                failures += 1
                self.log("source.error", f"{source.label}: {clean(exc, 200) or type(exc).__name__}", level="warning")
                self.db.update("job_queries", query["id"], status="failed", pages=query["pages"] + 1)
                if failures >= 5:
                    self._busy_sources.discard(name)
                    self._resting[name] = "Stopped after repeated errors"
                    return
                continue
            new = self._record(source, query, page)
            self.db.update("job_queries", query["id"], cursor=page.next_cursor, pages=query["pages"] + 1,
                           projects=query["projects"] + page.projects, discovered=query["discovered"] + new, status="pending" if page.next_cursor else "done")
            self.log("search", f"{source.label}: “{query['query'].removeprefix('Category:')}” gave {new} new image{'s' * (new != 1)}",
                     projects=page.projects, images=new)
            self._busy_sources.discard(name)
            self._wake.set()

    def _expand(self, name: str) -> bool:
        """Ask the planner for new directions. True if there is something to try."""
        if self._rounds >= MAX_ROUNDS * 3:
            return False
        self._rounds += 1
        tried = {(r["source"], r["query"]) for r in self.db.all("SELECT source, query FROM job_queries WHERE job_id=?", (self.id,))}
        ideas = expand(self.plan, [name], tried, self._accepted_tags)  # type: ignore[arg-type]
        if self._add_queries(ideas, "discovered"):
            self.log("discover", "Trying new directions: " + ", ".join(i["text"].removeprefix("Category:") for i in ideas[:5]))
            return True
        return False

    def _record(self, source, query: dict, page: ResultPage) -> int:
        now, new = time.time(), 0
        q = self.app.settings.quality
        with self.db.transaction():
            for ref in page.references:
                self._reference(ref.source, ref.page_url, ref.title, ref.artist, ref.artist_url, ref.preview_url, ref.license, ref.reason)
            for c in page.candidates:
                status, reason = "queued", None
                if source.kind == "api" and source.config.mode == "reference":
                    self._reference(c.source, c.page_url, c.title, c.artist, c.artist_url, c.image_url, c.license.name, "Links only, as set in Settings")
                    status, reason = "restricted", "Links only, as set in Settings"
                elif c.width and c.height and (max(c.width, c.height) < q.min_long_edge or min(c.width, c.height) < q.min_short_edge):
                    status, reason = "rejected", f"too_small: listed as {c.width}x{c.height}"
                elif self.db.scalar("SELECT 1 FROM assets WHERE image_url=?", (c.image_url,)):
                    status, reason = "duplicate", "Already in your library"
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO candidates(job_id, query_id, source, image_url, alt_urls, page_url, title, artist, artist_url, license, "
                    "license_url, license_source, attribution, tags, width, height, via_browser, status, reason, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (self.id, query["id"], c.source, c.image_url, json.dumps([*c.alt_urls, *([f"track:{c.track_url}"] if c.track_url else [])]),
                     c.page_url, c.title, c.artist, c.artist_url, c.license.name, c.license.url, c.license_source, c.attribution,
                     json.dumps(c.tags), c.width, c.height, int(c.via_browser), status, reason, now, now))
                new += cur.rowcount
        self.push(True)
        return new

    def _reference(self, source: str, page_url: str, title: str, artist, artist_url, preview, license_: str, reason: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO restricted_refs(job_id, source, page_url, title, artist, artist_url, preview_url, license, reason, "
                        "created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (self.id, source, page_url, title, artist, artist_url, preview, license_, reason, time.time()))

    # -- acquisition ----------------------------------------------------------------------------
    def _held(self, source: str) -> float:
        return max(0.0, self._holds.get(source, 0.0) - time.monotonic())

    def _hold(self, source: str, exc: Exception) -> None:
        """Rest a source whose image server is unreachable; its images stay queued."""
        if self._held(source) or source in self._resting:
            return
        self._strikes[source] += 1
        n = self._strikes[source]
        if n > len(HOLDS):
            self._resting[source] = str(exc)
            self.log("source.unavailable", f"{exc}. Leaving {source} for now; resume the job later to try its images again.", level="warning")
        else:
            self._holds[source] = time.monotonic() + HOLDS[n - 1]
            self.log("source.unavailable", f"{exc}. Trying other sources and coming back in {HOLDS[n - 1]} seconds.", level="warning")

    def _waiting_on_hold(self) -> bool:
        """True while images are queued at a source that will be tried again shortly."""
        return any(self._held(s) and s not in self._resting and self.db.scalar(
            "SELECT 1 FROM candidates WHERE job_id=? AND source=? AND status='queued' LIMIT 1", (self.id, s)) for s in list(self._holds))

    def _claim(self) -> dict | None:
        """Take one image, spreading work across searches so no single one dominates."""
        blocked = [s for s in {*self._holds, *self._resting} if self._held(s) or s in self._resting]
        skip = f"AND c.source NOT IN ({','.join('?' * len(blocked))}) " if blocked else ""
        with self.db.transaction():
            row = self.db.one(
                f"SELECT c.* FROM candidates c LEFT JOIN job_queries q ON q.id=c.query_id WHERE c.job_id=? AND c.status='queued' {skip}"
                "ORDER BY (SELECT COUNT(*) FROM candidates x WHERE x.query_id=c.query_id AND x.status IN "
                "('downloading','validating','analysing','stored')) - 12.0*(q.accepted+1)/(q.seen+2), c.id LIMIT 1", (self.id, *blocked))
            if row:
                self.db.update("candidates", row["id"], status="downloading", updated_at=time.time())
            return row

    async def _sleep(self, seconds: float) -> None:
        self._wake.clear()
        try:
            await asyncio.wait_for(self._wake.wait(), seconds)
        except TimeoutError:
            pass

    async def _work(self, feeders: list[asyncio.Task]) -> None:
        downloader = Downloader(self.app.net, self.app.library.incoming, self.app.browser.fetch, self.log)
        while True:
            await self.checkpoint()
            if self.stored >= self.target:
                return
            in_flight = self.db.scalar("SELECT COUNT(*) FROM candidates WHERE job_id=? AND status IN ('downloading','validating','analysing')", (self.id,))
            # Do not fetch more than could still be needed.
            row = self._claim() if in_flight < (self.target - self.stored) * 2 + 1 else None
            if row is None:
                if all(f.done() for f in feeders) and not in_flight and not self._waiting_on_hold():
                    return
                await self._sleep(0.7)
                continue
            try:
                await self._process(row, downloader)
            except (JobStopped, asyncio.CancelledError):
                self.db.execute("UPDATE candidates SET status='queued' WHERE id=? AND status IN ('downloading','validating','analysing')", (row["id"],))
                raise
            except StorageFull as exc:
                self._set(row["id"], "queued")
                self.stop("partial", str(exc))
            except ModelMissing as exc:
                self._set(row["id"], "queued")
                self.stop("failed", str(exc))
            except Exception as exc:
                self._set(row["id"], "failed", f"{type(exc).__name__}: {clean(exc, 200)}")
                self.log("error", f"Unexpected problem with “{row['title']}”: {clean(exc, 200)}", level="error")
            self._wake.set()

    def _count_seen(self, row: dict, accepted: bool) -> None:
        self.db.execute("UPDATE job_queries SET seen=seen+1, accepted=accepted+? WHERE id=?", (int(accepted), row["query_id"]))

    async def _process(self, row: dict, downloader: Downloader) -> None:
        app, cid = self.app, row["id"]
        if why := self._artist_full(row):  # decided before spending a download on it
            return self._reject(row, "diversity", why)
        extra = loads(row["alt_urls"], [])
        track = next((u[6:] for u in extra if u.startswith("track:")), None)
        try:
            got = await downloader.fetch([row["image_url"], *(u for u in extra if not u.startswith("track:"))],
                                         referer=row["page_url"] or "", via_browser=bool(row["via_browser"]))
        except AccessRestricted as exc:
            self._reference(row["source"], row["page_url"] or row["image_url"], row["title"], row["artist"], row["artist_url"],
                            row["image_url"], row["license"], str(exc))
            self._set(cid, "restricted", str(exc))
            self._count_seen(row, False)
            self.log("restricted", f"“{row['title']}” kept as a link: {exc}", level="warning", url=row["page_url"])
            return
        except HostUnavailable as exc:
            self._hold(row["source"], exc)
            if row["attempts"] + 1 < MAX_DEFERRALS:
                self._set(cid, "queued", str(exc), attempts=row["attempts"] + 1)
            else:
                self._set(cid, "failed", str(exc), attempts=row["attempts"] + 1)
            return
        except (DownloadFailed, BlockedAddress, httpx.HTTPError, TimeoutError) as exc:
            self._set(cid, "failed", clean(exc, 250) or type(exc).__name__, attempts=row["attempts"] + 1)
            self._count_seen(row, False)
            self.log("download.failed", f"“{row['title']}”: {clean(exc, 200) or type(exc).__name__}", level="warning", url=row["image_url"])
            return
        try:
            if track and (src := app.sources().get(row["source"])):
                try:
                    await src.on_downloaded(track)
                except Exception:
                    pass
            await self._judge(row, got)
        finally:
            got.path.unlink(missing_ok=True)

    async def _judge(self, row: dict, got) -> None:
        app, cid = self.app, row["id"]
        q = app.settings.quality
        self._strikes.pop(row["source"], None)
        lib = app.library
        self._set(cid, "validating", bytes=got.size, attempts=row["attempts"] + got.attempts)
        if hit := lib.index.exact(got.sha256):
            return self._duplicate(row, hit)
        try:
            async with app.cpu:
                valid = await asyncio.to_thread(validate, got.path, q)
                ph, dh = await asyncio.to_thread(hashes, valid.preview)
        except Rejected as exc:
            return self._reject(row, exc.code, str(exc))
        if hit := lib.index.perceptual(ph, dh, q.phash_distance):
            return self._duplicate(row, hit)
        await self.checkpoint()
        self._set(cid, "analysing")
        tags = loads(row["tags"], [])
        objective = self.plan.as_objective()  # type: ignore[union-attr]
        async with app.vision:
            vec = await asyncio.to_thread(app.model.image, valid.preview)
            if hit := lib.index.semantic(vec, q.embedding_duplicate):
                return self._duplicate(row, hit)
            relevance = await asyncio.to_thread(app.analyzer.relevance, vec, objective)
            if relevance < (self.options.get("min_relevance") or q.min_relevance):
                junk = await asyncio.to_thread(app.analyzer.junk, vec)
                why = "It looks like a document or page scan" if junk > 0.5 else "It does not match the request"
                return self._reject(row, "irrelevant", f"{why} (relevance {relevance:.0%})", relevance=relevance)
            if not await asyncio.to_thread(app.analyzer.on_subject, vec, objective):
                return self._reject(row, "irrelevant", f"It is not one of the “{self.plan.subject}” you asked for", relevance=relevance)  # type: ignore[union-attr]
            analysis = await asyncio.to_thread(
                lambda: app.analyzer.analyse(valid.preview, vector=vec, text=" ".join([row["title"] or "", *tags]).lower(), frames=valid.frames,
                                             source_url=row["image_url"], review_threshold=app.settings.ai.review_threshold,
                                             wanted=self.plan.nodes))  # type: ignore[union-attr]
        if q.reject_watermarks and analysis.watermark >= 0.999:
            return self._reject(row, "watermark", "Stock preview with a watermark")
        async with self._store_lock:
            # Another worker may have finished while this one was analysing.
            if hit := lib.index.perceptual(ph, dh, q.phash_distance) or lib.index.semantic(vec, q.embedding_duplicate):
                return self._duplicate(row, hit)
            if why := self._too_similar(row, vec):
                return self._reject(row, "diversity", why)
            if self.stored >= self.target:
                return self._set(cid, "surplus", "The target was already met")
            from ..licensing import License

            lic = License(row["license"] or "Unknown", row["license_url"] or "", _redistributable(row))
            query = self.db.scalar("SELECT query FROM job_queries WHERE id=?", (row["query_id"],))
            saving = asyncio.ensure_future(asyncio.to_thread(lambda: lib.add(
                got.path, valid, analysis, sha256=got.sha256, phash=ph, dhash=dh, title=row["title"], artist=row["artist"],
                artist_url=row["artist_url"], source=row["source"], source_url=row["page_url"], image_url=got.url, license_=lic,
                license_source=row["license_source"], attribution=row["attribution"], tags=tags, relevance=round(relevance, 4),
                job_id=self.id, query=query, candidate_id=cid)))
            try:
                asset_id = await asyncio.shield(saving)
            except asyncio.CancelledError:
                await saving  # an image that is being filed is finished before the job stops
                raise
        self._count_seen(row, True)
        self._accepted_tags.update(t for t in tags if 3 < len(t) < 60)
        if row["artist"]:
            self._artists[row["artist"]] += 1
        n = self.stored
        self.log("saved", f"Saved “{row['title']}” to {'/'.join(analysis.category_path)} ({n} of {self.target})", asset_id=asset_id,
                 width=valid.width, height=valid.height, bytes=got.size, confidence=analysis.confidence)
        self.push(True)

    def _artist_full(self, row: dict) -> str | None:
        cap = max(4, round(self.target * self.app.settings.quality.max_share_per_artist))
        if row["artist"] and self._artists[row["artist"]] >= cap:
            return f"Already have {cap} by {row['artist']}"
        return None

    def _too_similar(self, row: dict, vec) -> str | None:
        """Keep a set varied: cap one artist's share, and clusters of near-lookalikes."""
        if why := self._artist_full(row):
            return why
        near = sum(1 for _, s in self.app.library.index.nearest(vec, 12) if s > 0.91)
        return "Several very similar images are already saved" if near >= 5 else None

    def _duplicate(self, row: dict, hit) -> None:
        self.db.insert("duplicates", asset_id=hit.asset_id, image_url=row["image_url"], page_url=row["page_url"], title=row["title"],
                       kind=hit.kind, similarity=hit.similarity, job_id=self.id, created_at=time.time())
        self._set(row["id"], "duplicate", f"{hit.kind}: matches {hit.asset_id}")
        self._count_seen(row, False)
        self.log("duplicate", f"“{row['title']}” is already in the library ({hit.kind} match)", asset_id=hit.asset_id)

    def _reject(self, row: dict, code: str, message: str, **data) -> None:
        self._set(row["id"], "rejected", f"{code}: {message}")
        self._count_seen(row, False)
        self.log("rejected", f"“{row['title']}” skipped: {message}", code=code, **data)

    # -- the end ------------------------------------------------------------------------------------
    async def _finish(self, outcome: JobStopped) -> None:
        app = self.app
        self.elapsed += min(time.monotonic() - self._tick, 30)
        self.now = {"source": None, "query": None}
        stored = self.stored
        status, why = outcome.status, outcome.why
        if status == "interrupted":  # the app is closing; the next start resumes the job
            self.db.update("jobs", self.id, status="interrupted", elapsed_s=self.elapsed)
            return
        if status == "completed" and stored < self.target:
            status = "partial"
            why = "Every available source and search was exhausted"
            if left := self.db.scalar("SELECT COUNT(*) FROM candidates WHERE job_id=? AND status='queued'", (self.id,)):
                why = f"{left} images are still queued at sources that stopped responding; resume the job later to try them"
        if status == "partial" and stored >= self.target:
            status, why = "completed", ""
        if stored >= self.target:
            self.db.execute("UPDATE candidates SET status='surplus', reason='The target was already met' WHERE job_id=? AND status='queued'", (self.id,))
        try:
            async with app.vision:
                found = await asyncio.to_thread(app.library.categories.discover, app.library, app.settings.ai.emergent_min_images)
            for f in found:
                self.log("category", f"Created folder {f['path']} for {f['images']} images that belong together", **f)
        except Exception as exc:
            self.log("error", f"Could not look for new categories: {clean(exc, 200)}", level="error")
        await asyncio.to_thread(app.library.write_index)
        report = await asyncio.to_thread(build_report, app, self.id, self.plan, self.target, self.elapsed, status, why, dict(self._resting))
        self.db.update("jobs", self.id, status=status, finished_at=time.time(), elapsed_s=self.elapsed, error=why or None, report=json.dumps(report))
        self.log("finished", report["summary"], level="info" if status in ("completed", "stopped", "cancelled") else "warning")
        self.push(True)
        if stored and status in ("completed", "partial", "stopped"):
            await app.after_job(self.id)


def _redistributable(row: dict) -> bool:
    from ..licensing import normalise

    return normalise(row["license"], None, row["license_url"]).redistributable


def _leaves(group: BaseExceptionGroup):
    for e in group.exceptions:
        if isinstance(e, BaseExceptionGroup):
            yield from _leaves(e)
        else:
            yield e
