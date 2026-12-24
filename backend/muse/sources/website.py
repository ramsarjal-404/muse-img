"""Browser-driven sources: user-configured websites and design portfolios."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import quote_plus, urldefrag, urlsplit

from ..browser.artwork import Snapshot, best_urls, reject_reason
from ..licensing import UNKNOWN, License, normalise
from ..net import AccessRestricted
from ..textutil import clean
from .base import Candidate, Query, Reference, ResultPage, SourceAdapter, SourceContext

if TYPE_CHECKING:
    from ..config import CustomSite

SKIP_PATH = re.compile(r"/(login|signin|sign-in|signup|register|account|cart|checkout|privacy|terms|cookies?|contact|help|"
                       r"support|jobs|careers|press|legal|feed|rss|wp-login|wp-admin)(/|$|\.)", re.I)


class BrowserSiteAdapter(SourceAdapter):
    """Open a listing, follow its projects, collect each project's gallery.

    Layout changes are expected: ``project_link`` narrows things down when a
    site's address pattern is known, and when it stops matching the adapter
    falls back to "links that wrap a large image".
    """

    kind = "browser"
    project_link: ClassVar[re.Pattern | None] = None
    image_host: ClassVar[re.Pattern | None] = None
    wait_for: ClassVar[str | None] = None
    projects_per_page: ClassVar[int] = 6

    def __init__(self, ctx: SourceContext):
        super().__init__(ctx)
        self._opened: set[str] = set()  # different searches often lead to the same project

    # -- things a site may override -------------------------------------------------
    def listing_url(self, query: Query) -> str:
        raise NotImplementedError

    def mode(self) -> str:
        return self.config.mode

    def fallback_license(self) -> tuple[License, str]:
        """Licence to assume when the page itself states none."""
        return UNKNOWN, ""

    def max_projects(self) -> int:
        return 24

    # -- flow -----------------------------------------------------------------------
    async def search(self, query: Query, cursor: str | None) -> ResultPage:
        state = json.loads(cursor) if cursor else {"url": self.listing_url(query), "queue": [], "seen": [], "done": 0}
        out = ResultPage()
        if state["url"] and not state["queue"]:
            async with self.ctx.browser.visit(state["url"], log=self.ctx.log, wait_for=self.wait_for) as visit:
                snap = await visit.extract()
            seen = set(state["seen"])
            linked = self.project_urls(snap)
            projects = [u for u in linked if u not in seen and u not in self._opened]
            state["queue"] = projects[: self.max_projects() - state["done"]]
            state["seen"] = [*state["seen"], *state["queue"]][-300:]
            state["url"] = snap.next_url if snap.next_url != state["url"] else ""
            self._collect(snap, out, direct_only=bool(linked))
        for url in state["queue"][: self.projects_per_page]:
            self._opened.add(url)
            try:
                async with self.ctx.browser.visit(url, log=self.ctx.log) as visit:
                    snap = await visit.extract()
            except AccessRestricted as exc:
                out.references.append(Reference(url, self.name, title=url, reason=str(exc)))
                continue
            except Exception as exc:
                self.ctx.log("source.warning", f"Could not read {url[:140]}: {clean(exc, 160)}", level="warning")
                continue
            out.projects += 1
            self._collect(snap, out)
        state["done"] += len(state["queue"][: self.projects_per_page])
        state["queue"] = state["queue"][self.projects_per_page:]
        if state["done"] < self.max_projects() and (state["queue"] or state["url"]):
            out.next_cursor = json.dumps(state)
        return out

    def project_urls(self, snap: Snapshot) -> list[str]:
        host = urlsplit(snap.url).netloc
        here = urldefrag(snap.url)[0]
        strict, loose = [], []
        for link in snap.links:
            url = urldefrag(link.url)[0]
            if urlsplit(url).netloc != host or url == here or SKIP_PATH.search(urlsplit(url).path):
                continue
            if self.project_link and self.project_link.search(url):
                strict.append(url.split("?")[0])
            elif link.has_image and not link.in_chrome and not re.search(r"\.(jpe?g|png|webp|gif|svg|avif)$", url, re.I):
                loose.append(url)
        if self.project_link and not strict and loose:
            self.ctx.log("source.layout", f"{self.label}'s layout looks different; using generic discovery", level="warning")
        return list(dict.fromkeys(strict or loose))

    def _collect(self, snap: Snapshot, out: ResultPage, direct_only: bool = False) -> None:
        license_, license_source = snap.license, snap.license_source
        if license_ is UNKNOWN:
            license_, license_source = self.fallback_license()
        may_download = self.mode() == "download" or license_.downloadable
        found: dict[str, Candidate] = {}
        for img in snap.images:
            if reject_reason(img):
                continue
            urls = best_urls(img)
            if self.image_host:
                urls = [u for u in urls if self.image_host.search(u)]
            if not urls:
                continue
            # On a listing, small images that link elsewhere are previews of projects.
            if direct_only and img.get("link") and urls[0] != img["link"]:
                continue
            found.setdefault(urls[0], Candidate(
                image_url=urls[0], alt_urls=urls[1:], page_url=snap.url, source=self.name, via_browser=True,
                title=clean(img.get("caption") or img.get("alt"), 200) or snap.title or "Untitled",
                artist=snap.author or None, artist_url=snap.author_url or None,
                license=license_, license_source=license_source or None))
        if may_download:
            out.candidates.extend(found.values())
        elif found or snap.og_image:
            first = next(iter(found.values()), None)
            out.references.append(Reference(
                snap.url, self.name, title=snap.title or "Untitled", artist=snap.author or None,
                artist_url=snap.author_url or None, preview_url=first.image_url if first else snap.og_image,
                license=license_.name, reason=f"{self.label} does not permit downloading this project"))


class WebsiteAdapter(BrowserSiteAdapter):
    """A website the user added in Settings, on the terms they stated."""

    name = "website"
    label = "Website"
    homepage = ""
    policy = "Uses the permission you recorded when adding the site, and follows its robots.txt."

    def __init__(self, ctx: SourceContext, site: "CustomSite"):
        super().__init__(ctx)
        self.site = site
        self.name = f"site:{site.id}"  # type: ignore[misc]
        self.label = site.name  # type: ignore[misc]
        self.homepage = site.url  # type: ignore[misc]

    @property
    def searchable(self) -> bool:
        return "{query}" in self.site.search_url

    def availability(self) -> tuple[bool, str]:
        return (True, "Ready") if self.site.enabled else (False, "Turned off in Settings")

    def listing_url(self, query: Query) -> str:
        if "{query}" in self.site.search_url:
            return self.site.search_url.replace("{query}", quote_plus(query.text))
        return self.site.url

    def mode(self) -> str:
        return self.site.mode

    def max_projects(self) -> int:
        return self.site.max_pages

    def fallback_license(self) -> tuple[License, str]:
        if self.site.license in ("", "Unknown"):
            return UNKNOWN, ""
        return normalise(self.site.license, None, self.site.license_url), "Stated by you when adding this site"
