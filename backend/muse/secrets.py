"""Credentials live only in the operating system's credential store."""

from __future__ import annotations

import os

SERVICE = "Muse Visual Intelligence Agent"
KNOWN = ("github_token", "unsplash_key", "pexels_key", "openverse_client_id", "openverse_client_secret", "s3_access_key", "s3_secret_key")
_ENV = {k: "MUSE_" + k.upper() for k in KNOWN}


def _check(name: str) -> None:
    if name not in KNOWN:
        raise KeyError(f"Unknown credential: {name}")


def get(name: str) -> str | None:
    _check(name)
    if value := os.environ.get(_ENV[name]):
        return value
    try:
        import keyring

        return keyring.get_password(SERVICE, name)
    except Exception:
        return None


def set(name: str, value: str) -> None:  # noqa: A001 - module-level verb reads naturally
    _check(name)
    import keyring

    keyring.set_password(SERVICE, name, value.strip())


def delete(name: str) -> None:
    _check(name)
    import keyring
    from keyring.errors import PasswordDeleteError

    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        pass


def status() -> dict[str, bool]:
    """Which credentials exist. Values are never returned to the interface."""
    return {name: bool(get(name)) for name in KNOWN}
