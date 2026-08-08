"""Static disassembly of one function, and of the functions it calls.

Every other command here answers a question by *running* something. This one
just reads, which makes it the cheapest thing in the tool and the first thing
anyone reaches for — `probe` and `abi` both fault on a routine that takes
arguments, and when they do the disassembly is the only evidence left.

It exists because three agents in a row rebuilt it. Each wrote a capstone
driver over `Target`, and each paid for the same three mistakes: guessing the
config loader's name, guessing how to get a `Target` out of it, and shadowing
the stdlib's `dis` module by naming the scratch file `dis.py`. The arithmetic
was never the hard part; the missing thirty lines were.

**`--depth` is the point.** A short function is often a wrapper whose whole
substance is elsewhere: `load_lib_sprite` is 38 instructions and one basic
block, and every fact needed to sweep it lives in the five routines it calls.
For that shape the function's own body is the least informative thing about
it, so this follows direct calls — near and far — to a chosen depth, and names
the ones it did not follow rather than dropping them.

Blocks are marked because branch structure is what a sweep has to cover, and
the marks come from the same worklist discovery `cov` reports against, so the
two cannot disagree about what a block is.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config, FnCfg


@dataclass
class Listing:
    gseg: int
    off: int
    name: str
    blocks: int = 0
    text: dict[int, str] = field(default_factory=dict)
    leaders: set[int] = field(default_factory=set)
    unresolved: list[tuple[int, str]] = field(default_factory=list)
    #: Direct call targets, as (gseg, off, is_far).
    calls: list[tuple[int, int, bool]] = field(default_factory=list)
    error: str = ""

    @property
    def ghidra(self) -> str:
        return f"FUN_{self.gseg:04x}_{self.off:04x}"


def _callees(target, fn: FnCfg, text: dict[int, str]) -> list[tuple[int, int, bool]]:
    """Direct call targets in this function, in address order.

    Read from capstone's structured operands, never the rendered text (B10):
    a far branch carries two immediates, segment first, and the text form has
    silently cost this project every cross-segment edge once already.
    """
    from capstone import CS_GRP_CALL
    from capstone.x86 import X86_OP_IMM
    from .atlas import far_target
    from .cov import _decoder

    md = _decoder(target)
    base = target.real_seg(fn.gseg) * 16
    base_para = fn.gseg - target.real_seg(fn.gseg)
    out: list[tuple[int, int, bool]] = []
    for off in sorted(text):
        for ins in md.disasm(target.lm[base + off: base + off + 16], off, count=1):
            if CS_GRP_CALL not in ins.groups:
                continue
            far = far_target(ins)
            if far is not None:
                # far_target reads the segment the *instruction* encodes, which
                # is a real segment; everything named in this project is a
                # Ghidra segment. Mixing the two silently reads a function
                # 0x1000 paragraphs away — the footgun sr2pc's notes call #1.
                out.append((far[0] + base_para, far[1], True))
            elif len(ins.operands) == 1 and ins.operands[0].type == X86_OP_IMM:
                out.append((fn.gseg, ins.operands[0].imm & 0xFFFF, False))
            # An indirect call has no static target; `cov` already counts those
            # and printing a second, differently-shaped count here would invite
            # the two to disagree.
    seen, uniq = set(), []
    for c in out:
        if c[:2] not in seen:
            seen.add(c[:2])
            uniq.append(c)
    return uniq


def one(cfg: Config, ref: str) -> Listing:
    """Disassemble a single function, by config name or by `<gseg>:<off>`."""
    from . import cov

    fn = cfg.fn(ref)
    lst = Listing(gseg=fn.gseg, off=fn.off, name=fn.name)
    try:
        target = cfg.load_target()
        blocks, unresolved, text = cov.discover(target, fn)
    except Exception as e:                      # noqa: BLE001 — reported, not raised
        lst.error = f"{type(e).__name__}: {e}"
        return lst
    lst.blocks = len(blocks)
    lst.text = text
    lst.leaders = {b.off for b in blocks.values()}
    lst.unresolved = list(unresolved)
    lst.calls = _callees(target, fn, text)
    return lst


def walk(cfg: Config, ref: str, depth: int = 0) -> list[Listing]:
    """`ref` and everything it calls, to `depth` hops. Breadth first.

    A callee reached twice is listed once: the second listing would be
    identical and the reader has to scroll past it either way.
    """
    seen: set[tuple[int, int]] = set()
    out: list[Listing] = []
    frontier = [(ref, 0)]
    while frontier:
        cur, d = frontier.pop(0)
        lst = one(cfg, cur)
        key = (lst.gseg, lst.off)
        if key in seen:
            continue
        seen.add(key)
        out.append(lst)
        if d >= depth or lst.error:
            continue
        for gseg, off, _far in lst.calls:
            if (gseg, off) not in seen:
                frontier.append((f"{gseg:04x}:{off:04x}", d + 1))
    return out


def render(listings: list[Listing], names: dict[tuple[int, int], str] | None = None) -> str:
    names = names or {}
    lines: list[str] = []
    for i, l in enumerate(listings):
        # A function named only by its address carries the Ghidra form as its
        # `name`, which is a placeholder rather than a name — so fall through
        # to the project's registry, which is the whole reason `--depth` reads
        # as anything better than a wall of addresses.
        declared = l.name if l.name and l.name != l.ghidra else ""
        label = declared or names.get((l.gseg, l.off), "") or l.ghidra
        header = f"{label}  ({l.ghidra})" if label != l.ghidra else l.ghidra
        if i:
            lines.append("")
        lines.append(header)
        lines.append("-" * len(header))
        if l.error:
            lines.append(f"  ({l.error})")
            continue
        lines.append(f"  {l.blocks} block(s), {len(l.text)} instruction(s). "
                     f"'>' marks a block leader.")
        if l.calls:
            lines.append("  calls: " + ", ".join(
                f"FUN_{g:04x}_{o:04x}" + ("(far)" if f else "")
                for g, o, f in l.calls))
        if l.unresolved:
            # Counted and named rather than dropped: blocks behind an indirect
            # branch are not in the listing and the denominator has to say so.
            lines.append(f"  {len(l.unresolved)} indirect branch(es) not "
                         f"followed — blocks behind them are NOT listed:")
            for off, why in l.unresolved:
                lines.append(f"    {l.gseg:04x}:{off:04x}  {why}")
        lines.append("")
        for off in sorted(l.text):
            mark = ">" if off in l.leaders else " "
            lines.append(f"  {mark} {l.gseg:04x}:{off:04x}  {l.text[off]}")
    return "\n".join(lines) + "\n"
