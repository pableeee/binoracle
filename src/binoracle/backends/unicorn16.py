"""x86-16 real-mode backend on Unicorn. The generalization of sr2pc's SR2Emu.

Maps `Layout.mem_size` of flat memory, writes the load module at linear 0, and
delegates calls to the configured Abi.

Reset semantics: the runner calls `snapshot()` once after generator `setup()`
has written per-run constants (tables, course data, …), then `reset()` before
every case. Restoring the full image is semantically identical to the old
scripts' fresh-emulator-per-case, just ~two orders of magnitude cheaper — and
it correctly reverts anything the swept function scribbled on, DGROUP or not.

Interrupts: there is no INT handling. Functions worth sweeping don't syscall
mid-call (sr2pc swept nine subsystems without ever needing it). If a target
does, the hook belongs here — a table of INT -> python handler — and that is
explicitly post-v1 (docs/roadmap.md).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..target import Target

if TYPE_CHECKING:
    from ..abi import Abi
    from ..config import FnCfg


class Unicorn16Backend:
    def __init__(self, target: Target, abi: "Abi") -> None:
        from unicorn import Uc, UC_ARCH_X86, UC_MODE_16

        self.target = target
        self.abi = abi
        self.uc = Uc(UC_ARCH_X86, UC_MODE_16)
        self.uc.mem_map(0, target.mem_size)
        self.uc.mem_write(0, target.lm)
        self._snapshot: bytes | None = None

    # ---- Backend protocol --------------------------------------------------

    def snapshot(self) -> None:
        self._snapshot = bytes(self.uc.mem_read(0, self.target.mem_size))

    def reset(self) -> None:
        if self._snapshot is None:
            self.uc.mem_write(0, b"\x00" * self.target.mem_size)
            self.uc.mem_write(0, self.target.lm)
        else:
            self.uc.mem_write(0, self._snapshot)

    def mem_read(self, lin: int, n: int) -> bytes:
        return bytes(self.uc.mem_read(lin, n))

    def mem_write(self, lin: int, data: bytes) -> None:
        self.uc.mem_write(lin, data)

    def call(self, fn: "FnCfg", args: tuple[int, ...] = ()) -> int:
        return self.abi.call(self, fn, args)

    # ---- optional: coverage ------------------------------------------------

    def trace_instructions(self, sink: set[int]) -> None:
        """Record the linear address of every instruction executed from now on.

        Optional part of the Backend protocol — `cov` checks for it and says
        so when a backend cannot answer. Per-instruction hooks cost real time
        (a Python call per instruction), which is why tracing is opt-in rather
        than always on.
        """
        from unicorn import UC_HOOK_CODE

        def hook(uc, address, size, user_data):
            sink.add(address)

        self._trace = self.uc.hook_add(UC_HOOK_CODE, hook)

    def trace_ordered(self, sink: list) -> None:
        """Record executed instruction addresses **in order**.

        `trace_instructions` collects a set, which is all coverage needs.
        Determining a calling convention needs the sequence: "read before
        written" is a statement about order, and a set cannot express it.
        Optional part of the Backend protocol, like its unordered sibling.
        """
        from unicorn import UC_HOOK_CODE

        def hook(uc, address, size, user_data):
            sink.append(address)

        self._ordered = self.uc.hook_add(UC_HOOK_CODE, hook)

    def trace_writes(self, on_write) -> None:
        """Report every data write: `on_write(address, size, site)`, where
        `site` is the linear address of the instruction responsible.

        **Writes only, deliberately.** `UC_HOOK_MEM_READ` corrupts execution
        in Unicorn 2.1.4's x86-16 mode: installing one makes SR2's
        `FUN_1001_cb98` run away and fault on 6 of 40 cases that are clean
        without it (and clean with `UC_HOOK_MEM_WRITE` or `UC_HOOK_CODE`
        installed instead). An oracle whose observation changes the result is
        not an oracle, so reads are recovered by decoding the instructions
        that actually executed — see `probe.py`.

        The site comes from a companion code hook rather than from reading IP
        inside the memory callback, where it is not dependable.
        """
        from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

        site = [0]

        def at_insn(uc, address, size, user_data):
            site[0] = address

        def at_write(uc, access, address, size, value, user_data):
            on_write(address, size, site[0])

        self._site_hook = self.uc.hook_add(UC_HOOK_CODE, at_insn)
        self._write_hook = self.uc.hook_add(UC_HOOK_MEM_WRITE, at_write)
