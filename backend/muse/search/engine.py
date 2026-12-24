"""Natural-language and by-example search over the local library.

A request is split into what can be checked exactly (colours, category, format,
orientation, favourites) and what cannot (everything else).  The first part
filters; the second is ranked by image embeddings, detected attributes and a
full-text index together.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image

from ..ai.analyzer import has_term
from ..ai.features import NAMED, hex_to_lab
from ..ai.vocabulary import ATTRIBUTES
from ..library.store import Library

ALIASES = {"gray": "grey", "violet": "purple", "golden": "gold", "scarlet": "red", "maroon": "crimson", "aqua": "turquoise",
           "cyan": "turquoise", "azure": "sky blue", "khaki": "tan", "ivory": "cream", "rust": "terracotta", "burgundy": "crimson"}
ROOT_WORDS = {
    "Illustrations": "illustration|illustrations|drawing|drawings|illustrated|sketches",
    "Photography": "photo|photos|photograph|photographs|photography|pictures taken",
    "Graphic-Design": "graphic design|poster|posters|packaging|branding",
    "UI-UX": "ui|ux|dashboard|dashboards|interface|interfaces|app design|app designs|website design|website designs|landing page|landing pages|saas",
    "Digital-Art": "digital art", "Concept-Art": "concept art", "Motion-Design": "motion design", "Textures": "textures",
    "Patterns": "patterns", "Icons": "icons|icon set", "3D-Rendering": "3d render|3d renders|3d rendering"}
STOP = re.compile(r"\b(show|me|find|all|the|some|any|get|give|please|images?|pictures?|references?|designs?|suitable|for|with|using|that|are|"
                  r"is|a|an|of|and|in|my|library|similar|to|this|uploaded|colou?rs?|tones?|textures?|backgrounds?|lighting|premium|look|like|"
                  r"use|have|has|which|on)\b", re.I)
SYNONYM = {"grain": ("texture", "Grain"), "grainy": ("texture", "Grain"), "dramatic lighting": ("lighting", "Dramatic lighting"),
           "minimalist": ("style", "Minimal"), "dark backgrounds": ("design", "Dark background"), "dark background": ("design", "Dark background"),
           "dark": ("design", "Dark background"), "white background": ("design", "White background"), "watercolor": ("technique", "Watercolour"),
           "black and white": ("design", "Monochrome"), "monochrome": ("design", "Monochrome"), "moody": ("mood", "Mysterious"),
           "surrealist": ("style", "Surreal"), "fintech": ("use_case", "Fintech website"), "finance": ("use_case", "Fintech website")}


@dataclass
class Parsed:
    text: str
    colours: list[str] = field(default_factory=list)  # hex
    colour_names: list[str] = field(default_factory=list)
    root: str | None = None
    subcategories: list[str] = field(default_factory=list)
    attributes: list[tuple[str, str]] = field(default_factory=list)
    orientation: str | None = None
    favourites: bool = False

    def explain(self) -> list[dict]:
        out = [{"kind": "colour", "value": n, "hex": h} for n, h in zip(self.colour_names, self.colours)]
        if self.root:
            out.append({"kind": "category", "value": self.root.replace("-", " ")})
        out += [{"kind": "subcategory", "value": s.replace("-", " ")} for s in self.subcategories]
        out += [{"kind": k.replace("_", " "), "value": v} for k, v in self.attributes]
        if self.orientation:
            out.append({"kind": "orientation", "value": self.orientation})
        if self.favourites:
            out.append({"kind": "only", "value": "Favourites"})
        return out


def parse(query: str, category_names: list[tuple[str, str | None]] = ()) -> Parsed:  # type: ignore[assignment]
    """``category_names`` is [(name, parent)] from the live tree, so new folders are searchable by name."""
    low = " " + re.sub(r"\s+", " ", query.lower()) + " "
    p = Parsed(query.strip())
    for hexv in re.findall(r"#[0-9a-f]{6}\b", low):
        p.colours.append(hexv.upper())
        p.colour_names.append(hexv.upper())
    names = sorted([*NAMED, *ALIASES], key=len, reverse=True)
    scan = low.replace("black and white", " ").replace("black-and-white", " ")
    scan = re.sub(r"\b(dark|white|black|light) (?=backgrounds?\b)", " ", scan)
    for name in names:
        if re.search(rf"\b{name}(?:ish)?\b", scan):
            canon = ALIASES.get(name, name)
            if canon not in p.colour_names:
                p.colour_names.append(canon)
                p.colours.append(NAMED[canon].upper())
            scan = re.sub(rf"\b{name}(?:ish)?\b", " ", scan)
    for root, words in ROOT_WORDS.items():
        if re.search(rf"\b(?:{words})\b", low):
            p.root = root
            break
    for name, parent in category_names:
        words = name.replace("-", " ").lower()
        if parent and len(words) > 2 and has_term(low, words.rstrip("s")) and name not in p.subcategories:
            p.subcategories.append(name)
    for phrase, attr in SYNONYM.items():
        if has_term(low, phrase) and attr not in p.attributes:
            p.attributes.append(attr)
    for kind, labels in ATTRIBUTES.items():
        for label in labels:
            if len(label) > 3 and has_term(low, label.lower()) and (kind, label) not in p.attributes:
                p.attributes.append((kind, label))
    for word, value in (("portrait orientation", "Portrait"), ("vertical", "Portrait"), ("horizontal", "Landscape"), ("square", "Square")):
        if word in low:
            p.orientation = value
    p.favourites = bool(re.search(r"\bfavou?rites?\b", low))
    return p


class SearchEngine:
    def __init__(self, library: Library):
        self.lib = library

    # -- filters ----------------------------------------------------------------------
    def filter_sql(self, f: dict[str, Any]) -> tuple[str, list]:
        where, args = ["a.trashed_at IS " + ("NOT NULL" if f.get("trashed") else "NULL")], []
        if cid := f.get("category_id"):
            where.append("(a.category_id=? OR a.category_id IN (SELECT id FROM categories WHERE parent_id=?) OR a.id IN "
                         "(SELECT asset_id FROM asset_categories WHERE category_id=?))")
            args += [cid, cid, cid]
        if f.get("unclassified"):
            where.append("a.category_id IS NULL")
        if col := f.get("collection_id"):
            where.append("a.id IN (SELECT asset_id FROM collection_assets WHERE collection_id=?)")
            args.append(col)
        for key, sql in (("job_id", "a.job_id=?"), ("source", "a.source_platform=?"), ("format", "a.format=?"), ("license", "a.license=?")):
            if f.get(key):
                where.append(sql)
                args.append(f[key])
        if f.get("favourite"):
            where.append("a.favourite=1")
        if f.get("needs_review"):
            where.append("a.needs_review=1")
        for tag in f.get("tags") or []:
            kind, _, value = tag.partition(":")
            where.append("a.id IN (SELECT asset_id FROM asset_tags WHERE kind=? AND value=?)")
            args += [kind, value]
        return " AND ".join(where), args

    def _colour_scores(self, hexes: list[str], ids: set[str] | None) -> dict[str, float]:
        """How strongly each image contains *all* the requested colours (0..1)."""
        rows = self.lib.db.all("SELECT asset_id, share, l, a, b FROM asset_colors")
        if not rows:
            return {}
        lab = np.array([(r["l"], r["a"], r["b"]) for r in rows], dtype=np.float32)
        share = np.array([r["share"] for r in rows], dtype=np.float32)
        total: dict[str, float] = {}
        for n, hexv in enumerate(hexes):
            target = np.array(hex_to_lab(hexv), dtype=np.float32)
            # Lightness matters less than hue: "blue" should match dark and light blues.
            diff = (lab - target) * np.array([0.55, 1.0, 1.0], dtype=np.float32)
            close = np.clip(1 - np.sqrt((diff**2).sum(1)) / 32, 0, 1) * np.minimum(1, 0.35 + share * 3)
            best: dict[str, float] = {}
            for r, c in zip(rows, close):
                if c > best.get(r["asset_id"], 0):
                    best[r["asset_id"]] = float(c)
            total = best if n == 0 else {k: min(v, best[k]) for k, v in total.items() if k in best}
        return {k: v for k, v in total.items() if v > 0.12 and (ids is None or k in ids)}

    # -- entry points ---------------------------------------------------------------------
    def browse(self, filters: dict[str, Any], *, sort: str = "newest", offset: int = 0, limit: int = 100) -> dict:
        where, args = self.filter_sql(filters)
        order = {"newest": "a.collected_at DESC", "oldest": "a.collected_at", "title": "a.title COLLATE NOCASE", "largest": "a.width*a.height DESC",
                 "quality": "a.quality DESC, a.collected_at DESC", "confidence": "a.classification_confidence"}.get(sort, "a.collected_at DESC")
        if hexes := filters.get("colors"):
            ids = [r["id"] for r in self.lib.db.all(f"SELECT a.id FROM assets a WHERE {where} ORDER BY {order}", args)]
            scores = self._colour_scores(hexes, set(ids))
            ids = sorted(scores, key=lambda i: -scores[i])
            total = len(ids)
            ids = ids[offset:offset + limit]
        else:
            total = self.lib.db.scalar(f"SELECT COUNT(*) FROM assets a WHERE {where}", args)
            ids = [r["id"] for r in self.lib.db.all(f"SELECT a.id FROM assets a WHERE {where} ORDER BY {order}, a.id LIMIT ? OFFSET ?",
                                                    [*args, limit, offset])]
        return {"total": total, "items": self.lib.assets(ids)}

    def search(self, query: str, filters: dict[str, Any] | None = None, *, limit: int = 80) -> dict:
        filters = dict(filters or {})
        tree = self.lib.db.all("SELECT c.name, p.name AS parent FROM categories c LEFT JOIN categories p ON p.id=c.parent_id")
        p = parse(query, [(t["name"], t["parent"]) for t in tree])
        if p.favourites:
            filters["favourite"] = True
        where, args = self.filter_sql(filters)
        rows = self.lib.db.all(f"SELECT a.id, a.category_id, a.attributes FROM assets a WHERE {where}", args)
        allowed = {r["id"]: r for r in rows}
        if not allowed:
            return {"total": 0, "items": [], "understood": p.explain()}
        scores = dict.fromkeys(allowed, 0.0)

        topic = " ".join(STOP.sub(" ", query).split())
        if topic:
            vec = self.lib.analyzer.model.texts([query, topic, f"an image of {topic}"])
            v = vec.mean(0)
            v /= np.linalg.norm(v)
            sims = dict(self.lib.index.nearest(v, limit=len(self.lib.index.vec_ids)))
            vals = np.array([sims.get(i, -1.0) for i in allowed])
            good = vals[vals > -1]
            # SigLIP cosines occupy a narrow band, so judge each against this library.
            mean, std = (float(good.mean()), float(good.std()) or 1e-3) if len(good) else (0.0, 1.0)
            for i, s in zip(allowed, vals):
                scores[i] += float(np.clip((s - mean) / std / 3, -0.5, 1.0))
            words = re.findall(r"[a-z0-9]{3,}", topic.lower())
            if words:
                hits = self.lib.db.all("SELECT asset_id, bm25(assets_fts, 0, 3, 2, 1, 1.5) AS s FROM assets_fts WHERE assets_fts MATCH ? "
                                       "ORDER BY s LIMIT 400", (" OR ".join(f'"{w}"' for w in words),))
                top = -hits[0]["s"] if hits else 1
                for h in hits:
                    if h["asset_id"] in scores:
                        scores[h["asset_id"]] += 0.35 * (-h["s"] / (top or 1))

        paths = {cid: self.lib.categories.path(cid) for cid in {r["category_id"] for r in rows}}
        if p.root:
            matches = {i for i, r in allowed.items() if paths[r["category_id"]][0] == p.root}
            extra = {r["asset_id"] for r in self.lib.db.all(
                "SELECT ac.asset_id FROM asset_categories ac JOIN categories c ON c.id=ac.category_id LEFT JOIN categories q ON q.id=c.parent_id "
                "WHERE c.name=? OR q.name=?", (p.root, p.root))}
            for i in scores:
                scores[i] += 0.5 if i in matches else 0.2 if i in extra else -0.6
        for i, r in allowed.items():
            path = paths[r["category_id"]]
            if len(path) > 1 and path[1] in p.subcategories:
                scores[i] += 0.5
        for kind, value in p.attributes:
            for r in self.lib.db.all("SELECT asset_id, score FROM asset_tags WHERE kind=? AND value=?", (kind, value)):
                if r["asset_id"] in scores:
                    scores[r["asset_id"]] += 0.3 + 0.2 * (r["score"] or 0.5)
        if p.orientation:
            scores = {i: s for i, s in scores.items() if f'"orientation": "{p.orientation}"' in allowed[i]["attributes"]}
        if p.colours:
            colour = self._colour_scores(p.colours, set(scores))
            scores = {i: s + 0.8 * colour[i] for i, s in scores.items() if i in colour}
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        if ranked:
            best = ranked[0][1]
            ranked = [(i, s) for i, s in ranked if s > max(0.05, best * 0.3)]
        items = self.lib.assets([i for i, _ in ranked[:limit]])
        for item, (_, s) in zip(items, ranked):
            item["score"] = round(s, 3)
        return {"total": len(ranked), "items": items, "understood": p.explain()}

    def similar(self, vector: np.ndarray, *, exclude: str | None = None, limit: int = 40) -> list[dict]:
        live = {r["id"] for r in self.lib.db.all("SELECT id FROM assets WHERE trashed_at IS NULL")}
        near = [(i, s) for i, s in self.lib.index.nearest(vector, limit + 40) if i in live and i != exclude][:limit]
        items = self.lib.assets([i for i, _ in near])
        for item, (_, s) in zip(items, near):
            item["score"] = round(s, 4)
        return items

    def by_image(self, img: Image.Image, limit: int = 40) -> list[dict]:
        return self.similar(self.lib.analyzer.model.image(img), limit=limit)
