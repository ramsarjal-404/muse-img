"""The local HTTP server behind the interface, the extension and the MCP server.

It listens on 127.0.0.1 only.  Web pages open in the user's browser can still
send requests to local addresses, so every request is checked: the Host header
must be local (stops DNS rebinding), anything a browser marks as coming from
another site is refused, and the extension must present its pairing token.
"""

from __future__ import annotations

import asyncio
import os
import secrets as rng
import socket
import sys
import threading
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response

from .. import __version__
from ..acquire import Rejected
from ..agent.manager import JobError
from ..ai.model import ModelMissing
from ..config import muse_home
from ..core import AlreadyRunning, Muse
from ..github.api import GitHubError
from ..github.sync import SyncStopped
from ..library.categories import CategoryError
from ..netguard import BlockedAddress
from .routes import NotFound, router

WEBUI = Path(__file__).resolve().parents[1] / "webui"
EXTENSION_PATHS = ("/api/ping", "/api/capture")
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self' ipc: http://ipc.localhost; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")


def extension_token() -> str:
    """A pairing code for the Chrome extension, created once per installation."""
    path = muse_home() / "extension-token"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rng.token_urlsafe(24), "utf-8")
    return path.read_text("utf-8").strip()


def refusal(request: Request) -> str | None:
    host = request.headers.get("host", "").rsplit(":", 1)[0].strip("[]").lower()
    if host not in ("127.0.0.1", "localhost", "::1", "testserver"):
        return "Muse only answers on this computer"
    path, origin = request.url.path, request.headers.get("origin", "")
    if not path.startswith("/api/"):
        return None
    pairing = request.headers.get("x-muse-token")
    # Browsers leave the origin out of some extension requests, so a code is checked whenever one is sent.
    if pairing is not None or origin.startswith(("chrome-extension://", "moz-extension://")):
        if path in EXTENSION_PATHS and rng.compare_digest((pairing or "").encode(), extension_token().encode()):
            return None
        return "Pair the extension with the code shown in Muse settings"
    if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
        return "Requests from other websites are not accepted"
    if request.headers.get("sec-fetch-site", "none") not in ("none", "same-origin"):
        return "Requests from other websites are not accepted"
    return None


def create_app(muse: Muse, *, resume_jobs: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await muse.start(resume_jobs=resume_jobs)
        try:
            yield
        finally:
            await muse.close()

    api = FastAPI(title="Muse", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
    api.state.muse = muse

    @api.middleware("http")
    async def guard(request: Request, call_next):
        if why := refusal(request):
            return JSONResponse({"error": why}, 403)
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", CSP)
        return response

    async def problem(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, 404 if isinstance(exc, NotFound) else 503 if isinstance(exc, ModelMissing) else 400)

    for kind in (NotFound, JobError, CategoryError, GitHubError, SyncStopped, Rejected, ModelMissing, BlockedAddress, ValueError):
        api.add_exception_handler(kind, problem)

    @api.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"][1:])
        return JSONResponse({"error": f"{where}: {first['msg']}".strip(": ")}, 422)

    api.include_router(router, prefix="/api")

    @api.get("/{path:path}", include_in_schema=False)
    async def interface(path: str) -> Response:
        if path.startswith("api/"):
            return JSONResponse({"error": "Not found"}, 404)
        root = WEBUI.resolve()
        file = (root / path).resolve()
        if path and file.is_relative_to(root) and file.is_file():
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        index = root / "index.html"
        if not index.exists():
            return Response("The interface has not been built. Run: npm --prefix frontend install && npm --prefix frontend run build", 503,
                            media_type="text/plain")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return api


def _in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _follow_parent(pid: int, stop) -> None:
    """End when the desktop window's process ends, however it ended."""
    def wait() -> None:
        if os.name == "nt":
            import ctypes

            kernel = ctypes.windll.kernel32
            kernel.OpenProcess.restype = ctypes.c_void_p
            handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
            if handle:
                kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0xFFFFFFFF)
        else:
            import time

            while True:
                try:
                    os.kill(pid, 0)
                except OSError:
                    break
                time.sleep(1)
        stop()

    threading.Thread(target=wait, daemon=True, name="parent-watch").start()


def serve(port: int = 8765, *, open_browser: bool = False, parent_pid: int | None = None) -> int:
    import uvicorn

    url = f"http://127.0.0.1:{port}"
    if _in_use(port):
        print(f"Port {port} is already in use. If Muse is running, open {url}", file=sys.stderr)
        if open_browser:
            webbrowser.open(url)
        return 3
    try:
        muse = Muse()
    except AlreadyRunning as exc:
        print(f"{exc}.", file=sys.stderr)
        return 2
    server = uvicorn.Server(uvicorn.Config(create_app(muse), host="127.0.0.1", port=port, log_level="warning", access_log=False,
                                           timeout_graceful_shutdown=3))

    async def run() -> None:
        if parent_pid:
            loop = asyncio.get_running_loop()
            _follow_parent(parent_pid, lambda: loop.call_soon_threadsafe(setattr, server, "should_exit", True))
        task = asyncio.create_task(server.serve())
        while not server.started and not task.done():
            await asyncio.sleep(0.05)
        if server.started:
            print(f"Muse is ready at {url}", flush=True)
            if open_browser:
                webbrowser.open(url)
        await task

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    return 0
