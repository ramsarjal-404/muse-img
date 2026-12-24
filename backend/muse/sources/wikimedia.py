"""Wikimedia Commons.

Discovery runs in stages, each feeding the next page of the same query:

1. find categories that match the query;
2. ``browse``  - the browser opens each category page, scrolls it and collects the gallery;
3. ``members`` - the API pages through those categories beyond what the page showed;
4. ``search``  - full-text search widens the net.

Commons' search cluster regularly answers "too busy".  Stages 1-3 can run
entirely on category listings, which do not use it.  Licence and author data
always come from the API.  robots.txt disallows /wiki/Special: and
/w/index.php, so those pages are never opened in the browser.
"""

from __future__ import annotations

import asyncio
import json
import re
from urllib.parse import quote, unquote, urlsplit

from ..licensing import normalise
from ..net import backoff
from ..textutil import clean, title_from
from .base import Candidate, Query, ResultPage, SourceAdapter, as_int, broader, register

API = "https://commons.wikimedia.org/w/api.php"
WIKI = "https://commons.wikimedia.org/wiki/"
SKIP_CATEGORY = re.compile(r"\b(uploaded|media needing|files? (?:by|from)|template|user|stubs?|deletion|maintenance|unidentified|"
                           r"logos?|videos?|audio|requests?|to be categorised)\b", re.I)
FILE_RE = re.compile(r"/wiki/(File:[^?#]+\.(?:jpe?g|png|webp|tiff?|gif|svg))$", re.I)
IMAGEINFO = {"prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920,
             "iiextmetadatafilter": "ObjectName|Artist|LicenseShortName|LicenseUrl|Credit|Categories"}


class SearchBusy(RuntimeError):
    pass


