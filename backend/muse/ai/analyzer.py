"""Turn one validated image into structured visual knowledge.

Three kinds of evidence are combined and kept distinguishable:
* SigLIP similarity between the picture and written labels (``vision``);
* pixel measurements (``measured``);
* words in the source's own title and tags, a small nudge only (``source``).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from .features import Colour, measure, palette
from .model import SCALE, VisionModel, softmax
from .vocabulary import (ATTRIBUTES, CONTRADICTED_BY, JUNK, NOT_WATERMARK, PHOTO_TECHNIQUES, WATERMARK, WATERMARK_HOSTS,
                         WATERMARK_MARGIN)

ROOT_SCALE = SCALE * 0.62
SUB_SCALE = SCALE * 0.5
TERM_BONUS = 1.1  # in logits; can settle a close call, cannot overturn a clear one
WANTED_BONUS = 0.9


@dataclass
class CategoryNode:
    id: int
    name: str
    parent_id: int | None
    prompts: list[str]
    terms: list[str]


@dataclass
class Tag:
    kind: str
    value: str
    score: float
    origin: str = "vision"


@dataclass
class Analysis:
    vector: np.ndarray
    category_id: int | None
    category_path: tuple[str, ...]
    confidence: float
    alternatives: list[tuple[int, float]]  # other fitting categories, for virtual membership
    tags: list[Tag]
    colours: list[Colour]
    measured: dict
    watermark: float
    junk: float
    description: str
    review_reason: str | None = None
    extras: dict = field(default_factory=dict)

    def values(self, kind: str) -> list[str]:
        return [t.value for t in self.tags if t.kind == kind]


# Plain names an image should not fit much better than the exact request. Trade cards score about -0.08
# against "vintage travel posters", real matches above -0.02.
GENERAL = ["a poster", "an event poster", "a political poster", "a vintage printed advertisement", "a trade card", "an engraving", "an illustration", "a drawing",
           "a painting", "a photograph", "a portrait", "a landscape", "a magazine cover", "a book cover", "a pattern", "a user interface", "a logo"]
SUBJECT_MARGIN = -0.03


@dataclass
class Objective:
    """What a job is looking for, in the model's terms."""

    prompts: list[str]
    root: str | None = None
    allied: tuple[str, ...] = ()
    exact: tuple[str, ...] = ()  # set when the request names more than a folder does, e.g. "travel" posters


