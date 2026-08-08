"""Case generator for `screen_roll` (`FUN_1dcb_0379`).

Mode 8's screen-space rotation about a pivot, in Q8 fixed point — the only
rotation anywhere in the renderer (`docs/sr2-symbols.md`: "Nothing in the main
renderer does this"). Eleven callers, among them `alloc_rotated_bitmap`
(`1dcb:bb22`), which spins a source bitmap's three free corners through it to
size the rotated bounding box, and the video-slot-19 point plotter behind
`mode8_mirror_sky_dots` (`1dcb:85a0`), which rolls every sky dot when
`DS:0x9e70 != 0`.

**Near** cdecl — it ends in `ret`, not `retf`, and its first argument is at
`[bp+4]` rather than `[bp+6]`, which is what distinguishes it from every other
declared function in the `1dcb` chunk. Four arguments, no return value:

    screen_roll(x, y, int *out_x, int *out_y)

Argument order is read off a call site, not off the push order alone:
`1dcb:bb8a` pushes `&dst_y`, `&dst_x`, `y`, `x` in that order and the callee
reads `[bp+4]` as the value it subtracts `DS:0xa7a8` (the pivot **x**) from.

What the listing does, in order:

    dx = x - a7a8                             # 1dcb:037f  pivot x
    dy = y - a7cc                             # 1dcb:0391  pivot y
    *out_x = a7a8 + ((dx*ba90) >> 8) + ((dy*a540) >> 8)     # 1dcb:03a7
    *out_y = a7cc + ((dy*ba90) >> 8) + ((-dx*a540) >> 8)    # 1dcb:03c8

`DS:0xa540` is `sin(a)·256` and `DS:0xba90` is `sin(a+90)·256` — that pairing
is not inferred, it is written literally at `1dcb:bb52`/`1dcb:bb5f`, where
`alloc_rotated_bitmap` installs `sin_deg_q8(a)` and `sin_deg_q8(a+90)` into
exactly those two words (and saves the previous pair to `DS:0x9708`/`0x970e`).
So the two coefficient words are a `(sin, cos)` pair, and the whole routine is
the standard 2x2 rotation with the pivot translated out and back.

Three details of the fixed-point arithmetic are the reason this fixture
exists at all, and each is a place a Rust port written from the formula rather
than from the listing goes wrong:

* **`imul` is 16x16 -> 32.** `imul word ptr [0xba90]` puts the full signed
  32-bit product in `DX:AX`; nothing is truncated at 16 bits before the shift.
* **`>> 8` is `xchg al, ah` / `xchg ah, dl`.** That pair takes bits 8..23 of
  `DX:AX` into `AX` — an *arithmetic* shift of the 32-bit product, so a
  negative product floors toward minus infinity. A port that writes
  `(dx * cos) / 256` in `i32` truncates toward zero instead and is off by one
  on every negative term whose low 8 bits are not zero. Half the fixed grid
  exists to make that visible.
* **The accumulation is 16-bit and wraps.** `cx` is a word: the two shifted
  terms and the pivot add-back are all `add cx, …`, so a large enough
  coordinate wraps silently rather than saturating.

The routine is **straight-line — one basic block, 35 instructions, no
branch of any kind.** There is no gate to sweep on either side of and no arm
that can go unreached; coverage here is a formality, and the whole of the
sweep's value is in the arithmetic.

## What is declared, and what is not

Four DGROUP words: the coefficient pair `DS:0xa540` / `DS:0xba90` and the
pivot `DS:0xa7a8` / `DS:0xa7cc`. All four are read-only from this routine's
point of view — the atlas lists them `rw` because the *callers* install them
(`docs/sr2-data-map.md` names them `p_screen_roll_shared9_rw1` and friends).
Nothing else in DGROUP is touched; `probe` confirms it.

The two outputs go through near pointers, which in this small-model program
are plain DGROUP offsets, so they are ordinary declared words at scratch
addresses (`SCRATCH_OUT_X` / `SCRATCH_OUT_Y`, 0xc160 / 0xc162 — above the
`[struct.rect]` block that ends at 0xc151 and above the highest global the
atlas has observed, `ds:bc4c`). Real callers point them at stack locals with
no fixed address, so any disjoint pair is as faithful as any other; `setup()`
returns both so a consumer can see what the pointer arguments meant. They are
declared `out` only and never seeded: both are written unconditionally on
every path — there is only one path — so there is no "left untouched" case a
sentinel could distinguish.

`sin_table` (`DS:0x1504`, 91 bytes) is **read and reported, never written**.
It is `sin_deg_q8`'s quarter-wave table, real file-backed game data, and the
generator uses it to build the coefficient pairs the same way the binary does
rather than inventing a sine of its own. `setup()` returns it into the fixture
header so a port compares against the image's table instead of re-deriving it
from `libm` and rounding differently at the ties.

## The sweep

**The coefficient pair stays on the `sin_deg_q8` manifold.** Every caller
installs `(sin(a), sin(a+90))` for some whole-degree `a`, so that is what is
swept: sixteen angles, run through a Python transcription of `FUN_1dcb_02b4`
(`_sin_q8` below, including its single ±360 fold and its `cx` sign flag) over
the image's own table. Arbitrary `(a540, ba90)` pairs are *arithmetically*
legal — the routine has no idea where the words came from — but they are
states no caller can produce, and a divergence on one would be a divergence
about nothing. The angles are 0, 90, 180 and 270 plus one degree either side
of each, because those are `sin_deg_q8`'s own quadrant-fold boundaries and the
points where one coefficient is 0 and the other is at full scale (0xff, i.e.
255/256 — the table is bytes, so |sin| never actually reaches 1.0, which is
itself worth pinning); plus 30/45/60/120/135/225 for the general case where
both terms contribute.

**The geometry is eight curated `(x, y, pivot_x, pivot_y)` points**, chosen
for what each proves rather than for coverage of a rectangle:

1. `(0, 0, 0, 0)` — everything zero. Output must be exactly `(0, 0)` at every
   angle; a sign error anywhere shows up here as nothing at all, which is why
   it is the *only* row that is allowed to be boring.
2. `(319, 199, 0, 0)` — the far corner of a 320x200 source with the zero pivot
   `alloc_rotated_bitmap` installs at `1dcb:bb64`. This is a real case, not a
   synthetic one: it is literally the third corner that routine rotates.
3. `(1, 199, 0, 0)` — both deltas positive and both odd, so neither product is
   a multiple of 256 and the `>> 8` has a remainder to drop in both terms.
4. `(160, 84, 160, 84)` — the point *is* the pivot. Both deltas are zero, so
   the output must equal the pivot exactly, at every angle. A port that
   translated out of the pivot and forgot to add it back is green on rows 1-3
   (pivot 0) and fails only here.
5. `(0, 0, 160, 84)` — both deltas negative. This is the arithmetic-shift row:
   `-160 * cos` and `-84 * sin` are negative products with non-zero low bytes
   at most of the sixteen angles, and floor and truncate-toward-zero differ by
   one on each.
6. `(319, 199, 160, 84)` — both deltas positive off a non-zero pivot: the same
   arithmetic with the other sign, so a port that floors *everything* (rather
   than shifting) is caught by the pair of rows 5 and 6 together.
7. `(-0x7f60, 84, 160, 84)` — the word `0x80a0`, so
   `dx = 0x80a0 - 0x00a0 = 0x8000 = -32768`, and
   `1dcb:03b5` is a 16-bit `neg`, whose fixed point that is: `-(-32768)` is
   `-32768`, not `+32768`. The `out_y` term therefore keeps the sign a
   sign-flipped-in-i32 port would reverse. No caller can reach this — corner
   coordinates are screen-sized — so it is here purely as an ABI statement
   about the width of the negate, and a port may legitimately choose to skip
   this row rather than model it. It is named here so that choice is informed.
8. `(0x7fff, 0x7fff, 0, 0)` — deltas at the top of the signed range, where
   `32767 * 255 >> 8` is 32642 and the sum of the two terms leaves 16 bits.
   This is the wrap row.

Sixteen angles x eight points = **128 fixed cases**, so `-n 128` is exactly
the deterministic part and the seed does not matter for it.

Above 128 the top-up draws fresh geometry against the same sixteen angles: a
pivot picked from the curated list and `x`, `y` within ±0x400 of it. That
window is deliberate rather than full-width — a rotated bitmap corner is a
screen coordinate, and ±1024 already covers every one of them with three
octaves of headroom, while a full 16-bit draw would spend most of its rows on
the wrap arithmetic that row 8 already pins once, exactly.

There is no `normalize`: no field of a case is derived from another *as the
machine sees it*. The `(sin, cos)` manifold is a caller's invariant, not this
routine's — it reads four independent words and would happily rotate by an
impossible matrix — so a `shrink` that walks a coefficient off the manifold is
still asking the binary a question the binary has a real answer to.

## Coverage

`cov` reports **1/1 blocks, 35/35 instructions**. Nothing is unreached, and
nothing can be: the function has no branch. That number is reported here for
completeness rather than as evidence — for a straight-line routine the
coverage figure says only that it was called.
"""

