"""Cleaning for strings that come from web pages, APIs and image metadata.

All of it is untrusted: it is stored and displayed as plain text, and is never
handed to a model as part of a prompt.
"""

from __future__ import annotations

import html
import re
import unicodedata

_TAG = re.compile(r"<(style|script)\b.*?</\1>|<[^>]+>", re.I | re.S)
_WS = re.compile(r"\s+")


def clean(value: object, limit: int = 300) -> str:
    if value is None:
        return ""
    text = html.unescape(_TAG.sub(" ", str(value)))
    text = "".join(c if c in " \n\t" or unicodedata.category(c)[0] != "C" else " " for c in text)
    text = _WS.sub(" ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def slugify(value: str, limit: int = 60) -> str:
    ascii_ = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")
    return slug[:limit].strip("-")


# Names Windows refuses regardless of extension.
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


def folder_name(value: str) -> str:
    """'Black and White' -> 'Black-and-White'; safe on every platform."""
    ascii_ = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    name = re.sub(r"[^A-Za-z0-9]+", "-", ascii_).strip("-")[:48].strip("-")
    if not name or name.lower() in _RESERVED:
        name = f"Category-{name}" if name else "Category"
    return name


def title_from(value: str) -> str:
    """Turn a file name into a readable title: 'File:My_photo_01.jpg' -> 'My photo 01'."""
    text = re.sub(r"^(File|Image):", "", clean(value), flags=re.I)
    text = re.sub(r"\.(jpe?g|png|webp|avif|svg|tiff?|gif)$", "", text, flags=re.I)
    return clean(text.replace("_", " "), 200) or "Untitled"
