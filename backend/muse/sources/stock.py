"""Unsplash and Pexels, through their official APIs only.

Both sites' terms rule out scraping, so without a (free) API key these sources
stay idle and say so, rather than falling back to the browser.
"""

from __future__ import annotations

from ..licensing import normalise
from ..textutil import clean
from .base import Candidate, Query, ResultPage, SourceAdapter, as_int, register


@register
class Unsplash(SourceAdapter):
    name = "unsplash"
    label = "Unsplash"
    homepage = "https://unsplash.com"
    policy = "Official API with your own key. Photos may be used freely but not republished as a collection."
    needs_key = "unsplash_key"
    mediums = {"any", "photography"}

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Client-ID {self.ctx.secret('unsplash_key')}", "Accept-Version": "v1"}

    async def search(self, query: Query, cursor: str | None) -> ResultPage:
        page = int(cursor or 1)
        data = await self.ctx.net.json("https://api.unsplash.com/search/photos", headers=self._headers(),
                                       params={"query": query.text, "page": page, "per_page": 30, "content_filter": "high"})
        out = ResultPage(projects=len(data.get("results", [])))
        for item in data.get("results", []):
            user = item.get("user") or {}
            out.candidates.append(Candidate(
                image_url=item["urls"]["raw"], alt_urls=[item["urls"]["full"]],
                page_url=item["links"]["html"], source=self.name,
                title=clean(item.get("description") or item.get("alt_description"), 200) or "Untitled",
                artist=clean(user.get("name"), 160) or None, artist_url=(user.get("links") or {}).get("html"),
                license=normalise("Unsplash License"), license_source="Unsplash API",
                attribution=f"Photo by {clean(user.get('name'), 100)} on Unsplash",
                tags=[clean(t.get("title"), 60) for t in item.get("tags") or [] if t.get("title")],
                width=as_int(item.get("width")), height=as_int(item.get("height")),
                track_url=item["links"].get("download_location"),
            ))
        if page < min(data.get("total_pages") or 1, 10):
            out.next_cursor = str(page + 1)
        return out

    async def on_downloaded(self, track_url: str) -> None:
        if track_url.startswith("https://api.unsplash.com/"):
            await self.ctx.net.json(track_url, headers=self._headers(), retries=0)


@register
class Pexels(SourceAdapter):
    name = "pexels"
    label = "Pexels"
    homepage = "https://www.pexels.com"
    policy = "Official API with your own key. Photos may be used freely but not republished as a collection."
    needs_key = "pexels_key"
    mediums = {"any", "photography"}

    async def search(self, query: Query, cursor: str | None) -> ResultPage:
        page = int(cursor or 1)
        data = await self.ctx.net.json("https://api.pexels.com/v1/search",
                                       headers={"Authorization": self.ctx.secret("pexels_key") or ""},
                                       params={"query": query.text, "page": page, "per_page": 40})
        out = ResultPage(projects=len(data.get("photos", [])))
        for item in data.get("photos", []):
            out.candidates.append(Candidate(
                image_url=item["src"]["original"], alt_urls=[item["src"]["large2x"]],
                page_url=item["url"], source=self.name, title=clean(item.get("alt"), 200) or "Untitled",
                artist=clean(item.get("photographer"), 160) or None, artist_url=item.get("photographer_url"),
                license=normalise("Pexels License"), license_source="Pexels API",
                attribution=f"Photo by {clean(item.get('photographer'), 100)} on Pexels",
                width=as_int(item.get("width")), height=as_int(item.get("height")),
            ))
        if data.get("next_page") and page < 10:
            out.next_cursor = str(page + 1)
        return out
