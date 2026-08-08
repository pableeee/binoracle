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
from .target import cs_mode as _cs_mode

def far_target(ins) -> tuple[int, int] | None:
    """`(segment, offset)` of a direct far branch, or None.

    Read from capstone's *structured* operands — a `ptr16:16` branch carries
    two immediates, segment first — never from the rendered text. The text
    form cost real damage: the original pattern expected `0x1dcb:0x4322`
    while capstone writes `0x1dcb, 0x4322`, so it matched nothing, every
    inter-segment call in a large-model program was silently counted
    unfollowable, and the resulting call graph had *no* cross-segment edges
    at all. The operand list cannot drift the way a rendering can.
    """
    from capstone.x86 import X86_OP_IMM

    ops = ins.operands
    if len(ops) == 2 and all(op.type == X86_OP_IMM for op in ops):
        return (ops[0].imm & 0xFFFF, ops[1].imm & 0xFFFF)
    return None
_FUN = re.compile(r"FUN_([0-9a-f]{4})_([0-9a-f]{4})")
# A symbol-registry row: | `FUN_1001_cb98` | `powertrain_step` | …
_NAMED = re.compile(r"`FUN_([0-9a-f]{4})_([0-9a-f]{4})`\s*\|\s*`([a-z0-9_]+)`",
                    re.IGNORECASE)
