"""Determine a function's calling convention instead of trusting the config.

gaps.md U3: `[fn.x] call = …` is a *claim about the binary*, and a wrong one
does not announce itself. Arguments placed where the callee never looks mean
it reads whatever was there, runs to completion, and returns a plausible
number — the sentinel is reached, the instruction budget is not exhausted,
nothing faults, and every B6 check passes. Demonstrated on real machine code:
Carmageddon's `FUN_000d24b5` matches its predicted behaviour on 500/500 cases
as `cdecl32` and returns a clean silent wrong answer as `watcall32`.

The method is liveness, not guesswork: **a register that is read before it is
written is an incoming argument.** Nothing else can explain the read. The
same trace answers the stack side by resolving frame-relative reads above the
return address.

Two things make this harder than it sounds, and both are handled explicitly
rather than papered over:

* **Callee-saved pushes look like reads.** `push ebx` in a prologue reads
  EBX. It is preservation, not use — and EBX is *both* callee-saved and a
  Watcom argument register, so the two cannot be told apart by register
  identity. They are told apart by pairing: a push whose value is restored by
  a matching `pop` before the return is preservation.
* **Only executed paths can be seen.** A function that reads ECX solely on a
  branch no case took looks like it ignores ECX. That shortfall is reported
  as unreached coverage rather than folded into the verdict (B8).

Sub-registers count as their 32-bit parent: reading AL is reading EAX.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config

#: Watcom passes the first four integer arguments here, in this order.
WATCALL_ORDER = ("eax", "edx", "ebx", "ecx")

#: Registers a callee must preserve. EBX overlaps WATCALL_ORDER on purpose —
#: that overlap is exactly why push/pop pairing is required.
CALLEE_SAVED = ("ebx", "esi", "edi", "ebp")


@dataclass
class AbiFinding:
    fn: str
    declared: str
    arch: str
    reg_args: list[str] = field(default_factory=list)
    stack_args: list[int] = field(default_factory=list)   # offsets above retaddr
    preserved: list[str] = field(default_factory=list)
    #: Live-in registers outside the Watcom order. Not part of the verdict —
    #: they belong to conventions this tool does not implement — but hiding
    #: them would mean silently discarding evidence.
    other_live_in: list[str] = field(default_factory=list)
    blocks_reached: int = 0
    blocks_total: int = 0
    cases: int = 0
    unresolved: int = 0        # frame-relative reads we could not place

    @property
    def overflow_args(self) -> bool:
        """Stack slots used *in addition to* a full-looking register prefix.

        Not ambiguity: Watcom passes the first four integer arguments in
        registers and the rest on the stack, so a five-argument `__watcall`
        function legitimately reads both. Surveying 129 direct call targets in
        Carmageddon found 25% of them in exactly this shape.
        """
        return bool(self.reg_args and self.stack_args)

    @property
    def verdict(self) -> str:
        """The convention the evidence supports, or why it can't say.

        The discriminator is the *registers*, not the stack: stack reads are
        compatible with both conventions, live-in argument registers are not.
        A register set that is a prefix of Watcom's order is Watcom's order;
        one that is not belongs to a convention this tool does not implement,
        and saying so beats forcing it into one that fits badly.
        """
        if self.reg_args:
            prefix = set(WATCALL_ORDER[:len(self.reg_args)])
            return "watcall32" if set(self.reg_args) == prefix else "ambiguous"
        if self.stack_args:
            # On a segmented target every convention this tool implements
            # passes arguments on the stack; the near/far distinction is the
            # *return address*, which is frame geometry rather than evidence
            # about the caller. So the stack tells us arguments exist and the
            # declaration says which frame they sit in.
            return "stack16" if self.arch == "x86-16" else "cdecl32"
        return "no-arguments"

    @property
    def agrees(self) -> bool:
        """Whether the evidence contradicts the declaration.

        `no-arguments` never contradicts: a function taking nothing looks the
        same under every convention, so there is nothing to disagree with.
        `ambiguous` does not either — it is an admission, not a finding.
        """
        if self.verdict in ("no-arguments", "ambiguous"):
            return True
        if self.verdict == "stack16":
            return self.declared in ("near-cdecl", "far-cdecl")
        return self.verdict == self.declared

    @property
    def complete(self) -> bool:
        return (self.blocks_total and self.blocks_reached == self.blocks_total
                and not self.unresolved)

    def report(self) -> str:
        lines = [f"{self.fn} — {self.cases} case(s), "
                 f"{self.blocks_reached}/{self.blocks_total} blocks reached"]
        if self.reg_args:
            order = ", ".join(self.reg_args)
            lines.append(f"  register arguments (read before written): {order}")
        if self.stack_args:
            slots = ", ".join(f"+{o:#x}" for o in self.stack_args)
            kind = ("overflow arguments (past the 4 register slots)"
                    if self.overflow_args else "stack arguments")
            lines.append(f"  {kind}, above the return address: {slots}")
        if self.preserved:
            lines.append(f"  saved and restored (not arguments): "
                         f"{', '.join(self.preserved)}")
        if self.other_live_in:
            lines.append(f"  also read before written, outside any convention "
                         f"this tool implements: {', '.join(self.other_live_in)}")
        if not self.reg_args and not self.stack_args:
            lines.append("  no incoming arguments observed on the paths taken")

        lines.append(f"\n  declared: {self.declared}")
        lines.append(f"  evidence: {self.verdict}"
                     + ("" if self.agrees else "   <-- CONTRADICTS the config"))

        caveats = []
        if self.blocks_total and self.blocks_reached < self.blocks_total:
            caveats.append(
                f"{self.blocks_total - self.blocks_reached} block(s) never ran; "
                f"an argument read only there is invisible here")
        if self.unresolved:
            caveats.append(
                f"{self.unresolved} frame-relative read(s) could not be placed "
                f"(no standard prologue, or ESP moved unpredictably)")
        if self.verdict == "no-arguments":
            caveats.append("a function that takes nothing looks identical "
                           "under every convention — this is not a check")
        if self.verdict == "ambiguous":
            caveats.append(
                f"live-in registers {', '.join(self.reg_args)} are not a "
                f"prefix of Watcom's order {', '.join(WATCALL_ORDER)}; this "
                f"is some other convention, and no verdict is offered")
        if caveats:
            lines.append("\n  caveats:")
            lines.extend(f"    - {c}" for c in caveats)
        return "\n".join(lines)


def _is_zeroing_idiom(insn) -> bool:
    """`xor eax, eax` and friends: encoded as a read, semantically a write.

    Counting these as reads would make every function that zeroes a register
    look like it takes that register as an argument.
    """
    if insn.mnemonic not in ("xor", "sub", "sbb", "pxor"):
        return False
    ops = insn.op_str.split(",")
    return len(ops) == 2 and ops[0].strip() == ops[1].strip()


def _canon(md, reg: int) -> str | None:
    """Sub-register -> its 32-bit parent name; None for anything irrelevant."""
    name = md.reg_name(reg)
    if name is None:
        return None
    aliases = {
        "al": "eax", "ah": "eax", "ax": "eax", "eax": "eax",
        "bl": "ebx", "bh": "ebx", "bx": "ebx", "ebx": "ebx",
        "cl": "ecx", "ch": "ecx", "cx": "ecx", "ecx": "ecx",
        "dl": "edx", "dh": "edx", "dx": "edx", "edx": "edx",
        "si": "esi", "esi": "esi", "di": "edi", "edi": "edi",
        "bp": "ebp", "ebp": "ebp", "sp": "esp", "esp": "esp",
    }
    return aliases.get(name)


def determine(cfg: Config, fn_name: str, n: int = 8, seed: int = 1) -> AbiFinding:
    """Sweep with an ordered instruction trace and read the evidence off it."""
    from capstone import CS_ARCH_X86, Cs
    from capstone.x86 import X86_OP_MEM, X86_OP_REG

    from . import cov
    from .runner import Runner
    from .target import cs_mode

    run = Runner(cfg, fn_name, require_generator=False)
    fn = run.fn
    if not hasattr(run.backend, "trace_ordered"):
        raise RuntimeError(
            f"the {cfg.target.arch} backend cannot record an ordered "
            f"instruction trace, so the convention cannot be determined")

    seq: list[int] = []
    run.backend.trace_ordered(seq)
    cases = 0
    for case in run.cases(n, seed):
        run.eval(case)
        cases += 1

    md = Cs(CS_ARCH_X86, cs_mode(run.target))
    md.detail = True
    lm = run.target.lm

    # Frame geometry, from the address model and the declared call — not
    # from a 32-bit assumption. `[bp+0]` is the saved frame pointer and the
    # return address follows it; arguments start past both. A near return is
    # one word, a far return is two (IP and CS).
    word = 4 if run.target.layout.flat else 2
    ret_size = word if not fn.call.startswith("far") else 2 * word
    args_at = word + ret_size          # first argument's [bp+…] displacement

    written: set[str] = set()
    read_first: list[str] = []
    pushed: dict[str, int] = {}          # reg -> index in seq of its push
    popped: set[str] = set()
    stack_offsets: set[int] = set()
    unresolved = 0
    frame_ok = False                     # saw `push ebp; mov ebp, esp`
    depth = 0                            # pushes below the return address

    # Only the function under test. The trace records everything that ran,
    # and a callee's frame looks exactly like this one's: `[bp+4]` in a
    # subroutine is *its* first argument, not ours. Measured on SR2's
    # `build_powertrain`, 857 of 1,786 traced instructions — 48% — belonged
    # to callees, and three unrelated `build_*` routines consequently
    # reported the same five arguments and the same saved registers, because
    # they share helpers. Depth is counted rather than range-filtered so a
    # function whose blocks are interleaved with another's still works.
    call_depth = 0

    seen_addrs: set[int] = set()
    for i, addr in enumerate(seq):
        if addr in seen_addrs and i > len(seq) // max(cases, 1):
            pass                          # later cases retread the same code
        seen_addrs.add(addr)
        decoded = next(md.disasm(bytes(lm[addr:addr + 16]), addr, 1), None)
        if decoded is None:
            continue

        is_call = decoded.mnemonic.endswith("call") or decoded.mnemonic == "call"
        is_ret = decoded.mnemonic in ("ret", "retf", "iret", "iretd")
        if call_depth:
            if is_call:
                call_depth += 1
            elif is_ret:
                call_depth -= 1
            continue
        if is_call:
            call_depth = 1
            continue

        regs_read, regs_write = decoded.regs_access()
        reads = {r for r in (_canon(md, x) for x in regs_read) if r}
        writes = {r for r in (_canon(md, x) for x in regs_write) if r}

        # Operands, never the rendered text (B10). `push si` and `push esi`
        # are the same instruction to a 16- and a 32-bit reader, and matching
        # `op_str == "ebp,esp"` silently recognised neither on x86-16 — which
        # is how this whole check came to report "no arguments" for every
        # 16-bit function that has them.
        ops = decoded.operands
        op0 = _canon(md, ops[0].reg) if ops and ops[0].type == X86_OP_REG else None
        op1 = _canon(md, ops[1].reg) if len(ops) > 1 and ops[1].type == X86_OP_REG else None

        if decoded.mnemonic == "push":
            depth += 1
            if op0 in CALLEE_SAVED or op0 in WATCALL_ORDER:
                pushed.setdefault(op0, i)
            if op0 == "ebp":
                frame_ok = None           # pending: needs the mov to confirm
            written.add("esp")
            continue
        if decoded.mnemonic == "pop":
            depth -= 1
            if op0 in pushed:
                popped.add(op0)
            if op0:
                written.add(op0)
            written.add("esp")
            continue
        if frame_ok is None and decoded.mnemonic == "mov" and \
                op0 == "ebp" and op1 == "esp":
            frame_ok = True

        # Frame-relative reads above the return address are stack arguments.
        for op in decoded.operands:
            if op.type != X86_OP_MEM or op.mem.index != 0:
                continue
            # Canonical, not raw: the base of `[bp+8]` renders as "bp" and
            # would never equal "ebp". Same class of mistake as matching the
            # prologue by its text.
            base = _canon(md, op.mem.base) if op.mem.base else None
            if base == "ebp" and frame_ok is True:
                if op.mem.disp >= args_at:
                    stack_offsets.add(op.mem.disp - word)
            elif base == "esp":
                slot = op.mem.disp - depth * word
                if slot >= ret_size:
                    stack_offsets.add(slot)
                elif op.mem.disp >= 0:
                    unresolved += 1
            elif base in ("ebp", "esp"):
                unresolved += 1

        # A register that is read *and* written by one instruction is still
        # read first — `add eax, edx` consumes EAX before replacing it, so EAX
        # is an incoming argument. Subtracting writes from reads would lose
        # exactly the case a register convention is made of.
        #
        # The exception is the zeroing idioms, where the "read" is an artefact
        # of the encoding and not a use of the previous value.
        if _is_zeroing_idiom(decoded):
            reads = set()

        for reg in reads:
            if reg in ("esp", "ebp"):
                continue
            if reg not in written and reg not in read_first:
                read_first.append(reg)
        written |= writes

    preserved = sorted(pushed.keys() & popped)
    # Reported in Watcom's argument order, not in the order the trace
    # happened to touch them: which register is read first is an artefact of
    # instruction scheduling, not of the convention.
    # Register arguments are a 32-bit Watcom notion. On a segmented target
    # every convention this tool implements passes on the stack, so a live-in
    # register is a routine reading whatever the caller happened to leave —
    # evidence about nothing, and reporting it as an argument would send a
    # reader looking for a caller that sets it. Kept out of `reg_args`; the
    # registers themselves still surface under `other_live_in`, because
    # discarding evidence silently is the other failure.
    reg_args = ([] if not run.target.layout.flat else
                [r for r in WATCALL_ORDER
                 if r in read_first and r not in preserved])

    hit_blocks = total_blocks = 0
    try:
        blocks, _unres, _dis = cov.discover(run.target, fn)
        base = run.target.lin(fn.gseg, 0)
        executed = {a - base for a in seq}
        total_blocks = len(blocks)
        hit_blocks = sum(1 for off in blocks if off in executed)
    except Exception:                     # discovery is a nicety here, not the point
        pass

    other = [r for r in read_first
             if r not in WATCALL_ORDER and r not in preserved]
    return AbiFinding(
        fn=fn_name, declared=fn.call, arch=cfg.target.arch,
        reg_args=reg_args, stack_args=sorted(stack_offsets),
        other_live_in=other,
        preserved=preserved, blocks_reached=hit_blocks,
        blocks_total=total_blocks, cases=cases, unresolved=unresolved,
    )


class AbiMismatch(RuntimeError):
    """The binary disagrees with the declared calling convention."""


def check(cfg: Config, fn_name: str, n: int = 8, seed: int = 1) -> AbiFinding:
    """Determine, and raise if the evidence contradicts the declaration."""
    finding = determine(cfg, fn_name, n=n, seed=seed)
    if not finding.agrees:
        raise AbiMismatch(
            f"{fn_name}: declared `{finding.declared}`, but the binary reads "
            f"its arguments as `{finding.verdict}`"
            + (f" (registers: {', '.join(finding.reg_args)})"
               if finding.reg_args else "")
            + (f" (stack: {', '.join(f'+{o:#x}' for o in finding.stack_args)})"
               if finding.stack_args else "")
            + ". Recording this sweep would produce a fixture built from "
              "whatever happened to be where the callee looked — see "
              "docs/gaps.md U3.")
    return finding
