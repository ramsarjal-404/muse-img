"""Shared fixtures. Nothing here touches the network, the real library or saved credentials."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MUSE_LIBRARY", str(tmp_path / "library"))
    vault: dict[str, str] = {}
    import keyring

    monkeypatch.setattr(keyring, "get_password", lambda s, n: vault.get(n))
    monkeypatch.setattr(keyring, "set_password", lambda s, n, v: vault.__setitem__(n, v))
    monkeypatch.setattr(keyring, "delete_password", lambda s, n: vault.pop(n, None))
    return vault


class FakeModel:
    """Same interface as the vision model, with vectors derived from pixels and words."""

    name = "fake"
    installed = True

    def __init__(self, *_):
        self.folder = Path("fake")

    @staticmethod
    def _unit(v: np.ndarray) -> np.ndarray:
        return (v / (np.linalg.norm(v) or 1)).astype(np.float32)

    def image(self, img: Image.Image) -> np.ndarray:
        small = np.asarray(img.convert("RGB").resize((16, 16)), dtype=np.float32).ravel()
        return self._unit(small - small.mean() + 1e-3)

    def texts(self, prompts: list[str]) -> np.ndarray:
        return np.stack([self._unit(np.random.default_rng(int(hashlib.md5(p.encode()).hexdigest()[:8], 16)).normal(size=768)) for p in prompts])

    def release_idle(self) -> None: ...


def picture(seed: int, size=(1200, 900), fmt="JPEG") -> bytes:
    """A distinct, detailed image for every seed."""
    rng = np.random.default_rng(seed)
    base = Image.fromarray(rng.integers(0, 255, (6, 8, 3), dtype=np.uint8)).resize(size, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(base)
    for _ in range(40):
        x, y, r = rng.integers(0, size[0]), rng.integers(0, size[1]), int(rng.integers(20, 160))
        draw.ellipse([x, y, x + r, y + r], fill=tuple(int(c) for c in rng.integers(0, 255, 3)))
    out = io.BytesIO()
    base.save(out, fmt, quality=90)
    return out.getvalue()


@pytest.fixture
def app(monkeypatch):
    from muse import core

    monkeypatch.setattr(core, "VisionModel", FakeModel)
    muse = core.Muse()
    yield muse
    muse.db.close()
    muse._lock_file.close()


@pytest.fixture
def add(app, tmp_path):
    """Put a generated picture into the library and return its id."""
    from muse.licensing import normalise

    def _add(seed: int, *, license: str = "CC0", category: tuple[str, str] | None = ("Illustrations", "Editorial"), title: str | None = None, **extra) -> str:
        file = app.library.incoming / f"t{seed}.bin"
        file.write_bytes(picture(seed))
        asset, _ = app.library.import_file(file, app.settings.quality, title=title or f"Picture {seed}", artist=extra.get("artist"), artist_url=None,
                                           source="test", source_url=f"https://example.org/{seed}", image_url=None, license_=normalise(license),
                                           license_source="test", attribution=None, tags=[])
        if category:
            root = app.library.categories.find(category[0])
            app.library.assign([asset], app.library.categories.find(category[1], root), lock=False)
        return asset

    return _add
