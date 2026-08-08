"""Case generator for `load_lib_sprite` (`FUN_2a21_6b04`).

The whole of it, off the disassembly — 38 instructions, three calls, no
globals of its own::

    load_lib_sprite(id, pool):
        sprite_dims(id, &w, &h, &flags)          # 2a21:6ac6
        bmp = alloc_bitmap(w, h, flags, pool)    # 2a21:9a68, far
        decode_lib_sprite(id, bmp)               # 2a21:683a
        return bmp                               # far pointer in DX:AX

so the routine itself is argument shuffling and every behaviour a sweep can
observe belongs to those three. The atlas is right that it reads and writes no
DGROUP word; it is also why oracling it means oracling the LIB load path.

The runtime sprite directory
----------------------------
`sprite_dims` indexes a table of **0x22-byte runtime records** at
`[DS:0x86e2]:index*0x22`; `DS:0x86e2` holds `0x3726` in the image, the same
segment as the cruise course arrays. The three archives' 299 records run to
0x2794 and the arrays start at 0x27b6, so the two fit in one segment with
34 bytes to spare — which is why the sprite buffers this sweep installs have
to go somewhere else entirely.

`load_lib_directory` (`FUN_2a21_6432`) fills it by seeking to file offset
**2** and reading 0x1c bytes per record — two bytes past where
`sr2-data/src/lib_archive.rs` starts each record. That shift is the whole
reason the runtime layout looks unfamiliar, and it is what puts the
compressed size inside the record instead of on the next one:

    runtime +0x00 w        file +0x02      (lib_archive: `w`)
            +0x02 h             +0x04      (`h`)
            +0x04 bpp           +0x06      never read at runtime
            +0x05 masked        +0x07      (`masked`) -> alloc_bitmap flags
            +0x06 dict[16]      +0x08      (`dict`)
            +0x16 file off      +0x18      (`off`) never read after load
            +0x1a csize    next file +0x00 (`prev_size` of record i+1)
            +0x1c plane mask    -- runtime only, 0xff = no override
            +0x1e data far ptr  -- runtime only, null until resident

`FUN_2a21_629a` maps a resource id to that index: `id >= 0x7d0 -> id - 0x6f8`
(LIB3, so LIB3 #0 is index 216), `id >= 0x3e8 -> id - 0x3e4` (LIB2), else
`id - 1` (LIB1) — all three archives share one table, which is why the port's
`0x7d0 + index` convention exists at all. Signed comparisons.

Allocation (`alloc_bitmap`, 2a21:9a68)
--------------------------------------
    plane = (((w - 1) >> DS:0xad20) + 1) * h        # ad20 = pixels-per-byte
    size  = 0x14 + plane * (DS:0xad1e + (flags != 0))   # unless flags & 2,
                                                        # which drops the 4
`pool == -1` bump-allocates from the static arena — far base at `DS:0x9e6c`,
cursor at `DS:0x79e0` — and the returned far pointer is the 18-byte bitmap
descriptor (`clip_blit_rect` reads height `+0x02` and stride `+0x0e` out of
the same shape), with the pixel planes starting at `+0x12`.

What the cases install, and why the sweep is possible at all
------------------------------------------------------------
`decode_lib_sprite` calls `ensure_resident` (`FUN_2a21_652a`), which returns
1 immediately when the record's `+0x1e` far pointer is already non-null
(`2a21:6557`). **Preloading the compressed stream is therefore the whole
trick**: it takes the DOS file read out of the path, and no other step needs
the operating system. Each case writes one record, one stream, and the four
driver/arena words:

* `w`, `h`, `masked` and a 16-byte dictionary of its own choosing;
* a dictionary-RLE stream synthesised to inflate to exactly the allocation's
  pixel capacity under the SR2 grammar (`lib_archive::decode_stream`) —
  synthetic and not a byte of shipped art, so the fixture stays free of game
  data (B3). It travels in the fixture as the `csize` and `body` columns, so
  a consumer can rebuild the input without this file;
* `plane_count = 4` and `ad20 = 3`, the planar EGA driver's constants (both
  zero in the image; the driver installs them at init, so a sweep that left
  them alone would size every bitmap at 0x14 bytes);
* the arena parked at a fixed scratch offset with the cursor zeroed, so the
  descriptor lands at the same address on every case and `arena_cur` reads
  back as the allocation size.

Deliberately NOT swept
----------------------
* **`pool != -1`.** Any other selector goes to `heap_pool_alloc`
  (`FUN_2a21_99d2`) against the pools at `DS:0xa31e` / `DS:0xa7d8`, which are
  live linked-list heaps with no state in the image. Nothing in the port has
  a heap pool at all, so the pointer it would return is not a fact worth
  fabricating a heap for.
* **A plane mask other than 0xff** at record `+0x1c`. It gates two `out`
  instructions to the graphics controller (`2a21:692a`, `2a21:6a93`);
  writing VGA ports under Unicorn is not observation, it is an unhandled
  instruction.
* **`DS:0xad1c` other than 0.** It selects the video driver: -2 and -6 route
  the decode to two other far decoders (`26b3:000c` is the planar one the
  default path uses). Only the planar path is ported.
* **`bpp` (record +0x04).** Nothing in this path reads it; the runtime picks
  its packing from the driver, not the record. Declaring it as an input would
  invent a dependency.
* **Widths that are not a multiple of 8.** `alloc_bitmap` rounds with
  `(w-1)>>3 + 1` and it would be tempting to sweep the remainder, but all 299
  records in LIB1/LIB2/LIB3 have `w % 8 == 0`, so a width of 12 is a state the
  game cannot present and the rounding is unreachable code in practice.
* **Anything but `pool = -1` reaching the arena empty.** The cursor is zeroed
  per case, so the sweep never observes a second allocation following the
  first. That is a property of the arena, not of this routine.

The port has no callable equivalent
-----------------------------------
`sr2-data::LibArchive::parse_as` covers the *decode* half only, from file
bytes rather than from a resident record, and there is no port counterpart at
all for the record lookup, the pool selector or the bitmap descriptor. So
these rows are a fixture for `decode_stream` plus a specification of the two
pieces of arithmetic (the index map and the allocation size) that the port
currently keeps in comments.
"""

