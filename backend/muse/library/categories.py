"""The living category tree and the folders that mirror it."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from typing import TYPE_CHECKING

import numpy as np

from ..ai.analyzer import CategoryNode
from ..ai.model import SCALE, softmax
from ..ai.vocabulary import EMERGENT, SEED
from ..db import Database, loads
from ..textutil import folder_name

if TYPE_CHECKING:
    from .store import Library

SYSTEM = {"unclassified", "metadata", "thumbnails", "library-index.json", ".incoming", ".trash"}
_DULL_TAG = re.compile(r"\d|flickr|wiki|commons|file|image|photo|upload|creative|public domain|cc[ -]|pd|license|collection|museum|"
                       r"unknown|author|category|template|metadata|scan|source|with|from|without|century|published|archive|library|download", re.I)


class CategoryError(ValueError):
    pass


class Categories:
    def __init__(self, db: Database):
        self.db = db
        if not db.scalar("SELECT COUNT(*) FROM categories"):
            with db.transaction():
                for name, (prompts, terms, children) in SEED.items():
                    root = self._insert(name, None, prompts, terms, "seed")
                    for child, (cp, ct, _) in children.items():
                        self._insert(child, root, cp, ct, "seed")

    def _insert(self, name: str, parent: int | None, prompts: list[str], terms: list[str], origin: str) -> int:
        return self.db.insert("categories", name=name, slug=name.lower(), parent_id=parent, prompts=json.dumps(prompts),
                              terms=json.dumps(terms), origin=origin, created_at=time.time())

    # -- reading --------------------------------------------------------------------
    def nodes(self) -> list[CategoryNode]:
        return [CategoryNode(r["id"], r["name"], r["parent_id"], loads(r["prompts"], []), loads(r["terms"], []))
                for r in self.db.all("SELECT * FROM categories ORDER BY id")]

    def get(self, category_id: int) -> dict:
        row = self.db.one("SELECT * FROM categories WHERE id=?", (category_id,))
        if not row:
            raise CategoryError("That category no longer exists")
        return row

    def path(self, category_id: int | None) -> tuple[str, ...]:
        if category_id is None:
            return ("Unclassified",)
        row = self.db.one("SELECT c.name, p.name AS parent FROM categories c LEFT JOIN categories p ON p.id=c.parent_id WHERE c.id=?",
                          (category_id,))
        if not row:
            return ("Unclassified",)
        return (row["parent"], row["name"]) if row["parent"] else (row["name"],)

    def find(self, name: str, parent_id: int | None = None) -> int | None:
        return self.db.scalar("SELECT id FROM categories WHERE slug=? AND COALESCE(parent_id,0)=?",
                              (folder_name(name).lower(), parent_id or 0))

    def tree(self) -> list[dict]:
        counts = dict(self._pairs("SELECT category_id, COUNT(*) FROM assets WHERE trashed_at IS NULL GROUP BY category_id"))
        virtual = dict(self._pairs("SELECT ac.category_id, COUNT(*) FROM asset_categories ac JOIN assets a ON a.id=ac.asset_id "
                                   "WHERE a.trashed_at IS NULL GROUP BY ac.category_id"))
        rows = self.db.all("SELECT id, name, parent_id, origin FROM categories ORDER BY parent_id IS NOT NULL, id")
        nodes = {r["id"]: {**r, "count": counts.get(r["id"], 0), "virtual": virtual.get(r["id"], 0), "children": []} for r in rows}
        roots = []
        for node in nodes.values():
            if node["parent_id"] in nodes:
                nodes[node["parent_id"]]["children"].append(node)
            else:
                roots.append(node)
        for root in roots:
            root["total"] = root["count"] + sum(c["count"] for c in root["children"])
        if n := counts.get(None):
            roots.append({"id": None, "name": "Unclassified", "parent_id": None, "origin": "system", "count": n, "total": n,
                          "virtual": 0, "children": []})
        return roots

    def _pairs(self, sql: str) -> list[tuple]:
        return [tuple(r.values()) for r in self.db.all(sql)]

    # -- changing -------------------------------------------------------------------
    def create(self, name: str, parent_id: int | None = None, prompts: list[str] | None = None, origin: str = "user",
               terms: list[str] | None = None) -> int:
        clean = folder_name(name)
        if parent_id is None and clean.lower() in SYSTEM:
            raise CategoryError(f"“{clean}” is reserved by Muse")
        if parent_id is not None and self.get(parent_id)["parent_id"] is not None:
            raise CategoryError("Categories go two levels deep")
        if existing := self.find(clean, parent_id):
            return existing
        words = clean.replace("-", " ").lower()
        if not prompts:
            noun = {"Illustrations": "illustration", "Photography": "photograph", "UI-UX": "user interface"}.get(
                self.path(parent_id)[0] if parent_id else "", "artwork")
            prompts = [f"{'an' if words[0] in 'aeiou' else 'a'} {words} {noun}"]
        return self._insert(clean, parent_id, prompts, terms if terms is not None else [words], origin)

    def rename(self, lib: "Library", category_id: int, name: str) -> None:
        row, clean = self.get(category_id), folder_name(name)
        other = self.find(clean, row["parent_id"])
        if other and other != category_id:
            raise CategoryError(f"“{clean}” already exists here. Merge the two instead.")
        if row["parent_id"] is None and clean.lower() in SYSTEM:
            raise CategoryError(f"“{clean}” is reserved by Muse")
        self.db.update("categories", category_id, name=clean, slug=clean.lower())
        self._refile(lib, category_id)

    def move(self, lib: "Library", category_id: int, parent_id: int | None) -> None:
        row = self.get(category_id)
        if parent_id == category_id:
            raise CategoryError("A category cannot contain itself")
        if parent_id is not None:
            if self.get(parent_id)["parent_id"] is not None:
                raise CategoryError("Categories go two levels deep")
            if self.db.scalar("SELECT COUNT(*) FROM categories WHERE parent_id=?", (category_id,)):
                raise CategoryError("Move or merge its subcategories first")
        if self.find(row["name"], parent_id) not in (None, category_id):
            raise CategoryError(f"“{row['name']}” already exists there. Merge the two instead.")
        self.db.update("categories", category_id, parent_id=parent_id)
        self._refile(lib, category_id)

    def merge(self, lib: "Library", source: int, target: int) -> None:
        if source == target:
            raise CategoryError("Choose two different categories")
        src, dst = self.get(source), self.get(target)
        children = self.db.all("SELECT id, name FROM categories WHERE parent_id=?", (source,))
        if children and dst["parent_id"] is not None:
            raise CategoryError("That category has subcategories; merge it into a top-level category")
        for child in children:
            twin = self.find(child["name"], target)
            if child["id"] == target:
                raise CategoryError("A category cannot be merged into its own subcategory")
            if twin:
                self.merge(lib, child["id"], twin)
            else:
                self.move(lib, child["id"], target)
        ids = [r["id"] for r in self.db.all("SELECT id FROM assets WHERE category_id=?", (source,))]
        lib.assign(ids, target, lock=False)
        with self.db.transaction():
            self.db.execute("INSERT OR IGNORE INTO asset_categories SELECT asset_id, ?, score, origin FROM asset_categories WHERE category_id=?",
                            (target, source))
            # The merged name keeps attracting the same kind of image.
            self.db.update("categories", target, prompts=json.dumps((loads(dst["prompts"], []) + loads(src["prompts"], []))[:6]),
                           terms=json.dumps(list(dict.fromkeys(loads(dst["terms"], []) + loads(src["terms"], [])))))
            self.db.execute("DELETE FROM categories WHERE id=?", (source,))
        lib.categories_changed()

    def delete(self, lib: "Library", category_id: int) -> int:
        """Remove a category. Its images move up one level; none are deleted."""
        row = self.get(category_id)
        ids = [r["id"] for r in self.db.all(
            "SELECT id FROM assets WHERE category_id=? OR category_id IN (SELECT id FROM categories WHERE parent_id=?)",
            (category_id, category_id))]
        lib.assign(ids, row["parent_id"], lock=False)
        self.db.execute("DELETE FROM categories WHERE id=?", (category_id,))
        lib.categories_changed()
        return len(ids)

    def _refile(self, lib: "Library", category_id: int) -> None:
        ids = [r["id"] for r in self.db.all(
            "SELECT id FROM assets WHERE category_id=? OR category_id IN (SELECT id FROM categories WHERE parent_id=?)",
            (category_id, category_id))]
        lib.refile(ids)
        lib.categories_changed()

    # -- discovery ------------------------------------------------------------------
    def discover(self, lib: "Library", min_images: int) -> list[dict]:
        """Create subfolders for styles that several images share but no category covers.

        Candidates are a built-in list of styles plus phrases that recur in the
        sources' own tags.  Each image is then compared against its current
        category and every candidate; a folder is created only when enough
        images clearly prefer the same new one.
        """
        created = []
        roots = self.db.all("SELECT id, name FROM categories WHERE parent_id IS NULL")
        for root in roots:
            rows = self.db.all(
                "SELECT a.id, a.category_id, e.vec, a.classification_confidence AS conf FROM assets a JOIN embeddings e ON e.asset_id=a.id "
                "WHERE a.trashed_at IS NULL AND a.category_locked=0 AND (a.category_id=? OR a.category_id IN "
                "(SELECT id FROM categories WHERE parent_id=?))", (root["id"], root["id"]))
            if len(rows) < min_images:
                continue
            children = self.db.all("SELECT id, name, slug, prompts FROM categories WHERE parent_id=?", (root["id"],))
            existing = {c["slug"] for c in children}
            pool = {folder_name(k): v for k, v in EMERGENT.get(root["name"], {}).items() if k.lower() not in existing}
            pool.update({k: v for k, v in self._tag_candidates(root, rows, min_images).items()
                         if k.lower() not in existing and k not in pool})
            if not pool:
                continue
            model = lib.analyzer.model
            vecs = np.stack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
            current = {c["id"]: model.texts(loads(c["prompts"], []) or [c["name"]]) for c in children}
            base = np.array([float((current[r["category_id"]] @ v).max()) if r["category_id"] in current else -1.0
                             for r, v in zip(rows, vecs)])
            names = list(pool)
            sims = vecs @ model.texts(list(pool.values())).T
            wins: dict[str, list[tuple[str, float]]] = {}
            for i, row in enumerate(rows):
                probs = softmax(sims[i] * SCALE * 0.5)
                j = int(probs.argmax())
                if sims[i, j] > base[i] + 0.012 and probs[j] > 0.3:
                    wins.setdefault(names[j], []).append((row["id"], float(probs[j])))
            for name, hits in sorted(wins.items(), key=lambda kv: -len(kv[1])):
                if len(hits) < min_images:
                    continue
                # No words of its own: a tag like "lithograph" would otherwise pull in every print.
                new_id = self.create(name, root["id"], [pool[name]], "discovered", terms=[])
                lib.assign([a for a, _ in hits], new_id, lock=False)
                created.append({"id": new_id, "path": f"{root['name']}/{name}", "images": len(hits)})
        if created:
            lib.categories_changed()
        return created

    def _tag_candidates(self, root: dict, rows: list[dict], min_images: int) -> dict[str, str]:
        ids = [r["id"] for r in rows]
        counts: Counter[str] = Counter()
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in self.db.all(f"SELECT value, COUNT(*) AS n FROM asset_tags WHERE kind='source' AND asset_id IN ({','.join('?' * len(chunk))}) "
                                 "GROUP BY value", chunk):
                counts[r["value"].lower()] += r["n"]
        noun = {"Illustrations": "illustration", "Photography": "photograph", "Graphic-Design": "graphic design", "UI-UX": "interface"}.get(root["name"], "artwork")
        generic = {noun, noun + "s", "art", "artwork", "design", "print", "prints", "drawing", "drawings", "vintage", "illustrations", "graphics"}
        out: dict[str, str] = {}
        for value, n in counts.most_common(80):
            # A tag on nearly everything says nothing; a tag on too few is noise.
            if n < min_images or n > len(rows) * 0.6 or value in generic or _DULL_TAG.search(value):
                continue
            words = value.split()
            if 1 <= len(words) <= 3 and all(3 <= len(w) <= 14 and w.isalpha() and w.isascii() for w in words):
                out[folder_name(value.title())] = f"{'an' if value[0] in 'aeiou' else 'a'} {value} {noun}"
            if len(out) >= 25:
                break
        return out
