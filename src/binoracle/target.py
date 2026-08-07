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
    """Memory/ABI facts about the target, from oracle.toml [target.layout].

    Two address models share this record, distinguished by `flat`:

    * **segmented** (x86-16 real mode) — the fields below mean what their
      names say, and `lin()` does the paragraph arithmetic.
    * **flat** (x86-32) — there are no segments. `ghidra_base` and `dgroup`
      are 0, a function's address *is* its linear address, and the segment
      arithmetic degenerates to the identity rather than being bypassed. That
      is deliberate: one code path, exercised by both, instead of a second
      one that only the newer target runs.
    """
    ghidra_base: int          # paragraphs Ghidra adds to CODE segments
    dgroup: int               # real segment of DGROUP
    stack: str = "dgroup"     # "dgroup" (SS == DS) or a hex segment string
    sentinel: int = 0x9000    # far-return trap segment (nothing may live there)
    mem_size: int = 0         # emulated memory; 0 = size it from the image
    sp: int = 0xFF00          # initial SP/ESP (descending)
    flat: bool = False        # 32-bit flat model: no segmentation
    stack_size: int = 0x40000  # flat only: bytes reserved above the image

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
    """The loaded image + the address math to reach into it.

    `lm` is one contiguous byte string indexed by **linear** address. For a
    segmented target that is the load module at linear 0; for a flat target
    it is the assembled objects at their own bases, with the holes between
    them zero. Everything above (`cov`, `probe`, `atlas`) indexes it the same
    way in both cases, which is why they needed no changes for x86-32.
    """

    def __init__(self, image, layout: Layout) -> None:
        from .loaders import Image, Segment

        if isinstance(image, (bytes, bytearray)):   # pre-Image callers
            image = Image((Segment(0, bytes(image), len(image)),))
        self.image = image
        self.layout = layout
        self.lm = bytes(image.flatten())
        self.entry = image.entry

        size = layout.mem_size
        if not size:
            # Room for the image, the stack above it, and the sentinel page.
            size = _align(image.end + layout.stack_size + 0x2000, 0x1000)
        if image.end > size:
            raise ValueError(
                f"image ends at {image.end:#x}, past the {size:#x} bytes of "
                f"emulated memory (raise [target.layout] mem_size)")
        self.mem_size = size

    # ---- flat-model regions (meaningless when segmented) ------------------

    @property
    def stack_top(self) -> int:
        """Highest usable stack address. Descends toward the image."""
        return _align(self.image.end + self.layout.stack_size, 0x1000)

    @property
    def sentinel_lin(self) -> int:
        """Where a flat call's return address points: mapped, never executed."""
        return self.stack_top + 0x1000

    @property
    def dgroup_lin(self) -> int:
        return self.layout.dgroup * 16

    def real_seg(self, gseg: int) -> int:
        """Ghidra CODE segment -> real (load-base-relative) segment."""
        return gseg - self.layout.ghidra_base

    def lin(self, gseg: int, off: int) -> int:
        """Ghidra seg:off -> physical linear (== load-module offset).

        Flat targets declare `gseg = 0` with `ghidra_base = 0`, so this is
        the identity for them without a branch.
        """
        return self.real_seg(gseg) * 16 + off


def _align(value: int, to: int) -> int:
    return (value + to - 1) & ~(to - 1)


def cs_mode(target) -> int:
    """Capstone mode for this target's address model.

    Lives here because the address model is this module's job, and because
    the alternative — each of `cov`, `probe` and `atlas` deciding for itself —
    is four places to forget. Decoding 32-bit code as 16-bit does not error;
    it silently produces plausible wrong instructions, which is the worst
    available failure mode for a coverage denominator.
    """
    from capstone import CS_MODE_16, CS_MODE_32

    return CS_MODE_32 if target.layout.flat else CS_MODE_16
