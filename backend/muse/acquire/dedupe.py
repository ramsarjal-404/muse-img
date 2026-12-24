"""Duplicate detection: identical bytes, near-identical pixels, near-identical content."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import imagehash
import numpy as np
from PIL import Image

from ..db import Database


@dataclass
class Match:
    asset_id: str
    kind: str  # exact | perceptual | semantic
    similarity: float


def hashes(preview: Image.Image) -> tuple[str, str]:
    return str(imagehash.phash(preview)), str(imagehash.dhash(preview))


def _bits(hex_hash: str) -> np.uint64:
    return np.uint64(int(hex_hash, 16))


class DuplicateIndex:
    """In-memory view of every hash and embedding in the library."""

    def __init__(self, db: Database):
        self._db = db
        self._lock = threading.RLock()
        self.reload()

    def reload(self) -> None:
        with self._lock:
            rows = self._db.all("SELECT a.id, a.sha256, a.phash, a.dhash, e.vec FROM assets a "
                                "LEFT JOIN embeddings e ON e.asset_id=a.id")
            self._sha = {r["sha256"]: r["id"] for r in rows}
            hashed = [r for r in rows if r["phash"] and r["dhash"]]
            self._hash_ids = [r["id"] for r in hashed]
            self._ph = np.array([_bits(r["phash"]) for r in hashed], dtype=np.uint64)
            self._dh = np.array([_bits(r["dhash"]) for r in hashed], dtype=np.uint64)
            vec = [(r["id"], np.frombuffer(r["vec"], dtype=np.float32)) for r in rows if r["vec"]]
            dim = max((v.shape[0] for _, v in vec), default=0)
            vec = [(i, v) for i, v in vec if v.shape[0] == dim]
            self.vec_ids = [i for i, _ in vec]
            self.matrix = np.stack([v for _, v in vec]) if vec else np.zeros((0, 0), dtype=np.float32)

    def add(self, asset_id: str, sha256: str, phash: str, dhash: str, vec: np.ndarray | None) -> None:
        with self._lock:
            self._sha[sha256] = asset_id
            self._hash_ids.append(asset_id)
            self._ph = np.append(self._ph, _bits(phash))
            self._dh = np.append(self._dh, _bits(dhash))
            if vec is not None:
                self.vec_ids.append(asset_id)
                self.matrix = vec[None, :].copy() if self.matrix.size == 0 else np.vstack([self.matrix, vec])

    def exact(self, sha256: str) -> Match | None:
        with self._lock:
            hit = self._sha.get(sha256)
        return Match(hit, "exact", 1.0) if hit else None

    def perceptual(self, phash: str, dhash: str, max_distance: int) -> Match | None:
        """Both hashes must agree, so two pictures that merely share a layout do not match."""
        with self._lock:
            if not len(self._ph):
                return None
            d1 = np.bitwise_count(self._ph ^ _bits(phash))
            d2 = np.bitwise_count(self._dh ^ _bits(dhash))
            ok = (d1 <= max_distance) & (d2 <= max_distance + 4)
            if not ok.any():
                return None
            total = np.where(ok, d1.astype(np.int32) + d2, 999)
            i = int(total.argmin())
            return Match(self._hash_ids[i], "perceptual", round(1 - float(total[i]) / 128, 4))

    def semantic(self, vec: np.ndarray, threshold: float) -> Match | None:
        with self._lock:
            if self.matrix.size == 0 or self.matrix.shape[1] != vec.shape[0]:
                return None
            sims = self.matrix @ vec
            i = int(sims.argmax())
            return Match(self.vec_ids[i], "semantic", round(float(sims[i]), 4)) if sims[i] >= threshold else None

    def nearest(self, vec: np.ndarray, limit: int = 60) -> list[tuple[str, float]]:
        with self._lock:
            if self.matrix.size == 0 or self.matrix.shape[1] != vec.shape[0]:
                return []
            sims = self.matrix @ vec
            order = np.argsort(-sims)[:limit]
            return [(self.vec_ids[i], float(sims[i])) for i in order]

    def vector(self, asset_id: str) -> np.ndarray | None:
        with self._lock:
            try:
                return self.matrix[self.vec_ids.index(asset_id)]
            except ValueError:
                return None

    def similar_groups(self, threshold: float) -> list[tuple[str, str, float]]:
        """Pairs already in the library that look alike, for the Duplicate manager."""
        with self._lock:
            n = len(self.vec_ids)
            pairs: list[tuple[str, str, float]] = []
            for start in range(0, n, 512):
                block = self.matrix[start:start + 512] @ self.matrix.T
                for i, j in zip(*np.nonzero(block >= threshold)):
                    if start + i < j:
                        pairs.append((self.vec_ids[start + i], self.vec_ids[j], float(block[i, j])))
            return sorted(pairs, key=lambda p: -p[2])[:500]
