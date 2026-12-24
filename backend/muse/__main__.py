"""Command line entry point: ``muse serve | collect | search | sync | model | browser | doctor | mcp``."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="muse", description="Muse - Visual Intelligence Agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the local application server")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--open", action="store_true", help="open the interface in the default browser")
    s.add_argument("--parent-pid", type=int, help=argparse.SUPPRESS)
    c = sub.add_parser("collect", help="run one research job in the terminal")
    c.add_argument("objective")
    c.add_argument("--target", type=int)
    c.add_argument("--minutes", type=int)
    c.add_argument("--sources", help="comma-separated, for example wikimedia,met")
    f = sub.add_parser("search", help="search the library")
    f.add_argument("query")
    f.add_argument("--limit", type=int, default=10)
    sub.add_parser("sync", help="synchronise with the configured repository")
    sub.add_parser("model", help="download the local vision model")
    sub.add_parser("browser", help="download the research browser (Chromium); without it Muse uses Edge or Chrome")
    sub.add_parser("doctor", help="check that everything Muse needs is in place")
    sub.add_parser("mcp", help="run the MCP server over stdio")
    a = p.parse_args(argv)
    if a.cmd == "serve":
        from .api.server import serve

        return serve(a.port, open_browser=a.open, parent_pid=a.parent_pid)
    if a.cmd == "mcp":
        from .mcp.server import run

        run()
        return 0
    if a.cmd == "browser":
        return _install_browser()
    from .core import AlreadyRunning

    try:
        return asyncio.run(_offline(a))
    except AlreadyRunning as exc:
        print(f"{exc}. Use the app window, or close it first.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def _install_browser() -> int:
    import os
    import subprocess

    from playwright._impl._driver import compute_driver_executable, get_driver_env

    from .browser.manager import BROWSERS

    BROWSERS.mkdir(parents=True, exist_ok=True)
    env = get_driver_env() | {"PLAYWRIGHT_BROWSERS_PATH": str(BROWSERS), "NODE_OPTIONS": "--use-system-ca"}
    return subprocess.run([*compute_driver_executable(), "install", "chromium"], env={**os.environ, **env}).returncode


async def _offline(a: argparse.Namespace) -> int:
    from .core import Muse

    app = Muse()
    try:
        if a.cmd == "doctor":
            return await _doctor(app)
        if a.cmd == "model":
            await app.download_model()
            print("Ready" if app.model.installed else app.model_download.get("error"))
            return 0 if app.model.installed else 1
        if a.cmd == "search":
            result = await asyncio.to_thread(app.search.search, a.query, None, limit=a.limit)
            print("Understood as:", json.dumps(result["understood"], ensure_ascii=False))
            for i in result["items"]:
                print(f"{i['score']:6.2f}  {i['category']}/{i['subcategory'] or '-'}  {i['title'][:60]}  {i['local_path']}")
            return 0
        if a.cmd == "sync":
            app.events.bind(asyncio.get_running_loop())
            print(json.dumps(await app.sync.run(), indent=1, default=str))
            return 0
        await app.start(resume_jobs=False)
        printer = asyncio.create_task(_print_events(app))
        await asyncio.sleep(0)
        job = app.jobs.create(a.objective, target=a.target, options={
            k: v for k, v in {"max_minutes": a.minutes, "sources": a.sources.split(",") if a.sources else None}.items() if v})
        task = app.jobs._tasks[job["id"]]
        await task
        await asyncio.sleep(0.2)
        printer.cancel()
        done = app.jobs.summary(job["id"])
        return 0 if done["status"] == "completed" else 1
    finally:
        await app.close()


async def _print_events(app) -> None:
    async for e in app.events.listen():
        if e and e["type"] == "event":
            print(f"[{e['kind']}] {e['message']}", flush=True)


async def _doctor(app) -> int:
    ok = True

    def line(good: bool, label: str, detail: str = "") -> None:
        nonlocal ok
        ok &= good
        print(("ok   " if good else "FIX  ") + label + (f" - {detail}" if detail else ""))

    line(app.model.installed, "Vision model", "" if app.model.installed else "run: muse model")
    usage = app.library.usage()
    line(app.storage_problem() is None, "Storage", f"{usage['images']} images, {usage['free_bytes'] / 1e9:.0f} GB free")
    try:
        await app.browser._context(headless=True)
        line(True, "Browser")
    except Exception as exc:
        line(False, "Browser", str(exc))
    for name, src in app.sources().items():
        ready, why = src.availability()
        print(f"{'ok  ' if ready else 'off '} Source {src.label} - {why}")
        if ready and (left := app.net.resting.remaining({"openverse": "api.openverse.org"}.get(name, ""))) > 0:
            print(f"     resting for another {left / 3600:.1f} h (daily limit reached)")
    from .ai.ollama import Ollama

    state = await Ollama(app.settings.ai.ollama_url, app.settings.ai.ollama_model).status()
    print("ok   Ollama - ready" if state["ready"] else "off  Ollama - optional, for richer descriptions")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
