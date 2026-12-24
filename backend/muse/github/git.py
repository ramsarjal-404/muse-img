"""A small async wrapper around the git command line."""

from __future__ import annotations

import asyncio
import base64
import os
import re
import subprocess
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_AUTH = re.compile(r"authentication failed|could not read username|invalid username or|403|401|permission to .* denied|access denied", re.I)
_NETWORK = re.compile(r"could not resolve|timed out|timeout|connection (?:was )?(?:reset|refused|aborted)|failed to connect|early eof|"
                      r"remote end hung up|ssl|certificate|network|\b50\d\b|unable to access", re.I)
_REJECTED = re.compile(r"non-fast-forward|fetch first|\[rejected\]|cannot lock ref|stale info", re.I)


class GitError(RuntimeError):
    def __init__(self, message: str, output: str = ""):
        super().__init__(message)
        self.output = output

    @property
    def rejected(self) -> bool:
        return bool(_REJECTED.search(self.output))

    @property
    def auth(self) -> bool:
        return not self.rejected and bool(_AUTH.search(self.output))

    @property
    def network(self) -> bool:
        return not self.rejected and not self.auth and bool(_NETWORK.search(self.output))


class Git:
    """Runs git inside one folder. A token travels in the environment only.

    Passing it on the command line would show it to every other program, and
    storing it in .git/config would leave it on disk.
    """

    def __init__(self, folder: Path, token: str | None = None):
        self.folder, self._token = folder, token

    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_CONFIG_", "MUSE_"))}
        config = [("core.autocrlf", "false"), ("core.longpaths", "true"), ("commit.gpgsign", "false"), ("gc.auto", "0")]
        if os.name == "nt":  # use the certificates Windows trusts
            config.append(("http.sslBackend", "schannel"))
        if self._token:
            basic = base64.b64encode(f"x-access-token:{self._token}".encode()).decode()
            config += [("http.https://github.com/.extraheader", f"AUTHORIZATION: basic {basic}"), ("credential.helper", "")]
        env.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C", "GIT_CONFIG_COUNT": str(len(config))})
        for i, (k, v) in enumerate(config):
            env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = k, v
        return env

    async def run(self, *args: str, ok: tuple[int, ...] = (0,), timeout: float = 120, stdin: bytes | None = None) -> str:
        try:
            proc = await asyncio.create_subprocess_exec(
                "git", *args, cwd=self.folder, env=self._env(), stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, creationflags=NO_WINDOW)
        except FileNotFoundError:
            raise GitError("Git is not installed on this computer") from None
        try:
            out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
        except BaseException as exc:
            proc.kill()
            await proc.wait()
            if isinstance(exc, TimeoutError):
                raise GitError(f"git {args[0]} timed out", "timed out") from None
            raise
        text = out.decode("utf-8", "replace")
        if proc.returncode not in ok:
            detail = self._redact((err.decode("utf-8", "replace") + text).strip())
            raise GitError(f"git {args[0]} failed: {detail[-400:]}", detail)
        return text

    def _redact(self, text: str) -> str:
        if self._token:
            text = text.replace(self._token, "[hidden]")
        return re.sub(r"(https?://)[^/@\s]+@", r"\1", text)

    async def head(self, ref: str = "HEAD") -> str | None:
        out = await self.run("rev-parse", "--verify", "--quiet", ref, ok=(0, 1, 128))
        return out.strip() or None

    async def paths(self, *args: str) -> list[str]:
        """Output of a git command that prints NUL separated paths (-z)."""
        return [p for p in (await self.run(*args)).split("\0") if p]
