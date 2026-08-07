"""Helpers for generator modules.

Generators are per-function Python files owned by the *project*, not the tool
(docs/generators.md). This module is the small standard library they import.
"""

from __future__ import annotations

from typing import Callable


def lcg16(seed: int) -> Callable[[], int]:
    """The 16-bit-output LCG used across sr2pc's synthetic fixtures
    (glibc constants; state 32-bit, output bits 16..31).

    >>> nxt = lcg16(0xCB98_0000)
    >>> isinstance(nxt(), int)
    True

    Deterministic synthetic data belongs in `setup()`'s return value so it
    lands in the fixture and the port reads it back instead of re-deriving it.
    """
    x = seed & 0xFFFFFFFF

    def nxt() -> int:
        nonlocal x
        x = (x * 1103515245 + 12345) & 0xFFFFFFFF
        return (x >> 16) & 0xFFFF

    return nxt
