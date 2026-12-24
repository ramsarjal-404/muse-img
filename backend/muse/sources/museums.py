"""Open-access museum collections (CC0 / public domain, no key needed)."""

from __future__ import annotations

import asyncio
import json

import httpx

from ..licensing import License, normalise
from ..textutil import clean
from .base import Candidate, Query, ResultPage, SourceAdapter, as_int, broader, register


@register
class Met(SourceAdapter):
    name = "met"
    label = "The Met Open Access"
    homepage = "https://www.metmuseum.org/art/collection"
    policy = "Public API. Only objects the museum marks as public domain are downloaded."
    mediums = {"any", "illustration", "design", "photography"}
    BASE = "https://collectionapi.metmuseum.org/public/collection"
    # Object types, applied after fetching: the API's own "medium" filter drops most matches.
    KEEP = {"photography": ("photograph",), "illustration": ("print", "drawing", "book", "illustrat", "poster", "manuscript",
                                                             "paint", "ephemera", "album"),
            "design": ("print", "poster", "ephemera", "book", "textile", "drawing", "album")}

    PAGE = 20

    async def search(self, query: Query, cursor: str | None) -> ResultPage:
        offset = int(cursor or 0)
        params = {"q": query.text, "hasImages": "true", "isPublicDomain": "true", "offset": offset, "limit": self.PAGE}
        data = await self.ctx.net.json(f"{self.BASE}/v1.1/search", params=params)
        batch = data.get("objectIDs") or []
        objects = await asyncio.gather(*(self._object(i) for i in batch))
        out = ResultPage(projects=len(batch))
        keep = self.KEEP.get(query.medium)
        for obj in objects:
            if not obj or not obj.get("isPublicDomain") or not obj.get("primaryImage"):
                continue
            kind = f"{obj.get('classification', '')} {obj.get('objectName', '')} {obj.get('medium', '')}".lower()
            if keep and not any(k in kind for k in keep):
                continue
            out.candidates.append(Candidate(
                image_url=obj["primaryImage"],
                alt_urls=[u for u in [obj.get("primaryImageSmall")] if u],
                page_url=obj.get("objectURL") or self.homepage, source=self.name,
                title=clean(obj.get("title"), 200) or "Untitled",
                artist=clean(obj.get("artistDisplayName"), 160) or None,
                artist_url=obj.get("artistWikidata_URL") or None,
                license=normalise("CC0"), license_source="The Met Open Access API (isPublicDomain)",
                attribution=clean(obj.get("creditLine"), 300) or None,
                tags=[t for t in ([clean(x.get("term"), 60) for x in obj.get("tags") or []]
                                  + [clean(obj.get(k), 60) for k in ("classification", "culture", "period", "objectName")]) if t],
            ))
        if batch and offset + len(batch) < min(data.get("total") or 0, 240):
            out.next_cursor = str(offset + len(batch))
        return out

    async def _object(self, object_id: int) -> dict | None:
        try:
            return await self.ctx.net.json(f"{self.BASE}/v1/objects/{object_id}", retries=1)
        except httpx.HTTPError:
            return None


@register
class Cleveland(SourceAdapter):
    name = "cleveland"
    label = "Cleveland Museum of Art"
    homepage = "https://www.clevelandart.org/art/collection/search"
    policy = "Public API, limited to works released under CC0."
    mediums = {"any", "illustration", "design", "photography"}
    API = "https://openaccess-api.clevelandart.org/api/artworks/"
    TYPE = {"photography": "Photograph", "illustration": "Print"}

    async def search(self, query: Query, cursor: str | None) -> ResultPage:
        """This API needs every word to match, so long queries are shortened until something is found."""
        skip, text = (json.loads(cursor) if cursor else (0, None))
        for candidate in [text] if text else broader(query.text):
            out = await self._page(query, candidate, skip)
            if out.projects:
                break
        return out

    async def _page(self, query: Query, text: str, skip: int) -> ResultPage:
        params = {"q": text, "cc0": 1, "has_image": 1, "limit": 25, "skip": skip,
                  "fields": "id,title,images,creators,url,share_license_status,technique,culture,department,type"}
        if kind := self.TYPE.get(query.medium):
            params["type"] = kind
        data = await self.ctx.net.json(self.API, params=params)
        rows = data.get("data") or []
        out = ResultPage(projects=len(rows))
        for row in rows:
            images = row.get("images") or {}
            pick = images.get("print") or images.get("web") or {}
            if row.get("share_license_status") != "CC0" or not pick.get("url"):
                continue
            creators = row.get("creators") or []
            culture = row.get("culture") or []
            out.candidates.append(Candidate(
                image_url=pick["url"], page_url=row.get("url") or self.homepage, source=self.name,
                alt_urls=[images["web"]["url"]] if images.get("web") and pick is not images["web"] else [],
                title=clean(row.get("title"), 200) or "Untitled",
                artist=clean(creators[0].get("description"), 160) if creators else None,
                license=normalise("CC0"), license_source="Cleveland Museum of Art Open Access API",
                tags=[clean(t, 60) for t in [row.get("technique"), row.get("type"), *culture] if t],
                width=as_int(pick.get("width")), height=as_int(pick.get("height")),
            ))
        total = (data.get("info") or {}).get("total") or 0
        if rows and skip + len(rows) < min(total, 200):
            out.next_cursor = json.dumps([skip + len(rows), text])
        return out


@register
class VictoriaAlbert(SourceAdapter):
    name = "vam"
    label = "V&A Collections"
    homepage = "https://collections.vam.ac.uk"
    policy = "Public API. Images are free for personal and non-commercial use, so they are kept locally and not synchronised as files."
    mediums = {"any", "illustration", "design", "photography"}
    API = "https://api.vam.ac.uk/v2/objects/search"
    KIND = {"photography": "Photograph"}
    TERMS = License("V&A Terms (non-commercial)", "https://www.vam.ac.uk/info/va-websites-terms-conditions", False)

    async def search(self, query: Query, cursor: str | None) -> ResultPage:
        page = int(cursor or 1)
        params = {"q": query.text, "images_exist": 1, "page_size": 40, "page": page}
        if kind := self.KIND.get(query.medium):
            params["q_object_type"] = kind
        data = await self.ctx.net.json(self.API, params=params)
        rows = data.get("records") or []
        out = ResultPage(projects=len(rows))
        for row in rows:
            base = (row.get("_images") or {}).get("_iiif_image_base_url") or ""
            if not base.startswith("https://"):
                continue
            maker = row.get("_primaryMaker") or {}
            name = clean(maker.get("name"), 160)
            kind = clean(row.get("objectType"), 60)
            out.candidates.append(Candidate(
                image_url=f"{base}full/full/0/default.jpg", alt_urls=[f"{base}full/!1600,1600/0/default.jpg"],
                page_url=f"{self.homepage}/item/{row.get('systemNumber')}/", source=self.name,
                title=clean(row.get("_primaryTitle"), 200) or (f"{kind}, {clean(row.get('_primaryDate'), 40)}".strip(", ") or "Untitled"),
                artist=None if not name or name.lower().startswith("unknown") else name,
                license=self.TERMS, license_source="V&A Collections API",
                attribution="© Victoria and Albert Museum, London", tags=[t for t in (kind, clean(row.get("_primaryPlace"), 60)) if t]))
        if page < min((data.get("info") or {}).get("pages") or 1, 8):
            out.next_cursor = str(page + 1)
        return out
