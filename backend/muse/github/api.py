"""The few GitHub REST calls Muse needs."""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from ..net import Net

API = "https://api.github.com"
FULL_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")


class GitHubError(RuntimeError):
    pass


class GitHubAPI:
    def __init__(self, net: Net, token: str | None):
        self.net, self.token = net, token

    async def _call(self, method: str, path: str, **kw: Any) -> Any:
        if not self.token:
            raise GitHubError("Connect GitHub in Settings first")
        try:
            r = await self.net.client.request(method, API + path, timeout=30, headers={
                "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}, **kw)
        except httpx.HTTPError as exc:
            raise GitHubError(f"GitHub could not be reached: {type(exc).__name__}") from exc
        if r.status_code == 401:
            raise GitHubError("GitHub did not accept the token. It may have expired or been revoked.")
        if r.status_code in (403, 429) and r.headers.get("x-ratelimit-remaining") == "0":
            minutes = max(1, round((int(r.headers.get("x-ratelimit-reset", 0)) - time.time()) / 60))
            raise GitHubError(f"GitHub's request limit is reached; try again in {minutes} minutes")
        if r.status_code == 404:
            raise GitHubError("GitHub cannot find that repository, or the token has no access to it")
        if r.status_code >= 400:
            try:
                body = r.json()
                detail = "; ".join([body.get("message", "")] + [e.get("message", "") for e in body.get("errors", []) if isinstance(e, dict)])
            except ValueError:
                detail = f"HTTP {r.status_code}"
            raise GitHubError(f"GitHub refused the request: {detail.strip('; ')[:200]}")
        return r.json()

    async def user(self) -> dict:
        me = await self._call("GET", "/user")
        return {"login": me["login"], "name": me.get("name"), "avatar": me.get("avatar_url")}

    async def repositories(self) -> list[dict]:
        rows = await self._call("GET", "/user/repos", params={"per_page": 100, "sort": "updated", "affiliation": "owner,collaborator"})
        return [_repo(r) for r in rows if (r.get("permissions") or {}).get("push")]

    async def repository(self, full_name: str) -> dict:
        if not FULL_NAME.match(full_name):
            raise GitHubError("Write the repository as owner/name")
        return _repo(await self._call("GET", f"/repos/{full_name}"))

    async def create(self, name: str) -> dict:
        """Always private; making a repository public is left to the user on GitHub."""
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", name):
            raise GitHubError("Use letters, numbers, dots, dashes and underscores for the name")
        return _repo(await self._call("POST", "/user/repos", json={
            "name": name, "private": True, "auto_init": False, "description": "Visual reference library kept by Muse"}))

    # -- sign in with a code (needs the user's own OAuth app) -----------------------------
    async def device_start(self, client_id: str) -> dict:
        r = await self.net.client.post("https://github.com/login/device/code", data={"client_id": client_id, "scope": "repo"},
                                       headers={"Accept": "application/json"}, timeout=30)
        body = r.json()
        if "device_code" not in body:
            raise GitHubError(body.get("error_description") or "GitHub did not start the sign-in")
        return body

    async def device_poll(self, client_id: str, device_code: str) -> str | None:
        r = await self.net.client.post("https://github.com/login/oauth/access_token", timeout=30, headers={"Accept": "application/json"}, data={
            "client_id": client_id, "device_code": device_code, "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        body = r.json()
        if token := body.get("access_token"):
            return token
        if body.get("error") in ("authorization_pending", "slow_down"):
            return None
        raise GitHubError(body.get("error_description") or "The sign-in was not completed")


def _repo(r: dict) -> dict:
    return {"full_name": r["full_name"], "private": r["private"], "url": r["html_url"], "size_kb": r.get("size", 0),
            "default_branch": r.get("default_branch") or "main", "writable": bool((r.get("permissions") or {}).get("push"))}
