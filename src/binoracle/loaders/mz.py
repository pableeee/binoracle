"""DOS MZ executable loader.

An MZ file is a header (whose size in paragraphs is at offset 8) followed by
the load module. We map the load module only; relocations are NOT applied.

That is deliberate, not lazy: the sr2pc convention maps the load module at
linear 0 and computes real segments relative to the load base, so far pointers
that would need relocation are instead handled by the same segment arithmetic
(`Target.lin`). This is sufficient for calling individual functions. If a
swept function ever chases an absolute far pointer stored in the image, that
pointer is wrong without relocation — the symptom is a fault at a nonsense
CS:IP, and the fix is implementing the relocation table here (header offsets
6/24: count and table position).
"""

from __future__ import annotations

import struct

MZ_MAGICS = (b"MZ", b"ZM")


def load_module(raw: bytes) -> bytes:
    """Strip the MZ header, returning the load module."""
    if raw[:2] not in MZ_MAGICS:
        raise ValueError(f"not an MZ executable (magic {raw[:2]!r})")
    header_paragraphs = struct.unpack_from("<H", raw, 8)[0]
    return raw[header_paragraphs * 16:]


def load_image(raw: bytes):
    """The load module as a one-segment `Image` at linear 0.

    MZ is the degenerate case of the segment-list protocol, which is the
    point: the generalization that lets LE express three objects at three
    bases costs MZ one wrapper and changes no byte it produces (B1).
    """
    from . import Image, Segment

    lm = load_module(raw)
    return Image((Segment(0, lm, len(lm), "rwx", "load-module"),))