import random

# Dictionary-RLE run tables, DS:0x4b72 / DS:0x4b82 (mirrored in the port's
# lib_archive.rs). A dictionary byte expands to RUN_COUNTS[i] copies of
# RUN_VALUES[i].
RUN_COUNTS = (1, 1, 2, 3, 4, 2, 3, 5, 6, 6, 4, 7, 7, 5, 8, 8)
RUN_VALUES = (0x00, 0xFF, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0x00,
              0xFF, 0x00, 0xFF, 0xFF, 0x00, 0xFF, 0xFF, 0x00)

# Sixteen escape bytes, chosen away from the literals below and from the
# 0x00/0xFF run escapes, so every token in a stream is unambiguous.
DICT = tuple(range(0x01, 0x11))
LITERALS = tuple(range(0x21, 0x41))

# The scratch segment and the two offsets in it, mirroring `[region.scratch]`
# and `[struct.bmp] base` in oracle.toml. The segment has to be spelled here
# because it goes *into* the state: the record's data pointer and the arena
# base are far pointers the cases install. It cannot be the directory's own
# segment — the record table runs to 0x2794 at the last LIB3 index, the course
# arrays start at 0x27b6, and everything above them aliases DGROUP.
SCRATCH_SEG = 0x5000
STREAM_OFF = 0x0000     # the resident compressed buffer
ARENA_OFF = 0x0100      # the bump arena the bitmap is cut from
REC_STRIDE = 0x22
BODY_CAP = 24           # fixture column width for the token body

# (w, h) pairs: widths are whole bytes at the driver's 8-pixels-per-byte, and
# w*h/2 has to fit the declared pixel window ([struct.bmp] px, 96 bytes).
SHAPES = ((8, 1), (8, 4), (8, 12), (16, 1), (16, 3), (16, 8), (16, 12))
# Resource ids, paired one-to-one with SHAPES: two into each archive plus the
# LIB3 backdrop id the band pass uses, so all three branches of the index map
# fire and each row carries a different sprite. The record is installed at the
# index the generator's own copy of `FUN_2a21_629a` computes, so an id the
# binary maps elsewhere reads an all-zero record and returns a 0x0 bitmap —
# that is how these rows pin the map.
#
# The branch *boundaries* (0x3e7, 0x7cf) are not swept: their indices are 998
# and 2003, and a record that far into the table would land on top of the
# course arrays at 0x27b6. Real LIB1/LIB2 ids never get near them.
IDS = (1, 3, 0x3E8, 0x3EA, 0x7D0, 0x7D3, 0x807)
FLAGS = (0, 1, 2)       # record +0x05: opaque / masked / mask-only


def _index(rid):
    """`FUN_2a21_629a`: resource id -> runtime record index."""
    if rid >= 0x7D0:
        return rid - 0x6F8
    if rid >= 0x3E8:
        return rid - 0x3E4
    return rid - 1


