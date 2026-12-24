"""Tell artwork apart from page furniture, using only plain page data."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urlsplit

from ..licensing import UNKNOWN, License, normalise
from ..textutil import clean

IMAGE_EXT = re.compile(r"\.(jpe?g|png|webp|avif|svg|tiff?|gif)$", re.I)
_word = r"(?:^|[\s_/.\-])(?:{})(?:$|[\s_/.\-\d])"
AVATAR = re.compile(_word.format("avatars?|profile|userpic|user-?image|gravatar|author-?(?:photo|image)|headshot"), re.I)
FURNITURE = re.compile(_word.format("logos?|icons?|sprite|favicon|badge|emoji|flag|button|btn|placeholder|spacer|loader|"
                                    "spinner|captcha|rating|stars?|social|share|cookie|menu|navbar|masthead"), re.I)
ADS = re.compile(_word.format("ads?|adsense|advert(?:isement)?s?|sponsor(?:ed)?|promo(?:ted)?|doubleclick|banner-?ad|taboola|outbrain"), re.I)
AD_HOSTS = ("doubleclick.net", "googlesyndication.com", "adservice.google", "amazon-adsystem.com", "taboola.com",
            "outbrain.com", "scorecardresearch.com", "facebook.com/tr", "google-analytics.com", "gravatar.com")


@dataclass
class PageLink:
    url: str
    text: str = ""
    rel: str = ""
    has_image: bool = False
    download: bool = False
    in_chrome: bool = False


@dataclass
class Snapshot:
    """What the browser saw on one page."""

    url: str
    title: str = ""
    author: str = ""
    author_url: str = ""
    license: License = UNKNOWN
    license_source: str = ""
    og_image: str = ""
    next_url: str = ""
    body_text: str = ""
    images: list[dict] = field(default_factory=list)
    links: list[PageLink] = field(default_factory=list)

    @classmethod
    def from_raw(cls, raw: dict) -> "Snapshot":
        ld = _json_ld(raw.get("json_ld") or [])
        lic_url = raw.get("license_url") or ld.get("license") or ""
        lic = normalise(raw.get("license_text") if not lic_url else None, None, lic_url) if (
            lic_url or raw.get("license_text")) else UNKNOWN
        return cls(
            url=raw.get("url", ""),
            title=clean(raw.get("og_title") or raw.get("heading") or raw.get("title"), 200),
            author=clean(ld.get("author") or raw.get("author"), 160),
            author_url=raw.get("author_url") or "",
            license=lic, license_source="Licence link on the project page" if lic is not UNKNOWN else "",
            og_image=raw.get("og_image") or "", next_url=raw.get("next") or "",
            body_text=raw.get("body_text") or "",
            images=raw.get("images") or [],
            links=[PageLink(**{k: v for k, v in link.items() if k in PageLink.__dataclass_fields__})
                   for link in raw.get("links") or []],
        )


def _json_ld(blocks: list[str]) -> dict[str, str]:
    """Author and licence from schema.org data, if present."""
    found: dict[str, str] = {}

    def name(v):
        if isinstance(v, list):
            v = v[0] if v else None
        return v.get("name") or v.get("url") if isinstance(v, dict) else v

    def walk(node, depth=0):
        if depth > 6:
            return
        if isinstance(node, list):
            for n in node[:50]:
                walk(n, depth + 1)
        elif isinstance(node, dict):
            for key, slot in (("author", "author"), ("creator", "author"), ("license", "license")):
                if key in node and slot not in found and isinstance(name(node[key]), str):
                    found[slot] = name(node[key])
            for v in node.values():
                if isinstance(v, (dict, list)):
                    walk(v, depth + 1)

    for block in blocks:
        try:
            walk(json.loads(block))
        except (ValueError, RecursionError):
            continue
    return found


def reject_reason(img: dict, *, min_size: int = 160) -> str | None:
    """Why this image is not artwork, or None when it may be."""
    url = (img.get("urls") or [""])[0]
    path = unquote(urlsplit(url).path)
    names = f"{img.get('names', '')} {img.get('alt', '')}"
    if any(h in url for h in AD_HOSTS) or ADS.search(img.get("names", "")) or ADS.search(path):
        return "advertisement"
    w = max(img.get("natural_width") or 0, img.get("width") or 0)
    h = max(img.get("natural_height") or 0, img.get("height") or 0)
    if (0 < w <= 3) or (0 < h <= 3):
        return "tracking pixel"
    if AVATAR.search(names) or AVATAR.search(path) or (img.get("round") and w <= 240):
        return "avatar"
    if FURNITURE.search(img.get("names", "")) and w < 480 or FURNITURE.search(path) and w < 480:
        return "interface element"
    if img.get("in_chrome") and not img.get("in_main") and w < 600:
        return "interface element"
    if w and h:
        if max(w, h) < min_size:
            return "too small"
        if max(w, h) / max(1, min(w, h)) > 6:
            return "banner shape"
    return None


def best_urls(img: dict) -> list[str]:
    """Largest first. A link straight to an image file beats the preview it wraps."""
    urls = list(img.get("urls") or [])
    link = img.get("link") or ""
    if IMAGE_EXT.search(urlsplit(link).path):
        urls.insert(0, link)
    return list(dict.fromkeys(urls))[:6]


def is_thumbnail_url(url: str) -> bool:
    """URL patterns that name a reduced copy."""
    p = urlsplit(url)
    if re.search(r"(?:^|[/_\-.])(?:thumbs?|thumbnails?|small|tiny|preview|icon)(?:[/_\-.]|$)", p.path, re.I):
        return True
    if m := re.search(r"[-_](\d{2,4})x(\d{2,4})(?=\.\w+$)", p.path):
        return max(int(m.group(1)), int(m.group(2))) < 700
    q = parse_qs(p.query)
    for key in ("w", "width", "h", "height"):
        if key in q and q[key][0].isdigit():
            return int(q[key][0]) < 700
    return False
