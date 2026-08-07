"""The atlas: an inventory of everything the binary contains.

Every other binoracle command answers a question about *one* function you
already know about. This one answers "what is in here, and what have we not
looked at?" — which is the question you cannot answer by reading code, because
reading only ever finds what you already went looking for.

It works in four passes, all static (nothing is executed, so no test cases are
needed and branches your tests never reach are covered anyway):

1. **Discover.** Seeded with the addresses a project already knows, follow
   every direct call — near (same segment) and far (across segments) — until
   the graph closes. Seeding is not optional: real programs reach `main`
   through a pointer, so a walk from the entry point alone stops after a
   handful of functions.
2. **Account.** Mark every byte claimed by a discovered function. What is left
   over is padding, data, or *an undiscovered function*. Function counts can
   never prove completeness — you never know the true total — but the size of
   the file is a fact, so claimed-bytes is a denominator that cannot lie.
3. **Classify.** Bucket each function by what it does and where it lives, so
   every one of them carries an explicit disposition. Completeness comes from
   nothing being silently ignored, not from testing everything.
4. **Name.** Inventory every global the code touches, with its readers and
   writers, group consecutive slots that are always used together (those are
   arrays and structs, not unrelated variables), and propose a provisional
   name for anything unnamed so there is always something readable to say.

Provisional names are always marked as such. A machine guess that hardens into
an assumption is the failure mode to avoid, so they are derived only from
observable facts — who touches a variable, and how — never from what the code
appears to *mean*.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config

# `lcall 0x1dcb:0x4322` — capstone renders far targets in the operand text.
_FAR = re.compile(r"0x([0-9a-f]+)\s*:\s*0x([0-9a-f]+)")
_FUN = re.compile(r"FUN_([0-9a-f]{4})_([0-9a-f]{4})")
# A symbol-registry row: | `FUN_1001_cb98` | `powertrain_step` | …
_NAMED = re.compile(r"`FUN_([0-9a-f]{4})_([0-9a-f]{4})`\s*\|\s*`([a-z0-9_]+)`",
                    re.IGNORECASE)

FnKey = tuple[int, int]          # (real segment, offset)


@dataclass
class Function:
    seg: int
    off: int
    name: str = ""               # from the project's registry, if it has one
    insns: int = 0
    lo: int = 0                  # linear extent of the bytes it claims
    hi: int = 0
    interrupts: int = 0          # `int` instructions — asks DOS/BIOS for something
    indirect_calls: int = 0
    reads: set[int] = field(default_factory=set)
    writes: set[int] = field(default_factory=set)
    bucket: str = "unclassified"

    @property
    def key(self) -> FnKey:
        return (self.seg, self.off)

    @property
    def ghidra(self) -> str:
        return f"FUN_{self.seg + 0x1000:04x}_{self.off:04x}"

    @property
    def label(self) -> str:
        """What to call it in a report: the human name, else the address."""
        return self.name or self.ghidra


@dataclass
class Run:
    """One or more consecutive slots always touched by the same functions.

    A five-word stretch that only the powertrain controller reads is one
    table, not five variables, and saying so is most of what makes an atlas
    readable.
    """
    start: int
    slots: int
    stride: int
    readers: set[FnKey]
    writers: set[FnKey]
    reads: int = 0
    writes: int = 0
    name: str = ""               # curated, from the project's data-name file
    provisional: str = ""

    @property
    def end(self) -> int:
        return self.start + self.slots * self.stride

    @property
    def kind(self) -> str:
        if self.readers and self.writers:
            return "rw"
        return "r-" if self.readers else "-w"

    @property
    def display(self) -> str:
        return self.name or self.provisional

    @property
    def is_named(self) -> bool:
        return bool(self.name)


@dataclass
class Atlas:
    functions: dict[FnKey, Function]
    runs: list[Run]
    globals_count: int
    seeds: int
    claimed: list[tuple[int, int]]      # merged linear intervals
    gaps: list[tuple[int, int]]         # unclaimed, between claimed regions
    image_size: int
    segment_labels: dict[int, str]

    @property
    def claimed_bytes(self) -> int:
        return sum(hi - lo for lo, hi in self.claimed)

    @property
    def discovered(self) -> int:
        return len(self.functions) - self.seeds


def _load_seeds(path: Path) -> tuple[set[FnKey], dict[FnKey, str]]:
    """Scrape function addresses (and names, where present) from a document.

    Deliberately format-agnostic: any file mentioning `FUN_<seg>_<off>` works,
    so a project's existing notes are the seed list without a new export step.
    """
    text = Path(path).read_text(errors="replace")
    seeds = {(int(s, 16) - 0x1000, int(o, 16)) for s, o in _FUN.findall(text)}
    names = {(int(s, 16) - 0x1000, int(o, 16)): n
             for s, o, n in _NAMED.findall(text)}
    return seeds, names


def _merge(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for lo, hi in sorted(intervals):
        if out and lo <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def discover(cfg: Config, target, seeds: set[FnKey],
             names: dict[FnKey, str]) -> dict[FnKey, Function]:
    """Close the call graph from `seeds`, recording what each function touches."""
    from capstone import (Cs, CS_ARCH_X86, CS_MODE_16, CS_AC_READ, CS_AC_WRITE,
                          CS_GRP_CALL, CS_GRP_JUMP)
    from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_CS

    md = Cs(CS_ARCH_X86, CS_MODE_16)
    md.detail = True
    image = target.lm

    functions: dict[FnKey, Function] = {}
    queued: set[FnKey] = set(seeds)
    work = list(seeds)

    while work:
        seg, entry = work.pop()
        base = seg * 16
        fn = Function(seg=seg, off=entry, name=names.get((seg, entry), ""),
                      lo=base + entry, hi=base + entry)
        visited: set[int] = set()
        local = [entry]
        while local:
            off = local.pop()
            while off not in visited and 0 <= off < 0x10000:
                visited.add(off)
                window = bytes(image[base + off:base + off + 16])
                decoded = list(md.disasm(window, off, count=1))
                if not decoded:
                    break
                ins = decoded[0]
                groups, mnemonic = set(ins.groups), ins.mnemonic
                fn.hi = max(fn.hi, base + off + ins.size)
                fn.lo = min(fn.lo, base + off)

                if mnemonic.startswith("int") and mnemonic != "into":
                    fn.interrupts += 1

                for op in ins.operands:
                    if (op.type == X86_OP_MEM and op.mem.segment != X86_REG_CS
                            and not (op.mem.base or op.mem.index)):
                        slot = op.mem.disp & 0xFFFF
                        if op.access & CS_AC_READ:
                            fn.reads.add(slot)
                        if op.access & CS_AC_WRITE:
                            fn.writes.add(slot)

                if CS_GRP_CALL in groups:
                    far = _FAR.search(ins.op_str)
                    target_fn: FnKey | None = None
                    if mnemonic == "lcall" and far:
                        target_fn = (int(far.group(1), 16), int(far.group(2), 16))
                    elif (mnemonic == "call" and ins.operands
                            and ins.operands[0].type == X86_OP_IMM):
                        target_fn = (seg, ins.operands[0].imm)
                    else:
                        fn.indirect_calls += 1
                    if target_fn and target_fn not in queued:
                        queued.add(target_fn)
                        work.append(target_fn)
                    off += ins.size
                    continue

                if mnemonic in ("ret", "retf", "iret", "iretd"):
                    break
                if CS_GRP_JUMP in groups:
                    if (ins.operands and ins.operands[0].type == X86_OP_IMM
                            and not _FAR.search(ins.op_str)):
                        local.append(ins.operands[0].imm)
                    if mnemonic in ("jmp", "ljmp"):
                        break
                    off += ins.size
                    continue
                off += ins.size

        fn.insns = len(visited)
        functions[fn.key] = fn
    return functions


def classify(fn: Function, buckets: dict[int, str]) -> str:
    """Give every function an explicit disposition.

    Behaviour wins over location: a routine that asks DOS or the BIOS for
    something is platform glue whatever chunk it sits in, because the port
    replaces it wholesale rather than reproducing it.
    """
    if fn.interrupts:
        return "platform"
    return buckets.get(fn.seg, "unclassified")


def _provisional(run: Run, functions: dict[FnKey, Function],
                 seq: Counter) -> str:
    """A readable placeholder derived only from who touches the slot.

    Never from what the code appears to mean — a machine guess about *purpose*
    is exactly the kind of thing that hardens into a wrong assumption. Who
    reads and who writes is an observation, not an interpretation.
    """
    touchers = run.readers | run.writers
    if not touchers:
        return "p_untouched"
    owner = min((functions[k].label for k in touchers if k in functions),
                key=lambda s: (len(s), s), default="unknown")
    owner = owner.replace("FUN_", "fn").lower()
    if len(touchers) > 1:
        owner = f"{owner}_shared{len(touchers)}"
    seq[owner] += 1
    suffix = f"_x{run.slots}" if run.slots > 1 else ""
    return f"p_{owner}_{run.kind.replace('-', '')}{seq[owner]}{suffix}"


def build_runs(functions: dict[FnKey, Function],
               curated: dict[int, str]) -> list[Run]:
    """Inventory every global, then fuse consecutive slots used identically."""
    readers: dict[int, set[FnKey]] = defaultdict(set)
    writers: dict[int, set[FnKey]] = defaultdict(set)
    for key, fn in functions.items():
        for slot in fn.reads:
            readers[slot].add(key)
        for slot in fn.writes:
            writers[slot].add(key)

    slots = sorted(set(readers) | set(writers))
    runs: list[Run] = []
    for slot in slots:
        r, w = readers.get(slot, set()), writers.get(slot, set())
        prev = runs[-1] if runs else None
        # Fuse only when the accessor sets match exactly *and* the slot is
        # adjacent: same users + contiguous is the signature of one table.
        if (prev and slot == prev.end and prev.readers == r and prev.writers == w
                and slot not in curated and not prev.is_named):
            prev.slots += 1
            continue
        runs.append(Run(start=slot, slots=1, stride=2, readers=r, writers=w,
                        name=curated.get(slot, "")))

    seq: Counter = Counter()
    for run in runs:
        if not run.name:
            run.provisional = _provisional(run, functions, seq)
    return runs


def build(cfg: Config, seeds_path: Path, names_path: Path | None = None,
          curated: dict[int, str] | None = None) -> Atlas:
    target = cfg.load_target()
    seeds, names = _load_seeds(seeds_path)
    functions = discover(cfg, target, seeds, names)

    buckets = dict(getattr(cfg, "map_buckets", {}) or {})
    labels = dict(getattr(cfg, "map_labels", {}) or {})
    for fn in functions.values():
        fn.bucket = classify(fn, buckets)

    claimed = _merge([(f.lo, f.hi) for f in functions.values()])
    gaps = [(claimed[i][1], claimed[i + 1][0])
            for i in range(len(claimed) - 1)
            if claimed[i + 1][0] > claimed[i][1]]

    runs = build_runs(functions, curated or {})
    return Atlas(functions=functions, runs=runs,
                 globals_count=sum(r.slots for r in runs), seeds=len(seeds),
                 claimed=claimed, gaps=gaps, image_size=len(target.lm),
                 segment_labels=labels)
