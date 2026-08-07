"""Oracle backends: something that can reset / poke / call / peek.

The backend is THE pluggable seam of binoracle. v1 ships one implementation —
`unicorn16`, executing the original machine code under Unicorn — but the
protocol is deliberately emulator-agnostic so future backends can satisfy it:

* a *reference-build* backend (compile a known-good reimplementation, dlopen,
  call — the shape of the ReGameDLL oracle in a decomp project), or
* a *trace* backend (drive a debugger-enabled emulator like dosbox-x and
  scrape state — the shape of SkyRoads' pty harness).

Everything above this seam (runner, fixtures, diff, shrink) only speaks the
protocol.
"""

from __future__ import annotations

from typing import Protocol, TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Config, FnCfg
    from ..target import Target


class Backend(Protocol):
    def snapshot(self) -> None:
        """Capture current memory as the pristine per-case baseline."""
        ...

    def reset(self) -> None:
        """Restore the snapshot (or the freshly-loaded image if none taken)."""
        ...

    def mem_read(self, lin: int, n: int) -> bytes: ...
    def mem_write(self, lin: int, data: bytes) -> None: ...

    def call(self, fn: "FnCfg", args: tuple[int, ...] = ()) -> int:
        """Execute one function; return its raw (unsigned) return value."""
        ...


def make(cfg: "Config", target: "Target") -> Backend:
    if cfg.target.arch == "x86-16":
        from .unicorn16 import Unicorn16Backend
        return Unicorn16Backend(target, cfg.abi())
    raise ValueError(f"no backend for arch {cfg.target.arch!r} (v1: x86-16)")
