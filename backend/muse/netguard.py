"""Outbound request rules: public http(s) hosts only, and robots.txt."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from urllib.parse import urlsplit

import httpx


class BlockedAddress(ValueError):
    pass


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%")[0])
    return addr.is_global and not addr.is_multicast


async def check_url(url: str, allow_local_hosts: frozenset[str] = frozenset()) -> None:
    """Refuse non-http schemes and private addresses.

    Image URLs come out of untrusted pages, so without this a page could point
    the downloader at services on the user's own machine or network.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BlockedAddress(f"Unsupported address: {url[:120]}")
    if parts.netloc.lower() in allow_local_hosts:
        return
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            parts.hostname, parts.port or 443, type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise httpx.ConnectError(f"Could not resolve {parts.hostname}") from exc
    if not infos or not all(_is_public(i[4][0]) for i in infos):
        raise BlockedAddress(f"{parts.hostname} resolves to a private address")


class Robots:
    """Cached robots.txt lookups. Longest match wins, as in RFC 9309."""

    TTL = 6 * 3600

    def __init__(self, client: httpx.AsyncClient, agent: str = "MuseVisualAgent"):
        self._client, self._agent = client, agent
        self._cache: dict[str, tuple[float, list[tuple[bool, str]] | None, float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _rules(self, origin: str):
        lock = self._locks.setdefault(origin, asyncio.Lock())
        async with lock:
            hit = self._cache.get(origin)
            if hit and time.monotonic() - hit[0] < self.TTL:
                return hit[1], hit[2]
            rules: list[tuple[bool, str]] | None = []
            delay = 0.0
            try:
                r = await self._client.get(origin + "/robots.txt", timeout=15)
                if r.status_code >= 500:
                    rules = None  # RFC 9309: unreachable means assume disallowed
                elif r.status_code < 400:
                    rules, delay = parse_robots(r.text, self._agent)
            except httpx.HTTPError:
                rules = None
            ttl_start = time.monotonic() if rules is not None else time.monotonic() - self.TTL + 120
            self._cache[origin] = (ttl_start, rules, delay)
            return rules, delay

    async def allowed(self, url: str) -> bool:
        p = urlsplit(url)
        rules, _ = await self._rules(f"{p.scheme}://{p.netloc}")
        if rules is None:
            return False
        return match_rules(rules, (p.path or "/") + (f"?{p.query}" if p.query else ""))

    async def crawl_delay(self, url: str) -> float:
        p = urlsplit(url)
        return min((await self._rules(f"{p.scheme}://{p.netloc}"))[1], 30.0)


def parse_robots(text: str, agent: str) -> tuple[list[tuple[bool, str]], float]:
    groups: list[tuple[list[str], list[tuple[bool, str]], list[float]]] = []
    agents: list[str] = []
    fresh = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (s.strip() for s in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if not fresh:
                agents = []
                groups.append((agents, [], []))
            agents.append(value.lower())
            fresh = True
        elif groups:
            if key in ("allow", "disallow"):
                fresh = False
                if value:
                    groups[-1][1].append((key == "allow", value))
            elif key == "crawl-delay":
                fresh = False
                try:
                    groups[-1][2].append(float(value))
                except ValueError:
                    pass
    name = agent.lower()
    chosen = [g for g in groups if any(a != "*" and a in name for a in g[0])] or [
        g for g in groups if "*" in g[0]
    ]
    rules = [r for g in chosen for r in g[1]]
    delays = [d for g in chosen for d in g[2]]
    return rules, max(delays, default=0.0)


def match_rules(rules: list[tuple[bool, str]], path: str) -> bool:
    best_len, verdict = -1, True
    for allow, pattern in rules:
        if _robots_match(pattern, path):
            n = len(pattern)
            if n > best_len or (n == best_len and allow):
                best_len, verdict = n, allow
    return verdict


def _robots_match(pattern: str, path: str) -> bool:
    anchored = pattern.endswith("$")
    pieces = (pattern[:-1] if anchored else pattern).split("*")
    if not path.startswith(pieces[0]):
        return False
    pos = len(pieces[0])
    for piece in pieces[1:]:
        found = path.find(piece, pos)
        if found < 0:
            return False
        pos = found + len(piece)
    if anchored:
        return pos == len(path) or (len(pieces) > 1 and path.endswith(pieces[-1]))
    return True


__all__ = ["BlockedAddress", "Robots", "check_url", "match_rules", "parse_robots"]
