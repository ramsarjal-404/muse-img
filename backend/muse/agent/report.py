"""The honest end-of-job summary: what was saved, what was not, and why."""

from __future__ import annotations

import time
from collections import Counter
from typing import TYPE_CHECKING

import numpy as np

from ..library.store import iso

if TYPE_CHECKING:
    from ..core import Muse
    from .planner import Plan


def build_report(app: "Muse", job_id: str, plan: "Plan | None", target: int, elapsed: float, status: str, why: str,
                 resting: dict[str, str]) -> dict:
    db = app.db
    counts = {r["status"]: r["n"] for r in db.all("SELECT status, COUNT(*) AS n FROM candidates WHERE job_id=? GROUP BY status", (job_id,))}
    stored = counts.get("stored", 0)
    assets = db.all("SELECT id, category_id, source_platform, license, artist, width, height, file_size, needs_review, relevance FROM assets WHERE job_id=?",
                    (job_id,))
    reasons = Counter((r["reason"] or "").split(":")[0] for r in db.all(
        "SELECT reason FROM candidates WHERE job_id=? AND status='rejected'", (job_id,)))
    failures = db.all("SELECT title, source, page_url, image_url, reason FROM candidates WHERE job_id=? AND status='failed' ORDER BY id LIMIT 50", (job_id,))
    restricted = db.scalar("SELECT COUNT(*) FROM restricted_refs WHERE job_id=?", (job_id,)) or 0
    folders = Counter("/".join(app.library.categories.path(a["category_id"])) for a in assets)
    vecs = [v for a in assets if (v := app.library.index.vector(a["id"])) is not None]
    variety = None
    if len(vecs) > 2:
        m = np.stack(vecs)
        sims = (m @ m.T)[np.triu_indices(len(m), 1)]
        variety = round(float(1 - sims.mean()), 3)
    shortfall = max(0, target - stored)
    parts = [f"Saved {stored} of {target} images"]
    if folders:
        parts.append(f"into {len(folders)} folder{'s' * (len(folders) != 1)}")
    summary = " ".join(parts) + "."
    skipped = [f"{n} {label}{'s' * (plural and n != 1)}" for key, label, plural in (("duplicate", "duplicate", True), ("rejected", "unsuitable", False),
               ("failed", "failed download", True)) if (n := counts.get(key, 0))]
    if skipped:
        summary += f" Skipped {', '.join(skipped)}."
    if restricted:
        summary += f" Kept {restricted} as links only."
    if shortfall and why:
        summary += f" {why}."
    return {
        "summary": summary, "status": status, "finished_at": iso(time.time()), "target": target, "stored": stored, "shortfall": shortfall,
        "shortfall_reason": why or None, "elapsed_s": round(elapsed), "considered": sum(counts.values()), "outcomes": counts,
        "rejected_reasons": dict(reasons.most_common()), "failures": failures, "restricted_references": restricted, "resting_sources": resting,
        "folders": dict(folders.most_common()), "sources": dict(Counter(a["source_platform"] for a in assets).most_common()),
        "licenses": dict(Counter(a["license"] for a in assets).most_common()), "artists": len({a["artist"] for a in assets if a["artist"]}),
        "needs_review": sum(a["needs_review"] for a in assets), "bytes": sum(a["file_size"] for a in assets),
        "median_megapixels": round(float(np.median([a["width"] * a["height"] / 1e6 for a in assets])), 1) if assets else None,
        "variety": variety, "searches": db.all("SELECT source, query, origin, pages, discovered, seen, accepted, status FROM job_queries WHERE job_id=? "
                                               "AND pages>0 ORDER BY accepted DESC", (job_id,)),
        "plan": {"nodes": plan.nodes, "topic": plan.topic} if plan else None}
