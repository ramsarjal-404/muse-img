"""Measured visual features: palette, composition, light and texture (OpenCV / NumPy)."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

NAMED = {
    "black": "#111111", "charcoal": "#36393d", "grey": "#8a8d91", "silver": "#c4c7ca", "white": "#fafafa", "cream": "#f3e9d2",
    "beige": "#d9c4a0", "tan": "#c19a6b", "brown": "#7a4a2a", "dark brown": "#3f2a1d", "red": "#d0312d", "crimson": "#8f1d2c",
    "terracotta": "#c4603f", "orange": "#ee7f22", "peach": "#f7c1a0", "gold": "#cf9f33", "yellow": "#f4d231", "olive": "#7b7b35",
    "lime": "#a5cf3a", "green": "#3a9146", "forest green": "#1f4d33", "mint": "#a9dcc3", "teal": "#1c8080", "turquoise": "#45c1c1",
    "sky blue": "#87bfe8", "blue": "#2b62c9", "navy": "#17264f", "indigo": "#42389c", "purple": "#7a3f9d", "lavender": "#bfaee0",
    "magenta": "#c42b86", "pink": "#f2a0b9"}


def hex_to_lab(value: str) -> tuple[float, float, float]:
    v = value.lstrip("#")
    rgb = np.array([[[int(v[i:i + 2], 16) for i in (0, 2, 4)]]], dtype=np.float32) / 255
    l_, a, b = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)[0, 0]
    return float(l_), float(a), float(b)


_NAMES = list(NAMED)
_NAME_LAB = np.array([hex_to_lab(h) for h in NAMED.values()], dtype=np.float32)


def colour_name(hex_value: str) -> str:
    d = _NAME_LAB - np.array(hex_to_lab(hex_value), dtype=np.float32)
    return _NAMES[int((d**2).sum(1).argmin())]


@dataclass
class Colour:
    hex: str
    share: float
    lab: tuple[float, float, float]
    name: str


def palette(img: Image.Image, k: int = 6) -> list[Colour]:
    """Dominant colours by k-means in CIELAB, merged when hard to tell apart."""
    small = img.copy()
    small.thumbnail((120, 120))
    rgb = np.asarray(small, dtype=np.float32).reshape(-1, 1, 3) / 255
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).reshape(-1, 3)
    cv2.setRNGSeed(7)
    k = min(k + 2, len(np.unique(lab.round(), axis=0)))
    _, labels, centres = cv2.kmeans(lab, k, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 24, 0.5), 2,
                                    cv2.KMEANS_PP_CENTERS)
    share = np.bincount(labels.ravel(), minlength=k) / len(lab)
    # An accent covers little area but is what people remember, so chroma counts.
    weight = share * (1 + np.linalg.norm(centres[:, 1:], axis=1) / 60)
    kept: list[tuple[np.ndarray, float]] = []
    for i in np.argsort(-weight):
        for j, (centre, s) in enumerate(kept):
            if np.linalg.norm(centre - centres[i]) < 11:
                kept[j] = (centre, s + share[i])
                break
        else:
            if share[i] >= 0.008:
                kept.append((centres[i], float(share[i])))
    out = []
    for centre, s in kept[:6]:
        r, g, b = np.clip(cv2.cvtColor(centre.reshape(1, 1, 3).astype(np.float32), cv2.COLOR_LAB2RGB)[0, 0] * 255, 0, 255).round().astype(int)
        hexv = f"#{r:02X}{g:02X}{b:02X}"
        out.append(Colour(hexv, round(s, 4), tuple(float(x) for x in centre), colour_name(hexv)))  # type: ignore[arg-type]
    return out


def measure(img: Image.Image) -> dict[str, float | str]:
    """Numbers and labels derived from pixels rather than from a model."""
    small = img.copy()
    small.thumbnail((384, 384))
    rgb = np.asarray(small)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    f = gray.astype(np.float32) / 255
    brightness, contrast = float(f.mean()), float(f.std())
    saturation = float(hsv[..., 1].mean() / 255)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 70, 170) > 0
    density = float(edges.mean())
    h, w = gray.shape
    cells = cv2.resize(edges.astype(np.float32), (12, 12), interpolation=cv2.INTER_AREA)
    empty = float((cells < 0.02).mean())
    blur = cv2.GaussianBlur(f, (0, 0), 6)
    symmetry = float(np.corrcoef(blur.ravel(), blur[:, ::-1].ravel())[0, 1]) if contrast > 0.02 else 0.0
    ys, xs = np.nonzero(edges)
    cx, cy = (float(xs.mean() / w), float(ys.mean() / h)) if len(xs) else (0.5, 0.5)
    residual = f - cv2.GaussianBlur(f, (0, 0), 1.2)
    calm = ~cv2.dilate(edges.astype(np.uint8), np.ones((5, 5))).astype(bool)
    grain = float(residual[calm].std()) if calm.sum() > 200 else 0.0

    if empty > 0.62:
        composition = "Negative space"
    elif symmetry > 0.82:
        composition = "Symmetrical"
    elif density > 0.2 and empty < 0.05:
        composition = "All-over"
    elif abs(cx - 0.5) < 0.05 and abs(cy - 0.5) < 0.07 and empty > 0.12:
        composition = "Centred"
    elif min(abs(cx - 1 / 3), abs(cx - 2 / 3)) < 0.09:
        composition = "Rule of thirds"
    else:
        composition = "Asymmetrical"
    complexity = "Low" if density < 0.06 else "High" if density > 0.17 else "Medium"
    ratio = img.width / img.height
    return {"composition": composition, "complexity": complexity,
            "orientation": "Square" if 0.92 < ratio < 1.09 else "Landscape" if ratio > 1 else "Portrait",
            "brightness": round(brightness, 3), "contrast": round(contrast, 3), "saturation": round(saturation, 3),
            "edge_density": round(density, 3), "empty_space": round(empty, 3), "symmetry": round(symmetry, 3), "grain": round(grain, 4)}