class Analyzer:
    def __init__(self, model: VisionModel):
        self.model = model
        self._lock = threading.RLock()
        self._nodes: list[CategoryNode] = []

    def set_categories(self, nodes: Sequence[CategoryNode]) -> None:
        with self._lock:
            self._nodes = [n for n in nodes if n.prompts]

    # -- classification -----------------------------------------------------------
    def _rank(self, vec: np.ndarray, nodes: list[CategoryNode], text: str, scale: float,
              bonus: dict[str, float] | None = None) -> list[tuple[CategoryNode, float]]:
        prompts = [p for n in nodes for p in n.prompts]
        sims = self.model.texts(prompts) @ vec
        scores, i = [], 0
        for n in nodes:
            own = np.sort(sims[i:i + len(n.prompts)])[::-1]
            i += len(n.prompts)
            score = float(own[0] * 0.75 + own.mean() * 0.25) * scale
            if text and any(has_term(text, t) for t in n.terms):
                score += TERM_BONUS
            elif text and any(has_term(text, t) for t in CONTRADICTED_BY.get(n.name, ())):
                score -= 3 * TERM_BONUS
            scores.append(score + (bonus or {}).get(n.name, 0.0))
        probs = softmax(np.array(scores))
        order = np.argsort(-probs)
        return [(nodes[j], float(probs[j])) for j in order]

    def classify(self, vec: np.ndarray, text: str = "", frames: int = 1, wanted: Sequence[str] = ()):
        """(ranked roots, ranked children of the best root).

        ``wanted`` holds category paths the user asked for.  Having been found by
        a search for editorial work is mild evidence that a print is editorial,
        so it tips close calls without overruling a clear picture.
        """
        with self._lock:
            nodes = list(self._nodes)
        roots = [n for n in nodes if n.parent_id is None]
        if not roots:
            return [], []
        ranked = self._rank(vec, roots, text, ROOT_SCALE, {"Motion-Design": 3.0} if frames > 1 else None)
        children = [n for n in nodes if n.parent_id == ranked[0][0].id]
        return ranked, self._rank(
            vec, children, text, SUB_SCALE, {n.name: WANTED_BONUS for n in children if f"{ranked[0][0].name}/{n.name}" in wanted}) if children else []

    def attributes(self, vec: np.ndarray, root: str = "") -> list[Tag]:
        tags: list[Tag] = []
        limits = {"style": 3, "technique": 2, "subject": 3, "mood": 2, "lighting": 1, "texture": 2, "typography": 1, "culture": 1,
                  "design": 3, "use_case": 3}
        photo = root == "Photography"
        for kind, labels in ATTRIBUTES.items():
            if kind == "technique":
                labels = {k: v for k, v in labels.items() if (k in PHOTO_TECHNIQUES) == photo}
            probs = softmax(self.model.texts(list(labels.values())) @ vec * SCALE * 0.6)
            order = np.argsort(-probs)
            floor = max(1.6 / len(labels), float(probs[order[0]]) * 0.4)
            if kind == "culture":
                floor = max(floor, 0.42)  # say nothing rather than guess an origin
            elif kind == "lighting" and not photo:
                floor = max(floor, 0.4)
            for j in order[: limits[kind]]:
                if probs[j] >= floor:
                    tags.append(Tag(kind, list(labels)[j], round(float(probs[j]), 4)))
        return tags

    def relevance(self, vec: np.ndarray, objective: Objective) -> float:
        """Probability mass on the objective when set against everything else it might be."""
        with self._lock:
            roots = [n for n in self._nodes if n.parent_id is None]
        want = self.model.texts(objective.prompts) @ vec
        skip = {objective.root, *objective.allied}
        others = [p for n in roots if n.name not in skip for p in n.prompts] + JUNK
        rest = self.model.texts(others) @ vec
        probs = softmax(np.concatenate([[want.max() * 0.7 + want.mean() * 0.3], rest]) * ROOT_SCALE)
        return float(probs[0])

    def on_subject(self, vec: np.ndarray, objective: Objective) -> bool:
        """Is it the thing that was asked for, or merely the same kind of image?"""
        if not objective.exact:
            return True
        want, general = self.model.texts(list(objective.exact)) @ vec, self.model.texts(GENERAL) @ vec
        return float(want.max() - general.max()) >= SUBJECT_MARGIN

    def watermark(self, vec: np.ndarray) -> float:
        """0..1; above 0.5 means the overlay is worth a look by a person."""
        margin = float((self.model.texts(WATERMARK) @ vec).max() - (self.model.texts(NOT_WATERMARK) @ vec).max())
        return float(1 / (1 + np.exp(-(margin - WATERMARK_MARGIN) / 0.006)))

    def junk(self, vec: np.ndarray) -> float:
        with self._lock:
            roots = [p for n in self._nodes if n.parent_id is None for p in n.prompts]
        sims = self.model.texts(JUNK + roots) @ vec
        return float(softmax(sims * ROOT_SCALE)[: len(JUNK)].sum())

    # -- everything together --------------------------------------------------------
    def analyse(self, preview: Image.Image, *, vector: np.ndarray | None = None, text: str = "", frames: int = 1,
                source_url: str = "", review_threshold: float = 0.45, wanted: Sequence[str] = ()) -> Analysis:
        vec = self.model.image(preview) if vector is None else vector
        ranked, subs = self.classify(vec, text, frames, wanted)
        colours, measured = palette(preview), measure(preview)
        tags = self.attributes(vec, ranked[0][0].name if ranked else "")
        if measured["grain"] > 0.022 and not any(t.value == "Grain" for t in tags):  # type: ignore[operator]
            tags.append(Tag("texture", "Grain", round(min(1.0, float(measured["grain"]) / 0.05), 3), "measured"))
        watermark = 1.0 if any(h in source_url.lower() for h in WATERMARK_HOSTS) else self.watermark(vec)
        category, confidence, reason = None, 0.0, None
        path: tuple[str, ...] = ("Unclassified",)
        alternatives: list[tuple[int, float]] = []
        if ranked:
            root, p_root = ranked[0]
            category, confidence, path = root.id, p_root, (root.name,)
            if subs:
                sub, p_sub = subs[0]
                if p_sub >= max(0.2, 1.7 / len(subs)):
                    category, path = sub.id, (root.name, sub.name)
                    # Several subcategories often fit at once, so the root carries most of the weight.
                    confidence = p_root * (0.6 + 0.4 * min(1.0, p_sub / 0.5))
                else:
                    confidence = p_root * 0.7
                    reason = f"No clear subcategory within {root.name}"
                alternatives += [(n.id, round(p, 4)) for n, p in subs[1:4] if p >= 0.14]
            alternatives += [(n.id, round(p, 4)) for n, p in ranked[1:3] if p >= 0.2]
            if confidence < review_threshold:
                close = f" (also considered {ranked[1][0].name})" if len(ranked) > 1 and ranked[1][1] > 0.2 else ""
                reason = f"Low confidence that this is {'/'.join(path)}{close}"
            elif reason and confidence >= review_threshold:
                reason = None
        if watermark > 0.5:
            reason = "Possible watermark"
        result = Analysis(vec, category, path, round(confidence, 4), alternatives, tags, colours, measured, round(watermark, 4),
                          round(self.junk(vec), 4), "", reason)
        result.description = describe(result)
        return result


