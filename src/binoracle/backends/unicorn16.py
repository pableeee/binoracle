"""x86-16 real-mode backend on Unicorn. The generalization of sr2pc's SR2Emu.

Maps `Layout.mem_size` of flat memory, writes the load module at linear 0, and
delegates calls to the configured Abi.

Reset semantics: the runner calls `snapshot()` once after generator `setup()`
has written per-run constants (tables, course data, …), then `reset()` before
every case. Restoring the full image is semantically identical to the old
scripts' fresh-emulator-per-case, just ~two orders of magnitude cheaper — and
it correctly reverts anything the swept function scribbled on, DGROUP or not.

Interrupts: off unless the config declares `[interrupts]`, in which case
`install_interrupts` puts a `UC_HOOK_INTR` in front of every `INT` and hands
it to an `intr.Machine` (see `docs/interrupts.md`). The hook traps on the
executed instruction, not on an address, so an `INT` a routine *builds on its
own stack frame* — Borland's `int86` trampoline, and therefore every C-level
DOS and BIOS call in a Borland-built target — is trapped like any other.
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
        self.intr = None

    # ---- Backend protocol --------------------------------------------------

    def snapshot(self) -> None:
        self._snapshot = bytes(self.uc.mem_read(0, self.target.mem_size))
        if self.intr is not None:
            self.intr.snapshot()

    def reset(self) -> None:
        if self._snapshot is None:
            self.uc.mem_write(0, b"\x00" * self.target.mem_size)
            self.uc.mem_write(0, self.target.lm)
        else:
            self.uc.mem_write(0, self._snapshot)
        # The machine's own state is per-case too: an interrupt vector one
        # case installs must not be visible to the next, or the rows of a
        # sweep stop being comparable (B2) in a way nothing prints.
        if self.intr is not None:
            self.intr.reset()

    def mem_read(self, lin: int, n: int) -> bytes:
        return bytes(self.uc.mem_read(lin, n))

    def mem_write(self, lin: int, data: bytes) -> None:
        self.uc.mem_write(lin, data)

    def arm_pokes(self, pokes) -> None:
        """Schedule writes to happen *during* the next call, and every one
        after it — `(after, lin, nbytes, value)`, `after` in instructions.

        The DOS machine had a timer interrupt writing to DGROUP behind the
        program's back; a sweep has nothing of the kind, so a routine that
        spins on a counter it does not itself advance never returns
        (gaps.md G12). This supplies the missing agent.

        Timed in **executed instructions**, not wall time, so the write lands
        at the same point on every run and B2's "same seed, same bytes" still
        holds. `UC_HOOK_CODE` is the hook B8 records as clean in x86-16 —
        `UC_HOOK_MEM_READ` is the one that corrupts execution, and this must
        not use it.

        Idempotent per call: the counter is reset by `call`, so a poke armed
        once fires once per case rather than once per sweep.
        """
        from unicorn import UC_HOOK_CODE

        self._pokes = sorted(pokes)
        if not self._pokes:
            return
        count = self._poke_count = [0]
        uc_self = self

        def at_insn(uc, address, size, user_data):
            count[0] += 1
            for after, lin, nbytes, value in uc_self._pokes:
                if after == count[0]:
                    uc.mem_write(lin, int(value).to_bytes(nbytes, "little"))

        self._poke_hook = self.uc.hook_add(UC_HOOK_CODE, at_insn)

    def call(self, fn: "FnCfg", args: tuple[int, ...] = ()) -> int:
        # Each case starts the clock again, or the second case in a sweep
        # would find every poke already spent and behave differently from the
        # first — a sweep whose rows are not comparable is not a sweep.
        if getattr(self, "_poke_count", None) is not None:
            self._poke_count[0] = 0
        return self.abi.call(self, fn, args)

    # ---- optional: interrupt services --------------------------------------

    def install_interrupts(self, machine) -> None:
        """Route every trapped `INT` to `machine.dispatch(intno, cpu)`.

        `UC_HOOK_INTR` fires per interrupt, not per instruction, so unlike the
        tracing hooks this costs nothing on a routine that issues none. B8's
        check was still run before it landed: the three golden SR2 sweeps (720
        cases, none of which issues an interrupt) are byte-identical with the
        hook installed and without it — see docs/interrupts.md.

        Unicorn hands control to the hook with the `INT` already retired and
        having pushed nothing, which is what makes a handler's job simply
        "leave the registers as the service would have". Where the real
        service leaves the flags on the caller's stack, the machine pushes
        them explicitly (`intr.LEAVES_FLAGS_PUSHED`).

        An exception raised in here propagates out of `emu_start` — verified,
        not assumed — so an `Unserviced` interrupt reaches the caller as
        itself rather than as a fault at a meaningless address.
        """
        from unicorn import UC_HOOK_INTR

        self.intr = machine
        cpu = _Cpu16(self)

        def on_intr(uc, intno, user_data):
            machine.dispatch(intno, cpu)

        self._intr_hook = self.uc.hook_add(UC_HOOK_INTR, on_intr)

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

    def trace_calls(self, depth: int = 24) -> None:
        """Ring buffer of the last `depth` call/return sites executed,
        available as `self.call_trace` and rendered by `render_call_trace()`.

        Answers a question this project has hit twice and had no instrument
        for: a fault (or a runaway that never reaches the sentinel) reports
        only the CS:IP it stopped at — the constant DOS-trap address on an
        `int 21h`, or wherever a jump table went wrong — and that address
        alone does not say *which call got there*. `travel_to_destination`
        and `load_drive_assets` (sr2pc, 2026-08-08) each spent real budget
        turning that into an A/B-on-generator-edits exercise instead of a
        direct read.

        Classifies from the STATIC image (`target.lm`), not live memory — the
        same assumption `cov`'s disassembly already makes throughout this
        project; DOS real-mode code here does not self-modify. That keeps the
        per-instruction cost to a bytes index and a comparison, not an extra
        FFI round-trip, so this is cheap enough to leave on for a debug run of
        any length: only the rare call/ret hit pays for the two register
        reads that capture where it happened.

        Opt-in like `trace_instructions`/`trace_writes` — every `UC_HOOK_CODE`
        installed costs a Python call per instruction, and most sweeps never
        fault. `UC_HOOK_CODE` is B8's already-vetted clean hook (the same one
        `trace_instructions`/`trace_writes`/`arm_pokes` use) — `UC_HOOK_MEM_READ`
        is the one documented to corrupt x86-16 execution, and this never
        installs it.

        **Retry dedup, found while testing this against a real fault, not
        assumed.** When the instruction Unicorn is executing is the one that
        ultimately raises (an unmapped fetch at its target, here), the CODE
        hook fires several times for that SAME address before the exception
        reaches Python — confirmed empirically: 8 identical entries for one
        `lcall` on a controlled fault, zero duplication anywhere in a clean
        run of the same shape. A ring buffer that doesn't filter this fills
        entirely with retries of the LAST instruction and loses every real
        call that came before it — exactly the information this exists to
        keep. Consecutive identical `(cs, ip, kind)` cannot be genuine call
        control-flow either way: the instruction right after any call/ret is
        never that same call/ret again, since a call unconditionally
        transfers control elsewhere.
        """
        from unicorn import UC_HOOK_CODE
        from unicorn.x86_const import UC_X86_REG_CS, UC_X86_REG_IP

        image = self.target.lm
        n = len(image)
        trace: list[tuple[int, int, str]] = []
        self.call_trace = trace

        def hook(uc, address, size, user_data):
            if address >= n:
                return
            b0 = image[address]
            if b0 == 0x9A:
                kind = "call-far-imm"
            elif b0 == 0xE8:
                kind = "call-near-imm"
            elif b0 == 0xFF and address + 1 < n:
                reg = (image[address + 1] >> 3) & 7
                kind = ("call-near-ind" if reg == 2 else
                        "call-far-ind" if reg == 3 else None)
            elif b0 in (0xCB, 0xCA):
                kind = "retf"
            elif b0 in (0xC3, 0xC2):
                kind = "ret"
            else:
                kind = None
            if kind is None:
                return
            entry = (uc.reg_read(UC_X86_REG_CS), uc.reg_read(UC_X86_REG_IP), kind)
            if trace and trace[-1] == entry:
                return
            trace.append(entry)
            if len(trace) > depth:
                del trace[0]

        self._calls_hook = self.uc.hook_add(UC_HOOK_CODE, hook)

    def render_call_trace(self) -> str:
        """The armed ring buffer, oldest first, in Ghidra `seg:off` spelling
        (`real CS + ghidra_base` — the same constant `disas`/`cov` add
        everywhere else in this project, so an address here is greppable
        straight into the listing). Empty string when nothing was armed or
        nothing was hit yet."""
        trace = getattr(self, "call_trace", None)
        if not trace:
            return ""
        base = self.target.layout.ghidra_base
        return "\n".join(f"    {cs + base:04x}:{ip:04x}  {kind}"
                         for cs, ip, kind in trace)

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


#: Write mask per register name; anything absent is a 16-bit word.
_WIDTH = {"al": 0xFF, "ah": 0xFF, "bl": 0xFF, "bh": 0xFF, "cl": 0xFF,
          "ch": 0xFF, "dl": 0xFF, "dh": 0xFF, "flags": 0xFFFFFFFF}


class _Cpu16(object):
    """The register/memory window an interrupt handler gets (`intr.Cpu`).

    Deliberately the only place in the interrupt path that knows about
    Unicorn: `intr.py` names registers as strings ("ah", "es") the way a DOS
    reference does, and this translates. Sub-register reads and writes are
    done here rather than by masking in each handler, because "AH=0x30" is how
    every one of those tables is written and a handler that shifted by hand
    would be a handler with a chance of shifting wrong.
    """

    def __init__(self, backend: "Unicorn16Backend") -> None:
        from unicorn.x86_const import (
            UC_X86_REG_AH, UC_X86_REG_AL, UC_X86_REG_AX, UC_X86_REG_BH,
            UC_X86_REG_BL, UC_X86_REG_BP, UC_X86_REG_BX, UC_X86_REG_CH,
            UC_X86_REG_CL, UC_X86_REG_CS, UC_X86_REG_CX, UC_X86_REG_DH,
            UC_X86_REG_DI, UC_X86_REG_DL, UC_X86_REG_DS, UC_X86_REG_DX,
            UC_X86_REG_ES, UC_X86_REG_EFLAGS, UC_X86_REG_IP, UC_X86_REG_SI,
            UC_X86_REG_SP, UC_X86_REG_SS,
        )

        self._backend = backend
        self._uc = backend.uc
        self._reg = {
            "ax": UC_X86_REG_AX, "bx": UC_X86_REG_BX, "cx": UC_X86_REG_CX,
            "dx": UC_X86_REG_DX, "al": UC_X86_REG_AL, "ah": UC_X86_REG_AH,
            "bl": UC_X86_REG_BL, "bh": UC_X86_REG_BH, "cl": UC_X86_REG_CL,
            "ch": UC_X86_REG_CH, "dl": UC_X86_REG_DL, "dh": UC_X86_REG_DH,
            "si": UC_X86_REG_SI, "di": UC_X86_REG_DI, "bp": UC_X86_REG_BP,
            "sp": UC_X86_REG_SP, "ds": UC_X86_REG_DS, "es": UC_X86_REG_ES,
            "ss": UC_X86_REG_SS, "cs": UC_X86_REG_CS, "ip": UC_X86_REG_IP,
            "flags": UC_X86_REG_EFLAGS,
        }

    # ---- intr.Cpu ----------------------------------------------------------

    def get(self, reg: str) -> int:
        return self._uc.reg_read(self._reg[reg])

    def set(self, reg: str, value: int) -> None:
        # Masked to the register's own width, not uniformly to 16 bits: FLAGS
        # is the 32-bit EFLAGS in Unicorn, and truncating it to a word on
        # every carry-flag update would silently clear the high half.
        self._uc.reg_write(self._reg[reg], int(value) & _WIDTH.get(reg, 0xFFFF))

    def mem_read(self, lin: int, n: int) -> bytes:
        return self._backend.mem_read(lin, n)

    def mem_write(self, lin: int, data: bytes) -> None:
        self._backend.mem_write(lin, data)

    def set_cf(self, value: bool) -> None:
        self._set_flag(0, value)

    def set_zf(self, value: bool) -> None:
        self._set_flag(6, value)

    def _set_flag(self, bit: int, value: bool) -> None:
        flags = self.get("flags")
        self.set("flags", (flags | (1 << bit)) if value
                 else (flags & ~(1 << bit)))

    def push(self, word: int) -> None:
        sp = (self.get("sp") - 2) & 0xFFFF
        self._backend.mem_write(self.get("ss") * 16 + sp,
                                (int(word) & 0xFFFF).to_bytes(2, "little"))
        self.set("sp", sp)

    def where(self) -> str:
        """`seg:off  (in the image | built at runtime)`, Ghidra spelling.

        The distinction is the whole point of the second half. An `INT`
        binoracle cannot find in the static image was assembled by the program
        while it ran — the Borland trampoline — and a reader who greps the
        listing for that address and finds nothing has learned the wrong
        thing about their target. Classified by looking for `CD <n>` at the
        site, the same static-image assumption `cov` and `trace_calls` make.
        """
        cs, ip = self.get("cs"), self.get("ip")
        site = (ip - 2) & 0xFFFF        # IP is past the retired `CD nn`
        lin = cs * 16 + site
        image = self._backend.target.lm
        built = not (lin + 1 < len(image) and image[lin] == 0xCD)
        base = self._backend.target.layout.ghidra_base
        return (f"{cs + base:04x}:{site:04x}"
                + (" (built at runtime, not in the image)" if built
                   else " (in the image)"))
