"""Loaders turn an on-disk binary into load-module bytes to map at linear 0.

v1 ships `mz` (DOS MZ executables) and `flat` (raw bytes, used by tests and
anything already unpacked). PE/ELF loaders are a post-v1 concern — see
docs/roadmap.md.
"""

from __future__ import annotations

from pathlib import Path

from . import mz


def load(kind: str, path: Path) -> bytes:
    raw = Path(path).read_bytes()
    if kind == "mz":
        return mz.load_module(raw)
    if kind == "flat":
        return raw
    raise ValueError(f"unknown loader {kind!r} (have: mz, flat)")
