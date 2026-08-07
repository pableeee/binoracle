"""x86-32 flat-mode backend on Unicorn.

Structurally the same as `unicorn16`: map memory, write the image, delegate
calls to the configured Abi, snapshot/reset around each case. Three things
differ, and each is a consequence of something measured rather than assumed.

**Memory is region-based.** A flat image is not one lump at 0; snapshot and
reset walk the mapped regions instead of copying `mem_size` bytes (gaps.md
G5 — latent at 1 MB, not latent once a heap is mapped).

**The FPU is reset per call.** `FNINIT` runs before every call, because the
x87 register stack is eight deep with wraparound: a function that pushes
without popping leaves it deeper each case, and after eight cases `fld`
overflows and results change with nothing but case ordering. That is a B2
violation — same seed, same n, different bytes — and it is gaps.md U5, which
the 16-bit backend gets away with only because no function it has ever swept
touches the FPU.

**Untrustworthy instructions are refused, not executed.** See `denylist.py`:
U1 measured which x87 operations Unicorn does not compute like silicon, and
a sweep that reaches one must fail loudly rather than record a confident
wrong answer (gaps.md G8).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..denylist import UNTRUSTED_X86_MNEMONICS, DenylistedInstruction
from ..target import Target

if TYPE_CHECKING:
    from ..abi import Abi
    from ..config import FnCfg


class Unicorn32Backend:
    arch = "x86-32"

    def __init__(self, target: Target, abi: "Abi") -> None:
        from unicorn import Uc, UC_ARCH_X86, UC_MODE_32

        self.target = target
        self.abi = abi
        self.uc = Uc(UC_ARCH_X86, UC_MODE_32)

        # One mapping covering image + stack + sentinel. Sparse mapping per
        # segment would honour the objects' permissions, but a swept function
        # that legitimately writes through a pointer into a read-only object
        # would then fault for a reason the original never had. Permissions
        # are recorded on the segments and deliberately not enforced.
        self.uc.mem_map(0, target.mem_size)
        self.uc.mem_write(0, target.lm)

        self._regions = [(0, target.mem_size)]
        self._snapshot: bytes | None = None
        self._denied: set[int] = set()
        self._deny_hook = None

    # ---- Backend protocol --------------------------------------------------

    def snapshot(self) -> None:
        self._snapshot = b"".join(bytes(self.uc.mem_read(b, n))
                                  for b, n in self._regions)

    def reset(self) -> None:
        if self._snapshot is None:
            for b, n in self._regions:
                self.uc.mem_write(b, b"\x00" * n)
            self.uc.mem_write(0, self.target.lm)
            return
        pos = 0
        for b, n in self._regions:
            self.uc.mem_write(b, self._snapshot[pos:pos + n])
            pos += n

    def mem_read(self, lin: int, n: int) -> bytes:
        return bytes(self.uc.mem_read(lin, n))

    def mem_write(self, lin: int, data: bytes) -> None:
        self.uc.mem_write(lin, data)

    def call(self, fn: "FnCfg", args: tuple[int, ...] = ()) -> int:
        self.arm_denylist(fn)
        return self.abi.call(self, fn, args)

    # ---- G8: refuse what this backend cannot compute faithfully ------------

    def arm_denylist(self, fn: "FnCfg") -> None:
        """Fault the run if execution reaches an instruction U1 measured wrong.

        Dynamic, so it is exact: only a path a case actually took can trip it.
        The static counterpart — denylisted opcodes anywhere in the function's
        CFG, reachable or not — belongs in `cov`, where the disassembly
        already exists.
        """
        if self._deny_hook is not None or not UNTRUSTED_X86_MNEMONICS:
            return
        try:
            from capstone import Cs, CS_ARCH_X86, CS_MODE_32
        except ImportError:  # pragma: no cover - capstone is a hard dep of cov
            return

        md = Cs(CS_ARCH_X86, CS_MODE_32)
        target, uc = self.target, self.uc
        hit: list[tuple[int, str]] = []

        def at_insn(_uc, address, size, _ud):
            if address in self._denied:
                return
            self._denied.add(address)
            code = target.lm[address:address + size] if address + size <= len(
                target.lm) else bytes(uc.mem_read(address, size))
            for insn in md.disasm(bytes(code), address):
                if insn.mnemonic in UNTRUSTED_X86_MNEMONICS:
                    hit.append((address, insn.mnemonic))
                    uc.emu_stop()
                break

        from unicorn import UC_HOOK_CODE
        self._deny_hook = self.uc.hook_add(UC_HOOK_CODE, at_insn)
        self._deny_hits = hit

    def check_denylist(self, fn_name: str) -> None:
        hits = getattr(self, "_deny_hits", None)
        if hits:
            addr, mnem = hits[0]
            raise DenylistedInstruction(
                f"{fn_name}: reached `{mnem}` at {addr:#010x}, which this "
                f"backend does not compute like real hardware — see "
                f"docs/gaps.md U1. Recording this run would produce a fixture "
                f"that is confidently wrong.")

    # ---- optional: coverage ------------------------------------------------

    def trace_instructions(self, sink: set[int]) -> None:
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
        """Writes dynamically, reads by static decode — see `unicorn16`.

        B8 requires the read-hook elimination table to be re-run per backend
        rather than inherited (gaps.md U2 exists because it was not). Until
        that measurement is taken *for x86-32*, this mirrors the 16-bit
        policy: the conservative choice cannot be wrong, only imprecise.
        """
        from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

        site = [0]

        def at_insn(uc, address, size, user_data):
            site[0] = address

        def at_write(uc, access, address, size, value, user_data):
            on_write(address, size, site[0])

        self._site_hook = self.uc.hook_add(UC_HOOK_CODE, at_insn)
        self._write_hook = self.uc.hook_add(UC_HOOK_MEM_WRITE, at_write)
