"""Sweep coverage: which branches of the function did the cases actually reach?

A sweep that never enters half a function is quietly lying about being
exhaustive, and the fixture it emits inherits that lie. `binoracle cov`
answers the question directly: statically discover the function's basic
blocks, run the sweep with an instruction trace, and report what was never
executed — with the branch that guards each unreached block, which is the
part you can act on.

Two deliberate choices:

* **Static CFG from the binary, not from Ghidra.** A worklist disassembly
  from the entry point needs no export step and no second source of truth.
  Indirect branches (jump tables) cannot be followed, so they are *counted
  and reported* rather than silently dropped — a coverage figure whose
  denominator is quietly wrong is worse than none.
* **Instruction-level tracing, not `UC_HOOK_BLOCK`.** Unicorn's blocks are
  its translator's, and its boundaries need not match a static CFG's; that
  mismatch would show up as phantom misses. Every executed instruction
  address is recorded instead, and a block counts as reached when its leader
  ran. Slower, but the number means what it says.

Coverage is inherently backend-specific — it asks the execution engine what
it did. `Backend`s that cannot answer simply do not offer `trace_instructions`
and `cov` says so. (A reference-build backend would use gcov instead, and
report through the same shape.)
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config, FnCfg
from .runner import Runner
from .target import cs_mode as _cs_mode

# Instructions that end a block without transferring control anywhere we can
# follow. `hlt` included so a wildly wrong entry point terminates rather than
# disassembling the whole image.
_TERMINATORS = {"ret", "retf", "iret", "iretd", "hlt"}
_UNCONDITIONAL = {"jmp"}
# A far *jump* leaves the function for somewhere we cannot resolve; a far
# *call* returns, so the block continues after it (handled with near calls).
_FAR_JUMP = {"ljmp", "jmpf"}


@dataclass
class Block:
    """One basic block, addressed by its offset inside the code segment."""
    off: int
    end: int                      # offset just past the last instruction
    insns: list[int] = field(default_factory=list)
    terminator: str = ""
    # Offsets of blocks that can transfer control here, with the mnemonic
    # that does it — "who would have to branch for this to run?"
    preds: list[tuple[int, str]] = field(default_factory=list)


@dataclass
class Coverage:
    fn: FnCfg
    blocks: dict[int, Block]
    hit: set[int]                 # block offsets reached
    executed: set[int]            # instruction offsets executed
    unresolved: list[tuple[int, str]] = field(default_factory=list)
    cases: int = 0
    disasm: dict[int, str] = field(default_factory=dict)

    @property
    def total_insns(self) -> int:
        return sum(len(b.insns) for b in self.blocks.values())

    @property
    def hit_insns(self) -> int:
        return sum(1 for b in self.blocks.values()
                   for i in b.insns if i in self.executed)

    @property
    def missed(self) -> list[Block]:
        return [b for off, b in sorted(self.blocks.items()) if off not in self.hit]

    @property
    def denylisted(self) -> list[tuple[int, str, bool]]:
        """Instructions the backend cannot compute faithfully (gaps.md G8).

        The *static* half of the check: everything in the discovered CFG,
        whether a sweep reached it or not. The dynamic half lives in the
        backend and raises on the run that reaches one — this is the early
        warning, and it is the half that can see a branch no case has taken
        yet. Over-warning on genuinely dead code is the acceptable direction
        to be wrong in; the reverse would emit a fixture that is confidently
        wrong.
        """
        from .denylist import UNTRUSTED_X86_MNEMONICS

        out = []
        for off, text in sorted(self.disasm.items()):
            mnemonic = text.split(" ", 1)[0]
            if mnemonic in UNTRUSTED_X86_MNEMONICS:
                out.append((off, mnemonic, off in self.executed))
        return out

    def gname(self, off: int) -> str:
        """Offset -> the Ghidra-style address the RE notes use."""
        return f"{self.fn.gseg:04x}:{off:04x}"

    def report(self) -> str:
        nb, nh = len(self.blocks), len(self.hit)
        ni, nhi = self.total_insns, self.hit_insns
        pct = lambda a, b: f"{100 * a / b:.0f}%" if b else "n/a"

        lines = [
            f"{self.fn.name} ({self.fn.ghidra_name}) — {self.cases} "
            f"case{'' if self.cases == 1 else 's'}",
            f"  blocks:       {nh}/{nb} ({pct(nh, nb)})",
            f"  instructions: {nhi}/{ni} ({pct(nhi, ni)})",
        ]

        missed = self.missed
        if not missed:
            lines.append("\nEvery discovered block was reached.")
        else:
            lines.append(f"\n{len(missed)} block(s) never reached:")
            for b in missed:
                first = self.disasm.get(b.off, "?")
                lines.append(f"  {self.gname(b.off)}  {first}")
                for pred_off, mnemonic in b.preds:
                    reached = "reached" if pred_off in self.hit else "also unreached"
                    lines.append(f"      <- {self.gname(pred_off)} "
                                 f"`{mnemonic}` ({reached})")
                if not b.preds:
                    lines.append("      <- no direct predecessor found "
                                 "(indirect branch target, or dead code)")

        denied = self.denylisted
        if denied:
            lines.append(
                f"\n{len(denied)} instruction(s) this backend does not compute "
                f"like real hardware (docs/gaps.md U1) — a fixture covering "
                f"them would be wrong, not approximate:")
            for off, mnemonic, reached in denied:
                state = "REACHED by this sweep" if reached else "not reached"
                lines.append(f"  {self.gname(off)}  {mnemonic}  ({state})")

        if self.unresolved:
            lines.append(f"\n{len(self.unresolved)} indirect branch(es) not "
                         f"followed statically — blocks reachable only through "
                         f"them are missing from the denominator:")
            for off, text in self.unresolved:
                lines.append(f"  {self.gname(off)}  {text}")
        return "\n".join(lines)


def _decoder(target):
    from capstone import Cs, CS_ARCH_X86
    md = Cs(CS_ARCH_X86, _cs_mode(target))
    md.detail = True
    return md


#: How far back to look for the bound that guards a jump table. Borland emits
#: the compare, the conditional and the scale within a handful of
#: instructions; a wider window starts picking up unrelated compares.
_TABLE_LOOKBACK = 8
#: Refuse anything larger. A plausible switch has tens of arms, not hundreds,
#: and a bad bound read as a size is how a resolver walks off into data.
_TABLE_MAX = 256
#: How far from the table an arm may land. A switch's arms are basic blocks of
#: the function that owns the switch, so they sit near it; an "arm" on the far
#: side of the segment is the resolver reading code as offsets.
#:
#: Measured, not chosen. Every table in SR2 whose entries are visibly arms
#: keeps them within 0x34a of the table (`1dcb:2711` 0x4a, `2a21:4ab0` 0x226,
#: `3925:26fd` 0x34a). Every table whose entries are visibly *not* arms
#: overshoots by an order of magnitude (`1001:51dc` 0x9399, `1001:4146`
#: 0xbd20) — and its entries read as instruction bytes rather than offsets:
#: `0x8b55` is `55 8b`, a `push bp ; mov bp, sp` prologue. 0x1000 is three
#: times the largest observed arm and a seventh of the smallest false one.
_TABLE_REACH = 0x1000
#: Conditionals that send an out-of-range index to the default arm.
#: Their target is where the table ends, which is the only way to
#: place a table whose lowest case is not zero.
_OUT_OF_RANGE = {"ja", "jnbe", "jb", "jnae", "jae", "jnb"}


def _doubles_a_register(ins) -> bool:
    """Does this instruction multiply a register by two?

    The three spellings a 16-bit compiler uses for "word entries": `shl r, 1`
    (and its `sal` alias), `add r, r`, and the 8086's one-bit-only shift,
    which capstone renders with an explicit `1` operand either way. A shift
    by `cl` is *not* counted — the amount is not in the instruction, and
    guessing it is exactly the kind of register-tracking this resolver
    refuses to do badly (see the note on `recent`, above).
    """
    from capstone.x86 import X86_OP_IMM, X86_OP_REG

    ops = ins.operands
    if len(ops) != 2:
        return False
    if ins.mnemonic in ("shl", "sal"):
        return ops[1].type == X86_OP_IMM and ops[1].imm == 1
    if ins.mnemonic == "add":
        return (ops[0].type == X86_OP_REG and ops[1].type == X86_OP_REG
                and ops[0].reg == ops[1].reg)
    return False


def jump_table_targets(target, gseg: int, ins, recent,
                       fn_entry: int | None = None) -> tuple[list[int], str]:
    """Resolve `jmp word ptr cs:[reg + disp]` — the Borland switch (G10).

    Returns the targets and a one-line account of how they were obtained, or
    `([], reason)` when the shape is not recognised. The account is returned
    rather than logged because a resolver that adds call-graph edges silently
    is a resolver nobody can check.

    The shape, from SR2's gas station at `3925:26f2`:

        cmp ax, 8                 <- the bound, inclusive (jbe)
        jbe in_range
        jmp default
    in_range:
        shl ax, 1                 <- word entries
        xchg bx, ax
        jmp word ptr cs:[bx + 0x2702]

    Three things are required and each is checked structurally, from
    capstone's operand list rather than the rendered text (B10): a `cs`
    override, a base register, and a displacement. The bound comes from the
    most recent `cmp reg, imm` in `recent`; the register is deliberately
    **not** tracked through the `shl`/`xchg`, because tracking it badly is
    worse than admitting the window is a heuristic. What keeps that honest is
    the check on the far side: every target must decode inside the function's
    own segment, and a table that yields even one that does not is rejected
    whole rather than trusted in part.
    """
    from capstone.x86 import X86_OP_MEM, X86_REG_CS, X86_OP_IMM, X86_OP_REG

    if len(ins.operands) != 1:
        return [], "not a single-operand jump"
    op = ins.operands[0]
    if op.type != X86_OP_MEM:
        return [], "indirect through a register, not a table"
    if ins.reg_name(op.mem.segment) != "cs":
        # Distinguish the two things that land here, because one is a missing
        # feature and the other is a category error. `jmp word ptr [bp - 8]`
        # is a jump through a *frame slot* — whatever the caller left there —
        # and no amount of table-following will resolve it; SR2's three are
        # all of this kind. A base of bx/si/di with no override would be a
        # genuine DGROUP table, which this resolver does not read.
        base = ins.reg_name(op.mem.base) or ""
        if base in ("bp", "sp"):
            return [], (f"jump through the frame slot [{base}{op.mem.disp:+#x}] "
                        f"— a computed target, not a table")
        return [], "no cs override — any table would be in data, not code"
    if op.mem.base == 0 or op.mem.index != 0:
        return [], "not a simple [base + disp] table"
    # A 16-bit effective address is computed modulo 2^16, so a displacement's
    # sign is a *rendering* of the same bits and not a fact about the operand
    # (B10). Capstone hands back `disp` sign-extended, which is how five real
    # Borland switches — `jmp word ptr cs:[bx - 0x77e4]` at `1001:8806` among
    # them — were being declined as "non-positive": -0x77e4 mod 2^16 is
    # 0x881c, an ordinary table offset in that segment.
    #
    # Masking rather than widening the test to `disp != 0` is the point: the
    # address the CPU forms is the masked one, so that is the one to read.
    disp = op.mem.disp & 0xFFFF
    if disp == 0:
        return [], "zero displacement — `[reg]` has no table base"

    bound = None
    default = None
    window = recent[-_TABLE_LOOKBACK:]
    for i in range(len(window) - 1, -1, -1):
        prev = window[i]
        if prev.mnemonic == "cmp" and len(prev.operands) == 2 \
                and prev.operands[0].type == X86_OP_REG \
                and prev.operands[1].type == X86_OP_IMM:
            bound = prev.operands[1].imm
            # The conditional that skips the switch goes to the default arm,
            # and Borland puts the default *after* the table — so its target
            # is where the table ends. That is the second fact needed to
            # place a biased table; see below.
            if i + 1 < len(window) and window[i + 1].mnemonic in _OUT_OF_RANGE \
                    and window[i + 1].operands \
                    and window[i + 1].operands[0].type == X86_OP_IMM:
                default = window[i + 1].operands[0].imm & 0xFFFF
            break
    if bound is None:
        # **A table with no guard can still have a known end: the function's
        # own prologue.** SR2's two `scanf`-family format parsers
        # (`44b0:09ae`, `44b0:192c`) reach their dispatch through a nibble —
        # `xlatb`, `shr al, cl` with `cl = 4` — so the range is bounded by the
        # shift and no `cmp` is emitted at all. Both put the table *below* the
        # entry point:
        #
        #     0x191c  83 19 8e 19 a2 19 d6 19 02 1a 0a 1a 33 1a 65 1a   <- 8 arms
        #     0x192c  55 8b ec …                                        <- push bp
        #
        # `0x192c - 0x191c` is 0x10, exactly eight word entries, and entry 8
        # reads `0x8b55` — the prologue's own bytes. So the entry point ends
        # the table the way the `ja` default ends a biased one: a layout fact,
        # not a guess about what `cl` held.
        #
        # Only the displacement can be the base here (there is no guard to
        # derive another candidate from), and the distance test still has to
        # pass, so a coincidental gap below an entry buys nothing.
        gap = None if fn_entry is None else fn_entry - disp
        if gap is None or not (0 < gap <= _TABLE_MAX * 2) or gap % 2:
            return [], f"no `cmp reg, imm` within {_TABLE_LOOKBACK} instructions"
        count = gap // 2
        why_count = (f" (no guard; the table ends at the function's entry "
                     f"{fn_entry:#06x}, {gap} bytes on)")
        base = target.real_seg(gseg) * 16

        def _entries(table: int):
            raw = bytes(target.lm[base + table: base + table + count * 2])
            if len(raw) < count * 2:
                return None
            return [int.from_bytes(raw[i * 2:i * 2 + 2], "little")
                    for i in range(count)]

        targets = _entries(disp)
        if targets is None:
            return [], "table runs off the end of the image"
        if not (all(targets)
                and all(abs(t - disp) <= _TABLE_REACH for t in targets)):
            return [], (f"the {count} words below the entry do not all look "
                        f"like arms of this function")
        md = _decoder(target)
        for t in targets:
            if not list(md.disasm(bytes(target.lm[base + t: base + t + 16]),
                                  t, count=1)):
                return [], (f"entry {t:#06x} does not decode — refusing the "
                            f"whole table rather than part of it")
        return targets, (f"{count} entries at the displacement {disp:#06x}"
                         f"{why_count}")

    # **The bound counts index units, and an index unit is not always a
    # case.** The usual shape doubles the index between the guard and the
    # jump (`shl ax, 1`), so `cmp ax, n` bounds the *case* and the table has
    # n+1 entries. But the compiler can also arrive at an already-doubled
    # index and emit no scaling at all — SR2's sound driver does, at
    # `3c57:2bde`:
    #
    #     sub ax, 0x80 ; test al, 0xf ; je …   <- low nibble must be zero
    #     mov cl, 3 ; shr ax, cl                <- so ax lands on a multiple of 2
    #     cmp ax, 0xc ; jbe …
    #     xchg bx, ax ; jmp word ptr cs:[bx + 0x2be3]
    #
    # The `>>3` of a multiple of 16 is even by construction, so bx steps by
    # two and the seven reachable cases are 0,2,…,12. Read as `bound + 1` the
    # table is thirteen entries and overruns into code at 0xbf1 — which is
    # precisely what the refusal reported ("entries 0..7 land near the table
    # and 8..12 do not"). The base was right all along; only the count was
    # wrong.
    #
    # The rule is structural: with no doubling between the guard and the
    # jump, consecutive cases would read *overlapping* words, so the table
    # cannot be well-formed unless the index is already scaled — hence
    # `bound / 2 + 1`.
    scaled = any(_doubles_a_register(p) for p in window[i + 1:])
    if scaled:
        count = bound + 1      # the guard is `jbe`, so the bound is inclusive
        why_count = ""
    else:
        count = bound // 2 + 1
        why_count = (f" (the index is not doubled between the guard and the "
                     f"jump, so `cmp reg, {bound}` bounds bytes, not cases)")
    if not 1 <= count <= _TABLE_MAX:
        return [], f"implausible entry count {count}"

    base = target.real_seg(gseg) * 16

    def entries_at(table: int):
        raw = bytes(target.lm[base + table: base + table + count * 2])
        if len(raw) < count * 2:
            return None
        return [int.from_bytes(raw[i * 2:i * 2 + 2], "little")
                for i in range(count)]

    # **The displacement is not always the table's base.** When a switch's
    # lowest case is not zero the compiler folds the bias into the
    # displacement — `disp = table + 2 * (-low)` — so reading `count` entries
    # from `disp` walks off the end of a table that started earlier. SR2 has
    # two, both biased by exactly 8:
    #
    #   1001:bd4c  jmp cs:[bx-0x429e]   disp 0xbd62, table 0xbd52, ja 0xbd74
    #   1001:50e7  jmp cs:[bx+0x50fc]   disp 0x50fc, table 0x50ec, ja 0x511a
    #
    # Read from the displacement, both give a run of plausible arms followed
    # by code — 9 then 8, and 15 then 8, which is exactly the near/far split
    # the refusals reported. Read from `default - 2 * count` every entry is an
    # arm.
    #
    # `disp` is tried first so the four tables that already resolved keep
    # resolving the same way and the call graph does not move under a fix
    # aimed elsewhere.
    candidates = [(disp, "at the displacement")]
    if default is not None:
        biased = (default - 2 * count) & 0xFFFF
        if biased != disp:
            candidates.append(
                (biased, f"biased: the `ja` default at {default:#06x} ends the "
                         f"table, so it starts {2 * count} bytes earlier"))
    # Borland emits the table *inline*, immediately after the jump, aligned to
    # a word. That is the general form of the bias above and needs no guard
    # shape at all — where the `ja` rule places two of SR2's tables, this one
    # places six, including four whose default is reached by a separate `jmp`
    # so there is no adjacent target to derive from. In every one of the six
    # the displacement is exactly 0x10 past it: the switch's lowest case is 8.
    inline = (ins.address + ins.size + 1) & 0xFFFE
    if inline not in {c for c, _ in candidates}:
        candidates.append(
            (inline, f"inline: the table follows the jump at {inline:#06x}, "
                     f"and the displacement is {(disp - inline) & 0xFFFF:#x} "
                     f"past it"))

    targets = None
    for table, how in candidates:
        cand = entries_at(table)
        if cand is None:
            continue
        # An entry of 0 is not an arm: offset 0 of a code segment is not a
        # basic block of anything. Without this, a run of zeroed bytes passes
        # the distance test trivially — every zero is "near" a small base —
        # and a candidate base can be rescued by data that says nothing. The
        # synthetic table test caught exactly that when the inline candidate
        # was added.
        if all(cand) and all(abs(t - table) <= _TABLE_REACH for t in cand):
            targets, disp, why_base = cand, table, how
            break
    if targets is None:
        # Fall back to the displacement so the refusal below reports the run
        # length a reader can act on, rather than silently reporting the
        # second candidate's.
        targets = entries_at(disp)
        if targets is None:
            return [], "table runs off the end of the image"
        why_base = "at the displacement"

    # "It decodes" is very nearly no test at all: almost any 16-bit value is a
    # valid x86 instruction somewhere, so this gate passed tables made
    # entirely of code bytes. Distance is the check that actually separates
    # them, because it tests the one thing an arm must be — a block of *this*
    # function — rather than a property every byte pair happens to have.
    near = [abs(t - disp) <= _TABLE_REACH for t in targets]
    if not all(near):
        # Where the near run stops is the actionable number, not how many are
        # far: a table whose first k entries are plausible arms and whose
        # rest are not is a k-entry table read with too large a count, which
        # is a different bug from a "table" that is not one. Reporting the
        # index lets a reader tell those apart without re-deriving it.
        first_far = near.index(False)
        run = (f"no entry lands near the table" if first_far == 0 else
               f"entries 0..{first_far - 1} land near the table and "
               f"{first_far}..{count - 1} do not")
        return [], (f"{run} (first far entry {targets[first_far]:#06x}); "
                    f"refusing the table rather than the part of it that "
                    f"looks right")

    # Report *how many* entries fail the decode, not just the first. The
    # difference is the whole diagnosis: one bad entry in nine means the
    # placement is right and something else is going on at that one address,
    # while nine bad entries in nine means this was never a table. Stopping at
    # the first failure made those two read identically, and told a reader to
    # go and dump the bytes to find out which they had — `1001:51dc` cost
    # exactly that.
    md = _decoder(target)
    bad = [t for t in targets
           if not list(md.disasm(bytes(target.lm[base + t: base + t + 16]),
                                 t, count=1))]
    if bad:
        shown = ", ".join(f"{t:#06x}" for t in bad[:4])
        more = f" +{len(bad) - 4}" if len(bad) > 4 else ""
        verb = "does not" if len(bad) == 1 else "do not"
        return [], (f"{len(targets) - len(bad)} of {len(targets)} entries "
                    f"decode; {shown}{more} {verb} — refusing the whole table "
                    f"rather than the part of it that looks right")
    return targets, (f"{count} entries {why_base} {disp:#06x}, bound "
                     f"`cmp reg, {bound}`{why_count}")


def discover(target, fn: FnCfg, max_insns: int = 20_000) -> tuple[
        dict[int, Block], list[tuple[int, str]], dict[int, str]]:
    """Worklist disassembly from `fn`'s entry: basic blocks, unresolved
    indirect branches, and one-line disassembly per instruction.

    Calls are *not* followed — a callee is its own function, and sweeping its
    coverage is a separate question (give it its own `[fn.…]` entry).
    """
    from capstone import CS_GRP_CALL, CS_GRP_JUMP, CS_GRP_RET
    from capstone.x86 import X86_OP_IMM

    md = _decoder(target)
    code_base = target.real_seg(fn.gseg) * 16
    image = target.lm

    insns: dict[int, tuple[int, str, str]] = {}   # off -> (size, mnemonic, text)
    edges: list[tuple[int, int, str]] = []        # (from_off, to_off, mnemonic)
    leaders: set[int] = {fn.off}
    unresolved: list[tuple[int, str]] = []
    ends: set[int] = set()                        # offsets whose block terminates

    resolved: list[tuple[int, str]] = []
    decoded_ins: dict = {}         # off -> capstone insn, for table lookback
    worklist = [fn.off]
    while worklist:
        off = worklist.pop()
        while True:
            if off in insns or len(insns) >= max_insns:
                break
            lin = code_base + off
            chunk = bytes(image[lin:lin + 16])
            decoded = list(md.disasm(chunk, off, count=1))
            if not decoded:
                unresolved.append((off, "<undecodable>"))
                ends.add(off)
                break
            ins = decoded[0]
            decoded_ins[off] = ins
            text = f"{ins.mnemonic} {ins.op_str}".strip()
            insns[off] = (ins.size, ins.mnemonic, text)
            nxt = off + ins.size

            groups = set(ins.groups)
            if ins.mnemonic in _TERMINATORS or CS_GRP_RET in groups:
                ends.add(off)
                break

            if ins.mnemonic in _FAR_JUMP:
                unresolved.append((off, text))
                ends.add(off)
                break

            if CS_GRP_CALL in groups:
                # Neither near nor far calls are followed — a callee is its own
                # function. Execution resumes at the next instruction.
                off = nxt
                continue

            if CS_GRP_JUMP in groups:
                ops = ins.operands
                direct = ops and ops[0].type == X86_OP_IMM
                if direct:
                    tgt = ops[0].imm
                    leaders.add(tgt)
                    edges.append((off, tgt, ins.mnemonic))
                    worklist.append(tgt)
                else:
                    before = [decoded_ins[o] for o in sorted(decoded_ins)
                              if o < off]
                    tgts, why = jump_table_targets(target, fn.gseg, ins,
                                                   before, fn.off)
                    if tgts:
                        for t in tgts:
                            leaders.add(t)
                            edges.append((off, t, ins.mnemonic))
                            worklist.append(t)
                        resolved.append((off, f"{text} -> {why}"))
                    else:
                        unresolved.append((off, f"{text} ({why})"))
                if ins.mnemonic in _UNCONDITIONAL:
                    ends.add(off)
                    break
                # Conditional (incl. loop/jcxz): the fall-through is a leader.
                leaders.add(nxt)
                edges.append((off, nxt, f"{ins.mnemonic} not taken"))
                ends.add(off)
                worklist.append(nxt)
                break

            off = nxt

    # Second pass: cut the instruction stream into blocks at the leaders.
    blocks: dict[int, Block] = {}
    ordered = sorted(insns)
    for leader in sorted(leaders):
        if leader not in insns:
            continue                      # target outside what we decoded
        block = Block(off=leader, end=leader)
        cur = leader
        while cur in insns:
            block.insns.append(cur)
            size, mnemonic, _ = insns[cur]
            block.end = cur + size
            if cur in ends:
                block.terminator = mnemonic
                break
            nxt = cur + size
            if nxt in leaders:            # the next leader starts a new block
                block.terminator = "fallthrough"
                break
            cur = nxt
        blocks[leader] = block

    # Fall-through edges between adjacent blocks that do not end in a branch.
    for off, block in blocks.items():
        if block.terminator == "fallthrough" and block.end in blocks:
            edges.append((off, block.end, "fall through"))

    block_starts = set(blocks)
    for src, dst, mnemonic in edges:
        if dst in block_starts:
            owner = _owning_block(blocks, src)
            if owner is not None:
                blocks[dst].preds.append((owner, mnemonic))

    disasm = {off: text for off, (_, _, text) in insns.items()}
    return blocks, unresolved, disasm


def _owning_block(blocks: dict[int, Block], insn_off: int) -> int | None:
    for off, block in blocks.items():
        if insn_off in block.insns:
            return off
    return None


def measure(cfg: Config, fn_name: str, n: int, seed: int) -> Coverage:
    """Sweep with tracing on, and match what ran against the static CFG."""
    runner = Runner(cfg, fn_name)
    fn = runner.fn
    if not hasattr(runner.backend, "trace_instructions"):
        raise RuntimeError(
            f"the {cfg.target.arch} backend cannot trace instructions, so "
            f"coverage is unavailable (see docs/roadmap.md)")

    blocks, unresolved, disasm = discover(runner.target, fn)

    executed_lin: set[int] = set()
    runner.backend.trace_instructions(executed_lin)
    # Count what ran, not what was asked for. A generator is free to yield
    # fewer cases than `n` — an exhaustive grid ignores it, and a function
    # with no inputs yields exactly one — and reporting the request would
    # credit a single case with the confidence of 240.
    ran = 0
    for case in runner.cases(n, seed):
        runner.eval(case)
        ran += 1

    code_base = runner.target.real_seg(fn.gseg) * 16
    executed = {lin - code_base for lin in executed_lin}
    hit = {off for off in blocks if off in executed}

    return Coverage(fn=fn, blocks=blocks, hit=hit, executed=executed,
                    unresolved=unresolved, cases=ran, disasm=disasm)
