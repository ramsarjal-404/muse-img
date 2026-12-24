"""SigLIP image and text encoders, run locally with ONNX Runtime.

Vectors are unit length, so a dot product is cosine similarity.  The text
encoder is only needed for new labels and searches and is released after a few
idle minutes to give its ~450 MB back.
"""

from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

from ..config import SettingsStore, muse_home

REPO = "Xenova/siglip-base-patch16-224"
BASE = f"https://huggingface.co/{REPO}/resolve/main"
# Pinned so a changed or tampered download is refused.
FILES: dict[str, tuple[str, str | None]] = {
    "tokenizer.json": ("tokenizer.json", None),
    "vision_model.onnx": ("onnx/vision_model.onnx", "f89d41bac7f4d4b87e010a467d93f98689d708916ed22f5a07f96fdfa26f475f"),
    "text_model.onnx": ("onnx/text_model.onnx", "3aa7fdbd20eaa8740cce17bf82913de641fcb632a768fed59f661cdcd0c32553"),
}
SCALE = 117.33  # the model's learned logit scale
TEXT_LENGTH = 64
TEXT_IDLE_S = 180


class ModelMissing(RuntimeError):
    pass


class VisionModel:
    def __init__(self, store: SettingsStore, folder: Path | None = None):
        self._store = store
        self.name = store.get().ai.vision_model
        self.folder = folder or muse_home() / "models" / self.name
        self._lock = threading.RLock()
        self._vision = self._text = self._tok = None
        self._text_used = 0.0
        self._cache: dict[str, np.ndarray] = {}
        self._cache_file = self.folder / "text-cache.npz"
        self._load_cache()

    @property
    def installed(self) -> bool:
        return all((self.folder / f).exists() for f in FILES)

    def missing(self) -> list[str]:
        return [f for f in FILES if not (self.folder / f).exists()]

    def _session(self, file: str):
        path = self.folder / file
        if not path.exists():
            raise ModelMissing(f"The vision model is not installed ({file}). Download it in Settings.")
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = self._store.get().ai.threads
        opts.inter_op_num_threads = 1
        return ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])

    # -- images -------------------------------------------------------------------
    def image(self, img: Image.Image) -> np.ndarray:
        with self._lock:
            if self._vision is None:
                self._vision = self._session("vision_model.onnx")
        small = img.convert("RGB").resize((224, 224), Image.Resampling.BICUBIC)
        x = np.asarray(small, dtype=np.float32).transpose(2, 0, 1)[None] / 127.5 - 1.0
        vec = self._vision.run(["pooler_output"], {"pixel_values": x})[0][0]
        return _unit(vec.astype(np.float32))

    # -- text ---------------------------------------------------------------------
    def texts(self, items: list[str]) -> np.ndarray:
        """Encode phrases, reusing earlier results from memory and disk."""
        keys = [" ".join(t.lower().split()) for t in items]
        with self._lock:
            todo = [k for k in dict.fromkeys(keys) if k not in self._cache]
            if todo:
                self._encode(todo)
            return np.stack([self._cache[k] for k in keys])

    def _encode(self, phrases: list[str]) -> None:
        if self._text is None:
            self._text = self._session("text_model.onnx")
        if self._tok is None:
            from tokenizers import Tokenizer

            raw = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
            self._tok = raw.compile() if hasattr(raw, "compile") else raw  # tokenizers 1.x / 0.x
        for i in range(0, len(phrases), 16):
            batch = phrases[i:i + 16]
            ids = np.ones((len(batch), TEXT_LENGTH), dtype=np.int64)  # 1 is both </s> and padding
            for row, phrase in enumerate(batch):
                tokens = self._tok.encode(phrase).ids[:TEXT_LENGTH]
                ids[row, : len(tokens)] = tokens
            out = self._text.run(["pooler_output"], {"input_ids": ids})[0]
            for phrase, vec in zip(batch, out):
                self._cache[phrase] = _unit(vec.astype(np.float32))
        self._text_used = time.monotonic()
        if len(phrases) > 8:
            self._save_cache()

    def release_idle(self) -> None:
        with self._lock:
            if self._text is not None and time.monotonic() - self._text_used > TEXT_IDLE_S:
                self._text = None
                self._save_cache()

    def _load_cache(self) -> None:
        try:
            with np.load(self._cache_file, allow_pickle=False) as data:
                self._cache = dict(zip(data["keys"].tolist(), data["vecs"]))
        except (OSError, ValueError, KeyError):
            self._cache = {}

    def _save_cache(self) -> None:
        if not self._cache or not self.folder.exists():
            return
        keys = list(self._cache)[-6000:]
        tmp = self._cache_file.with_suffix(".tmp.npz")
        np.savez(tmp, keys=np.array(keys), vecs=np.stack([self._cache[k] for k in keys]))
        tmp.replace(self._cache_file)


def _unit(v: np.ndarray) -> np.ndarray:
    return v / max(float(np.linalg.norm(v)), 1e-9)


def softmax(scores: np.ndarray) -> np.ndarray:
    e = np.exp(scores - scores.max())
    return e / e.sum()


async def download(folder: Path, client, progress=lambda name, done, total: None) -> None:
    """Fetch the model files, resuming partial downloads and checking their hashes."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, (remote, digest) in FILES.items():
        dest = folder / name
        if dest.exists():
            continue
        part = dest.with_suffix(dest.suffix + ".part")
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        async with client.stream("GET", f"{BASE}/{remote}", headers=headers, follow_redirects=True, timeout=60) as r:
            if r.status_code == 200:
                have = 0
            elif r.status_code != 206:
                r.raise_for_status()
            total = have + int(r.headers.get("content-length") or 0)
            with part.open("ab" if have else "wb") as fh:
                async for chunk in r.aiter_bytes(1 << 20):
                    fh.write(chunk)
                    have += len(chunk)
                    progress(name, have, total)
        if digest:
            with part.open("rb") as fh:
                if hashlib.file_digest(fh, "sha256").hexdigest() != digest:
                    part.unlink()
                    raise RuntimeError(f"{name} did not match its expected checksum and was discarded")
        part.replace(dest)
