"""Openverse: 800M+ openly licensed works through its public API.

Anonymous use is limited to a handful of searches a day (10 at the time of
writing), so each one asks for as much as allowed.  Users can register free API
credentials and add them in Settings for far higher limits.  When the service
says the day's allowance is used up, Muse rests this source until the time it
gives and carries on with the others.
"""

from __future__ import annotations

import time

from ..licensing import normalise
from ..textutil import clean, title_from
from .base import Candidate, Query, ResultPage, SourceAdapter, as_int, register

API = "https://api.openverse.org/v1"


@register
class Openverse(SourceAdapter):
    name = "openverse"
    label = "Openverse"
    homepage = "https://openverse.org"
    policy = "Public API. Every result carries a Creative Commons or public domain licence. Free credentials raise the daily limit."
    _token: tuple[str, float] | None = None

    async def _headers(self) -> dict[str, str]:
        cid, key = self.ctx.secret("openverse_client_id"), self.ctx.secret("openverse_client_secret")
        if not (cid and key):
            return {}
        if self._token is None or self._token[1] < time.time():
            r = await self.ctx.net.client.post(f"{API}/auth_tokens/token/", data={
                "grant_type": "client_credentials", "client_id": cid, "client_secret": key})
            if r.status_code != 200:
                self.ctx.log("source.warning", "Openverse did not accept the saved credentials; continuing without them", level="warning")
                return {}
            data = r.json()
            self._token = (data["access_token"], time.time() + data.get("expires_in", 3600) - 60)
        return {"Authorization": f"Bearer {self._token[0]}"}

    async def search(self, query: Query, cursor: str | None) -> ResultPage:
        page = int(cursor or 1)
        # No type filter: most works have no recorded type and would be hidden.
        params = {"q": query.text, "page": page, "page_size": 20, "mature": "false"}
        data = await self.ctx.net.json(f"{API}/images/", params=params, headers=await self._headers())
        out = ResultPage(projects=len(data.get("results", [])))
        for item in data.get("results", []):
            url = item.get("url") or ""
            if not url.startswith("http") or item.get("mature"):
                continue
            out.candidates.append(Candidate(
                image_url=url, page_url=item.get("foreign_landing_url") or url, source=self.name,
                title=title_from(item.get("title") or "Untitled"),
                artist=clean(item.get("creator"), 160) or None, artist_url=item.get("creator_url") or None,
                license=normalise(item.get("license"), item.get("license_version"), item.get("license_url")),
                license_source=f"Openverse API ({clean(item.get('provider'), 40)})",
                attribution=clean(item.get("attribution"), 500) or None,
                tags=[clean(t.get("name"), 60) for t in (item.get("tags") or [])[:30] if t.get("name")],
                width=as_int(item.get("width")), height=as_int(item.get("height")),
            ))
        if page < min(int(data.get("page_count") or 1), 12):
            out.next_cursor = str(page + 1)
        return out
