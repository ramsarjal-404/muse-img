"""Last check before anything leaves the computer."""

from __future__ import annotations

import re
from pathlib import Path

from .. import secrets

ALLOWED = {".json", ".md", ".webp", ".jpg", ".jpeg", ".png", ".avif", ".gif", ".svg", ".tif", ".tiff"}
TEXT = {".json", ".md", ".svg", ""}
PATTERNS = {
    "GitHub token": rb"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})",
    "AWS key": rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    "private key": rb"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----",
    "Google key": rb"\bAIza[0-9A-Za-z_-]{35}\b",
    "Slack token": rb"\bxox[abprs]-[0-9A-Za-z-]{10,}",
    "session cookie": rb"(?i)\bset-cookie\s*:|\"(?:cookie|authorization)\"\s*:\s*\"[^\"]{12,}",
}
_COMPILED = {k: re.compile(v) for k, v in PATTERNS.items()}


def problems(root: Path, files: list[str]) -> list[str]:
    """Reasons these files must not be pushed (empty when all is well)."""
    stored = [v.encode() for k in secrets.KNOWN if (v := secrets.get(k)) and len(v) >= 8]
    found = []
    for rel in files:
        path = root / rel
        if not path.is_file():
            continue  # a deletion
        suffix = path.suffix.lower()
        if path.name != ".gitattributes" and suffix not in ALLOWED:
            found.append(f"{rel}: this kind of file is never synchronised")
            continue
        data = path.read_bytes()
        if any(s in data for s in stored):
            found.append(f"{rel}: contains one of your saved credentials")
        elif suffix in TEXT or path.name == ".gitattributes":
            found += [f"{rel}: looks like it contains a {label}" for label, rx in _COMPILED.items() if rx.search(data)]
    return found
