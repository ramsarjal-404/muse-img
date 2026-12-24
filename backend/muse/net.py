"""Shared HTTP client: per-host pacing, retries with backoff, safe redirects."""

from __future__ import annotations

import asyncio
import json
import random
import ssl
import time
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from .config import SettingsStore, muse_home
from .netguard import Robots, check_url

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


class AccessRestricted(Exception):
    """The site declined access. Muse records it and moves on; it never works around it."""


class HostUnavailable(httpx.ConnectError):
    """Nothing is wrong with this image; its server cannot be reached or trusted right now."""


class UntrustedCertificate(HostUnavailable):
    pass


class RateLimited(Exception):
    def __init__(self, host: str, wait: float):
        span = f"{wait / 3600:.0f} hours" if wait > 5400 else f"{wait / 60:.0f} minutes" if wait > 90 else f"{wait:.0f} seconds"
        super().__init__(f"{host} has reached its request limit; resting it for {span}")
        self.host, self.wait = host, wait


# Seconds between requests, from each service's published limits.
HOST_INTERVAL = {
    "api.openverse.org": 3.2,  # anonymous: 20 per minute
    "commons.wikimedia.org": 1.0,
    "upload.wikimedia.org": 1.0,
    "collectionapi.metmuseum.org": 0.25,
    "openaccess-api.clevelandart.org": 0.5,
    "api.vam.ac.uk": 0.6,
    "framemark.vam.ac.uk": 0.5,
    "api.unsplash.com": 1.0,
    "api.pexels.com": 1.0,
    "www.behance.net": 4.0,
    "dribbble.com": 4.0,
}


def tls_context() -> ssl.SSLContext:
    """Verify certificates against the operating system's trust store.

    Company proxies and antivirus products install their own root certificate
    there; Python's bundled list does not know it and would refuse every site.
    """
    import truststore

    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


class HostPacer:
    def __init__(self, store: SettingsStore):
        self._store = store
        self._next: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def wait(self, url: str, extra: float = 0.0) -> None:
        host = urlsplit(url).netloc.lower()
        gap = max(HOST_INTERVAL.get(host, 0.0), self._store.get().limits.host_interval_s, extra)
        async with self._locks.setdefault(host, asyncio.Lock()):
            delay = self._next.get(host, 0.0) - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next[host] = time.monotonic() + gap

    def hold(self, url: str, seconds: float) -> None:
        """A server said Retry-After: nobody calls that host until then."""
        host = urlsplit(url).netloc.lower()
        self._next[host] = max(self._next.get(host, 0.0), time.monotonic() + seconds)


class RestList:
    """Hosts that asked for a long pause, remembered across restarts."""

    def __init__(self) -> None:
        self._file = muse_home() / "resting.json"
        try:
            self._until = {k: float(v) for k, v in json.loads(self._file.read_text("utf-8")).items()}
        except (OSError, ValueError, AttributeError):
            self._until = {}

    def remaining(self, host: str) -> float:
        return max(0.0, self._until.get(host.lower(), 0.0) - time.time())

    def add(self, host: str, seconds: float) -> None:
        self._until[host.lower()] = time.time() + seconds
        self._until = {k: v for k, v in self._until.items() if v > time.time()}
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            self._file.write_text(json.dumps(self._until), "utf-8")
        except OSError:
            pass


def retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return None


def backoff(attempt: int, base: float = 1.0, cap: float = 60.0) -> float:
    """1, 2, 4, 8 ... seconds with jitter so parallel downloads do not retry in step."""
    return min(cap, base * 2**attempt) * random.uniform(0.75, 1.25)


class Net:
    def __init__(self, store: SettingsStore, transport: httpx.AsyncBaseTransport | None = None):
        self.store = store
        self.pacer = HostPacer(store)
        self.resting = RestList()
        tls = tls_context()
        self.client = httpx.AsyncClient(
            verify=tls,
            headers={"User-Agent": store.get().user_agent},
            timeout=httpx.Timeout(30, connect=15),
            limits=httpx.Limits(max_connections=24, max_keepalive_connections=12),
            follow_redirects=False,
            transport=transport,
        )
        self.robots = Robots(httpx.AsyncClient(verify=tls, headers={"User-Agent": store.get().user_agent},
                                               follow_redirects=True, transport=transport))

    def local_hosts(self) -> frozenset[str]:
        """Loopback hosts the user explicitly allowed for their own site."""
        return frozenset(
            urlsplit(s.url).netloc.lower() for s in self.store.get().custom_sites if s.enabled and s.allow_local
        )

    async def send(self, url: str, *, stream: bool = False, max_redirects: int = 6, **kw: Any) -> httpx.Response:
        """GET with every redirect hop checked against the address rules."""
        for _ in range(max_redirects + 1):
            await check_url(url, self.local_hosts())
            await self.pacer.wait(url)
            request = self.client.build_request("GET", url, **kw)
            try:
                response = await self.client.send(request, stream=stream)
            except httpx.ConnectError as exc:
                if "certificate" in str(exc).lower():
                    # Usually security software that inspects HTTPS and could not
                    # verify the site. Muse never turns verification off.
                    raise UntrustedCertificate(f"This computer does not trust the certificate shown for {urlsplit(url).netloc}") from exc
                raise
            location = response.headers.get("location")
            if response.status_code in (301, 302, 303, 307, 308) and location:
                await response.aclose()
                next_url = urljoin(str(response.url), location)
                if urlsplit(next_url).netloc != urlsplit(url).netloc and "headers" in kw:
                    # Never carry an API key to a different host.
                    kw["headers"] = {k: v for k, v in kw["headers"].items() if k.lower() != "authorization"}
                url = next_url
                kw.pop("params", None)
                continue
            return response
        raise httpx.TooManyRedirects(f"Too many redirects for {url}")

    async def json(self, url: str, *, params: dict | None = None, headers: dict | None = None,
                   retries: int | None = None) -> Any:
        """Call a JSON API, retrying transient failures."""
        limits = self.store.get().limits
        attempts = (limits.max_retries if retries is None else retries) + 1
        host = urlsplit(url).netloc
        if (left := self.resting.remaining(host)) > 0:
            raise RateLimited(host, left)
        last: Exception | None = None
        for attempt in range(attempts):
            try:
                r = await self.send(url, params=params, headers=headers or {})
            except UntrustedCertificate:
                raise
            except (httpx.TransportError, TimeoutError) as exc:
                last = exc
            else:
                if r.status_code < 300:
                    if "json" not in r.headers.get("content-type", ""):
                        raise AccessRestricted(f"{host} returned a web page instead of data")
                    return r.json()
                if r.status_code in (401, 402, 403, 451) or "cf-mitigated" in r.headers:
                    raise AccessRestricted(f"{host} declined access (HTTP {r.status_code})")
                if r.status_code not in RETRY_STATUS:
                    r.raise_for_status()
                wait = retry_after(r)
                if r.status_code == 429:
                    self.pacer.hold(url, min(wait or 30.0, 120.0))
                    if (wait or 0) > 120:
                        self.resting.add(host, wait or 0)
                        raise RateLimited(host, wait or 0)
                last = httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
            if attempt + 1 < attempts:
                await asyncio.sleep(backoff(attempt))
        raise last or RuntimeError("request failed")

    async def aclose(self) -> None:
        await self.client.aclose()
        await self.robots._client.aclose()
