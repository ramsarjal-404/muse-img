"""Turn the library into the file tree that is committed.

Three modes:

* ``metadata``   - one JSON record per image, plus the index. No image data.
* ``thumbnails`` - also a small preview of images that may be redistributed.
* ``full``       - also the original file of images that may be redistributed.

"May be redistributed" is decided per image: the licence, or the user's own
explicit choice.  Everything Muse writes sits below ``Muse-Library/``, so an
existing repository keeps its other content.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..library.store import Library

BASE = "Muse-Library"
MARK = "<!-- Written by Muse. Remove this line to stop Muse from updating this file. -->"
FIELDS = ("id", "title", "artist", "artist_url", "source_platform", "source_url", "category", "subcategory", "styles", "colors", "description",
          "composition", "texture", "mood", "width", "height", "format", "file_size", "license", "license_url", "license_source", "attribution",
          "github_sync_allowed", "local_path", "sha256", "classification_confidence", "collected_at", "also_in")
DERIVED = {"README.md", f"{BASE}/Library-Index.json", ".gitattributes"}
LFS_TYPES = ("jpg", "jpeg", "png", "webp", "avif", "gif", "tif", "tiff")


@dataclass
class Export:
    text: dict[str, bytes] = field(default_factory=dict)
    binary: dict[str, tuple[Path, str]] = field(default_factory=dict)  # path -> (source file, identity)
    skipped_large: int = 0
    images: int = 0
    shared: int = 0

    def identity(self, rel: str) -> str:
        return hashlib.sha256(self.text[rel]).hexdigest() if rel in self.text else self.binary[rel][1]

    @property
    def paths(self) -> set[str]:
        return {*self.text, *self.binary}


def build(lib: Library, mode: str, *, lfs: bool, max_file_mb: int) -> Export:
    out = Export()
    ids = [r["id"] for r in lib.db.all("SELECT id FROM assets WHERE trashed_at IS NULL ORDER BY collected_at, id")]
    objects = {r["asset_id"]: r["object_key"] for r in lib.db.all("SELECT asset_id, object_key FROM stored_objects")}
    index = []
    for i in range(0, len(ids), 200):
        for a in lib.assets(ids[i:i + 200], full=True):
            record = {k: a.get(k) for k in FIELDS}
            record["also_in"] = [o["path"] for o in a["also_in"]]
            record["tags"] = {k: v for k, v in a["tags"].items() if k != "source"}
            record["palette"] = a["palette"]
            record["in_repository"], record["thumbnail"], record["object_key"] = None, None, objects.get(a["id"])
            if a["github_sync_allowed"] and mode in ("thumbnails", "full"):
                out.shared += 1
                thumb = f"{BASE}/Thumbnails/{a['id']}.webp"
                source = lib.root / "Thumbnails" / f"{a['id']}.webp"
                if source.exists():
                    out.binary[thumb] = (source, a["sha256"])
                    record["thumbnail"] = thumb
                if mode == "full":
                    file = lib.resolve(a["local_path"])
                    if a["file_size"] > max_file_mb * 1e6 and not lfs:
                        out.skipped_large += 1
                    elif file.exists():
                        path = f"{BASE}/{a['local_path']}"
                        out.binary[path] = (file, a["sha256"])
                        record["in_repository"] = path
            out.text[f"{BASE}/Metadata/{a['id']}.json"] = _json(record)
            index.append({k: record[k] for k in ("id", "title", "artist", "category", "subcategory", "styles", "colors", "mood", "license", "source_url",
                                                 "in_repository", "thumbnail", "object_key")})
    out.images = len(ids)
    tree = [{"name": n["name"], "images": n["total"], "subcategories": [{"name": c["name"], "images": c["count"]} for c in n["children"] if c["count"]]}
            for n in lib.categories.tree() if n["total"]]
    out.text[f"{BASE}/Library-Index.json"] = _json({"generator": "Muse", "mode": mode, "images": len(ids), "categories": tree, "assets": index})
    out.text["README.md"] = readme(tree, len(ids), out.shared, mode).encode()
    if lfs and mode == "full":
        out.text[".gitattributes"] = "".join(f"{BASE}/**/*.{t} filter=lfs diff=lfs merge=lfs -text\n" for t in LFS_TYPES).encode()
    return out


def _json(data: object) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode()


def readme(tree: list[dict], images: int, shared: int, mode: str) -> str:
    what = {"metadata": "descriptions and source links only; no image files",
            "thumbnails": f"descriptions for all images and small previews of the {shared} whose licence allows sharing",
            "full": f"descriptions for all images and the files of the {shared} whose licence allows sharing"}[mode]
    lines = [MARK, "", "# Muse Library", "", f"A visual reference library of {images} images. This repository holds {what}.", "",
             "Each image keeps its own licence and creator credit in `Muse-Library/Metadata/<id>.json`. Check it before reusing anything.", "",
             "| Category | Images |", "| --- | ---: |"]
    for n in tree:
        lines.append(f"| **{n['name'].replace('-', ' ')}** | {n['images']} |")
        lines += [f"| &nbsp;&nbsp;{c['name'].replace('-', ' ')} | {c['images']} |" for c in n["subcategories"]]
    return "\n".join(lines) + "\n"


_PLURAL_ROOTS = {"Illustrations": "illustration", "Textures": "texture", "Patterns": "pattern", "Icons": "icon"}


def describe(records: list[dict]) -> str:
    """'85 editorial illustrations and 42 cinematic photography references'."""
    groups = Counter((r.get("category") or "Unclassified", r.get("subcategory")) for r in records)
    parts = []
    for (root, child), n in groups.most_common(3):
        child_words = _soft((child or "").replace("-", " "))
        if root in _PLURAL_ROOTS:
            words = f"{child_words} {_PLURAL_ROOTS[root]}{'s' * (n != 1)}"
        elif root == "Unclassified":
            words = f"unclassified image{'s' * (n != 1)}"
        else:
            words = f"{child_words} {_soft(root.replace('-', ' '))} reference{'s' * (n != 1)}"
        parts.append(f"{n} {words.strip()}".replace("  ", " "))
    rest = sum(groups.values()) - sum(n for _, n in groups.most_common(3))
    if rest:
        parts.append(f"{rest} more image{'s' * (rest != 1)}")
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1] if parts else ""


def _soft(name: str) -> str:
    """Lowercase ordinary words but keep SaaS, UI UX and 3D as they are."""
    keep = {"Japanese", "Scandinavian", "Bauhaus", "Swiss", "Art", "Deco", "Nouveau"}
    return " ".join(w if w in keep or re.search(r"[A-Z].*[A-Z]|\d", w) else w.lower() for w in name.split())


def commit_message(added: list[dict], removed: int, updated: int) -> str:
    parts = []
    if added:
        parts.append(f"Added {describe(added)}.")
    if removed:
        parts.append(f"Removed {removed} image{'s' * (removed != 1)}.")
    if updated and not added:
        parts.append(f"Updated {updated} image{'s' * (updated != 1)}.")
    return " ".join(parts) or "Updated the library index."
