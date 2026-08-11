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

    # ---- optional extensions ----------------------------------------------
    # Not part of every backend; callers that need one check with getattr()
    # and fail loudly (not silently) when it is missing — see `arm_pokes`,
    # `trace_calls` in unicorn16.py for the pattern.
    #
    # install_interrupts(machine): route trapped INTs to an `intr.Machine`,
    # and expose it as `.intr` so the runner can report what it answered.
    # `unicorn16` implements it; `make()` installs one only when the config
    # declares `[interrupts]` (docs/interrupts.md).
    #
    # last_regs: dict[str, int] | None, set by `call()` after it returns
    # (kept as an attribute rather than widening this method's return type,
    # since only a `call:seg=..,off=..` struct base — state.py — needs it).
    # Unicorn16Backend's far-cdecl path sets {"ax": ..., "dx": ...}.


def make(cfg: "Config", target: "Target", fn: "FnCfg" = None) -> Backend:
    """Build the backend for this target, with the ABI `fn` declares.

    The ABI is per-function (gaps.md G3): a config may mix conventions, so
    the backend cannot be handed one convention for every function in the
    file the way v1 did.
    """
    abi = cfg.abi(fn)
    if cfg.target.arch == "x86-16":
        from .unicorn16 import Unicorn16Backend
        backend = Unicorn16Backend(target, abi)
        # Only when the config asked for it. An always-installed hook would
        # change nothing measurable (720 golden SR2 cases are byte-identical
        # with one installed — B8's required check, recorded in
        # docs/interrupts.md), but binoracle services what a config declares
        # and nothing else, and a target with no `[interrupts]` section keeps
        # the fault it had.
        if cfg.interrupts is not None:
            from ..intr import Machine
            backend.install_interrupts(Machine(cfg.interrupts))
        return backend
    if cfg.target.arch == "x86-32":
        from .unicorn32 import Unicorn32Backend
        return Unicorn32Backend(target, abi)
    raise ValueError(
        f"no backend for arch {cfg.target.arch!r} (have: x86-16, x86-32)")
