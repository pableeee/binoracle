"""LE (Linear Executable) loader — DOS/4GW, DOS32A, Watcom-linked 32-bit DOS.

An LE file is an MZ stub followed by an LE header at `e_lfanew`. Unlike MZ
there is no single load module: the image is a set of *objects*, each with its
own preferred base address, assembled from fixed-size pages that the file
stores in one blob, plus a relocation ("fixup") section that has to be applied
before anything is executable.

Three things trip up a naive reader, all of them load-bearing:

* **The object page map stores a 24-bit page number big-endian**, in a
  little-endian file — two bytes high word, then one byte low, then flags.
  Reading it as a `u32` yields nonsense.
* **`vsize` routinely exceeds the stored pages.** The tail is BSS. A loader
  that sizes an object by its page count silently drops it, and the first
  write to an uninitialized global lands outside the image.
* **Fixup source offsets may be negative or run past the page end**, because
  a relocation can straddle a page boundary. Resolving them against absolute
  addresses in the assembled image handles both cases for free; resolving
  them per-page does not.

Only *internal* fixups (target type 0) can be applied here, which is what a
statically linked DOS/4GW binary has. Anything else — imports, 16:16 and
16:32 far pointers whose selectors only exist under a real extender — is
counted by reason and reported on `Image.unapplied` rather than dropped (B8).
"""

from __future__ import annotations

import struct

PAGE_MAP_ENTRY = 4
OBJECT_ENTRY = 24

#: Fixup source types (low nibble of the source byte).
SRC_BYTE = 0x00
SRC_SEL16 = 0x02
SRC_PTR1616 = 0x03
SRC_OFF16 = 0x05
SRC_PTR1632 = 0x06
SRC_OFF32 = 0x07
SRC_SELFREL32 = 0x08

_SRC_NAMES = {
    SRC_BYTE: "8-bit", SRC_SEL16: "16-bit selector",
    SRC_PTR1616: "16:16 far pointer", SRC_OFF16: "16-bit offset",
    SRC_PTR1632: "16:32 far pointer", SRC_OFF32: "32-bit offset",
    SRC_SELFREL32: "32-bit self-relative",
}


class LEError(ValueError):
    pass


def _u32(b: bytes, off: int) -> int:
    return struct.unpack_from("<I", b, off)[0]


def _u16(b: bytes, off: int) -> int:
    return struct.unpack_from("<H", b, off)[0]