# DGROUP offsets for the two output slots, mirroring the `[words]` lines in
# oracle.toml. Near pointers in a small-model 16-bit program are plain DGROUP
# offsets, so these are ordinary integer arguments.
SCRATCH_OUT_X = 0xC160
SCRATCH_OUT_Y = 0xC162

# The image's own quarter-wave table, filled by setup() from DS:0x1504.
_SIN_TABLE: list[int] = []


def _sin_q8(tbl, d):
    """`sin_deg_q8` (`FUN_1dcb_02b4`), transcribed instruction for instruction.

    Whole degrees in, `sin(d) * 256` out, folded by a **single** +-360
    correction rather than a modulus — so `d` outside -360..719 is not a
    domain this reproduces, and the generator never asks for one.
    """
    ax = d
    if not ax > -0x168:                 # 1dcb:02ba  cmp ax, 0xfe98 / jg
        ax += 0x168
    if ax >= 0x168:                     # 1dcb:02c2  cmp ax, 0x168 / jl
        ax -= 0x168
    cx = 0
    if ax < 0:                          # 1dcb:02cd
        ax = -ax
        cx = 1
    if ax >= 0x5A:                      # 1dcb:02d7
        if ax < 0xB4:                   # 1dcb:02dc  second quadrant
            ax = 0xB4 - ax
        elif ax < 0x10E:                # 1dcb:02e8  third
            ax -= 0xB4
            cx ^= 1
        elif ax < 0x168:                # 1dcb:02f5  fourth
            ax = 0x168 - ax
            cx ^= 1
        else:                           # 1dcb:0304
            ax = 0
    v = tbl[ax]                         # 1dcb:0309  byte, zero-extended
    return -v if cx else v


