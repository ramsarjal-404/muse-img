"""A small website on this computer that behaves well, badly, or not at all."""

from __future__ import annotations

import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from conftest import picture

HTML = "text/html; charset=utf-8"


class Site:
    def __init__(self):
        self.pages: dict[str, tuple[int, str, bytes]] = {}
        self.hits: list[str] = []
        self.down = False
        self.flaky: dict[str, int] = {}  # path -> times to break the connection first
        site = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a): ...

            def do_GET(self):
                path = self.path.split("?")[0]
                site.hits.append(self.path)
                if site.down:
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.close_connection = True
                    return
                status, kind, body = site.pages.get(self.path) or site.pages.get(path) or (404, HTML, b"<h1>Not found</h1>")
                start = 0
                if (rng := self.headers.get("Range")) and status == 200:
                    start = int(rng.removeprefix("bytes=").split("-")[0])
                    status = 206
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", '"1"')
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
                body = body[start:]
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if site.flaky.get(path, 0) > 0:
                    site.flaky[path] -= 1
                    self.wfile.write(body[: len(body) // 2])
                    self.wfile.flush()
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.close_connection = True
                    return
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.host = f"127.0.0.1:{self.server.server_address[1]}"
        self.url = f"http://{self.host}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def put(self, path: str, body: bytes | str, kind: str = "image/jpeg", status: int = 200) -> str:
        self.pages[path] = (status, kind, body.encode() if isinstance(body, str) else body)
        return self.url + path

    def photo(self, seed: int, **kw) -> str:
        return self.put(f"/img/{seed}.jpg", picture(seed, **kw))

    def close(self):
        self.server.shutdown()
        self.server.server_close()
