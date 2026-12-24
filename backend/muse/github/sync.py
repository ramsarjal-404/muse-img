"""Commit and push the library's exportable part to a git repository.

The repository is a separate working copy in ``~/.muse/sync``; the library
folder itself is never turned into a git repository.  Each run brings that copy
up to date with the remote, writes the export on top, checks it for secrets,
commits and pushes.  If someone changed the same files on the remote since the
last run, nothing is overwritten: the run stops and the user chooses.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .. import secrets
from ..config import GitHubSettings, muse_home
from ..library.store import iso
from ..net import backoff
from ..textutil import slugify
from .api import FULL_NAME, GitHubAPI, GitHubError
from .export import BASE, DERIVED, MARK, Export, build, commit_message
from .git import Git, GitError
from .objects import StoreError, open_store
from .scan import problems

if TYPE_CHECKING:
    from ..core import Muse

Strategy = Literal["mine", "remote"]
RETRY_MINUTES = (2, 10, 30, 60)


class SyncStopped(RuntimeError):
    """A problem that trying again will not fix."""


class SyncConflict(RuntimeError):
    def __init__(self, files: list[str]):
        one = len(files) == 1
        super().__init__(f"{len(files)} file{'' if one else 's'} {'was' if one else 'were'} edited in the repository since the last synchronisation")
        self.files = files


class GitHubSync:
    def __init__(self, app: "Muse"):
        self.app, self.db = app, app.db
        self._lock = asyncio.Lock()
        self.step: str | None = None
        self.retry_at: float | None = None
        self._failures = 0
        self._device: dict | None = None

    # -- state for the interface ----------------------------------------------------------
    @property
    def cfg(self) -> GitHubSettings:
        return self.app.settings.github

    def api(self) -> GitHubAPI:
        return GitHubAPI(self.app.net, secrets.get("github_token"))

    def remote(self) -> str:
        if self.cfg.remote_url:
            return self.cfg.remote_url
        if self.cfg.repository:
            if not FULL_NAME.match(self.cfg.repository):
                raise SyncStopped("Write the repository as owner/name")
            return f"https://github.com/{self.cfg.repository}.git"
        raise SyncStopped("Choose a repository first")

    @property
    def is_github(self) -> bool:
        return not self.cfg.remote_url

    def folder(self) -> Path:
        # A repository switched in Settings gets its own working copy.
        return muse_home() / "sync" / (slugify(self.remote().removeprefix("https://github.com/"), 60) or "repository")

    def status(self) -> dict:
        last = self.db.one("SELECT * FROM sync_history ORDER BY id DESC LIMIT 1")
        good = self.db.one("SELECT * FROM sync_history WHERE status IN ('pushed','unchanged') ORDER BY id DESC LIMIT 1")
        pending = self.db.scalar("SELECT COUNT(*) FROM assets WHERE updated_at>? OR trashed_at>?", ((good or {}).get("ts") or 0,) * 2) or 0
        size = (good or {}).get("repo_bytes") or 0
        conflict = json.loads(last["error"]) if last and last["status"] == "conflict" else None
        allowed = self.db.scalar("SELECT COUNT(*) FROM assets WHERE trashed_at IS NULL AND COALESCE(sync_override, github_sync_allowed)=1")
        return {"configured": bool(self.cfg.repository or self.cfg.remote_url), "repository": self.cfg.repository or self.cfg.remote_url, "mode": self.cfg.mode,
                "auto_sync": self.cfg.auto_sync, "running": self._lock.locked(), "step": self.step, "pending": pending, "last": _entry(last),
                "last_success": _entry(good), "repo_bytes": size, "size_warning": size > self.cfg.warn_repo_mb * 1e6, "conflict": conflict,
                "retry_at": iso(self.retry_at), "connected": bool(secrets.get("github_token")), "git": bool(shutil.which("git")),
                "lfs": bool(shutil.which("git-lfs")), "shareable": allowed}

    def history(self, limit: int = 100) -> list[dict]:
        return [_entry(r) for r in self.db.all("SELECT * FROM sync_history ORDER BY id DESC LIMIT ?", (limit,))]  # type: ignore[misc]

    def tick(self) -> None:
        """Called regularly; repeats a sync that failed for a passing reason."""
        if self.retry_at and time.time() >= self.retry_at and not self._lock.locked():
            self.retry_at = None
            self.app.spawn(self.run())

    # -- the run ----------------------------------------------------------------------------
    async def run(self, strategy: Strategy | None = None) -> dict:
        async with self._lock:
            started = time.time()
            attempts = 0
            entry: dict[str, Any] = {"mode": self.cfg.mode, "status": "failed", "files": 0, "images": 0}
            try:
                for attempts in range(1, 4):
                    try:
                        entry |= await self._once(strategy)
                        break
                    except GitError as exc:
                        # Someone pushed between our fetch and our push: look again.
                        if not exc.rejected or attempts == 3:
                            raise
                        self._say("The repository changed meanwhile; checking again")
                self._failures, self.retry_at = 0, None
            except SyncConflict as exc:
                entry |= {"status": "conflict", "message": str(exc), "error": json.dumps(exc.files[:200])}
                self.app.events.log("sync", f"{exc}. Choose which version to keep on the GitHub screen.", level="warning")
            except GitError as exc:
                message = str(exc)
                if exc.auth:
                    message = "The repository refused access. Check the token and its permission to write contents."
                elif exc.network:
                    self._schedule_retry()
                    message = f"The repository could not be reached. {message}"
                entry |= {"error": message[:600]}
            except (SyncStopped, GitHubError, StoreError, OSError) as exc:
                if isinstance(exc, GitHubError) and "could not be reached" in str(exc):
                    self._schedule_retry()
                entry |= {"error": str(exc)[:600]}
            finally:
                self.step = None
            row = self.db.insert("sync_history", ts=started, attempts=attempts, **entry)
            if entry["status"] == "failed":
                again = f" Muse will try again at {time.strftime('%H:%M', time.localtime(self.retry_at))}." if self.retry_at else ""
                self.app.events.log("sync", f"Synchronisation failed: {entry['error']}{again}", level="error")
            self.app.events.push("sync", status=self.status())
            return _entry(self.db.one("SELECT * FROM sync_history WHERE id=?", (row,)))  # type: ignore[return-value]

    def _schedule_retry(self) -> None:
        self.retry_at = time.time() + RETRY_MINUTES[min(self._failures, len(RETRY_MINUTES) - 1)] * 60
        self._failures += 1

    def _say(self, step: str) -> None:
        self.step = step
        self.app.events.push("sync", status=self.status())

    async def _once(self, strategy: Strategy | None) -> dict:
        cfg, app = self.cfg, self.app
        remote, folder = self.remote(), self.folder()
        token = None
        if self.is_github:
            self._say("Checking the repository")
            repo = await self.api().repository(cfg.repository)
            if not repo["writable"]:
                raise SyncStopped(f"The token cannot write to {cfg.repository}")
            if not repo["private"] and not cfg.allow_public:
                raise SyncStopped(f"{cfg.repository} is public. Allow public repositories in Settings if you want that, or choose a private one.")
            token = secrets.get("github_token")
        git = Git(folder, token)
        lfs = cfg.use_lfs and cfg.mode == "full"
        await self._prepare(git, remote, cfg.branch, lfs)
        uploaded = await self._upload_originals()

        self._say("Preparing files")
        export = await asyncio.to_thread(build, app.library, cfg.mode, lfs=lfs, max_file_mb=cfg.max_file_mb)
        tracking = f"refs/remotes/origin/{cfg.branch}"
        theirs, ours = await git.head(tracking), await git.head()
        moved = bool(theirs and ours and theirs != ours and not await self._contains(git, "HEAD", tracking))
        kept: dict[str, str] = _read(folder, "kept")
        if moved:
            base = (await git.run("merge-base", "HEAD", tracking, ok=(0, 1))).strip()
            remote_changed = set(await git.paths("diff", "--name-only", "-z", base, tracking)) if base else set(await git.paths("ls-tree", "-r", "-z", "--name-only", tracking))
            await self._check_conflicts(git, folder, export, remote_changed, tracking, strategy, kept)
        if theirs and (moved or not ours):
            # Everything of ours is regenerated below, so starting from the remote loses nothing.
            await git.run("reset", "--hard", tracking)
        changed_paths = await asyncio.to_thread(self._write, folder, export, kept)
        await git.run("add", "--all", "--", *[p for p in (BASE, "README.md", ".gitattributes") if (folder / p).exists() or p in changed_paths])
        staged = await git.paths("diff", "--cached", "--name-status", "--no-renames", "-z")
        changes = list(zip(staged[1::2], staged[0::2]))
        if changes:
            self._say("Checking for anything private")
            if bad := await asyncio.to_thread(problems, folder, [p for p, _ in changes]):
                await git.run("reset", "--hard", ok=(0, 128))
                raise SyncStopped("Nothing was sent. " + "; ".join(bad[:5]))
            message = await asyncio.to_thread(self._message, folder, changes)
            await git.run("-c", f"user.name={cfg.author_name}", "-c", f"user.email={cfg.author_email}", "commit", "--quiet", "--file=-",
                          stdin=message.encode())
        else:
            message = None
        images = sum(1 for p, s in changes if s == "A" and "/Metadata/" in p)
        size = await self._size(git)
        head = await git.head()
        if head and head != theirs:
            await self._push(git, cfg.branch)
            message = message or (await git.run("log", "-1", "--format=%s")).strip()
            app.events.log("sync", f"Pushed to {cfg.repository or 'the repository'}: {message}", commit=head)
            status = "pushed"
        else:
            status, message = "unchanged", "Already up to date"
        await asyncio.to_thread(_save, folder, "exported", sorted(export.paths))
        if export.skipped_large:
            app.events.log("sync", f"{export.skipped_large} files are over {cfg.max_file_mb} MB and were left out. Turn on Git LFS to include them.", level="warning")
        if size > cfg.warn_repo_mb * 1e6:
            app.events.log("sync", f"The repository holds {size / 1e6:.0f} MB. GitHub recommends staying under 1 GB; consider metadata only, or an object store.",
                           level="warning")
        return {"status": status, "commit_sha": head, "message": message, "files": len(changes), "images": images, "repo_bytes": size, "error": None,
                } | ({"message": f"{message} Uploaded {uploaded} originals."} if uploaded else {})

    # -- steps --------------------------------------------------------------------------------
    async def _prepare(self, git: Git, remote: str, branch: str, lfs: bool) -> None:
        self._say("Fetching from the repository")
        git.folder.mkdir(parents=True, exist_ok=True)
        if not (git.folder / ".git").exists():
            await git.run("init", "--quiet", f"--initial-branch={branch}")
            await git.run("remote", "add", "origin", remote)
        for lock in (git.folder / ".git").glob("*.lock"):  # left by a crash; this copy is only used here, under a lock
            lock.unlink(missing_ok=True)
        await git.run("remote", "set-url", "origin", remote)
        if (await git.run("symbolic-ref", "--short", "HEAD", ok=(0, 128))).strip() != branch:
            await git.run("symbolic-ref", "HEAD", f"refs/heads/{branch}")
        if lfs:
            if not shutil.which("git-lfs"):
                raise SyncStopped("Git LFS is turned on but not installed")
            await git.run("lfs", "install", "--local")
        for attempt in range(4):
            try:
                await git.run("fetch", "--quiet", "--prune", "origin", timeout=600)
                return
            except GitError as exc:
                if not exc.network or attempt == 3:
                    raise
                self._say(f"Connection problem; trying again ({attempt + 2} of 4)")
                await asyncio.sleep(backoff(attempt, 2))

    async def _contains(self, git: Git, ref: str, ancestor: str) -> bool:
        base = (await git.run("merge-base", ref, ancestor, ok=(0, 1))).strip()
        return base == await git.head(ancestor)

    async def _check_conflicts(self, git: Git, folder: Path, export: Export, remote_changed: set[str], tracking: str, strategy: Strategy | None,
                               kept: dict[str, str]) -> None:
        """Files changed on both sides since the last synchronisation."""
        clashes = []
        for path in sorted(remote_changed - DERIVED):
            if path not in export.text:
                continue  # binaries are named after their content and never edited in place
            now_there = (await git.run("show", f"{tracking}:{path}", ok=(0, 128))).encode()
            if now_there != export.text[path] and kept.get(path) != export.identity(path):
                clashes.append(path)
        if not clashes:
            return
        if strategy is None:
            raise SyncConflict(clashes)
        for path in clashes:
            if strategy == "remote":
                kept[path] = export.identity(path)
            else:
                kept.pop(path, None)
        await asyncio.to_thread(_save, folder, "kept", kept)
        self.app.events.log("sync", f"Kept {'the repository’s' if strategy == 'remote' else 'your'} version of {len(clashes)} files")

    def _write(self, folder: Path, export: Export, kept: dict[str, str]) -> set[str]:
        changed = set()
        for rel, data in export.text.items():
            path = folder / rel
            if kept.get(rel) == export.identity(rel):
                continue  # the user chose the repository's version of exactly this record
            current = path.read_bytes() if path.exists() else None
            if rel == "README.md" and current is not None and MARK.encode() not in current:
                continue  # the user's own README
            if current != data:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                changed.add(rel)
        for rel, (source, _) in export.binary.items():
            path = folder / rel
            if not path.exists() or path.stat().st_size != source.stat().st_size:
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, path)
                changed.add(rel)
        # Only remove what this library put there itself.
        for rel in set(_read(folder, "exported") or []) - export.paths:
            path = folder / rel
            if rel != "README.md" and path.is_file():
                path.unlink()
                changed.add(rel)
        return changed

    def _message(self, folder: Path, changes: list[tuple[str, str]]) -> str:
        meta = [(p, s) for p, s in changes if p.startswith(f"{BASE}/Metadata/")]
        added = [json.loads((folder / p).read_text("utf-8")) for p, s in meta if s == "A"]
        return commit_message(added, sum(s == "D" for _, s in meta), sum(s == "M" for _, s in meta))

    async def _push(self, git: Git, branch: str) -> None:
        for attempt in range(4):
            self._say("Pushing" if attempt == 0 else f"Connection problem; trying again ({attempt + 1} of 4)")
            try:
                await git.run("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", timeout=1800)
                await git.run("fetch", "--quiet", "origin", timeout=600)
                return
            except GitError as exc:
                if not exc.network or attempt == 3:
                    raise
                await asyncio.sleep(backoff(attempt, 2))

    async def _size(self, git: Git) -> int:
        values = dict(line.split(": ") for line in (await git.run("count-objects", "-v")).splitlines() if ": " in line)
        size = (int(values.get("size", 0)) + int(values.get("size-pack", 0))) * 1024
        lfs = git.folder / ".git" / "lfs" / "objects"
        return size + (sum(f.stat().st_size for f in lfs.rglob("*") if f.is_file()) if lfs.exists() else 0)

    async def _upload_originals(self) -> int:
        """Send originals to the object store, if one is connected. Same permission rule as GitHub."""
        store = open_store(self.app.settings.object_store, self.app.net)
        if store is None:
            return 0
        rows = self.db.all("SELECT a.id, a.local_path, a.sha256, a.format FROM assets a LEFT JOIN stored_objects o ON o.asset_id=a.id AND o.store=? "
                           "WHERE a.trashed_at IS NULL AND COALESCE(a.sync_override, a.github_sync_allowed)=1 AND o.asset_id IS NULL", (store.name,))
        prefix = self.app.settings.object_store.prefix.strip("/")
        for i, r in enumerate(rows):
            self._say(f"Storing originals ({i + 1} of {len(rows)})")
            file = self.app.library.resolve(r["local_path"])
            if not file.exists():
                continue
            key = "/".join(p for p in (prefix, r["sha256"][:2], r["sha256"] + file.suffix.lower()) if p)
            await store.put(key, file, r["sha256"], f"image/{'svg+xml' if r['format'].lower() == 'svg' else r['format'].lower()}")
            self.db.execute("INSERT OR REPLACE INTO stored_objects(asset_id, store, object_key, uploaded_at) VALUES (?,?,?,?)", (r["id"], store.name, key, time.time()))
        return len(rows)

    # -- connecting an account ------------------------------------------------------------------
    async def connect(self, token: str) -> dict:
        """Verify a token before saving it to the operating system's credential store."""
        user = await GitHubAPI(self.app.net, token.strip()).user()
        await asyncio.to_thread(secrets.set, "github_token", token)
        self.app.events.log("sync", f"Connected to GitHub as {user['login']}")
        return user

    async def disconnect(self) -> None:
        await asyncio.to_thread(secrets.delete, "github_token")
        self.app.events.log("sync", "Disconnected from GitHub")

    async def device_begin(self) -> dict:
        if not self.cfg.oauth_client_id:
            raise GitHubError("Add the client ID of your GitHub OAuth app in Settings, or use a token")
        self._device = await self.api().device_start(self.cfg.oauth_client_id)
        return {k: self._device[k] for k in ("user_code", "verification_uri", "expires_in", "interval")}

    async def device_check(self) -> dict | None:
        if not self._device:
            raise GitHubError("Start the sign-in first")
        token = await self.api().device_poll(self.cfg.oauth_client_id, self._device["device_code"])
        if not token:
            return None
        self._device = None
        return await self.connect(token)


def _entry(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {**row, "at": iso(row["ts"]), "error": None if row["status"] == "conflict" else row["error"]}


def _read(folder: Path, name: str) -> Any:
    try:
        return json.loads((folder / ".git" / f"muse-{name}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _save(folder: Path, name: str, data: Any) -> None:
    path = folder / ".git" / f"muse-{name}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), "utf-8")
    os.replace(tmp, path)
