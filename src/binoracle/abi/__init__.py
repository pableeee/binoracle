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


#: Which convention names each family serves. `Config.abi()` resolves per
#: function against this, closing gaps.md G3 — before, `[fn.x] call = …`
#: selected near vs far *within* cdecl16 and could not select anything else,
#: so a config could not mix families.
KINDS = ("near-cdecl", "far-cdecl", "cdecl32", "watcall32")


def make(kind: str) -> Abi:
    if kind in ("near-cdecl", "far-cdecl"):
        from . import cdecl16
        return cdecl16.Cdecl16()
    if kind == "cdecl32":
        from .flat32 import Cdecl32
        return Cdecl32()
    if kind == "watcall32":
        from .flat32 import Watcall32
        return Watcall32()
    raise ValueError(f"unknown calling convention {kind!r} "
                     f"(have: {', '.join(KINDS)})")
