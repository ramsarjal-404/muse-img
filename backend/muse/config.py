"""Settings and well-known paths.

Everything outside the image library lives in MUSE_HOME (default ``~/.muse``):
settings, the browser profile, model files, logs and GitHub sync clones.  The
database lives *inside* the library (``Metadata/muse.db``) so a library folder
is self-contained and can be moved to another disk or machine.

Secrets never go through this module - see ``muse.secrets``.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def muse_home() -> Path:
    return Path(os.environ.get("MUSE_HOME") or Path.home() / ".muse")


def project_root() -> Path | None:
    """The source checkout, or None when running from a packaged build."""
    if getattr(sys, "frozen", False):
        return None
    root = Path(__file__).resolve().parents[2]
    return root if (root / "pyproject.toml").exists() else None


def command(*args: str) -> list[str]:
    """How another program starts Muse: the packaged executable, or this Python."""
    return [sys.executable, *args] if getattr(sys, "frozen", False) else [sys.executable, "-m", "muse", *args]


def extension_folder() -> Path | None:
    root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else project_root()  # type: ignore[attr-defined]
    return root / "extension" if root and (root / "extension").is_dir() else None


def default_library() -> Path:
    if env := os.environ.get("MUSE_LIBRARY"):
        return Path(env)
    root = project_root()
    return (root or Path.home()) / "Muse-Library"


SourceMode = Literal["download", "reference"]


class SourceSettings(BaseModel):
    enabled: bool = True
    # "reference" keeps the project link and artist but never saves the file.
    mode: SourceMode = "download"
    weight: float = 1.0


class CustomSite(BaseModel):
    """A website the user added, with the permission they say they have."""

    id: str
    name: str
    url: str
    search_url: str = ""  # optional, contains {query}
    mode: SourceMode = "reference"
    license: str = "Unknown"
    license_url: str = ""
    permission_note: str = ""
    max_pages: int = Field(12, ge=1, le=200)
    enabled: bool = True
    allow_local: bool = False  # permits loopback/private hosts for this site only

    @field_validator("url")
    @classmethod
    def _http_only(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("Enter a full http:// or https:// address")
        return v


class BrowserSettings(BaseModel):
    headless: bool = True
    channel: Literal["chromium", "chrome", "msedge"] = "chromium"
    page_timeout_s: int = Field(35, ge=5, le=180)
    max_scrolls: int = Field(8, ge=0, le=60)
    live_frames: bool = True


class LimitSettings(BaseModel):
    concurrent_jobs: int = Field(2, ge=1, le=6)
    downloads_per_job: int = Field(4, ge=1, le=12)
    host_interval_s: float = Field(0.6, ge=0, le=30)
    download_timeout_s: int = Field(60, ge=5, le=600)
    max_retries: int = Field(4, ge=0, le=10)
    max_file_mb: int = Field(60, ge=1, le=1000)
    max_storage_gb: float = Field(10, gt=0)
    min_free_disk_gb: float = Field(2, ge=0)
    max_runtime_minutes: int = Field(60, ge=1, le=1440)
    default_target: int = Field(50, ge=1, le=5000)


class QualitySettings(BaseModel):
    min_long_edge: int = Field(900, ge=64)
    min_short_edge: int = Field(500, ge=64)
    phash_distance: int = Field(6, ge=0, le=20)
    embedding_duplicate: float = Field(0.965, ge=0.8, le=1.0)
    max_share_per_artist: float = Field(0.2, gt=0, le=1)
    min_relevance: float = Field(0.3, ge=0, le=1)
    reject_watermarks: bool = True


class AISettings(BaseModel):
    vision_model: str = "siglip-base-patch16-224"
    threads: int = Field(4, ge=1, le=32)
    review_threshold: float = Field(0.45, ge=0, le=1)
    emergent_min_images: int = Field(4, ge=2, le=100)
    ollama_enabled: bool = False
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "moondream"


class GitHubSettings(BaseModel):
    repository: str = ""  # owner/name
    remote_url: str = ""  # any git remote; overrides the GitHub URL
    branch: str = "main"
    mode: Literal["metadata", "thumbnails", "full"] = "metadata"
    auto_sync: bool = False
    allow_public: bool = False  # Muse refuses to push to a public repository until this is on
    oauth_client_id: str = ""  # optional: your own GitHub OAuth app, for signing in with a code
    use_lfs: bool = False
    warn_repo_mb: int = 900
    max_file_mb: int = 95
    author_name: str = "Muse"
    author_email: str = "muse@localhost"

    @field_validator("remote_url", "branch")
    @classmethod
    def _not_an_option(cls, v: str) -> str:
        v = v.strip()
        if v.startswith("-") or "::" in v or any(ord(c) < 32 for c in v):
            raise ValueError("That is not a valid git address or branch name")
        return v


class ObjectStoreSettings(BaseModel):
    kind: Literal["none", "folder", "s3"] = "none"
    folder: str = ""
    endpoint: str = ""
    region: str = "us-east-1"
    bucket: str = ""
    prefix: str = "muse/"


def _default_sources() -> dict[str, SourceSettings]:
    return {
        "openverse": SourceSettings(weight=1.0),
        "wikimedia": SourceSettings(weight=1.0),
        "met": SourceSettings(weight=0.6),
        "cleveland": SourceSettings(weight=0.5),
        "vam": SourceSettings(weight=0.6),
        # Official APIs; idle until the user adds a free key.
        "unsplash": SourceSettings(),
        "pexels": SourceSettings(),
        # Their terms restrict automated access, so these are opt-in and keep
        # links only unless the user says they hold permission.
        "behance": SourceSettings(enabled=False, mode="reference"),
        "dribbble": SourceSettings(enabled=False, mode="reference"),
    }


class Settings(BaseModel):
    library_path: str = Field(default_factory=lambda: str(default_library()))
    contact: str = ""  # optional; only added to the User-Agent if the user sets it
    theme: Literal["system", "dark", "light"] = "system"
    browser: BrowserSettings = Field(default_factory=BrowserSettings)
    limits: LimitSettings = Field(default_factory=LimitSettings)
    quality: QualitySettings = Field(default_factory=QualitySettings)
    ai: AISettings = Field(default_factory=AISettings)
    github: GitHubSettings = Field(default_factory=GitHubSettings)
    object_store: ObjectStoreSettings = Field(default_factory=ObjectStoreSettings)
    sources: dict[str, SourceSettings] = Field(default_factory=_default_sources)
    custom_sites: list[CustomSite] = Field(default_factory=list)

    @property
    def library(self) -> Path:
        return Path(self.library_path)

    @property
    def user_agent(self) -> str:
        from . import __version__

        extra = f"; contact: {self.contact}" if self.contact else ""
        return f"MuseVisualAgent/{__version__} (local desktop research tool{extra})"


def _merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for k, v in patch.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self.path = path or muse_home() / "config.json"
        self._lock = threading.RLock()
        self._settings = self._load()
        if not self.path.exists() and "MUSE_LIBRARY" not in os.environ:
            self.save()  # settles the library folder, so every way of starting Muse opens the same one

    def _load(self) -> Settings:
        settings = Settings()
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text("utf-8"))
                settings = Settings.model_validate(_merge(settings.model_dump(), saved))
            except (ValueError, OSError):
                # Keep the unreadable file for inspection instead of overwriting it.
                try:
                    self.path.replace(self.path.with_suffix(".broken.json"))
                except OSError:
                    pass
        if env := os.environ.get("MUSE_LIBRARY"):
            settings.library_path = env
        return settings

    def get(self) -> Settings:
        return self._settings

    def update(self, patch: dict[str, Any]) -> Settings:
        with self._lock:
            self._settings = Settings.model_validate(_merge(self._settings.model_dump(), patch))
            self.save()
            return self._settings

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(self._settings.model_dump_json(indent=2), "utf-8")
            os.replace(tmp, self.path)
