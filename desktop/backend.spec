# PyInstaller recipe for the Python backend. Run through scripts/build.ps1 or, on a Mac, scripts/build.sh.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
datas = [(str(ROOT / "backend/muse/webui"), "muse/webui"), (str(ROOT / "extension"), "extension"), *collect_data_files("muse", includes=["**/*.js"], excludes=["webui/**"])]
binaries, hidden = [], ["muse.mcp.server", "uvicorn.lifespan.on", "uvicorn.loops.auto", "uvicorn.protocols.http.auto", "uvicorn.protocols.websockets.auto"]
for package in ("keyring", "resvg_py"):
    d, b, h = collect_all(package)
    datas, binaries, hidden = datas + d, binaries + b, hidden + h
# Their command line parts need packages Muse does not use, and end the build when imported.
hidden += collect_submodules("fastmcp.server", on_error="ignore") + collect_submodules("fastmcp.tools", on_error="ignore") + collect_submodules("mcp.server", on_error="ignore")
datas += collect_data_files("fastmcp")
for package in ("fastmcp", "mcp"):
    datas += copy_metadata(package, recursive=True)

a = Analysis([str(ROOT / "desktop/backend_entry.py")], pathex=[str(ROOT / "backend")], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "pytest", "IPython", "torch", "tensorflow", "PyQt5", "PySide6"])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="muse-backend", console=True,
          icon=str(ROOT / "desktop/src-tauri/icons/icon.ico") if sys.platform == "win32" else None)
COLLECT(exe, a.binaries, a.datas, name="muse-backend")