def load_image(raw: bytes):
    from . import Image, Segment

    if raw[:2] not in (b"MZ", b"ZM"):
        raise LEError(f"not an MZ container (magic {raw[:2]!r})")
    base = _u32(raw, 0x3C)
    if raw[base:base + 2] != b"LE":
        raise LEError(f"no LE header at e_lfanew {base:#x} "
                      f"(found {raw[base:base + 2]!r}; LX is a different format)")

    h = lambda off: _u32(raw, base + off)  # noqa: E731
    n_pages = h(0x14)
    entry_obj, entry_off = h(0x18), h(0x1C)
    page_size = h(0x28)
    last_page_size = h(0x2C)
    objtab = base + h(0x40)
    n_objects = h(0x44)
    pagemap = base + h(0x48)
    fixup_pagetab = base + h(0x68)
    fixup_rectab = base + h(0x6C)
    data_pages = h(0x80)

    if page_size == 0 or page_size & (page_size - 1):
        raise LEError(f"implausible page size {page_size:#x}")

    # ---- objects ----------------------------------------------------------
    objects = []
    for i in range(n_objects):
        vsize, obase, flags, first_page, npages, _ = struct.unpack_from(
            "<6I", raw, objtab + i * OBJECT_ENTRY)
        objects.append((vsize, obase, flags, first_page, npages))

    # ---- pages ------------------------------------------------------------
    def page_bytes(page_no: int) -> bytes:
        """Page numbers are 1-based; the last page is short."""
        e = pagemap + (page_no - 1) * PAGE_MAP_ENTRY
        # 24-bit big-endian page number, then a flags byte.
        idx = (raw[e] << 16) | (raw[e + 1] << 8) | raw[e + 2]
        if idx == 0:
            idx = page_no
        size = last_page_size if (idx == n_pages and last_page_size) else page_size
        off = data_pages + (idx - 1) * page_size
        return raw[off:off + size]

    segs: list[list] = []          # [base, bytearray, vsize, perms, name]
    for i, (vsize, obase, flags, first_page, npages) in enumerate(objects):
        body = bytearray()
        for p in range(npages):
            body += page_bytes(first_page + p)
        perms = ("r" if flags & 0x1 else "") + ("w" if flags & 0x2 else "") + \
                ("x" if flags & 0x4 else "")
        segs.append([obase, body, max(vsize, len(body)), perms or "r",
                     f"obj{i + 1}"])

    obj_base = {i + 1: segs[i][0] for i in range(n_objects)}

    # ---- fixups -----------------------------------------------------------
    # Written into a flat view so a relocation straddling a page boundary --
    # or starting before one, at a negative source offset -- lands correctly
    # without special-casing either.
    end = max(b + max(vs, len(d)) for b, d, vs, _p, _n in segs)
    flat = bytearray(end)
    for b, d, _vs, _p, _n in segs:
        flat[b:b + len(d)] = d

    unapplied: dict[str, int] = {}
    applied = 0

    def skip(reason: str) -> None:
        unapplied[reason] = unapplied.get(reason, 0) + 1

    if fixup_pagetab > base and n_pages:
        page_of_object = {}
        for i, (_vs, _ob, _fl, first_page, npages) in enumerate(objects):
            for p in range(npages):
                page_of_object[first_page + p] = (i + 1, p)

        for page_no in range(1, n_pages + 1):
            start = _u32(raw, fixup_pagetab + (page_no - 1) * 4)
            stop = _u32(raw, fixup_pagetab + page_no * 4)
            if stop <= start:
                continue
            where = page_of_object.get(page_no)
            if where is None:
                skip("fixup for a page belonging to no object")
                continue
            objnum, page_in_obj = where
            page_base = obj_base[objnum] + page_in_obj * page_size

            pos = fixup_rectab + start
            limit = fixup_rectab + stop
            while pos < limit:
                src = raw[pos]
                flags = raw[pos + 1]
                pos += 2
                src_type = src & 0x0F
                if src & 0x20:                      # source list
                    count = raw[pos]
                    pos += 1
                    srcoffs = [struct.unpack_from("<h", raw, pos + 2 * k)[0]
                               for k in range(count)]
                    pos += 2 * count
                else:
                    srcoffs = [struct.unpack_from("<h", raw, pos)[0]]
                    pos += 2

                target_kind = flags & 0x03
                if target_kind != 0:                # not an internal reference
                    # Consume the record so parsing stays in sync, then count.
                    pos += 2 if flags & 0x40 else 1
                    if not flags & 0x80:
                        pos += 4 if flags & 0x10 else 2
                    if flags & 0x04:
                        pos += 4 if flags & 0x20 else 2
                    skip("import fixup (no extender/DLL resolution)")
                    continue

                tgt_obj = _u16(raw, pos) if flags & 0x40 else raw[pos]
                pos += 2 if flags & 0x40 else 1
                if src_type == SRC_SEL16:
                    tgt_off = 0                     # selector-only, no offset
                elif flags & 0x10:
                    tgt_off = _u32(raw, pos)
                    pos += 4
                else:
                    tgt_off = _u16(raw, pos)
                    pos += 2
                additive = 0
                if flags & 0x04:
                    additive = _u32(raw, pos) if flags & 0x20 else _u16(raw, pos)
                    pos += 4 if flags & 0x20 else 2

                if tgt_obj not in obj_base:
                    skip(f"internal fixup to unknown object {tgt_obj}")
                    continue
                value = obj_base[tgt_obj] + tgt_off + additive

                for srcoff in srcoffs:
                    at = page_base + srcoff
                    if src_type == SRC_OFF32:
                        if 0 <= at <= end - 4:
                            struct.pack_into("<I", flat, at, value & 0xFFFFFFFF)
                            applied += 1
                        else:
                            skip("fixup outside the image")
                    elif src_type == SRC_SELFREL32:
                        if 0 <= at <= end - 4:
                            struct.pack_into("<i", flat, at,
                                             _signed32(value - (at + 4)))
                            applied += 1
                        else:
                            skip("fixup outside the image")
                    elif src_type == SRC_OFF16:
                        if 0 <= at <= end - 2:
                            struct.pack_into("<H", flat, at, value & 0xFFFF)
                            applied += 1
                        else:
                            skip("fixup outside the image")
                    else:
                        # 16:16 / 16:32 far pointers need a selector that only
                        # exists under a real extender; a byte fixup needs a
                        # frame we do not model. Neither can be faked.
                        skip(f"{_SRC_NAMES.get(src_type, hex(src_type))} fixup")

    segments = tuple(
        Segment(base=b, data=bytes(flat[b:b + len(d)]), vsize=vs,
                perms=p, name=nm)
        for b, d, vs, p, nm in segs
    )
    entry = None
    if 1 <= entry_obj <= n_objects:
        entry = obj_base[entry_obj] + entry_off

    return Image(segments=segments, entry=entry,
                 unapplied=unapplied or None, applied=applied)


def _signed32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v
