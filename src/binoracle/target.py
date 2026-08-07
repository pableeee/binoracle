"""The target binary and its address model.

A `Target` owns the load-module bytes and answers one question everything else
keeps asking: *where is Ghidra's `seg:off` physically?*

Segment convention (established in sr2pc's sr2emu.py, kept here verbatim):
the load module is mapped at physical linear 0, so a *real* (load-base-
relative) segment S addresses physical S*16 == load-module offset. Ghidra
names code as FUN_<gseg>_<off> with an image base of `ghidra_base` paragraphs
added to CODE segments, so:

    real_code_seg          = gseg - ghidra_base
    physical(FUN gseg:off) = (gseg - ghidra_base) * 16 + off

DGROUP's segment is already a *real* segment — it is NOT rebased. (Verified in
SR2: the class>=4 speed LUT is accessed as DS:0x8016 and the real table sits at
load-module offset dgroup*16 + 0x8016.) Mixing these two conventions up is the
first bug every hand-rolled harness has; that's why the math lives here once.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Layout:
    """Memory/ABI facts about the target, from oracle.toml [target.layout]."""
    ghidra_base: int          # paragraphs Ghidra adds to CODE segments
    dgroup: int               # real segment of DGROUP
    stack: str = "dgroup"     # "dgroup" (SS == DS) or a hex segment string
    sentinel: int = 0x9000    # far-return trap segment (nothing may live there)
    mem_size: int = 0x100000  # emulated flat memory
    sp: int = 0xFF00          # initial SP (descending)

    @property
    def stack_seg(self) -> int:
        """SS for calls. Small-model C programs pass near pointers to stack
        locals into helpers that dereference them via DS — a separate stack
        segment silently redirects those writes to DS:<offset> garbage. Unless
        the target says otherwise, the stack belongs in DGROUP."""
        if self.stack == "dgroup":
            return self.dgroup
        return int(self.stack, 16)


class Target:
    """Load-module bytes + the segment math to address into them."""

    def __init__(self, load_module: bytes, layout: Layout) -> None:
        if len(load_module) > layout.mem_size:
            raise ValueError("load module larger than emulated memory")
        self.lm = load_module
        self.layout = layout

    @property
    def dgroup_lin(self) -> int:
        return self.layout.dgroup * 16

    def real_seg(self, gseg: int) -> int:
        """Ghidra CODE segment -> real (load-base-relative) segment."""
        return gseg - self.layout.ghidra_base

    def lin(self, gseg: int, off: int) -> int:
        """Ghidra seg:off -> physical linear (== load-module offset)."""
        return self.real_seg(gseg) * 16 + off