# A registry row whose *name* column says the address is not a routine, by the
# convention the registry already uses: `| \`FUN_2a21_3df0\` | *(alias)* | …`.
#
# Seeding is deliberately format-agnostic — any file mentioning an address
# seeds it — which means writing down that something is NOT a function is
# exactly what keeps it in the atlas. sr2pc documented `1001:fff0` as an alias
# of `1dcb:2350` and thereby guaranteed it a permanent rung-0 row. The note
# has to be able to retire the address, or the honest thing to write and the
# useful thing to write are opposites.
_NOT_A_ROUTINE = re.compile(
    r"`FUN_([0-9a-f]{4})_([0-9a-f]{4})`\s*\|\s*\*\((?:alias|not a routine)\)\*",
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
    #: Merged linear intervals of the bytes this function's instructions
    #: actually occupy. `lo`/`hi` are their bounding box, which is not the
    #: same thing once a switch's arms are followed: the arms sit anywhere in
    #: the segment, so the box swallows every routine in between while the
    #: claim does not. Containment tests must use this.
    claimed: list = field(default_factory=list)
    interrupts: int = 0          # `int` instructions — asks DOS/BIOS for something
    indirect_calls: int = 0
    callers: set[FnKey] = field(default_factory=set)
    ported: bool = False        # cited in the port's source
    oracled: bool = False       # has an [fn.*] entry in oracle.toml
    reads: set[int] = field(default_factory=set)
    writes: set[int] = field(default_factory=set)
    #: Direct memory operands carrying a segment override we cannot resolve
    #: (`es:`, `ss:`). Counted, never named — see `discover`.
    foreign_slots: int = 0
    #: Jump tables this function's walk resolved: `(off, account)`.
    jump_tables: list = field(default_factory=list)
    #: Indirect jumps the walk did *not* follow: `(off, text, reason)`.
    #:
    #: The blocks behind these are missing from everything computed here —
    #: the instruction count, the claimed bytes, and the caller list of
    #: whatever they call. Kept per function rather than summed so the report
    #: can say *where* the walk stopped, not only how often (B8, G10).
    jump_declines: list = field(default_factory=list)
    bucket: str = "unclassified"

    @property
    def key(self) -> FnKey:
        return (self.seg, self.off)

    @property
    def linear(self) -> int:
        """The one number a seg:off pair really names.

        Real mode writes each byte many ways, so any comparison against an
        address a human wrote down has to happen here rather than on the
        pair.
        """
        return self.seg * 16 + self.off

    @property
    def ghidra(self) -> str:
        return f"FUN_{self.seg + 0x1000:04x}_{self.off:04x}"

    @property
    def label(self) -> str:
        """What to call it in a report: the human name, else the address."""
        return self.name or self.ghidra

    @property
    def rung(self) -> int:
        """How far along this function is, computed rather than asserted.

        0 discovered · 1 named · 2 ported · 3 oracled. A project's real
        progress is the distribution across these, not anyone's estimate.
        """
        if self.oracled:
            return 3
        if self.ported:
            return 2
        return 1 if self.name else 0

    @property
    def rung_name(self) -> str:
        return ("discovered", "named", "ported", "oracled")[self.rung]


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
class IndirectSite:
    """A call whose destination is not written in the instruction.

    Three shapes, with very different prospects:

    * **pointer slot** — `lcall dword ptr [0x86f8]`: the destination is stored
      at a fixed address, so reading the image resolves it outright.
    * **table** — `call word ptr [bx+0x1234]`: a dispatch table with a fixed
      base and a runtime index. Scanning consecutive entries from the base
      recovers the whole table.
    * **stack or register** — `call [bp-102]`, `call ax`: the destination is a
      local variable or a computed value. Nothing static can resolve these;
      they are counted so the shortfall stays visible.
    """
    fn: FnKey
    off: int                     # site offset within the segment
    shape: str                   # "slot" | "table" | "stack" | "register"
    disp: int = 0
    far: bool = False
    entry_size: int = 2
    from_cs: bool = False        # operand read through CS, not DS


@dataclass
class Resolution:
    resolved: set[FnKey] = field(default_factory=set)
    tables: list[tuple[int, int, int]] = field(default_factory=list)  # base,size,n
    slots: int = 0
    unresolvable: Counter = field(default_factory=Counter)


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
    resolution: Resolution = field(default_factory=Resolution)
    rounds: int = 1
    init_report: list[str] = field(default_factory=list)
    mined: int = 0
    gap_scores: dict[tuple[int, int], float] = field(default_factory=dict)
    #: Port citations that named the right byte with the other segment
    #: spelling: `(as cited, as the atlas spells it)`. Recorded rather than
    #: quietly accepted — a project whose notes drift between two spellings
    #: for one routine has a problem the tool should surface, not absorb.
    citation_aliases: list = field(default_factory=list)

    @property
    def claimed_bytes(self) -> int:
        return sum(hi - lo for lo, hi in self.claimed)

    @property
    def discovered(self) -> int:
        return len(self.functions) - self.seeds


def scrape_addresses(path: Path) -> set[FnKey]:
    """Every `FUN_<seg>_<off>` mentioned under a file or directory.

    Used for the `ported` set: a project cites the address it implements, so
    its own source tells us which functions it claims — no separate list to
    maintain and drift.
    """
    path = Path(path)
    files = ([path] if path.is_file()
             else [p for p in path.rglob("*") if p.is_file()])
    found: set[FnKey] = set()
    for f in files:
        try:
            text = f.read_text(errors="replace")
        except OSError:
            continue
        found |= {(int(sg, 16) - 0x1000, int(o, 16))
                  for sg, o in _FUN.findall(text)}
    return found


def _load_seeds(path: Path) -> tuple[set[FnKey], dict[FnKey, str]]:
    """Scrape function addresses (and names, where present) from a document.

    Deliberately format-agnostic: any file mentioning `FUN_<seg>_<off>` works,
    so a project's existing notes are the seed list without a new export step.
    """
    text = Path(path).read_text(errors="replace")
    excluded = {(int(s, 16) - 0x1000, int(o, 16))
                for s, o in _NOT_A_ROUTINE.findall(text)}
    seeds = {(int(s, 16) - 0x1000, int(o, 16))
             for s, o in _FUN.findall(text)} - excluded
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
    from capstone import (Cs, CS_ARCH_X86, CS_AC_READ, CS_AC_WRITE,
                          CS_GRP_CALL, CS_GRP_JUMP)
    from capstone.x86 import (X86_OP_IMM, X86_OP_MEM, X86_REG_CS, X86_REG_DS,
                              X86_REG_ES, X86_REG_SS)

    md = Cs(CS_ARCH_X86, _cs_mode(target))
    md.detail = True
    image = target.lm

    # One spelling per address. A real-mode address has many segment:offset
    # forms — SR2 reaches its main code segment as both 0 and 1, sixteen bytes
    # apart — so the same function found two ways would otherwise become two
    # functions, in two "chunks", double-counted in every total. First
    # spelling wins, and seeds are registered first (sorted, so the choice is
    # deterministic — B2) which keeps a project's own notation authoritative.
    spelling: dict[int, FnKey] = {}

    def canonical(key: FnKey) -> FnKey:
        return spelling.setdefault(key[0] * 16 + key[1], key)

    seeds = {canonical(k) for k in sorted(seeds)}

    functions: dict[FnKey, Function] = {}
    callers_of: dict[FnKey, set[FnKey]] = {}
    queued: set[FnKey] = set(seeds)
    work = list(seeds)

    while work:
        seg, entry = work.pop()
        base = seg * 16
        fn = Function(seg=seg, off=entry, name=names.get((seg, entry), ""),
                      lo=base + entry, hi=base + entry)
        visited: set[int] = set()
        seen_sizes: dict = {}      # off -> instruction size, for the claim set
        seen_ins: dict = {}        # off -> capstone insn, for jump-table lookback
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
                seen_sizes[off] = ins.size
                seen_ins[off] = ins
                fn.hi = max(fn.hi, min(base + off + ins.size, len(image)))
                fn.lo = min(fn.lo, base + off)

                if mnemonic.startswith("int") and mnemonic != "into":
                    fn.interrupts += 1

                for op in ins.operands:
                    if (op.type != X86_OP_MEM or op.mem.base or op.mem.index
                            or op.mem.segment == X86_REG_CS):
                        continue
                    # An operand's displacement is an offset, not an address.
                    # Which segment it is an offset *into* is the segment
                    # register, and only DS (or no override, which means DS)
                    # lands in DGROUP. `es:[0x4e6a]` is a different place
                    # entirely — `author_mode8_strip` points ES at the far
                    # course segment and writes 370 words through it, which
                    # this loop used to file as DGROUP globals at ds:4e6a and
                    # friends. Naming them was worse than missing them: the
                    # addresses exist in DGROUP and mean something else.
                    #
                    # Resolving them properly needs to know what was loaded
                    # into ES, which is dataflow this walk does not do. So
                    # they are counted and reported rather than guessed (B8).
                    # Measured on SR2: 113 `es:` and 23 `ss:` operands against
                    # 9,336 plain ones, in 26 functions of 854 — and 23 of
                    # those 26 load ES themselves, so the override really is
                    # pointing somewhere else.
                    if op.mem.segment not in (0, X86_REG_DS):
                        fn.foreign_slots += 1
                        continue
                    slot = op.mem.disp & 0xFFFF
                    if op.access & CS_AC_READ:
                        fn.reads.add(slot)
                    if op.access & CS_AC_WRITE:
                        fn.writes.add(slot)

                if CS_GRP_CALL in groups:
                    far = far_target(ins)
                    target_fn: FnKey | None = None
                    if far is not None:
                        target_fn = canonical(far)
                    elif (mnemonic == "call" and ins.operands
                            and ins.operands[0].type == X86_OP_IMM):
                        # Mask to 16 bits: IP wraps, and capstone computes a
                        # near target as address + size + rel without wrapping.
                        # A call near the top of a segment therefore yields an
                        # offset past 0xFFFF, which the image-bounds guard below
                        # does NOT catch — seg*16 + 0x102b4 still lands inside
                        # the file. The result is a phantom function at an
                        # address 16-bit code cannot express, sitting at rung 0
                        # forever as a duplicate of the real one at
                        # `imm & 0xFFFF`. SR2 had six. `far_target` has always
                        # masked; this path was simply missed.
                        target_fn = canonical((seg, ins.operands[0].imm & 0xFFFF))
                    else:
                        fn.indirect_calls += 1
                    # A far call whose operand bytes are really data yields a
                    # nonsense segment. Left unchecked it invents a "function"
                    # gigabytes past the end of the image, which then wrecks
                    # the byte accounting the whole atlas rests on.
                    if target_fn is not None:
                        lin = target_fn[0] * 16 + target_fn[1]
                        if not (0 <= lin < len(image)):
                            target_fn = None
                            fn.indirect_calls += 1
                    if target_fn is not None:
                        callers_of.setdefault(target_fn, set()).add(fn.key)
                    if target_fn and target_fn not in queued:
                        queued.add(target_fn)
                        work.append(target_fn)
                    off += ins.size
                    continue

                if mnemonic in ("ret", "retf", "iret", "iretd"):
                    break
                if CS_GRP_JUMP in groups:
                    # A *far* jump leaves this function for another segment;
                    # its target is not an offset in the current one, so it
                    # must not join the local worklist.
                    if (ins.operands and ins.operands[0].type == X86_OP_IMM
                            and far_target(ins) is None):
                        local.append(ins.operands[0].imm & 0xFFFF)   # IP wraps
                    elif mnemonic == "jmp":
                        # A Borland switch, followed for the same reason `cov`
                        # follows it (G10): a routine called only from an arm
                        # behind one otherwise reads as having no callers, and
                        # `_drop_non_functions` acts on that.
                        #
                        # This was tried once before and reverted, because the
                        # arms stretch `fn.hi` across every routine between
                        # them and the containment test then deleted 38 real
                        # functions. That test now runs against `fn.claimed`,
                        # the bytes actually decoded, so a gap between arms is
                        # no longer inside anything.
                        from . import cov as _cov
                        before = [seen_ins[o] for o in sorted(seen_ins) if o < off]
                        tgts, why = _cov.jump_table_targets(
                            target, seg + 0x1000, ins, before, fn.off)
                        local.extend(tgts)
                        # Record either way. A resolver that only reports its
                        # successes lets a declined table read as "there was
                        # nothing there", which is how G10 stayed invisible.
                        text = f"{mnemonic} {ins.op_str}".strip()
                        # Keyed by offset: a function can be walked more than
                        # once across rounds, and the same site counted twice
                        # would inflate the shortfall the report exists to
                        # state accurately.
                        if tgts:
                            if off not in {o for o, _ in fn.jump_tables}:
                                fn.jump_tables.append((off, why))
                        elif off not in {o for o, _, _ in fn.jump_declines}:
                            fn.jump_declines.append((off, text, why))
                    if mnemonic in ("jmp", "ljmp"):
                        break
                    off += ins.size
                    continue
                off += ins.size

        fn.insns = len(visited)
        fn.claimed = _merge(sorted(
            (base + o, base + o + seen_sizes.get(o, 1)) for o in visited))
        functions[fn.key] = fn

    for key, callers in callers_of.items():
        if key in functions:
            functions[key].callers = callers

    dropped = _drop_non_functions(functions)
    if dropped:
        # Counted and printed, never silently shrunk (B8). Dropping these is a
        # judgement, and a reader has to be able to check it.
        for key, why in dropped:
            print(f"atlas: dropped FUN_{key[0] + 0x1000:04x}_{key[1]:04x} — {why}")
        print(f"atlas: {len(dropped)} discovered address(es) were not functions")
    return functions


def _drop_non_functions(functions: dict[FnKey, Function]) -> list[tuple[FnKey, str]]:
    """Remove discovered addresses that are not routines (gaps.md G9).

    A call-graph walk records whatever a call instruction points at. Two shapes
    of that are provably not functions, and both were sitting at rung 0 in SR2
    permanently, because there is nothing to name and so nothing can move them:

    * **Inside another function, and nobody calls it.** SR2's `1001:3f38` is
      five bytes of another instruction's tail: disassembling there lands
      mid-instruction and resyncs into `alloc_part_node`, and a segment-wide
      scan finds zero callers where every real routine finds at least one.
      Both halves are required — a real function *can* start inside another's
      byte range (SR2 has jump islands and shared epilogues), so overlap alone
      is not evidence; overlap with no caller is.

      **And that second half rests on a count G10 says can be short.** A
      caller list only holds the calls the worklist reached, so a routine
      called solely from behind an unresolved jump table reads as having none.
      Such a routine, if it also happens to start inside another's span, is
      dropped here — silently, and it was a real function. Nothing is known to
      have been lost this way, which is not the same as nothing having been:
      the drop reason now says which half fired so a reader can weigh it, and
      closing G10 is what removes the risk rather than the wording.
    * **The same bytes under a different segment.** SR2's `1001:fff0` is
      `1dcb:2350`, 0xce into `narrows`, reached through a different segment
      register. Both disassemble to the same 44 instructions.

    The alternative was to give them names so the ladder would round to zero,
    which reports a fact about this tool as a fact about the binary.
    """
    keep = sorted(functions.values(), key=lambda f: (-f.insns, f.seg, f.off))
    claimed: dict[int, FnKey] = {}          # linear entry -> the function owning it
    spans: list[tuple[int, int, FnKey]] = []   # (lo, hi, key) over *claimed* bytes
    dropped: list[tuple[FnKey, str]] = []

    for fn in keep:
        lin = fn.seg * 16 + fn.off
        owner = claimed.get(lin)
        if owner is not None and owner != fn.key:
            dropped.append((fn.key, f"linear {lin:#07x} is already "
                                    f"FUN_{owner[0] + 0x1000:04x}_{owner[1]:04x} "
                                    f"— the same bytes under another segment"))
            continue
        # Against the bytes actually claimed, not the bounding box. Once a
        # switch's arms are followed a function's box spans everything between
        # the arms, and testing against it deletes every routine that happens
        # to live in the gap — 38 of them on SR2, including save_game_screen.
        inside = next((k for lo, hi, k in spans
                       if k[0] == fn.seg and lo < lin < hi), None)
        if inside is not None and not fn.callers:
            dropped.append((fn.key, f"entry lies inside "
                                    f"FUN_{inside[0] + 0x1000:04x}_{inside[1]:04x} "
                                    f"and no *direct* caller was found (G10: a "
                                    f"caller behind an unresolved jump table "
                                    f"would not be counted)"))
            continue
        claimed[lin] = fn.key
        spans.extend((lo, hi, fn.key) for lo, hi in (fn.claimed or [(fn.lo, fn.hi)]))

    for key, _ in dropped:
        functions.pop(key, None)
    return dropped


_STACK_REGS = {"bp", "sp"}
_MAX_TABLE_ENTRIES = 512
_MISSES_END_TABLE = 4


def plausible_code(target, seg: int, off: int, code_segs: set[int]) -> bool:
    """Does `seg:off` look like the start of a real function?

    Deliberately strict. A wrong entry point invents a function that does not
    exist, pollutes the byte accounting, and attributes globals to a routine
    nobody wrote — worse than leaving a call site unresolved. Three gates:
    the address is inside the image, the segment is one that already holds
    known code, and the bytes there decode as a run of valid instructions.
    """
    from capstone import Cs, CS_ARCH_X86

    if seg == 0 and off == 0:
        return False
    if code_segs and seg not in code_segs:
        return False
    lin = seg * 16 + off
    if not (0 <= lin < len(target.lm) - 8):
        return False

    md = Cs(CS_ARCH_X86, _cs_mode(target))
    window = bytes(target.lm[lin:lin + 32])
    if not window or window[0] in (0x00, 0xFF):
        return False
    decoded = list(md.disasm(window, off))
    return len(decoded) >= 4


class Memory:
    """Where to read pointer values from.

    Two sources, and the difference is the whole story for dispatch tables.
    The **image** holds only initialised data — for SR2 that stops 34,832
    bytes into the data area, and every dispatch table sits above that line,
    so in the file they are simply *empty*. They are filled at startup, when
    the program picks a driver for the hardware it finds and installs that
    driver's function pointers.

    So a table can only be read after running the code that fills it. Given
    an `init` list, `Atlas` runs those routines under emulation first and
    reads from **emulated memory** instead. Their faulting is expected and
    harmless: SR2's driver selector asks the BIOS about the adapter and dies
    when nothing answers — *after* it has written all twenty slots.
    """

    def __init__(self, target, backend=None) -> None:
        self.target = target
        self.backend = backend

    def read(self, lin: int, size: int) -> bytes | None:
        if self.backend is not None:
            if not (0 <= lin < self.target.mem_size - size):
                return None
            return self.backend.mem_read(lin, size)
        if not (0 <= lin < len(self.target.lm) - size):
            return None
        return bytes(self.target.lm[lin:lin + size])


def _read_ptr(memory: Memory, dgroup_lin: int, base_lin: int, disp: int,
              size: int, from_cs: bool) -> tuple[int | None, int] | None:
    """A code pointer: 4 bytes give segment:offset, 2 an offset in the
    caller's own segment."""
    raw = memory.read((base_lin if from_cs else dgroup_lin) + disp, size)
    if raw is None:
        return None
    off = int.from_bytes(raw[0:2], "little")
    seg = int.from_bytes(raw[2:4], "little") if size == 4 else None
    return (seg, off)


def collect_sites(target, functions: dict[FnKey, Function]) -> list[IndirectSite]:
    """Re-scan discovered functions, classifying every indirect call site."""
    from capstone import Cs, CS_ARCH_X86, CS_GRP_CALL
    from capstone.x86 import X86_OP_MEM, X86_OP_REG, X86_REG_CS

    md = Cs(CS_ARCH_X86, _cs_mode(target))
    md.detail = True
    sites: list[IndirectSite] = []

    for key, fn in functions.items():
        base = fn.seg * 16
        off = fn.off
        end = min(fn.hi - base, 0x10000)
        while off < end:
            decoded = list(md.disasm(bytes(target.lm[base + off:base + off + 16]),
                                     off, count=1))
            if not decoded:
                off += 1
                continue
            ins = decoded[0]
            if (CS_GRP_CALL in set(ins.groups)
                    and ins.mnemonic in ("call", "lcall") and ins.operands):
                op = ins.operands[0]
                far = ins.mnemonic == "lcall"
                if op.type == X86_OP_REG:
                    sites.append(IndirectSite(key, off, "register", far=far))
                elif op.type == X86_OP_MEM:
                    reg = (ins.reg_name(op.mem.base) or "") if op.mem.base else ""
                    from_cs = op.mem.segment == X86_REG_CS
                    if reg in _STACK_REGS:
                        sites.append(IndirectSite(key, off, "stack", far=far))
                    elif op.mem.base or op.mem.index:
                        sites.append(IndirectSite(
                            key, off, "table", disp=op.mem.disp & 0xFFFF,
                            far=far, entry_size=op.size, from_cs=from_cs))
                    else:
                        sites.append(IndirectSite(
                            key, off, "slot", disp=op.mem.disp & 0xFFFF,
                            far=far, entry_size=op.size, from_cs=from_cs))
            off += ins.size
    return sites


def resolve(target, functions: dict[FnKey, Function], dgroup_lin: int,
            code_segs: set[int],
            memories: list[Memory] | None = None) -> Resolution:
    """Turn indirect call sites into function addresses where the binary says
    what they point at."""
    # One view per initialiser. A dispatch table holds whichever driver was
    # installed last, so reading a single post-init memory would find one
    # driver's functions and miss its siblings entirely.
    memories = memories or [Memory(target)]
    out = Resolution()
    sites = collect_sites(target, functions)
    seen_tables: set[tuple[int, int]] = set()

    for site in sites:
        base_lin = site.fn[0] * 16
        if site.shape in ("stack", "register"):
            out.unresolvable[site.shape] += 1
            continue

        if site.shape == "slot":
            hits = 0
            for memory in memories:
                ptr = _read_ptr(memory, dgroup_lin, base_lin, site.disp,
                                site.entry_size, site.from_cs)
                if ptr is None:
                    continue
                seg, off = ptr
                seg = site.fn[0] if seg is None else seg
                if plausible_code(target, seg, off, code_segs):
                    out.resolved.add((seg, off))
                    hits += 1
            if hits:
                out.slots += 1
            else:
                out.unresolvable["slot (never holds code)"] += 1
            continue

        # A table: walk consecutive entries from the base until the values
        # stop looking like code. The run length is inferred, not known, so a
        # few misses are tolerated before giving up (compilers pad).
        key = (site.disp, site.entry_size)
        if key in seen_tables:
            continue
        seen_tables.add(key)
        found = 0
        for memory in memories:
            misses, index = 0, 0
            while index < _MAX_TABLE_ENTRIES and misses < _MISSES_END_TABLE:
                ptr = _read_ptr(memory, dgroup_lin, base_lin,
                                site.disp + index * site.entry_size,
                                site.entry_size, site.from_cs)
                if ptr is None:
                    break
                seg, off = ptr
                seg = site.fn[0] if seg is None else seg
                if plausible_code(target, seg, off, code_segs):
                    out.resolved.add((seg, off))
                    found += 1
                    misses = 0
                else:
                    misses += 1
                index += 1
        if found:
            out.tables.append((site.disp, site.entry_size, found))
        else:
            out.unresolvable["table (no code entries)"] += 1
    return out


# How a 16-bit C compiler of this era opens a function that keeps locals or
# takes arguments: save the caller's frame pointer, then point it at the
# current stack top. Two encodings of the same two instructions.
_PROLOGUES = (b"\x55\x8b\xec", b"\x55\x89\xe5")


def mine_gaps(target, gaps: list[tuple[int, int]],
              functions: dict[FnKey, Function],
              code_segs: set[int]) -> set[FnKey]:
    """Look for function entry points inside unclaimed regions.

    Following calls can only ever find functions something calls *directly*.
    Whatever is reached through a stack local or a computed address stays
    invisible however long the graph is closed — and in SR2 those regions
    sample as overwhelmingly instruction-like, so they are not padding.

    So stop following and start looking: scan the unclaimed bytes for the
    standard function prologue. Every hit is a *candidate*, validated the same
    way a resolved pointer is before it counts, because inventing a function
    is worse than missing one.

    A gap's segment is inherited from the function it follows: a linear
    address has many segment:offset spellings, and the neighbouring function's
    is the one that keeps it addressable from the same chunk.
    """
    owner_by_end = {fn.hi: fn for fn in functions.values()}
    candidates: set[FnKey] = set()

    for lo, hi in gaps:
        owner = owner_by_end.get(lo)
        if owner is None:
            continue
        seg = owner.seg
        base = seg * 16
        region = bytes(target.lm[lo:hi])
        for prologue in _PROLOGUES:
            start = 0
            while True:
                at = region.find(prologue, start)
                if at < 0:
                    break
                start = at + 1
                off = lo + at - base
                if 0 <= off < 0x10000 and plausible_code(target, seg, off,
                                                         code_segs):
                    candidates.add((seg, off))
    return candidates - set(functions)


def code_likeness(target, lo: int, hi: int, samples: int = 8) -> float:
    """How much does an unclaimed region look like code rather than data?

    Sampled, not exhaustive: decode a short window at several points and see
    whether instructions keep decoding. Data (sprites, strings, tables) breaks
    down almost immediately; real code runs on. A high score means the region
    very likely holds functions nothing has discovered — reachable only
    through the indirect calls that cannot be resolved statically.

    A heuristic, and labelled as one wherever it is shown. It is a ranking for
    where to look next, not a claim.
    """
    from capstone import Cs, CS_ARCH_X86

    md = Cs(CS_ARCH_X86, _cs_mode(target))
    step = max(1, (hi - lo) // samples)
    hits = tried = 0
    for pos in range(lo, min(hi, lo + step * samples), step):
        window = bytes(target.lm[pos:pos + 48])
        if len(window) < 16:
            continue
        tried += 1
        if len(list(md.disasm(window, 0))) >= 10:
            hits += 1
    return hits / tried if tried else 0.0


#: Buckets whose policy is "the host language replaces this wholesale", so a
#: function in one is not port surface and sits outside the ported denominator.
NOT_PORT_SURFACE = ("runtime", "platform")


def classify(fn: Function, buckets: dict[int, str],
             fn_buckets: dict[tuple[int, int], str] | None = None) -> str:
    """Give every function an explicit disposition.

    Behaviour wins over location: a routine that asks DOS or the BIOS for
    something is platform glue whatever chunk it sits in, because the port
    replaces it wholesale rather than reproducing it.

    A per-function override beats the segment, because some segments are
    genuinely mixed. SR2's `2a21` is labelled "library/runtime" and contains
    the sprite decoder, the asset loaders and a 605-instruction scene
    controller — real port surface that whole-segment classification cannot
    describe. An explicit override is the only honest way to say so, and it
    beats even the interrupt rule: a routine can issue an interrupt and still
    be something the port reimplements around.
    """
    if fn_buckets:
        override = fn_buckets.get((fn.seg, fn.off))
        if override:
            return override
    if fn.interrupts:
        return "platform"
    return buckets.get(fn.seg, "unclassified")


def contradictions(functions) -> list:
    """Functions the port has reimplemented while sitting in a bucket that
    says the port replaces them wholesale.

    Both facts are independently derived — the bucket from configuration, the
    port citation by scraping the port's own source — and they cannot both be
    true. A function cannot be "replaced by the host's standard library" and
    also be reimplemented citing its address.

    Reported rather than resolved, because the tool cannot know which side is
    wrong: the segment may be mixed (the usual case), or the port may be
    reimplementing something it should be calling its own runtime for. Both
    happen, and the difference is a judgement about the port.
    """
    return sorted(
        (f for f in functions
         if f.bucket in NOT_PORT_SURFACE and getattr(f, "rung", 0) >= 2),
        key=lambda f: -f.insns,
    )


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
          curated: dict[int, str] | None = None,
          resolve_indirect: bool = True, mine: bool = True,
          max_rounds: int = 6) -> Atlas:
    target = cfg.load_target()
    seeds, names = _load_seeds(seeds_path)
    buckets = dict(getattr(cfg, "map_buckets", {}) or {})
    fn_buckets = dict(getattr(cfg, "map_fn_buckets", {}) or {})
    labels = dict(getattr(cfg, "map_labels", {}) or {})

    functions = discover(cfg, target, seeds, names)

    # Dispatch tables live in uninitialised memory and are empty in the file,
    # so run whatever fills them first and read from emulated memory after.
    memories = [Memory(target)]
    init_report: list[str] = []
    init_specs = list(getattr(cfg, "map_init", []) or [])
    if init_specs and resolve_indirect:
        from . import backends
        from .config import FnCfg

        for spec in init_specs:
            # A fresh machine per initialiser. Installing one driver
            # overwrites the table the previous one wrote, so they must not
            # share memory or only the last would ever be seen.
            backend = backends.make(cfg, target)
            seg_text, _, off_text = spec.partition(":")
            fn_cfg = FnCfg(name=f"init {spec}",
                           gseg=int(seg_text, 16), off=int(off_text, 16),
                           call="near-cdecl", generator=None, in_cols=[],
                           out=[], max_insns=20_000_000)
            try:
                backend.call(fn_cfg)
                init_report.append(f"{spec}: returned")
            except RuntimeError:
                # Expected: an initialiser typically ends by asking the BIOS
                # about hardware nothing here emulates. It has already
                # written the tables by then, which is all we need.
                init_report.append(f"{spec}: faulted (tables already written)")
            memories.append(Memory(target, backend))

    # Resolving indirect calls yields new entry points, which are themselves
    # walked and may contain further indirect calls. Iterate to a fixpoint —
    # bounded, because each round can only add functions.
    code_segs = set(buckets) | {seg for seg, _ in functions}
    resolution = Resolution()
    rounds = 1
    if resolve_indirect:
        for rounds in range(1, max_rounds + 1):
            found = resolve(target, functions, target.dgroup_lin, code_segs,
                            memories)
            resolution.tables = found.tables
            resolution.slots = found.slots
            resolution.unresolvable = found.unresolvable
            fresh = found.resolved - set(functions)
            resolution.resolved |= found.resolved
            if not fresh:
                break
            functions = discover(cfg, target, set(functions) | fresh, names)
            code_segs |= {seg for seg, _ in functions}
    # Rung 2/3: what the port already claims, and what already has an oracle.
    ported = scrape_addresses(cfg.map_ported) if getattr(cfg, "map_ported", None) else set()
    oracled = {(f.gseg - cfg.target.layout.ghidra_base, f.off)
               for f in cfg.fns.values()}
    # Match on the linear address, not on the pair. `discover` canonicalises
    # every key it makes — one spelling per byte — but these two sets are
    # *written by hand elsewhere*: a project cites `FUN_1001_c6f6` in a doc
    # comment, oracle.toml names `1000:c706`, and in real mode both are the
    # same byte, because a segment step of 1 is an offset step of 0x10.
    #
    # Comparing pairs made those miss, silently and in the direction that
    # understates: four sr2pc functions the port really had implemented read
    # as rung 1 and sat on the "not ported yet" work list. A citation that
    # names the right byte is a correct citation, whichever way it spells it.
    ported_lin = {seg * 16 + off for seg, off in ported}
    oracled_lin = {seg * 16 + off for seg, off in oracled}
    aliases = sorted(
        (k, fn.key) for fn in functions.values() for k in ported
        if k != fn.key and k[0] * 16 + k[1] == fn.seg * 16 + fn.off)
    for fn in functions.values():
        fn.bucket = classify(fn, buckets, fn_buckets)
        fn.ported = fn.linear in ported_lin
        fn.oracled = fn.linear in oracled_lin

    claimed = _merge([(f.lo, f.hi) for f in functions.values()])
    gaps = [(claimed[i][1], claimed[i + 1][0])
            for i in range(len(claimed) - 1)
            if claimed[i + 1][0] > claimed[i][1]]

    # Mining is a second discovery mechanism, not a refinement of the first:
    # it finds functions nothing calls directly. Each mined candidate is a new
    # entry point, so re-close the graph and re-account afterwards.
    mined: set[FnKey] = set()
    if mine:
        for _ in range(max_rounds):
            fresh = mine_gaps(target, gaps, functions, code_segs)
            if not fresh:
                break
            mined |= fresh
            functions = discover(cfg, target, set(functions) | fresh, names)
            code_segs |= {seg for seg, _ in functions}
            claimed = _merge([(f.lo, f.hi) for f in functions.values()])
            gaps = [(claimed[i][1], claimed[i + 1][0])
                    for i in range(len(claimed) - 1)
                    if claimed[i + 1][0] > claimed[i][1]]
        for fn in functions.values():
            fn.bucket = classify(fn, buckets, fn_buckets)
            fn.ported = fn.linear in ported_lin
            fn.oracled = fn.linear in oracled_lin

    # Score only the largest gaps — the rest are padding-sized and the
    # sampling would cost more than the answer is worth.
    gap_scores = {g: code_likeness(target, *g)
                  for g in sorted(gaps, key=lambda g: g[1] - g[0],
                                  reverse=True)[:25]}

    runs = build_runs(functions, curated or {})
    return Atlas(functions=functions, runs=runs,
                 globals_count=sum(r.slots for r in runs), seeds=len(seeds),
                 claimed=claimed, gaps=gaps, image_size=len(target.lm),
                 segment_labels=labels, resolution=resolution, rounds=rounds,
                 init_report=init_report, gap_scores=gap_scores,
                 mined=len(mined), citation_aliases=aliases)
