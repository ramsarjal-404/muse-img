"""Decide whether downloaded bytes are a sound, useful image.

The file is identified by content (never by extension or Content-Type), decoded
completely, measured, and only then accepted.  The original bytes are kept
untouched; the smaller RGB copy returned here is for analysis and thumbnails.
"""

from __future__ import annotations

import io
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageFile, ImageOps, UnidentifiedImageError

from ..config import QualitySettings

ImageFile.LOAD_TRUNCATED_IMAGES = False
Image.MAX_IMAGE_PIXELS = 160_000_000
ANALYSIS_EDGE = 1024
FORMATS = {"JPEG": "jpg", "MPO": "jpg", "PNG": "png", "WEBP": "webp", "AVIF": "avif", "TIFF": "tif", "GIF": "gif"}


class Rejected(Exception):
    """The file is not usable. ``code`` groups reasons in reports."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class ValidImage:
    format: str
    ext: str
    width: int
    height: int
    frames: int
    preview: Image.Image  # RGB, at most ANALYSIS_EDGE on the long side
    quality: float  # 0..1, resolution and compression combined
    metrics: dict[str, float] = field(default_factory=dict)


def validate(path: Path, quality: QualitySettings, *, allow_small: bool = False) -> ValidImage:
    head = path.open("rb").read(2048)
    if not head:
        raise Rejected("corrupt", "The file is empty")
    if _is_svg(head):
        return _validate_svg(path, quality)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as im:
                fmt = im.format or ""
                if fmt not in FORMATS:
                    raise Rejected("format", f"Unsupported format: {fmt or 'unknown'}")
                width, height = im.size
                if im.getexif().get(0x0112) in (5, 6, 7, 8):
                    width, height = height, width
                _check_size(width, height, quality, allow_small)
                frames = getattr(im, "n_frames", 1)
                jpeg_q = _jpeg_quality(im) if fmt in ("JPEG", "MPO") else None
                if fmt == "JPEG":
                    # Decodes every byte of the file (so truncation is caught) but
                    # at reduced scale, which keeps memory flat for large scans.
                    im.draft("RGB", (ANALYSIS_EDGE * 2, ANALYSIS_EDGE * 2))
                im.load()
                preview = to_preview(im)
    except Rejected:
        raise
    except (Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise Rejected("too_large", "The image has too many pixels to open safely") from None
    except UnidentifiedImageError:
        raise Rejected("corrupt", "The file is not a recognisable image") from None
    except (OSError, SyntaxError, ValueError, EOFError, MemoryError) as exc:
        raise Rejected("corrupt", f"The image is damaged: {exc}") from None
    return _finish(path, fmt.replace("MPO", "JPEG"), FORMATS[fmt], width, height, frames, preview, jpeg_q)


def _check_size(width: int, height: int, q: QualitySettings, allow_small: bool) -> None:
    long_, short = max(width, height), min(width, height)
    if short <= 3:
        raise Rejected("tracking_pixel", f"Tracking pixel ({width}x{height})")
    if allow_small:
        return
    if long_ < q.min_long_edge or short < q.min_short_edge:
        raise Rejected("too_small", f"Only {width}x{height}; the minimum is {q.min_long_edge}x{q.min_short_edge}")
    if long_ / short > 5:
        raise Rejected("shape", f"Banner-shaped image ({width}x{height})")


def to_preview(im: Image.Image, edge: int = ANALYSIS_EDGE) -> Image.Image:
    """Upright RGB copy; transparency is composited on white."""
    im = ImageOps.exif_transpose(im)
    if im.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        arr = np.asarray(im, dtype=np.float32)
        span = float(arr.max() - arr.min()) or 1.0
        im = Image.fromarray(((arr - arr.min()) / span * 255).astype(np.uint8))
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        base = Image.new("RGB", im.size, "white")
        base.paste(im, mask=im.getchannel("A"))
        return base
    im = im.convert("RGB")
    im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    return im


def _finish(path: Path, fmt: str, ext: str, width: int, height: int, frames: int, preview: Image.Image,
            jpeg_q: float | None) -> ValidImage:
    gray = np.asarray(preview.convert("L"), dtype=np.float32)
    hist = np.histogram(gray, bins=64, range=(0, 256))[0] / gray.size
    entropy = float(-(hist[hist > 0] * np.log2(hist[hist > 0])).sum())
    if float(gray.std()) < 3.0 or entropy < 0.25:
        raise Rejected("blank", "The image is blank or a flat placeholder")
    megapixels = width * height / 1e6
    bpp = path.stat().st_size * 8 / (width * height)
    metrics = {"entropy": round(entropy, 3), "megapixels": round(megapixels, 2), "bits_per_pixel": round(bpp, 3)}
    if jpeg_q is not None:
        metrics["jpeg_quality"] = round(jpeg_q)
        if jpeg_q < 30:
            raise Rejected("compression", f"Heavily compressed (JPEG quality about {jpeg_q:.0f})")
    resolution = min(1.0, (megapixels / 4) ** 0.5)
    compression = 1.0 if jpeg_q is None else min(1.0, jpeg_q / 90)
    return ValidImage(fmt, ext, width, height, frames, preview, round(0.6 * resolution + 0.4 * compression, 3), metrics)


_STD_LUMA = np.array([16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40, 57, 69, 56, 14, 17,
                      22, 29, 51, 87, 80, 62, 18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92, 49, 64,
                      78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99])


def _jpeg_quality(im: Image.Image) -> float | None:
    """Estimate the encoder quality setting from the quantisation table."""
    tables = getattr(im, "quantization", None)
    if not tables or 0 not in tables or len(tables[0]) != 64:
        return None
    scale = float(np.mean(np.sort(tables[0]) / np.sort(_STD_LUMA)) * 100)
    return max(1.0, min(100.0, 5000 / scale if scale > 100 else (200 - scale) / 2))


# -- SVG ----------------------------------------------------------------------------

def _is_svg(head: bytes) -> bool:
    text = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return text.startswith(b"<svg") or (text.startswith((b"<?xml", b"<!--", b"<!doctype svg")) and b"<svg" in text)


def _validate_svg(path: Path, quality: QualitySettings) -> ValidImage:
    """Parse with entity expansion off, refuse active content, rasterise in-process."""
    from defusedxml import ElementTree
    from defusedxml.common import DefusedXmlException

    if path.stat().st_size > 8_000_000:
        raise Rejected("too_large", "The SVG file is too large")
    data = path.read_bytes()
    try:
        root = ElementTree.fromstring(data)
    except (ElementTree.ParseError, DefusedXmlException, ValueError) as exc:
        raise Rejected("corrupt", f"Invalid SVG: {exc}") from None
    for node in root.iter():
        tag = str(node.tag).rsplit("}", 1)[-1].lower()
        if tag in ("script", "foreignobject", "iframe"):
            raise Rejected("unsafe", f"The SVG contains active content (<{tag}>)")
        for key, value in node.attrib.items():
            name = key.rsplit("}", 1)[-1].lower()
            if name.startswith("on") or (name == "href" and not str(value).startswith(("#", "data:image/"))
                                         and tag != "a"):
                raise Rejected("unsafe", "The SVG contains scripts or loads outside files")
    try:
        import resvg_py

        png = resvg_py.svg_to_bytes(svg_string=data.decode("utf-8", "replace"), width=ANALYSIS_EDGE)
        with Image.open(io.BytesIO(bytes(png))) as im:
            im.load()
            aspect = im.height / im.width
            preview = to_preview(im)
    except ImportError:
        raise Rejected("format", "SVG support is not installed") from None
    except Exception as exc:
        raise Rejected("corrupt", f"The SVG could not be drawn: {exc}") from None
    width, height = _svg_size(root, aspect)
    if max(width, height) / max(1, min(width, height)) > 5:
        raise Rejected("shape", "Banner-shaped image")
    out = _finish(path, "SVG", "svg", width, height, 1, preview, None)
    out.quality = 0.9  # vector artwork has no fixed resolution
    return out


def _svg_size(root, aspect: float) -> tuple[int, int]:
    def num(v: str | None) -> float | None:
        m = re.match(r"\s*([\d.]+)\s*(px|pt|mm|cm|in)?\s*$", v or "")
        return float(m.group(1)) * {"pt": 1.333, "mm": 3.78, "cm": 37.8, "in": 96}.get(m.group(2) or "", 1) if m else None

    w, h = num(root.get("width")), num(root.get("height"))
    if w and h:
        return round(w), round(h)
    box = re.split(r"[\s,]+", (root.get("viewBox") or "").strip())
    if len(box) == 4:
        try:
            return max(1, round(float(box[2]))), max(1, round(float(box[3])))
        except ValueError:
            pass
    return ANALYSIS_EDGE, max(1, round(ANALYSIS_EDGE * aspect))
