"""Case generator for `clip_blit_rect` (`FUN_2a21_17ee`).

The clipper every blit goes through. `block_copy` (`DS:0xa0ae`,
`FUN_3f32_198a`) and `masked_block_copy` (`DS:0xa0b6`, `FUN_3f32_1dd8`) call
it before a byte moves; 11 call sites in total. It trims a six-word rectangle
against two bitmap descriptors and answers "is there anything left to copy".

    clip_blit_rect(src: far*, dst: far*, in: near*, out: near*) -> int

far cdecl, 12 bytes of arguments, `retf`. `in` and `out` are the same pointer
at every caller — it clips in place — and that is safe: every read of the
input rectangle happens before the first store at `2a21:1892`.

What it actually does, off the disassembly
------------------------------------------
Let `sh = DS:0xad20`, the driver's pixels-per-byte shift (3 on the planar
modes). All arithmetic is 16-bit signed and every add wraps.

    wb  = w     >> sh          # sar, so negatives floor      2a21:1811
    h   = h                                                   2a21:1819
    sxb = src_x >> sh                                         2a21:1801
    sy  = src_y                                               2a21:180a
    dxb = dst_x >> sh          # sh is re-read here           2a21:184a
    dy  = dst_y                                               2a21:1850

    if src.stride  < wb + sxb: wb = src.stride  - sxb         2a21:1822
    if src.height  < h  + sy:  h  = src.height  - sy          2a21:1835
    if dy < 0:  h += dy;  sy -= dy;  dy = 0                   2a21:1854
    if dst.height  < h  + dy:  h  = dst.height  - dy          2a21:186c
    if dxb < 0: wb += dxb; sxb -= dxb; dxb = 0                2a21:1875
    if dst.stride  < wb + dxb: wb = dst.stride  - dxb         2a21:188a

    out = (wb, h, sxb, sy, dxb, dy)                           2a21:1892
    return 1 if wb > 0 and h > 0 else 0                       2a21:18b9

Two things fall out of that and explain geometry all over the renderer.
**The horizontal terms are shifted down to bytes and never shifted back**, so
a width or an X that is not a multiple of 8 loses its remainder — the source
of the `& 0xfff8` snapping in the band pass. And **the clip window
(`DS:0x7e12`…`0x7e18`) is never consulted**; callers that need it pre-clip
with `clip_rect_vertical` (`FUN_1dcb_35c4`).

What is declared, and what deliberately is not
----------------------------------------------
`DS:0xad20` is the only DGROUP location the routine touches. The bitmap
descriptor is 18 bytes (docs/sr2-video-thunks.md §2) and it reads exactly two
fields of each: `+0x02` height in rows and `+0x0e` stride in **bytes**. Width
`+0x00`, the plane size, both buffer far pointers and the type byte are never
read, so they are not declared — declaring them would invent a dependency the
binary does not have. They stay zero in the scratch descriptors.

Near pointers in a small-model 16-bit program are plain DGROUP offsets, so
the rectangle and the two descriptors are ordinary declared structs at
scratch offsets and their addresses are ordinary integer arguments. The
`SCRATCH_*` constants below are the only addresses here and they mirror the
`[struct.*] base` lines in oracle.toml; `setup()` returns them so a consumer
can see what the pointer columns meant.

The sweep
---------
Five deterministic families, then a random fill.

* **kind 0/1/2 — the band pass, built the way the game builds it.** These are
  not invented rectangles: `band_town` (`FUN_1dcb_3cca`) and `band_country`
  (`FUN_1dcb_3e66`) derive theirs from the elevation, the projected horizon
  and the scrolling hatch phase, and each issues *two* blits whose widths sum
  to a full screen. `hatch()` and `clip_v()` below are the binary's own
  arithmetic (transcribed from the port's `bands.rs`, which cites the
  addresses), so the rectangles that reach the clipper are the ones a real
  frame produces — including the degenerate `w = 0` second blit at phase 0
  and the negative `h` a horizon of 0x13 hands it. Source and destination are
  both the 320x200 page: the backdrop bank lives in video memory below the
  road window, and the band pass copies strips of it back up.
* **kind 3 — one-axis boundary grid.** The whole routine is six signed
  comparisons, so each field is walked past its own boundary against a fixed
  nominal rectangle, plus a small cross of the two negative-origin fixups
  firing together.
* **kind 4 — sprite to page.** The other callers hand it a loaded sprite as
  the source, so the two descriptors disagree about both dimensions. Sprite
  strides are `w / 8`, the way a planar sprite is laid out.
* **kind 5 — the shift is data, not a constant.** A handful of kind-3
  rectangles replayed at `DS:0xad20` in 0..4. The planar driver installs 3
  and the port hardcodes `>> 3`; these rows record what the binary does at
  the other pixel densities its own driver can install, and a port that only
  implements the planar modes should skip them rather than treat them as a
  divergence. Shifts stay under 8 because an 8086 does not mask the count and
  a 186+ masks it to 5 bits — that difference is the emulator's, not the
  game's, and there is no reason to sweep into it.
* the random fill (kind 4) is drawn only after the deterministic set, so
  `-n` smaller than the fixed families still emits all of them.

The deterministic set is **549 cases after dedup and reaches 18/18 blocks and
92/92 instructions**, so `-n 549` emits exactly it and the seed does not
matter; anything larger is fuzz on top. Nothing here is unreached, so there
is no unreached branch to excuse.

Negative widths, heights and origins are all in range on purpose: a sprite
walking off the left edge of the screen arrives here with `dst_x < 0`, and
the country band's `h = horizon - 0x1e` is genuinely negative near the top of
the clamp.
"""

