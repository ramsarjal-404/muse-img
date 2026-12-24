"""Fetch the bytes of one image, or explain precisely why that was not possible.

Order of attempts for a candidate: best URL, then each alternative URL, and for
images found in the browser, the browser session itself.  Partial files are kept
next to a small state file so an interrupted download resumes with a Range
request.  Nothing here decides whether the bytes are a good image - see
``validate.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..net import RETRY_STATUS, AccessRestricted, HostUnavailable, Net, UntrustedCertificate, backoff, retry_after
from ..netguard import BlockedAddress

ACCEPT = "image/avif,image/webp,image/png,image/svg+xml,image/*;q=0.9,*/*;q=0.5"


class DownloadFailed(Exception):
    """Permanent for this URL: gone, wrong content, too large."""


class StorageFull(Exception):
    pass


@dataclass
class Download:
    path: Path
    url: str
    size: int
    sha256: str
    attempts: int
    method: str  # http | browser


BrowserFetch = Callable[[str, str, int], Awaitable[tuple[int, dict[str, str], bytes]]]


def looks_like_markup(head: bytes, content_type: str) -> bool:
    start = head.lstrip(b"\xef\xbb\xbf \t\r\n")[:400].lower()
    if start.startswith((b"<!doctype html", b"<html", b"<head", b"{", b"[")):
        return True
    return "text/html" in content_type and b"<svg" not in start


class Downloader:
    def __init__(self, net: Net, incoming: Path, browser_fetch: BrowserFetch | None = None,
                 log: Callable[..., None] = lambda *a, **k: None):
        self.net, self.incoming, self.browser_fetch, self.log = net, incoming, browser_fetch, log
        incoming.mkdir(parents=True, exist_ok=True)

    async def fetch(self, urls: list[str], *, referer: str = "", via_browser: bool = False,
                    accept: Callable[[Path], str | None] | None = None) -> Download:
        """Try each URL in turn. ``accept`` may veto a file (returns the reason)."""
        problems: list[Exception] = []
        for url in dict.fromkeys(u for u in urls if u):
            try:
                result = await self._http(url, referer)
            except (AccessRestricted, DownloadFailed, BlockedAddress, httpx.HTTPError, TimeoutError) as exc:
                problems.append(exc)
                if via_browser and self.browser_fetch and isinstance(exc, (AccessRestricted, httpx.HTTPError)):
                    # The page was shown in the user's own session, so ask that
                    # same session. If it says no as well, that is the answer.
                    try:
                        result = await self._browser(url, referer)
                    except (AccessRestricted, DownloadFailed, BlockedAddress) as exc2:
                        problems.append(exc2)
                        continue
                    except Exception as exc2:
                        problems.append(DownloadFailed(f"Browser could not load the image: {exc2}"))
                        continue
                else:
                    continue
            if accept and (reason := await asyncio.to_thread(accept, result.path)):
                result.path.unlink(missing_ok=True)
                problems.append(DownloadFailed(reason))
                continue
            return result
        if not problems:
            raise DownloadFailed("No image address was available")
        restricted = [p for p in problems if isinstance(p, AccessRestricted)]
        raise restricted[0] if restricted and len(restricted) == len(problems) else problems[-1]

    def _paths(self, url: str) -> tuple[Path, Path]:
        stem = hashlib.sha256(url.encode()).hexdigest()[:32]
        return self.incoming / f"{stem}.part", self.incoming / f"{stem}.json"

    async def _http(self, url: str, referer: str) -> Download:
        limits = self.net.store.get().limits
        max_bytes = limits.max_file_mb * 1_000_000
        part, state = self._paths(url)
        last: Exception | None = None
        attempt = 0
        for attempt in range(limits.max_retries + 1):
            wait = None
            try:
                async with asyncio.timeout(limits.download_timeout_s * (2 if part.exists() else 1)):
                    size = await self._stream(url, referer, part, state, max_bytes)
                digest = await asyncio.to_thread(_sha256, part)
                done = part.with_suffix(".bin")
                os.replace(part, done)
                state.unlink(missing_ok=True)
                return Download(done, url, size, digest, attempt + 1, "http")
            except _Retry as exc:
                last, wait = exc.cause, exc.wait
            except UntrustedCertificate:
                raise
            except (httpx.TransportError, TimeoutError) as exc:
                last = exc
            except (DownloadFailed, AccessRestricted, BlockedAddress):
                part.unlink(missing_ok=True)
                state.unlink(missing_ok=True)
                raise
            if attempt < limits.max_retries:
                pause = backoff(attempt) if wait is None else min(wait, 120)
                self.log("download.retry", f"Retrying in {pause:.0f}s: {_describe(last)}", level="warning", url=url)
                await asyncio.sleep(pause)
        # The partial file stays so a later run can resume it.
        if isinstance(last, (httpx.ConnectError, httpx.ConnectTimeout)):
            raise HostUnavailable(f"Could not connect to {urlsplit(url).netloc}")
        raise httpx.ReadError(f"{_describe(last)} after {attempt + 1} attempts")

    async def _stream(self, url: str, referer: str, part: Path, state: Path, max_bytes: int) -> int:
        headers = {"Accept": ACCEPT}
        if referer.startswith("http"):
            headers["Referer"] = referer
        have = part.stat().st_size if part.exists() else 0
        tag = _read_state(state).get("etag") if have else None
        if have and tag:
            headers["Range"], headers["If-Range"] = f"bytes={have}-", tag
        else:
            have = 0
        r = await self.net.send(url, stream=True, headers=headers)
        try:
            code = r.status_code
            if code in (401, 402, 403, 407, 451) or "cf-mitigated" in r.headers:
                raise AccessRestricted(f"{urlsplit(url).netloc} declined the download (HTTP {code})")
            if code == 416:
                part.unlink(missing_ok=True)
                raise _Retry(httpx.ReadError("partial file no longer matches"), 0)
            if code in RETRY_STATUS:
                wait = retry_after(r)
                if code == 429:
                    self.net.pacer.hold(url, min(wait or 20, 120))
                raise _Retry(httpx.HTTPStatusError(f"HTTP {code}", request=r.request, response=r), wait)
            if code not in (200, 206):
                raise DownloadFailed(f"HTTP {code}" + (" - the link has expired" if code in (404, 410) else ""))
            if code == 200:
                have = 0
            length = int(r.headers.get("content-length") or 0)
            if have + length > max_bytes:
                raise DownloadFailed(f"File is {(have + length) / 1e6:.0f} MB, over the {max_bytes / 1e6:.0f} MB limit")
            etag = r.headers.get("etag", "")
            if etag and not etag.startswith("W/"):
                state.write_text(json.dumps({"etag": etag, "url": url}), "utf-8")
            else:
                state.unlink(missing_ok=True)
            total, first = have, have == 0
            ctype = r.headers.get("content-type", "").lower()
            encoded = "content-encoding" in r.headers
            try:
                with part.open("ab" if have else "wb") as fh:
                    async for chunk in r.aiter_bytes(65536):
                        if first:
                            first = False
                            if looks_like_markup(chunk, ctype):
                                raise DownloadFailed("The address returned a web page, not an image")
                        total += len(chunk)
                        if total > max_bytes:
                            raise DownloadFailed(f"File exceeds the {max_bytes / 1e6:.0f} MB limit")
                        fh.write(chunk)
            except OSError as exc:
                if exc.errno == 28:
                    raise StorageFull("The disk is full") from exc
                raise
            if total == 0:
                raise DownloadFailed("The server sent an empty file")
            if length and not encoded and total < have + length:
                raise _Retry(httpx.ReadError(f"connection closed at {total} of {have + length} bytes"), None)
            return total
        finally:
            await r.aclose()

    async def _browser(self, url: str, referer: str) -> Download:
        limits = self.net.store.get().limits
        assert self.browser_fetch is not None
        status, headers, body = await self.browser_fetch(url, referer, limits.download_timeout_s)
        if status in (401, 402, 403, 407, 429, 451):
            raise AccessRestricted(f"{urlsplit(url).netloc} declined the download (HTTP {status})")
        if status >= 300 or not body:
            raise DownloadFailed(f"HTTP {status}")
        if looks_like_markup(body[:1000], headers.get("content-type", "")):
            raise DownloadFailed("The address returned a web page, not an image")
        if len(body) > limits.max_file_mb * 1_000_000:
            raise DownloadFailed("File exceeds the size limit")
        done = self._paths(url)[0].with_suffix(".bin")
        await asyncio.to_thread(done.write_bytes, body)
        return Download(done, url, len(body), hashlib.sha256(body).hexdigest(), 1, "browser")


class _Retry(Exception):
    def __init__(self, cause: Exception, wait: float | None):
        self.cause, self.wait = cause, wait


def _describe(exc: Exception | None) -> str:
    text = str(exc) if exc else ""
    return text or type(exc).__name__


def _read_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()
