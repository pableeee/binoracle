"""What state does this function actually touch?

The first question when reverse-engineering a routine is which globals it
reads and which it writes. Reading decompiler output answers it slowly and
incompletely; running the function and watching what it touches answers it
exactly. `binoracle probe` reports the addresses, split by read/write, with
the instruction responsible.

Two uses, both real:

* **Identifying an unknown function.** Point probe at a bare address —
  `binoracle probe 1001:c6f6`, with no `[fn.…]` entry and no generator: it
  calls the routine on the image's own initial state and reports what it
  touched. "Reads DS:0xa9c6 and DS:0xa55e, writes DS:0xb18e" places a routine
  in a subsystem in seconds. A routine that takes *arguments* is the limit of
  this: called without any it reads whatever the stack held and usually runs
  away, so when every case faults the report says outright that what follows
  describes where it went rather than what it does.
* **Auditing a generator you already have.** probe cross-checks the trace
  against `oracle.toml` and names state the function touches that you never
  declared (your cases leave it at whatever the image held), and state you
  declare that the function never reads (dead weight in the fixture, or a
  branch your cases never reach).

## Why reads and writes come from different places

**Writes** are observed directly (`UC_HOOK_MEM_WRITE`), so indexed writes
through a table pointer are caught exactly.

**Reads** are recovered *statically*: every instruction that actually
executed is decoded, and its direct memory operands are attributed. This is
not a stylistic choice. `UC_HOOK_MEM_READ` corrupts execution in Unicorn
2.1.4's x86-16 mode — with one installed, SR2's `FUN_1001_cb98` runs away and
faults on 6 of 40 cases that are clean without it, and clean with a write or
code hook instead. An instrument that changes the measurement is worse than a
narrower instrument, so reads are derived from the instruction stream, which
costs nothing in fidelity for *direct* operands.

The cost is real and is reported rather than hidden: a read through a
register (`[bx+si]` — arrays, tables, anything indexed) has no static
address, so those are **counted and reported as unresolved** instead of
silently omitted. Writes do not have this limitation.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .config import Config
from .runner import Runner
from .target import cs_mode as _cs_mode

DEFAULT_STACK_WINDOW = 0x1000


class _InsnCounter:
    """Sink for `trace_instructions`, counting executions per address."""

    def __init__(self) -> None:
        self.counts: Counter[int] = Counter()

    def add(self, address: int) -> None:
        self.counts[address] += 1


@dataclass
class Access:
    """Every touch of one address, aggregated over the sweep."""
    off: int
    reads: int = 0
    writes: int = 0
    sizes: set[int] = field(default_factory=set)
    sites: set[int] = field(default_factory=set)   # code offsets responsible

    @property
    def kind(self) -> str:
        if self.reads and self.writes:
            return "rw"
        return "r-" if self.reads else "-w"


@dataclass
class ProbeReport:
    fn_name: str
    ghidra: str
    code_seg: int
    cases: int
    accesses: dict[int, Access]
    outside: dict[int, Access]
    stack_writes: int
    unresolved_reads: int
    #: Operands under a segment override (`es:`, `ss:`) whose segment this
    #: walk cannot resolve. Counted so the shortfall is visible rather than
    #: being silently attributed to DGROUP.
    foreign_reads: int
    unresolved_sites: set[int]
    faults: list[str]
    declared: dict[int, str]
    used_declared: set[str]
    set_by_cases: set[str]
    had_generator: bool

    @property
    def undeclared(self) -> list[Access]:
        return [a for off, a in sorted(self.accesses.items())
                if off not in self.declared]

    @property
    def unused_declared(self) -> list[str]:
        """State the cases install that the function was never seen to touch.

        Compared against what the generator actually `set()`, not against the
        whole config — a shared `[words]` table serves every function, so the
        config-wide difference would be mostly noise.
        """
        return sorted(self.set_by_cases - self.used_declared)

    def _site_list(self, a: Access, limit: int = 3) -> str:
        shown = ", ".join(f"{self.code_seg:04x}:{s:04x}"
                          for s in sorted(a.sites)[:limit])
        extra = len(a.sites) - limit
        return shown + (f" +{extra}" if extra > 0 else "")

    def report(self, limit: int = 60, sites: bool = False) -> str:
        ran = f"{self.cases} case(s)"
        if self.faults:
            ran += f" completed, {len(self.faults)} faulted"
        lines = [f"{self.fn_name} ({self.ghidra}) — {ran}"]
        if not self.had_generator:
            lines.append("  no generator: called on the image's own initial "
                         "state, so only that one path was observed")
        lines.append(f"  {len(self.accesses)} DGROUP address(es) touched"
                     f"; {self.stack_writes} stack write(s) filtered")
        if self.outside:
            lines.append(f"  {len(self.outside)} address(es) written outside "
                         f"DGROUP (other segments)")
        if self.faults:
            lines.append(f"  first fault: {self.faults[0]}")
        # Everything below is derived from instructions that executed. If no
        # case ever returned, some of those instructions belong to whatever
        # the routine ran away into, and reading the table as a description
        # of *this* function is how a probe misleads instead of informing.
        if self.faults and not self.cases:
            lines.append(
                "  ** every case faulted — the state below is what ran, not "
                "necessarily what this function does. The usual cause is a "
                "routine that takes arguments being called without any: try "
                f"`binoracle abi {self.fn_name}` to determine the convention "
                "from the binary, then declare `args` and a generator.")

        if self.accesses:
            lines.append("\nDGROUP state:")
            lines.append("  addr      r/w  reads  writes  site(s)              name")
            for off, a in sorted(self.accesses.items())[:limit]:
                lines.append(f"  ds:{off:04x}   {a.kind}  {a.reads:6d}  "
                             f"{a.writes:6d}  {self._site_list(a):<20} "
                             f"{self.declared.get(off, '')}")
            if len(self.accesses) > limit:
                lines.append(f"  … and {len(self.accesses) - limit} more")

        if self.outside:
            lines.append("\nWritten outside DGROUP:")
            for lin, a in sorted(self.outside.items())[:limit]:
                lines.append(f"  {lin:#08x}  -w  {a.writes:6d}  "
                             f"{self._site_list(a)}")

        if self.foreign_reads:
            lines.append(
                f"\n{self.foreign_reads} operand(s) under a segment override "
                f"(`es:`/`ss:`) — an offset into a segment this walk cannot "
                f"resolve, so they are absent from the list above rather than "
                f"attributed to DGROUP, where the same offset means something "
                f"else.")

        if self.unresolved_reads:
            lines.append(
                f"\n{self.unresolved_reads} indexed read(s) could not be "
                f"resolved to an address (register-relative operands — arrays, "
                f"tables); they are missing from the list above:")
            lines.append("  at " + ", ".join(
                f"{self.code_seg:04x}:{s:04x}"
                for s in sorted(self.unresolved_sites)[:12]))

        undeclared = self.undeclared
        if undeclared:
            lines.append(f"\n{len(undeclared)} touched but NOT declared in "
                         f"oracle.toml — cases leave these at whatever the "
                         f"image held:")
            lines.append("  " + ", ".join(f"ds:{a.off:04x}({a.kind})"
                                          for a in undeclared[:24]))
            if len(undeclared) > 24:
                lines.append(f"  … and {len(undeclared) - 24} more")

        unused = self.unused_declared
        if unused and self.had_generator:
            caveat = (" (unreliable while indexed reads are unresolved — "
                      "state read through a register cannot be seen)"
                      if self.unresolved_reads else "")
            lines.append(f"\n{len(unused)} set by the cases but never seen "
                         f"touched — dead weight, or a branch the cases never "
                         f"reach{caveat}:")
            lines.append("  " + ", ".join(unused[:24]))
            if len(unused) > 24:
                lines.append(f"  … and {len(unused) - 24} more")

        if sites and (self.accesses or self.outside):
            # The table above truncates each site list at 3 with a `+N`,
            # which downstream turned into a grep-the-disassembly exercise
            # (eight sites recovered by hand). This is the same data with
            # the truncation off — every touching instruction, one address
            # per line, grep-shaped.
            lines.append("\nsites, untruncated:")
            for off, a in sorted(self.accesses.items()):
                lines.append(f"  ds:{off:04x}  {a.kind}  " + ", ".join(
                    f"{self.code_seg:04x}:{s:04x}" for s in sorted(a.sites)))
            for lin, a in sorted(self.outside.items()):
                lines.append(f"  {lin:#08x}  {a.kind}  " + ", ".join(
                    f"{self.code_seg:04x}:{s:04x}" for s in sorted(a.sites)))

        return "\n".join(lines)


def _static_reads(target, executed: Counter, code_base: int):
    """Attribute direct memory operands of the instructions that executed.

    Returns (offset -> [reads, writes, sizes, sites], unresolved_count,
    unresolved_sites, foreign_count).

    **Only DS-relative operands are DGROUP.** This used to resolve every
    non-CS override to DGROUP, on the reasoning that small-model C keeps
    DS == ES == SS. That is true of the *default* state and false the moment
    a routine reloads a segment register on purpose: SR2's
    `author_mode8_strip` points ES at the far course segment and writes 370
    words through it, and this loop reported them as DGROUP globals whose
    addresses mean something else entirely. An operand under an override we
    cannot resolve is counted and reported, never named (B8).
    """
    from capstone import Cs, CS_ARCH_X86, CS_AC_READ, CS_AC_WRITE
    from capstone.x86 import X86_OP_MEM, X86_REG_CS, X86_REG_DS

    md = Cs(CS_ARCH_X86, _cs_mode(target))
    md.detail = True

    found: dict[int, tuple[int, int, set, set]] = {}
    unresolved = 0
    unresolved_sites: set[int] = set()
    foreign = 0

    for lin, count in executed.items():
        chunk = bytes(target.lm[lin:lin + 16])
        decoded = list(md.disasm(chunk, lin, count=1))
        if not decoded:
            continue
        ins = decoded[0]
        site = lin - code_base
        for op in ins.operands:
            if op.type != X86_OP_MEM:
                continue
            if op.mem.segment == X86_REG_CS:
                continue                       # code-relative, not state
            if op.mem.base or op.mem.index:
                unresolved += count
                unresolved_sites.add(site)
                continue
            if op.mem.segment not in (0, X86_REG_DS):
                # es:/ss: — an offset into a segment this walk cannot resolve.
                foreign += count
                unresolved_sites.add(site)
                continue
            off = op.mem.disp & 0xFFFF
            reads, writes, sizes, sites = found.get(off, (0, 0, set(), set()))
            if op.access & CS_AC_READ:
                reads += count
            if op.access & CS_AC_WRITE:
                writes += count
            sizes.add(op.size)
            sites.add(site)
            found[off] = (reads, writes, sizes, sites)

    return found, unresolved, unresolved_sites, foreign


def measure(cfg: Config, fn_name: str, n: int, seed: int,
            stack_window: int = DEFAULT_STACK_WINDOW) -> ProbeReport:
    runner = Runner(cfg, fn_name, require_generator=False)
    backend, target, fn = runner.backend, runner.target, runner.fn
    for capability in ("trace_instructions", "trace_writes"):
        if not hasattr(backend, capability):
            raise RuntimeError(
                f"the {cfg.target.arch} backend cannot {capability}, so probe "
                f"is unavailable (see docs/roadmap.md)")

    dgroup = target.dgroup_lin
    dgroup_end = dgroup + 0x10000
    stack_floor = target.layout.sp - stack_window
    code_base = target.real_seg(fn.gseg) * 16

    accesses: dict[int, Access] = {}
    outside: dict[int, Access] = {}
    stack_writes = [0]

    def on_write(address: int, size: int, site: int) -> None:
        if dgroup <= address < dgroup_end:
            off = address - dgroup
            if off >= stack_floor:
                stack_writes[0] += 1
                return
            bucket, key = accesses, off
        else:
            bucket, key = outside, address
        a = bucket.get(key)
        if a is None:
            a = bucket[key] = Access(off=key)
        a.writes += 1
        a.sizes.add(size)
        a.sites.add(site - code_base)

    executed = _InsnCounter()
    backend.trace_instructions(executed)
    backend.trace_writes(on_write)
    written: set[str] = set()
    runner.mem.written = written

    faults: list[str] = []
    ran = 0
    for case in runner.cases(n, seed):
        try:
            runner.eval(case)
            ran += 1
        except RuntimeError as e:
            # An unidentified routine called on arbitrary state may well
            # fault; what it touched before dying is still evidence.
            faults.append(str(e))

    static, unresolved, unresolved_sites, foreign = _static_reads(
        target, executed.counts, code_base)
    for off, (reads, _writes, sizes, sites) in static.items():
        if off >= stack_floor:
            continue
        a = accesses.get(off)
        if a is None:
            a = accesses[off] = Access(off=off)
        a.reads += reads          # writes stay dynamic — they are exact
        a.sizes |= sizes
        a.sites |= sites

    declared: dict[int, str] = {}
    for name in runner.state.names():
        var = runner.state.var(name)
        if dgroup <= var.lin < dgroup_end:
            base = var.lin - dgroup
            for i in range(var.ty.count):
                declared.setdefault(base + i * var.ty.elem_size, name)

    used = {declared[off] for off in accesses if off in declared}

    return ProbeReport(
        fn_name=fn_name, ghidra=fn.ghidra_name, code_seg=fn.gseg, cases=ran,
        accesses=accesses, outside=outside, stack_writes=stack_writes[0],
        unresolved_reads=unresolved, foreign_reads=foreign,
        unresolved_sites=unresolved_sites,
        faults=faults, declared=declared, used_declared=used,
        set_by_cases=set(written),
        had_generator=runner.has_generator,
    )
