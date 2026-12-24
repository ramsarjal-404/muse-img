"""Application container: builds every part once and wires them together."""

from __future__ import annotations

import asyncio
import os
import time
from typing import IO

from . import secrets
from .agent.manager import JobManager
from .ai.analyzer import Analyzer
from .ai.model import VisionModel, download
from .ai.ollama import Ollama, OllamaUnavailable
from .browser.manager import BrowserManager
from .config import Settings, SettingsStore
from .db import Database
from .events import EventBus
from .library.store import Library
from .net import Net
from .search.engine import SearchEngine
from .sources import SourceAdapter, SourceContext, build_sources


class AlreadyRunning(RuntimeError):
    pass


class Muse:
    def __init__(self, store: SettingsStore | None = None, *, transport=None):
        self.store = store or SettingsStore()
        root = self.settings.library
        root.mkdir(parents=True, exist_ok=True)
        (root / "Metadata").mkdir(exist_ok=True)
        self._lock_file = _lock(root / "Metadata" / "muse.lock")
        self.db = Database(root / "Metadata" / "muse.db")
        self.events = EventBus(self.db)
        self.net = Net(self.store, transport)
        self.model = VisionModel(self.store)
        self.analyzer = Analyzer(self.model)
        self.library = Library(root, self.db, self.analyzer)
        self.search = SearchEngine(self.library)
        self.browser = BrowserManager(self.store, self.net, self.events.log)
        self.jobs = JobManager(self)
        from .github.sync import GitHubSync

        self.sync = GitHubSync(self)
        self.cpu = asyncio.Semaphore(2)
        self.vision = asyncio.Lock()
        self.model_download: dict = {"active": False}
        self._tasks: set[asyncio.Task] = set()

    @property
    def settings(self) -> Settings:
        return self.store.get()

    def sources(self) -> dict[str, SourceAdapter]:
        return build_sources(SourceContext(self.net, self.browser, self.store, secrets.get, self.events.log))

    def storage_problem(self) -> str | None:
        limits, usage = self.settings.limits, self.library.usage()
        if usage["bytes"] >= limits.max_storage_gb * 1e9:
            return f"The library reached its {limits.max_storage_gb:g} GB limit"
        if usage["free_bytes"] < limits.min_free_disk_gb * 1e9:
            return f"Less than {limits.min_free_disk_gb:g} GB is free on this disk"
        return None

    # -- life cycle --------------------------------------------------------------------
    async def start(self, *, resume_jobs: bool = True) -> None:
        self.events.bind(asyncio.get_running_loop())
        found = await asyncio.to_thread(self.library.reconcile)
        if found["missing"]:
            self.events.log("library", f"{len(found['missing'])} image files are missing from the library folder", level="warning")
        if resume_jobs:
            self.jobs.recover()
        self.spawn(self._housekeeping())
        self.spawn(self._enrich())

    def spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def close(self) -> None:
        await self.jobs.shutdown()
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.browser.aclose()
        await self.net.aclose()
        await asyncio.to_thread(self.library.write_index)
        self.db.close()
        self._lock_file.close()

    async def _housekeeping(self) -> None:
        while True:
            await asyncio.sleep(20)
            try:
                self.jobs.run_due()
                self.jobs.pump()
                self.sync.tick()
                self.model.release_idle()
                await asyncio.to_thread(self.library.write_index)
                self.db.execute("DELETE FROM events WHERE id < (SELECT MAX(id) FROM events) - 50000")
            except Exception as exc:
                self.events.log("error", f"Background upkeep: {exc}", level="error")

    async def after_job(self, job_id: str) -> None:
        gh = self.settings.github
        if gh.auto_sync and (gh.repository or gh.remote_url):
            self.spawn(self.sync.run())

    # -- models ---------------------------------------------------------------------------
    async def download_model(self) -> None:
        if self.model_download["active"]:
            return
        self.model_download = {"active": True, "file": None, "done": 0, "total": 0, "error": None}

        def progress(name: str, done: int, total: int) -> None:
            self.model_download.update(file=name, done=done, total=total)

        try:
            self.events.log("model", "Downloading the vision model (about 820 MB)")
            await download(self.model.folder, self.net.client, progress)
            self.events.log("model", "The vision model is ready")
            self.model_download["active"] = False
        except Exception as exc:
            self.model_download.update(active=False, error=str(exc))
            self.events.log("model", f"Model download stopped: {exc}. Start it again to continue where it left off.", level="error")

    async def _enrich(self) -> None:
        """With Ollama on, replace assembled descriptions by written ones, one image at a time."""
        from PIL import Image

        while True:
            await asyncio.sleep(5)
            ai = self.settings.ai
            if not ai.ollama_enabled or any(j.gate.is_set() for j in self.jobs.live.values()):
                continue
            row = self.db.one("SELECT id, thumb_path FROM assets WHERE enriched=0 AND trashed_at IS NULL ORDER BY collected_at DESC LIMIT 1")
            if not row:
                await asyncio.sleep(30)
                continue
            client = Ollama(ai.ollama_url, ai.ollama_model)
            try:
                with Image.open(self.library.resolve(row["thumb_path"])) as im:
                    data = await client.describe(im.convert("RGB"))
            except OllamaUnavailable as exc:
                self.events.log("model", f"Ollama descriptions paused: {exc}", level="warning")
                await asyncio.sleep(300)
                continue
            except Exception:
                self.db.update("assets", row["id"], enriched=2)
                continue
            with self.db.transaction():
                self.db.update("assets", row["id"], description=data["description"], description_source=f"ollama:{ai.ollama_model}", enriched=1,
                               updated_at=time.time())
                self.db.many("INSERT OR IGNORE INTO asset_tags(asset_id, kind, value, origin) VALUES (?, 'described', ?, 'ollama')",
                             [(row["id"], t) for t in data["tags"]])
                self.library._index_text(row["id"])
            self.library.write_sidecar(row["id"])
            self.events.push("asset", id=row["id"])


def _lock(path) -> IO:
    """One Muse process per library; two would overwrite each other's index."""
    fh = open(path, "a+")  # noqa: SIM115 - held for the life of the process
    try:
        fh.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        raise AlreadyRunning("Muse is already open for this library") from None
    return fh
