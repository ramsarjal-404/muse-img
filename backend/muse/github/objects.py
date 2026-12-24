"""Optional storage for original files outside GitHub.

GitHub is a poor home for tens of gigabytes of images.  With an object store
connected, originals go there and the repository keeps the searchable index,
including the key of every stored file.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import shutil
import time
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, urlsplit

import httpx

from .. import secrets
from ..config import ObjectStoreSettings
from ..net import Net, backoff


class StoreError(RuntimeError):
    pass


class ObjectStore(Protocol):
    name: str

    async def put(self, key: str, file: Path, sha256: str, mime: str) -> None: ...


class FolderStore:
    """A folder on another disk, a network share or a synchronised drive."""

    def __init__(self, folder: str):
        self.root = Path(folder)
        self.name = f"folder:{self.root}"

    async def put(self, key: str, file: Path, sha256: str, mime: str) -> None:
        def copy() -> None:
            dest = self.root / key
            if dest.exists() and dest.stat().st_size == file.stat().st_size:
                return
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_name(dest.name + ".part")
            shutil.copyfile(file, part)
            os.replace(part, dest)

        if not self.root.is_dir():
            raise StoreError(f"The storage folder {self.root} is not available")
        await asyncio.to_thread(copy)


class S3Store:
    """Any S3-compatible service (AWS, Cloudflare R2, Backblaze B2, MinIO)."""

    def __init__(self, cfg: ObjectStoreSettings, net: Net):
        self.cfg, self.net = cfg, net
        self.name = f"s3:{cfg.endpoint}/{cfg.bucket}"
        self.access, self.secret = secrets.get("s3_access_key"), secrets.get("s3_secret_key")
        if not (cfg.endpoint.startswith(("https://", "http://127.0.0.1", "http://localhost")) and cfg.bucket and self.access and self.secret):
            raise StoreError("Add the endpoint (https), bucket, access key and secret key in Settings")

    def sign(self, method: str, url: str, sha256: str, now: float | None = None) -> dict[str, str]:
        """AWS Signature Version 4."""
        t = time.gmtime(now)
        stamp, day = time.strftime("%Y%m%dT%H%M%SZ", t), time.strftime("%Y%m%d", t)
        parts = urlsplit(url)
        headers = {"host": parts.netloc, "x-amz-content-sha256": sha256, "x-amz-date": stamp}
        signed = ";".join(sorted(headers))
        canonical = "\n".join([method, parts.path or "/", parts.query, *(f"{k}:{headers[k]}" for k in sorted(headers)), "", signed, sha256])
        scope = f"{day}/{self.cfg.region}/s3/aws4_request"
        to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
        key = f"AWS4{self.secret}".encode()
        for piece in (day, self.cfg.region, "s3", "aws4_request"):
            key = hmac.new(key, piece.encode(), hashlib.sha256).digest()
        signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
        return {**headers, "Authorization": f"AWS4-HMAC-SHA256 Credential={self.access}/{scope}, SignedHeaders={signed}, Signature={signature}"}

    async def put(self, key: str, file: Path, sha256: str, mime: str) -> None:
        url = f"{self.cfg.endpoint.rstrip('/')}/{quote(self.cfg.bucket)}/{quote(key)}"
        data = await asyncio.to_thread(file.read_bytes)
        for attempt in range(4):
            try:
                r = await self.net.client.put(url, content=data, headers={**self.sign("PUT", url, sha256), "Content-Type": mime}, timeout=300)
            except httpx.TransportError as exc:
                error = f"{type(exc).__name__}"
            else:
                if r.status_code < 300:
                    return
                error = f"HTTP {r.status_code}"
                if r.status_code < 500 and r.status_code != 429:
                    break
            await asyncio.sleep(backoff(attempt))
        raise StoreError(f"The object store refused {key}: {error}")


def open_store(cfg: ObjectStoreSettings, net: Net) -> ObjectStore | None:
    if cfg.kind == "folder":
        if not cfg.folder:
            raise StoreError("Choose a storage folder in Settings")
        return FolderStore(cfg.folder)
    if cfg.kind == "s3":
        return S3Store(cfg, net)
    return None