# Scratch layout — DGROUP offsets, matching [struct.rect] / [struct.src_desc]
# / [struct.dst_desc] in oracle.toml.
SCRATCH_RECT = 0xC100
SCRATCH_SRC = 0xC120
SCRATCH_DST = 0xC140
DGROUP = 0x3E08          # [target.layout] dgroup — the descriptors' segment

# The planar page every band blit runs against.
PAGE_W, PAGE_H, PAGE_STRIDE = 320, 200, 40
SHIFT = 3                # DS:0xad20 on EGA/VGA
BANK_TOP = 0x66          # first page row of the backdrop bank
WIN_Y0, WIN_Y1 = 0x12, 0x65      # the road window, DS:0x7e14 / DS:0x7e16


def s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v >= 0x8000 else v


def hatch(steer, k):
    """`FUN_1dcb_3cca`'s scrolling phase: the pair always sums to a screen."""
    m = s16(s16(s16(steer * k) % PAGE_W) & 0xFFF8)
    return (s16(PAGE_W - m), m) if steer > 0 else (m, s16(PAGE_W - m))


def clip_v(r):
    """`clip_rect_vertical` (`FUN_1dcb_35c4`), which runs before the clipper."""
    w, h, sx, sy, dx, dy = r
    if dy < WIN_Y0:
        h = s16(h + dy - WIN_Y0)
        sy = s16(sy + WIN_Y0 - dy)
        dy = WIN_Y0
    if WIN_Y1 < s16(h + dy):
        h = s16(WIN_Y1 - dy)
    return (w, h, sx, sy, dx, dy)


def _case(kind, rect, src, dst, shift=SHIFT):
    w, h, sx, sy, dx, dy = rect
    return {
        "kind": kind, "ad20": shift,
        "src_h": src[0], "src_stride": src[1],
        "dst_h": dst[0], "dst_stride": dst[1],
        "w": w, "h": h, "src_x": sx, "src_y": sy, "dst_x": dx, "dst_y": dy,
        "src_off": SCRATCH_SRC, "src_seg": DGROUP,
        "dst_off": SCRATCH_DST, "dst_seg": DGROUP,
        "rect_in": SCRATCH_RECT, "rect_out": SCRATCH_RECT,
    }


PAGE = (PAGE_H, PAGE_STRIDE)

# Elevation rises the town band survives its own clamp with, and the steer
# values that put the hatch phase on interesting 8-pixel cells (0 gives the
# degenerate zero-width second blit; 156*2 % 320 = 312 is the last one).
RISES = (-40, -16, -8, -4, -1, 0, 1, 4, 8)
STEERS = (0, 1, 4, 39, 76, 80, 156, -1, -4, -76, -156)
# Post-clamp horizons: `1dcb:3ebc` folds <=0x12 and >=0x52 onto 0x52.
HORIZONS = (0x13, 0x14, 0x1e, 0x1f, 0x2a, 0x40, 0x51, 0x52)

# kind 3: one nominal rectangle, one axis walked past its boundary at a time.
NOMINAL = (64, 32, 64, 100, 64, 32)
AXIS_VALUES = (
    (0, (-2560, -320, -8, -1, 0, 1, 7, 8, 64, 312, 320, 328, 640, 2560)),  # w
    (1, (-50, -5, -1, 0, 1, 50, 168, 199, 200, 201, 260)),                 # h
    (2, (-320, -8, -1, 0, 1, 7, 8, 152, 312, 320, 328)),                   # src_x
    (3, (-200, -64, -1, 0, 1, 100, 168, 199, 200, 201, 260)),              # src_y
    (4, (-2560, -320, -128, -8, -1, 0, 1, 7, 8, 312, 320, 328)),           # dst_x
    (5, (-260, -200, -64, -1, 0, 1, 100, 168, 199, 200, 201)),             # dst_y
)

# Planar sprite shapes: (pixel width, rows). Stride is width / 8.
SPRITES = ((8, 8), (16, 16), (32, 24), (64, 48), (120, 90), (160, 100),
           (320, 200), (8, 200), (320, 8))


def setup(mem):
    """Addresses behind the pointer arguments, for whoever reads the fixture."""
    return {"rect": SCRATCH_RECT, "src_desc": SCRATCH_SRC,
            "dst_desc": SCRATCH_DST, "dgroup": DGROUP,
            "page": {"w": PAGE_W, "h": PAGE_H, "stride": PAGE_STRIDE},
            "shift": SHIFT}