@register
class Wikimedia(SourceAdapter):
    name = "wikimedia"
    label = "Wikimedia Commons"
    homepage = "https://commons.wikimedia.org"
    policy = "Freely licensed media. The browser visits category pages only; everything else uses the public API."

    async def _api(self, attempts: int = 3, **params) -> dict:
        error = {}
        for attempt in range(attempts):
            data = await self.ctx.net.json(API, params={"action": "query", "format": "json", "formatversion": 2, **params})
            error = data.get("error") or {}
            if not error:
                return data
            if "too-busy" not in error.get("code", "") and error.get("code") not in ("maxlag", "ratelimited"):
                break
            if attempt + 1 < attempts:
                await asyncio.sleep(backoff(attempt, 1.5))
        message = f"Commons: {clean(error.get('info'), 160)}"
        raise SearchBusy(message) if "too-busy" in error.get("code", "") else RuntimeError(message)

    async def search(self, query: Query, cursor: str | None) -> ResultPage:
        state = json.loads(cursor) if cursor else None
        if state is None:
            cats = await self._categories(query)
            state = {"stage": "browse", "cats": cats, "all": cats} if cats else {"stage": "search", "offset": 0}
        if state["stage"] == "browse":
            return await self._browse(state)
        if state["stage"] == "members":
            return await self._members(state)
        return await self._search(query, state.get("offset", 0))

    async def _categories(self, query: Query) -> list[str]:
        if query.text.lower().startswith("category:"):
            return await self._descend(query.text[9:].strip())
        words = {w[:5] for w in re.findall(r"[a-z]{4,}", query.text.lower())}
        names: dict[str, int] = {}
        try:
            data = await self._api(attempts=1, list="search", srnamespace=14, srsearch=query.text, srlimit=15)
            for hit in data["query"]["search"]:
                names[hit["title"].removeprefix("Category:")] = 0
        except SearchBusy:
            for phrase in broader(query.text)[:2]:
                prefix = re.sub(r"(s|es)$", "", phrase)
                data = await self._api(list="allcategories", acprefix=prefix[:1].upper() + prefix[1:], aclimit=40,
                                       acmin=8, acprop="size")
                for cat in data["query"]["allcategories"]:
                    names[cat["category"]] = cat.get("files", 0)
        ranked = []
        for name, files in names.items():
            if SKIP_CATEGORY.search(name):
                continue
            overlap = sum(1 for w in words if w in name.lower())
            if overlap >= max(1, len(words) - 1):
                ranked.append((-overlap, len(name) - min(files, 400) / 20, name))
        return [n for *_, n in sorted(ranked)[:3]]

    async def _descend(self, name: str) -> list[str]:
        """A category plus, when it is mostly a container, its largest subcategories."""
        data = await self._api(prop="categoryinfo", titles=f"Category:{name}")
        info = (data["query"]["pages"][0] or {}).get("categoryinfo") or {}
        cats = [name] if info.get("files") else []
        if info.get("files", 0) < 60 and info.get("subcats"):
            sub = await self._api(generator="categorymembers", gcmtitle=f"Category:{name}", gcmtype="subcat", gcmlimit=50, prop="categoryinfo")
            rows = [(p["categoryinfo"].get("files", 0), p["title"].removeprefix("Category:"))
                    for p in sub.get("query", {}).get("pages", []) if p.get("categoryinfo") and not SKIP_CATEGORY.search(p["title"])]
            cats += [title for files, title in sorted(rows, reverse=True)[:4] if files >= 4]
        return cats

    async def _browse(self, state: dict) -> ResultPage:
        cat, rest = state["cats"][0], state["cats"][1:]
        out = ResultPage()
        titles: list[str] = []
        try:
            url = WIKI + quote(f"Category:{cat}".replace(" ", "_"), safe=":/(),'")
            async with self.ctx.browser.visit(url, log=self.ctx.log, scrolls=5) as visit:
                snapshot = await visit.extract()
            out.projects = 1
            for link in snapshot.links:
                if m := FILE_RE.search(unquote(urlsplit(link.url).path)):
                    titles.append(m.group(1).replace("_", " "))
        except Exception as exc:
            # The browser is one of several ways in; losing it must not end the job.
            self.ctx.log("source.warning", f"Could not browse Commons category “{cat}”: {clean(exc, 160)}", level="warning")
        titles = list(dict.fromkeys(titles))
        for i in range(0, len(titles), 40):
            out.candidates += self._parse(await self._api(titles="|".join(titles[i:i + 40]), **IMAGEINFO))
        out.next_cursor = json.dumps({**state, "cats": rest} if rest else {"stage": "members", "cats": state["all"]})
        return out

    async def _members(self, state: dict) -> ResultPage:
        cat, rest = state["cats"][0], state["cats"][1:]
        params = {"gcmcontinue": state["cont"]} if state.get("cont") else {}
        data = await self._api(generator="categorymembers", gcmtitle=f"Category:{cat}", gcmtype="file", gcmlimit=40,
                               **params, **IMAGEINFO)
        out = ResultPage(candidates=self._parse(data))
        out.projects = len(out.candidates)
        cont, pages = data.get("continue", {}).get("gcmcontinue"), state.get("pages", 0) + 1
        if cont and pages < 8:
            nxt = {"stage": "members", "cats": state["cats"], "cont": cont, "pages": pages}
        elif rest:
            nxt = {"stage": "members", "cats": rest}
        else:
            nxt = {"stage": "search", "offset": 0}
        out.next_cursor = json.dumps(nxt)
        return out

    async def _search(self, query: Query, offset: int) -> ResultPage:
        if query.text.lower().startswith("category:"):
            return ResultPage()
        kind = "filetype:bitmap" if query.medium == "photography" else "filetype:drawing|bitmap"
        try:
            data = await self._api(generator="search", gsrnamespace=6, gsrsearch=f"{query.text} {kind} filew:>900",
                                   gsrlimit=30, gsroffset=offset, **IMAGEINFO)
        except SearchBusy as exc:
            self.ctx.log("source.warning", f"{exc} Continuing with other sources.", level="warning")
            return ResultPage()
        out = ResultPage(candidates=self._parse(data))
        out.projects = len(out.candidates)
        nxt = data.get("continue", {}).get("gsroffset")
        if nxt and nxt < 300:
            out.next_cursor = json.dumps({"stage": "search", "offset": nxt})
        return out

    def _parse(self, data: dict) -> list[Candidate]:
        out = []
        limit = min(self.ctx.store.get().limits.max_file_mb * 1_000_000, 40_000_000)
        for page in sorted(data.get("query", {}).get("pages", []), key=lambda p: p.get("index", 0)):
            info = (page.get("imageinfo") or [None])[0]
            if not info or not str(info.get("mime", "")).startswith("image/"):
                continue
            meta = {k: v.get("value") for k, v in (info.get("extmetadata") or {}).items() if isinstance(v, dict)}
            # The API appends campaign parameters; the bare URL is the same file.
            original, rendered = info["url"].split("?")[0], (info.get("thumburl") or "").split("?")[0]
            urls = [original] + ([rendered] if rendered and rendered != original else [])
            # Archive scans can exceed 100 MB; prefer Commons' own large JPEG then.
            if (info.get("size") or 0) > limit and len(urls) > 1:
                urls.reverse()
            out.append(Candidate(
                image_url=urls[0], alt_urls=urls[1:], source=self.name,
                page_url=info.get("descriptionurl") or original,
                title=clean(meta.get("ObjectName"), 200) or title_from(page.get("title", "")),
                artist=_artist(meta.get("Artist")),
                license=normalise(meta.get("LicenseShortName"), None, meta.get("LicenseUrl")),
                license_source="Wikimedia Commons file page",
                attribution=clean(meta.get("Credit"), 300) or None,
                tags=[clean(c, 60) for c in str(meta.get("Categories") or "").split("|") if c][:30],
                width=as_int(info.get("width")), height=as_int(info.get("height")),
            ))
        return out


def _artist(raw: object) -> str | None:
    """Commons repeats names in hidden markup and uses stock phrases for unknown authors."""
    name = clean(raw, 160)
    half = len(name) // 2
    if name[:half].strip() and name[:half].strip() == name[half:].strip():
        name = name[:half].strip()
    if not name or re.match(r"(unknown|anonymous|not (stated|provided|known)|see (below|description))\b", name, re.I):
        return None
    return name
