"""Loaders turn an on-disk binary into an `Image`: where its pieces go.

A loader answers one question — *what bytes end up at what linear address?* —
and nothing else. It does not map memory, know the architecture, or decide
where the stack lives.

The v1 protocol returned raw `bytes` to place at linear 0, which is exactly
right for MZ (header, then one load module) and cannot express a container
whose pieces load at separate addresses with zero-fill tails and relocations.
Every modern container has them; see gaps.md G2.

What did *not* need to change is the memory model above this seam. Linear
addresses are absolute, so a flat 32-bit target's linear address *is* its
address — `Target` still materializes one contiguous byte image indexed by
linear address, and `cov` / `probe` / `atlas` keep working unmodified. The
gap was in expressing placement, not in representing memory.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Segment:
    """One piece of a loaded binary.

    `vsize` may exceed `len(data)`: the difference is zero-fill the container
    declares but does not store (BSS). Loaders must set it rather than
    truncating, or the first write past the file-backed part lands outside
    the image.
    """
    base: int
    data: bytes
    vsize: int = 0
    perms: str = "rwx"
    name: str = ""

    @property
    def size(self) -> int:
        return max(self.vsize, len(self.data))

    @property
    def end(self) -> int:
        return self.base + self.size


@dataclass(frozen=True)
class Image:
    segments: tuple[Segment, ...]
    entry: int | None = None
    #: Fixups the loader understood but could not apply, by reason. Counted
    #: and surfaced rather than dropped (B8) — a silently unrelocated pointer
    #: shows up much later as a fault at a nonsense address.
    unapplied: dict[str, int] | None = None
    #: How many relocations were applied, so the two numbers can be compared.
    #: A container with zero of both is either statically bound or misparsed,
    #: and those look identical from above unless the count is reported.
    applied: int = 0

    @property
    def end(self) -> int:
        return max((s.end for s in self.segments), default=0)

    def flatten(self) -> bytearray:
        """One contiguous image indexed by linear address."""
        buf = bytearray(self.end)
        for s in self.segments:
            buf[s.base:s.base + len(s.data)] = s.data
        return buf


def load(kind: str, path: Path) -> Image:
    raw = Path(path).read_bytes()
    if kind == "mz":
        from . import mz
        return mz.load_image(raw)
    if kind == "le":
        from . import le
        return le.load_image(raw)
    if kind == "flat":
        return Image((Segment(0, raw, len(raw), "rwx", "flat"),))
    raise ValueError(f"unknown loader {kind!r} (have: mz, le, flat)")