def _decoded(w, h, flags):
    """How many bytes the stream must inflate to, per the allocation.

    Four planes for an ordinary or masked record — `w*h/2`, the port's
    `size_of_mode` — and **one** for a mask-only one, which is a hypothesis
    rather than a reading: `alloc_bitmap` gives `flags & 2` a single plane, so
    four planes' worth of tokens would run off the end of the buffer, and the
    game plainly does not corrupt its heap every time it loads LIB2 #112 (the
    only shipped record carrying the value; 71 are 0 and 227 are 1).
    """
    plane = ((w - 1) // 8 + 1) * h
    return plane if flags & 2 else plane * 4


def _body(out_len):
    """A dictionary-RLE token body that inflates to exactly `out_len` bytes.

    Drawn from a fixed-seed generator, not the sweep's shared rng: it is a
    per-shape constant (B2), and `cases()` and `apply()` must agree on it byte
    for byte — the fixture carries the body as an input column, and `csize` is
    the length of the stream that actually ran.

    All three token kinds appear in every body long enough to hold them. Long
    stretches go out as `0x00`/`0xff` run escapes so the body stays inside
    `BODY_CAP`; the decoder has no output limit — it stops when the *source*
    is exhausted — so a body that inflates to one byte too many writes one
    byte past the bitmap.
    """
    rng = random.Random(0x11B + out_len)
    body, left = [], out_len
    while left:
        if left > 16:                                     # 0x00/0xff run
            n = min(left, 0x20)
            body += [rng.choice((0x00, 0xFF)), n - 1]
            left -= n
            continue
        fits = [i for i in range(16) if RUN_COUNTS[i] <= left]
        pick = rng.randrange(3)
        if pick == 0 and fits:                            # dictionary run
            i = rng.choice(fits)
            body.append(DICT[i])
            left -= RUN_COUNTS[i]
        elif pick == 1 and left >= 2:                     # short run escape
            n = rng.randint(2, left)
            body += [rng.choice((0x00, 0xFF)), n - 1]
            left -= n
        else:                                             # literal
            body.append(rng.choice(LITERALS))
            left -= 1
    if len(body) > BODY_CAP:
        raise ValueError(f"body of {len(body)} exceeds the fixture column")
    return bytes(body)


def cases(rng, n):
    """Seven (id, shape) pairs crossed with the three flag values. `n` bounds
    it; the seed is unused — every input here is a fact about the format
    rather than a draw."""
    seen = 0
    for rid, (w, h) in zip(IDS, SHAPES):
        for flags in FLAGS:
            if seen >= n:
                return
            seen += 1
            body = _body(_decoded(w, h, flags))
            yield {"id": rid, "pool": -1, "w": w, "h": h,
                   "masked": flags, "csize": len(body) + 1,
                   "body": list(body) + [0] * (BODY_CAP - len(body))}


def normalize(case):
    if case["id"] not in IDS:
        case["id"] = IDS[case["id"] % len(IDS)]
    case["pool"] = -1
    case["w"], case["h"] = SHAPES[IDS.index(case["id"])]
    case["masked"] %= 3
    body = _body(_decoded(case["w"], case["h"], case["masked"]))
    case["csize"] = len(body) + 1
    case["body"] = list(body) + [0] * (BODY_CAP - len(body))
    return case


def apply(mem, case):
    w, h, flags = case["w"], case["h"], case["masked"]
    lib = mem.region("libdir")

    # The resident buffer exactly as `ensure_resident` leaves it: the 0xbc
    # frame it checks at 2a21:66b0, the token body, then the spare byte of the
    # csize+1 it allocates.
    body = bytes(case["body"][:case["csize"] - 1])
    mem.region("scratch").write_words(
        STREAM_OFF, _words(bytes([0xBC]) + body + bytes([0xBC])))

    rec = [0] * (REC_STRIDE // 2)
    rec[0] = w
    rec[1] = h
    rec[2] = 0x04 | (flags << 8)          # +0x04 bpp, +0x05 masked
    for i in range(8):                    # +0x06 dict[16]
        rec[3 + i] = DICT[2 * i] | (DICT[2 * i + 1] << 8)
    rec[0x1A // 2] = case["csize"]        # +0x1a compressed size
    rec[0x1C // 2] = 0x00FF               # +0x1c plane mask: none
    rec[0x1E // 2] = STREAM_OFF           # +0x1e data far pointer
    rec[0x20 // 2] = SCRATCH_SEG
    lib.write_words(_index(case["id"]) * REC_STRIDE, rec)

    mem.set("arena_base_off", ARENA_OFF)
    mem.set("arena_base_seg", SCRATCH_SEG)
    mem.set("arena_cur", 0)
    mem.set("plane_count", 4)             # EGA/VGA bit planes
    mem.set("ad20", 3)                    # 8 pixels per byte
    mem.set("ad1c", 0)                    # planar driver


def _words(raw):
    raw = raw + b"\0" * (len(raw) % 2)
    return [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw), 2)]