def _band_rects():
    """Every rectangle a frame of the band pass hands the clipper."""
    for rise in RISES:
        for steer in STEERS:
            src_y = 0x6E - rise
            h = min(0xC7 - src_y, 0x53)
            first, second = hatch(steer, 2)
            r = clip_v((first, h, 0, src_y, second, WIN_Y0))
            yield 0, r
            yield 0, (second, r[1], first, r[3], 0, r[5])

    for horizon in HORIZONS:
        for steer in STEERS:
            sky0, sky1 = hatch(steer, 2)
            h, src_y = s16(horizon - 0x1E), s16(0xB8 - horizon)
            yield 1, (sky0, h, 0, src_y, sky1, WIN_Y0)
            yield 1, (sky1, h, sky0, src_y, 0, WIN_Y0)
            g0, g1 = hatch(steer, 4)
            r = clip_v((g0, 0x14, 0, 0xA3, g1, s16(horizon - 0xC)))
            yield 1, r
            yield 1, (g1, r[1], g0, r[3], 0, r[5])

    # The travel leg: fixed rows, full width, no hatch at all.
    yield 2, (PAGE_W, 0x1D, 0, BANK_TOP, 0, WIN_Y0)
    yield 2, clip_v((PAGE_W, 0x10, 0, 0xA3, 0, 0x2F))


def _boundary_rects():
    for axis, values in AXIS_VALUES:
        for v in values:
            r = list(NOMINAL)
            r[axis] = v
            yield tuple(r)
    # Both negative-origin fixups firing at once, which no single-axis walk
    # reaches: the width and the height are each rewritten twice.
    for dx in (-8, -64, -320, -328):
        for dy in (-1, -32, -200, -260):
            for w, h in ((320, 200), (64, 32), (8, 1), (2560, 260)):
                yield (w, h, 0, 0, dx, dy)


def _deterministic():
    """The fixed families, deduplicated.

    The band families collide heavily on purpose — several steer values land
    on the same 8-pixel hatch cell, and a rise below the clamp produces the
    same strip as the clamp itself — so identical rectangles are dropped
    rather than emitted five times. The set is a fact about the function; a
    repeated row is not more evidence.
    """
    seen, out = set(), []
    for kind, r in _band_rects():
        out.append(_case(kind, r, PAGE, PAGE))
    boundary = list(_boundary_rects())
    for r in boundary:
        out.append(_case(3, r, PAGE, PAGE))
    for sw, sh in SPRITES:
        src = (sh, sw // 8)
        for r in (
            (sw, sh, 0, 0, 0, 0),                  # whole sprite, top-left
            (sw, sh, 0, 0, PAGE_W - sw, PAGE_H - sh),   # bottom-right corner
            (sw, sh, 0, 0, -sw // 2, -sh // 2),    # half off the top-left
            (sw, sh, 0, 0, PAGE_W - sw // 2, PAGE_H - sh // 2),  # half off b-r
            (sw // 2, sh // 2, sw // 2, sh // 2, 0, 0),          # sub-rect
            (sw * 2, sh * 2, 0, 0, 0, 0),          # asks for more than exists
        ):
            out.append(_case(4, r, src, PAGE))
    for shift in (0, 1, 2, 4):
        for r in boundary[::11]:
            out.append(_case(5, r, PAGE, PAGE, shift=shift))
    for c in out:
        key = tuple(sorted(c.items()))
        if key not in seen:
            seen.add(key)
            yield c


def cases(rng, n):
    emitted = 0
    for c in _deterministic():
        yield c
        emitted += 1

    # Random fill: sprite-to-page with everything loose, inside the ranges a
    # 320x200 renderer can actually produce.
    while emitted < n:
        sw, sh = rng.choice(SPRITES)
        src = (sh, sw // 8)
        yield _case(4, (
            rng.randint(-16, sw + 16) & ~rng.choice((0, 0, 0, 7)),
            rng.randint(-8, sh + 8),
            rng.randint(-16, sw + 16),
            rng.randint(-8, sh + 8),
            rng.randint(-PAGE_W, PAGE_W),
            rng.randint(-PAGE_H, PAGE_H),
        ), src, PAGE)
        emitted += 1


def normalize(case):
    """Shrink mutates one field at a time; the pointers must survive it."""
    case["src_off"], case["src_seg"] = SCRATCH_SRC, DGROUP
    case["dst_off"], case["dst_seg"] = SCRATCH_DST, DGROUP
    case["rect_in"] = case["rect_out"] = SCRATCH_RECT
    case["ad20"] &= 7        # see the kind-5 note: never sweep into masking
    return case


def apply(mem, case):
    mem.set("ad20", case["ad20"])
    mem.set("src_desc.height", case["src_h"])
    mem.set("src_desc.stride", case["src_stride"])
    mem.set("dst_desc.height", case["dst_h"])
    mem.set("dst_desc.stride", case["dst_stride"])
    for f in ("w", "h", "src_x", "src_y", "dst_x", "dst_y"):
        mem.set(f"rect.{f}", case[f])
