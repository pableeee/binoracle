"""Calling conventions: how to invoke one function in the target and get back.

An `Abi` is a strategy object the backend delegates `call()` to. It builds the
stack frame, points the CPU at the function, arranges a *sentinel return* so
emulation stops when the function returns, and extracts the return value.

v1 ships 16-bit near/far cdecl (`cdecl16`). Watcom register-calling, pascal,
and 32-bit conventions are post-v1 — the seam is this protocol.
"""

from __future__ import annotations

from typing import Protocol, TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import FnCfg
    from ..backends.unicorn16 import Unicorn16Backend


class Abi(Protocol):
    def call(self, backend: "Unicorn16Backend", fn: "FnCfg",
             args: tuple[int, ...]) -> int:
        """Execute `fn` with `args`; return the raw (unsigned) return value."""
        ...


def make(kind: str) -> Abi:
    from . import cdecl16
    if kind in ("near-cdecl", "far-cdecl"):
        return cdecl16.Cdecl16()
    raise ValueError(f"unknown calling convention {kind!r} "
                     f"(have: near-cdecl, far-cdecl)")
