"""Normalise licence strings and decide what may be redistributed.

The rule is conservative: anything unknown, non-commercial or no-derivatives is
not synchronised as image data unless the user grants permission per asset.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class License:
    name: str
    url: str = ""
    redistributable: bool = False
    downloadable: bool = True  # may a local copy be saved for reference?


UNKNOWN = License("Unknown", "", False, False)

_CC = re.compile(r"\b(?:cc[\s_-]*)?(by(?:[\s_-]*(?:nc|nd|sa))*)\b[\s_-]*v?(\d\.\d)?", re.I)


def normalise(raw: str | None, version: str | None = None, url: str | None = None) -> License:
    text = (raw or "").strip()
    low = text.lower()
    link = (url or "").strip()
    if not link and re.match(r"https?://\S+$", text):  # pages often give only the address of the licence
        link, text, low = text, "", ""
    if link.startswith("//"):
        link = "https:" + link
    if m := re.search(r"creativecommons\.org/(licenses|publicdomain)/([a-z+-]+)(?:/(\d\.\d))?", link, re.I):
        kind, code, ver = m.group(1).lower(), m.group(2).lower(), m.group(3)
        if kind == "publicdomain":
            low = "cc0" if code == "zero" else "public domain mark"
        else:
            low, version = f"cc {code}", ver or version
    if not low and link:
        return License("See licence link", link, False, False)
    if not low or low == "unknown":
        return UNKNOWN
    if re.search(r"\bcc[\s_-]?(?:0|zero)\b", low) or low == "cc0":
        return License("CC0 1.0", link or "https://creativecommons.org/publicdomain/zero/1.0/", True)
    if low in ("pdm", "pd") or low.startswith("pd-") or "public domain" in low or "no restrictions" in low:
        return License("Public Domain", link or "https://creativecommons.org/publicdomain/mark/1.0/", True)
    if "unsplash" in low:
        return License("Unsplash License", "https://unsplash.com/license", False)
    if "pexels" in low:
        return License("Pexels License", "https://www.pexels.com/license/", False)
    if m := _CC.search(low):
        parts = [p for p in re.split(r"[\s_-]+", m.group(1).lower()) if p]
        ver = m.group(2) or version or ""
        code = "-".join(parts)
        name = f"CC {code.upper()}" + (f" {ver}" if ver else "")
        link = link or f"https://creativecommons.org/licenses/{code}/{ver or '4.0'}/"
        return License(name, link, not {"nc", "nd"} & set(parts))
    return License(text[:120], link, False, False)