def has_term(text: str, term: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(term.lower())}(?:s|es)?(?![a-z])", text) is not None


_SINGULAR = {"Illustrations": "illustration", "Photography": "photograph", "Graphic-Design": "graphic design piece", "UI-UX": "interface design",
             "Digital-Art": "digital artwork", "Concept-Art": "concept artwork", "Motion-Design": "motion design frame", "Textures": "texture",
             "Patterns": "pattern", "Icons": "icon design", "3D-Rendering": "3D render"}


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _a(words: str) -> str:
    """The words with "a" or "an" in front."""
    return f"{'an' if words[:1].lower() in 'aeio' or words[:2].lower() == 'un' else 'a'} {words}"


def describe(a: Analysis) -> str:
    """Plain-language summary assembled from the detected attributes only."""
    root = a.category_path[0]
    noun = _SINGULAR.get(root, "image")
    sub = a.category_path[1].replace("-", " ").lower() if len(a.category_path) > 1 else ""
    if sub in noun or sub in ("3d",):
        sub = ""
    lead = f"{sub} {noun}".strip()
    subjects = [ATTRIBUTES["subject"][s].removeprefix("a picture of ") for s in a.values("subject")
                if s not in ("Lettering", "Interface")]
    text = _a(lead).capitalize() if lead.islower() else "A" + _a(lead)[1:]
    if subjects:
        text += f" featuring {_join(subjects[:2])}"
    styles = [s.lower() if s not in ("Art Nouveau", "Art Deco", "Pop Art") else s for s in a.values("style")]
    if styles:
        text += f", in {_a(_join(styles[:2]))} style"
    text += "."
    technique = [t.lower() for t in a.values("technique")]
    texture = [t.lower() for t in a.values("texture")]
    if technique or texture:
        text += " It " + (f"looks like {_a(technique[0])}" if technique else "has")
        if texture:
            text += (" with " if technique else " ") + f"{_join(texture[:2])} texture"
        text += "."
    m = a.measured
    text += f" The composition is {str(m['composition']).lower()} with {str(m['complexity']).lower()} visual complexity"
    names = list(dict.fromkeys(c.name for c in a.colours))[:4]
    text += f", dominated by {_join(names)}." if names else "."
    tail = [x for x in ([f"{_a(a.values('mood')[0].lower())} mood"] if a.values("mood") else []) +
            ([a.values("lighting")[0].lower()] if a.values("lighting") else [])]
    if tail:
        text += f" It has {_join(tail)}."
    if typo := [t for t in a.values("typography") if t != "No text"]:
        text += f" Typography: {typo[0].lower()}."
    return text
