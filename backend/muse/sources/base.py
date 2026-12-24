"""The contract every image source implements.

To add a website: subclass ``SourceAdapter`` (or ``BrowserSiteAdapter`` for a
site without an API), then decorate it with ``@register``.  The agent, settings
screen and scheduler pick it up without further changes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from ..licensing import UNKNOWN, License

if TYPE_CHECKING:
    from ..browser.manager import BrowserManager
    from ..config import SettingsStore, SourceSettings
    from ..net import Net


@dataclass
class Query:
    """What to look for. ``medium`` lets a source apply its own type filter."""

    text: str
    medium: str = "any"  # illustration | photography | design | ui | any


@dataclass
class Candidate:
    """One image that may be downloaded."""

    image_url: str
    page_url: str
    source: str
    title: str = "Untitled"
    artist: str | None = None
    artist_url: str | None = None
    license: License = UNKNOWN
    license_source: str | None = None
    attribution: str | None = None
    alt_urls: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    width: int | None = None
    height: int | None = None
    via_browser: bool = False
    # Called by some APIs' terms when a download happens (Unsplash).
    track_url: str | None = None


@dataclass
class Reference:
    """A project Muse may link to but not download (method D)."""

    page_url: str
    source: str
    title: str = "Untitled"
    artist: str | None = None
    artist_url: str | None = None
    preview_url: str | None = None
    license: str = "Unknown"
    reason: str = ""


@dataclass
class ResultPage:
    candidates: list[Candidate] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)
    projects: int = 0
    next_cursor: str | None = None


@dataclass
class SourceContext:
    net: "Net"
    browser: "BrowserManager"
    store: "SettingsStore"
    secret: Callable[[str], str | None]
    log: Callable[..., None] = lambda *a, **k: None

    def with_log(self, log: Callable[..., None]) -> "SourceContext":
        return SourceContext(self.net, self.browser, self.store, self.secret, log)


class SourceAdapter(ABC):
    name: ClassVar[str]
    label: ClassVar[str]
    homepage: ClassVar[str]
    kind: ClassVar[str] = "api"  # api | browser
    policy: ClassVar[str] = ""
    needs_key: ClassVar[str | None] = None
    mediums: ClassVar[set[str]] = {"any", "illustration", "photography", "design", "ui"}

    @property
    def searchable(self) -> bool:
        """False when the source always returns the same pages, whatever is asked."""
        return True

    def __init__(self, ctx: SourceContext):
        self.ctx = ctx

    @property
    def config(self) -> "SourceSettings":
        from ..config import SourceSettings

        return self.ctx.store.get().sources.get(self.name) or SourceSettings()

    def availability(self) -> tuple[bool, str]:
        if not self.config.enabled:
            return False, "Turned off in Settings"
        if self.needs_key and not self.ctx.secret(self.needs_key):
            return False, f"Add a free {self.label} API key in Settings to use this source"
        return True, "Ready"

    @abstractmethod
    async def search(self, query: Query, cursor: str | None) -> ResultPage:
        """One page of results. ``next_cursor=None`` means the query is exhausted."""

    async def on_downloaded(self, track_url: str) -> None:
        """Hook for APIs whose terms ask to be told about downloads."""


_REGISTRY: dict[str, type[SourceAdapter]] = {}


def register(cls: type[SourceAdapter]) -> type[SourceAdapter]:
    _REGISTRY[cls.name] = cls
    return cls


def registry() -> dict[str, type[SourceAdapter]]:
    return dict(_REGISTRY)


def as_int(value: Any) -> int | None:
    try:
        return int(float(value)) or None
    except (TypeError, ValueError):
        return None


def broader(text: str) -> list[str]:
    """'vintage travel poster' -> itself, 'travel poster', 'poster'."""
    words = text.split()
    return [" ".join(words[i:]) for i in range(len(words))][:3]