# `sin_deg_q8`'s quadrant-fold boundaries (0/90/180/270) with one degree of
# slack either side, plus six general-position angles where both the sine and
# the cosine term carry weight.
ANGLES = (0, 1, 30, 45, 60, 89, 90, 91, 120, 135, 179, 180, 181, 225, 270, 359)

# (x, y, pivot_x, pivot_y) — see the docstring for what each one proves.
POINTS = (
    (0x0000, 0x0000, 0x0000, 0x0000),   # 1. all zero: output must be (0, 0)
    (0x013F, 0x00C7, 0x0000, 0x0000),   # 2. alloc_rotated_bitmap's own corner
    (0x0001, 0x00C7, 0x0000, 0x0000),   # 3. odd deltas, both positive
    (0x00A0, 0x0054, 0x00A0, 0x0054),   # 4. point == pivot: the add-back
    (0x0000, 0x0000, 0x00A0, 0x0054),   # 5. both deltas negative: the floor
    (0x013F, 0x00C7, 0x00A0, 0x0054),   # 6. both positive, non-zero pivot
    (-0x7F60, 0x0054, 0x00A0, 0x0054),  # 7. dx = -32768: `neg` fixed point
    (0x7FFF, 0x7FFF, 0x0000, 0x0000),   # 8. the 16-bit wrap
)

# `x` and `y` are recorded signed, not as raw words: every other column of the
# fixture is a signed 16-bit view, and point 7's `0x80a0` would not fit the
# emitted `i16` as an unsigned literal. -0x7f60 is the same word.

# Pivots the top-up draws around: the zero pivot alloc_rotated_bitmap installs
# and the screen-centre pivot the paint passes use.
PIVOTS = ((0x0000, 0x0000), (0x00A0, 0x0054))


def setup(mem):
    """Report the image's sine table and the two scratch addresses.

    The table at `DS:0x1504` is file-backed game data: seeding it would
    replace the bytes the coefficient pairs are built from. It is read back
    and returned instead, so a port tests against the image's sine rather than
    re-deriving one (docs/generators.md).
    """
    _SIN_TABLE[:] = list(mem.get("sin_table"))
    return {
        "sin_table": list(_SIN_TABLE),
        "angles": list(ANGLES),
        "out_x": SCRATCH_OUT_X,
        "out_y": SCRATCH_OUT_Y,
    }


def _case(angle, x, y, px, py):
    return {
        "roll_sin": _sin_q8(_SIN_TABLE, angle),          # DS:0xa540
        "roll_cos": _sin_q8(_SIN_TABLE, angle + 90),     # DS:0xba90
        "pivot_x": px,                                   # DS:0xa7a8
        "pivot_y": py,                                   # DS:0xa7cc
        "x": x,
        "y": y,
        "out_x_ptr": SCRATCH_OUT_X,
        "out_y_ptr": SCRATCH_OUT_Y,
    }


def cases(rng, n):
    emitted = 0
    for angle in ANGLES:
        for x, y, px, py in POINTS:
            yield _case(angle, x, y, px, py)
            emitted += 1
    while emitted < n:
        px, py = PIVOTS[rng.randrange(len(PIVOTS))]
        x = px + rng.randrange(-0x400, 0x401)
        y = py + rng.randrange(-0x400, 0x401)
        for angle in ANGLES:
            yield _case(angle, x, y, px, py)
            emitted += 1
