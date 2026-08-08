"""Case generator for `clip_poly` (`FUN_1dcb_7f30`).

Sutherland-Hodgman polygon clipping against the window at `DS:0x7e12`, in
four passes — left, right, top, bottom — with the two interpolation helpers
`draw_line_clipped` also uses. 300 instructions, 55 blocks, a `retf`.

    int clip_poly(near* in, int n, near* out, near* out_n)

## The signature, from the frame and the call sites

`retf` at 1dcb:827f / 8287, so **far-cdecl**. The body reads exactly four
stack words — `[bp+6]`, `[bp+8]`, `[bp+0xa]`, `[bp+0xc]` — and every call
site in the image is followed by `add sp, 8` and then `or ax, ax`, so four
arguments and the result is used as a boolean.

Twenty-two call sites, decoded from the bytes rather than taken from a call
graph. Six far (`9a 30 7f cb 0d`, file offsets 0x14a25, 0x160a4, 0x16f15,
0x16f87, 0x18240, 0x182b0) and sixteen near (`e8` rel16 inside segment 1dcb,
at 1dcb:8c7e, 8d0c, 8d9a, 8e40, 8ea6, 9222, 92b1, 9316, 937a, 9497, 9609,
9830, 9928, a48f, a51b, a586). Every one of the twenty-two is `... ; add sp,
8 ; or ax, ax ; j(e|z)`. The near sites are reached through the same far
frame — they are `push cs ; call`-style entries within 1dcb — which is why
`[bp+6]` is the first argument at all of them.

The argument roles come from the push blocks at the far sites, e.g. 1dcb:42c5:

    lea ax, [bp-2]     ; push ax        -> out_n   ([bp+0xc])
    lea ax, [bp-0x62]  ; push ax        -> out     ([bp+0xa])
    mov ax, 4          ; push ax        -> n       ([bp+8])
    lea ax, [bp-0x22]  ; push ax        -> in      ([bp+6])
    lcall 0xdcb,0x7f30 ; add sp, 8

**Every caller in the image passes n = 4** and gives `out` a 0x40-byte stack
local (16 vertices). A vertex is four bytes: x at +0, y at +2.

## What it does, block by block

Four passes with identical shape. Pass k reads a vertex list and a count,
walks `prev = n-1; for i in 0..n-1`, and for the edge `prev -> cur`:

  * both endpoints outside      -> emit nothing      (7fe3 / 80a6 / 8168 / 8241)
  * exactly one outside         -> emit the crossing (7f54 / 8024 / 80e6 / 81ac)
                                   and then `cur` too if `cur` is inside
                                   (7f8c..7f9e and the three mirrors)
  * both inside                 -> emit `cur`        (8005 -> 7f9e, and mirrors)

| pass | edge word | inside test | helper | buffer in | buffer out |
|---|---|---|---|---|---|
| 1 | `0x7e12` clip_x0 left   | `x >= clip_x0` (`jge` 7fdc) | `y_at_x` 0x350 | caller `in`  | `bp-0xce` |
| 2 | `0x7e18` clip_x1 right  | `x <= clip_x1` (`jle` 809d) | `y_at_x` 0x350 | `bp-0xce`   | `bp-0x42` |
| 3 | `0x7e14` clip_y0 top    | `y >= clip_y0` (`jge` 8160) | `x_at_y` 0x327 | `bp-0x42`   | `bp-0x84` |
| 4 | `0x7e16` clip_y1 bottom | `y <= clip_y1` (`jle` 8238) | `x_at_y` 0x327 | `bp-0x84`   | caller `out` |

Every inside test is *non-strict*: a vertex exactly on an edge is kept, and
the crossing vertex gets the edge coordinate written literally (`mov [bp+si
-0xce], ax` at 7f5c, where `ax` is the freshly loaded edge word) rather than
being recomputed — so the clipped coordinate on the clipping axis is exact
and only the other axis goes through `idiv`.

Then 1dcb:826a: `*out_n = count; return count > 0 ? 1 : 0` (`or ax,ax; jle`,
i.e. a *signed* test — but the count cannot go negative).

The two helpers were read, not inferred from push order (both near `ret`,
five words, `add sp,0xa` at every site — the same pair `draw_line_clipped`
uses):

    y_at_x(a1,a2,a3,a4,a5) = a4                          if a3 == a1
                           = a2 + (a5-a1)*(a4-a2)/(a3-a1)
    x_at_y(a1,a2,a3,a4,a5) = a3                          if a4 == a2
                           = a1 + (a5-a2)*(a3-a1)/(a4-a2)

called as `(prev.x, prev.y, cur.x, cur.y, edge)`. `idiv` truncates toward
zero. It cannot trap here for any polygon whose coordinate differences fit
i16: the crossing block is only entered when the edge lies *between* the two
endpoints, so `|a5-a1| <= |a3-a1|` and the quotient is bounded by
`|a4-a2|`. That is a property of the routine, not of this fixture, and it is
why no clamp is needed and no case in this sweep faults.

## Where the polygon comes from and where it goes

**It is not a DGROUP buffer.** `in`, `out` and `out_n` are near pointers the
caller supplies, and at every one of the 22 sites they are caller *stack
locals* (`lea ax,[bp-0x22]`, `[bp-0x62]`, `[bp-2]`, …) with no fixed address
to model. So this fixture does what `clip_blit_rect` does for its rectangle
and `draw_line_clipped` does for the driver's argument block: it declares
scratch at fixed DGROUP offsets, hands their addresses in as the pointer
arguments, and reads the result back as ordinary declared state. Near
pointers in a small-model 16-bit program are plain DGROUP offsets, so this is
an exact stand-in, not an approximation. The offsets below are the only
addresses in this file and they mirror the `[words]` lines in oracle.toml;
`setup()` returns them so a consumer can see what the pointer columns meant.

The scratch sits at 0xc2f0..0xc4f6 — above the highest global the atlas has
observed (`ds:0xbc4c`), clear of `[struct.fit]` (0xc000), `[struct.rect]` /
the blit descriptors (0xc100..0xc151), `roll_x`/`roll_y` (0xc160) and
`pal_src` (0xc200..0xc210), and far below the frame this call builds
(`sp = 0xff00`).

**Everything is seeded with a sentinel every case** so "untouched" is
observable (B8):

  * `poly_in` is 8 vertices wide but a case uses `n <= 8` of them; the unused
    tail keeps the sentinel, so a port that walks one vertex too far shows it.
  * `poly_out` is 16 vertices wide (the callers' real capacity) and is
    entirely sentinel on entry, so both the output count and "nothing was
    written past the count" are readable straight off the row.
  * `out_n` is sentinel, so a routine that returned without storing would be
    distinguishable from one that stored 0.
  * `c2f0`/`c314`, `c3f0`/`c434`, `c4f0`/`c4f6` bracket the three scratch
    objects, and `7e10`/`7e1a` bracket the clip window. All six are in `in`
    and `out`: the routine must write none of them.
  * the four clip words are in `in` and `out` too — this routine only reads
    them, and a port that clipped in place against a mutated window would
    show up here.

## The swept space

Enumerated, not sampled. `rng` is never consumed and `n` is ignored — the
list is a fact about the function, not a draw (B2 in its strongest form;
same argument as `set_road_clip` and `draw_line_clipped`).

Four windows, each with a coordinate alphabet chosen by its *relation* to
that window (outside-low, on-min, inside, inside, on-max, outside-high), and
two polygon families per window:

  * **rectangles** — the full `x_lo x x_hi x y_lo x y_hi` cross product,
    emitted as the quad `(x_lo,y_lo) (x_hi,y_lo) (x_hi,y_hi) (x_lo,y_hi)`.
    This is what enumerates the *branch* structure: for each of the four
    edges of the clip window, the four combinations of (prev inside, cur
    inside) all occur, in both directions, including the degenerate cases
    `x_lo > x_hi` (reversed winding) and `x_lo == x_hi` (zero-width). What it
    does NOT exercise is interpolation: every rectangle edge is axis-aligned,
    so each helper call takes either its `a3 == a1` / `a4 == a2` early-out or
    a numerator of zero.
  * **diamonds, triangles and descending wedges** — every edge oblique, so
    every helper call goes through `imul`/`idiv`. Radii and the wedges' odd
    offsets are chosen so the divisions are inexact and the quotients go
    negative, which is what pins truncation-toward-zero rather than
    flooring: 110 rows change if the division is floored, and every one of
    them is a wedge or a window-B triangle.

| window | (x0,y0,y1,x1) | alphabet | rects | oblique |
|---|---|---|---|---|
| A | (10,10,20,20) small square | 4,10,14,17,20,26 | 1296 | 240 |
| B | (0,18,101,319) the road window | -40,0,96,200,319,360 / 5,18,40,77,101,130 | 1296 | 240 |
| C | (15,15,15,15) one pixel | 10,15,20 | 81 | 240 |
| D | (20,20,10,10) inverted, empty | 5,15,25 | 81 | 240 |

3,738 rows in total (2,754 rectangles, 960 oblique, 24 tail).

Windows C and D exist for the same reason they do in `draw_line_clipped`:
every test here is `>=`/`<=`, and a port that writes `>`/`<` anywhere agrees
on ordinary rows and disagrees on these. D is never produced by the image's
clip-window writers (`set_road_clip`, `set_mirror_clip`); it is adversarial,
and what it pins is that the routine has no special case for an empty window.

Then a hand-written tail: `n = 0` and `n = -1` (both legal — the loop
condition is a signed `jle`, so neither reads a vertex), single points,
degenerate two- and three-vertex polygons, all-coincident vertices, a
polygon exactly equal to the window, a polygon strictly containing it, a
concave hexagon that crosses the left edge twice (the case that makes the
output *longer* than the input), and both windings of the same quad.

**What this does NOT cover.** The polygon count `n` is 4 at every real call
site; this sweep runs 0..8 but the vertex *content* beyond 4 is only the tail
rows, so a port that mishandles, say, a 7-gon in a way the tail does not hit
would pass. The window is four values of which four points are visited, so
the *relations* are exhaustive but the *arithmetic* is not: the interpolation
is exercised at whatever slopes these rows produce. And, exactly as in
`draw_line_clipped`, the fixture is blind to the 16-bit wrap — every row
stays inside the non-trapping domain, so an i32 port matches all of them.
Unlike `draw_line_clipped` there is no known input that traps: the crossing
block is only entered when the edge separates the endpoints, which bounds the
quotient. That is an argument from the listing, not an experiment, and it is
the one claim here a counter-example would be most interesting for.

One thing this fixture provably CANNOT see, established from the listing and
confirmed by instrumenting the model over all 3,738 rows: **the early-out
arms of both helpers (`a3 == a1` in `y_at_x`, `a4 == a2` in `x_at_y`) are
unreachable through `clip_poly`.** The crossing block is entered only when
the two endpoints are on opposite sides of the edge, which on the clipping
axis means they differ, which is exactly the condition those arms test for.
Zero hits in 3,738 cases. A port may implement that arm any way it likes and
no row here can tell — `draw_line_clipped`'s fixture is where it is pinned.

## Coverage

`cov` on the enumerated set: **55/55 blocks, 300/300 instructions** — the
whole function, with no unreached arm to account for. The rectangle family
is enumerated rather than sampled for exactly this reason: each pass has ten
blocks and all four (prev inside, cur inside) relations must occur in *each*
of the four passes, which a random polygon reaches only by luck in passes 3
and 4.
"""

# Scratch layout — DGROUP offsets, matching the `[words]` lines in
# oracle.toml. These are the only addresses in this file.
POLY_IN = 0xC2F4        # 8 vertices, 32 bytes: 0xc2f4..0xc313
POLY_OUT = 0xC3F4       # 16 vertices, 64 bytes: 0xc3f4..0xc433
POLY_N = 0xC4F4         # one word

IN_CAP = 8              # vertices declared in poly_in
OUT_CAP = 16            # vertices declared in poly_out (= the callers' size)

# Values no coordinate, count or clip edge in this sweep takes, so a slot
# still holding one is unambiguously a slot nothing wrote.
SENTINEL = 0x5AA5       # 23205 as i16
SENTINEL_ALT = -23206   # 0xa55a

# The four buffers this routine fills are 16 vertices each before they run
# into the next stack local (bufA bp-0xce vs the counter at bp-0x8e, bufC
# bp-0x84 vs bp-0x44, bufB bp-0x42 vs bp-2) and the callers' `out` is
# 0x40 bytes. No case in this sweep may exceed it.
BUF_CAP = 16

# Windows as (clip_x0, clip_y0, clip_y1, clip_x1) — address order, i.e.
# left/top/bottom/right and NOT x0,y0,x1,y1. See oracle.toml.
WINDOWS = [
    # A: small square. Tight alphabet, so the cross product stays readable.
    ((10, 10, 20, 20), (4, 10, 14, 17, 20, 26), (4, 10, 14, 17, 20, 26)),
    # B: the real road window (set_road_clip's four immediates), in real
    # screen coordinates including negative x.
    ((0, 18, 101, 319), (-40, 0, 96, 200, 319, 360), (5, 18, 40, 77, 101, 130)),
    # C: one pixel. Separates <= from < at every edge.
    ((15, 15, 15, 15), (10, 15, 20), (10, 15, 20)),
    # D: inverted — left > right, top > bottom. Adversarial.
    ((20, 20, 10, 10), (5, 15, 25), (5, 15, 25)),
]

# Oblique families, per window: (centre grid x, centre grid y, radii).
# Radii are deliberately not divisors of the spans, so the interpolations
# are inexact and truncation direction is observable.
OBLIQUE = [
    ((6, 12, 18, 24), (6, 12, 18, 24), (3, 7, 13)),
    ((-30, 60, 160, 330), (10, 45, 95, 125), (7, 37, 111)),
    ((9, 13, 17, 21), (9, 13, 17, 21), (2, 5, 11)),
    ((8, 14, 20, 26), (8, 14, 20, 26), (3, 9, 17)),
]

ROAD = (0, 18, 101, 319)
SQUARE = (10, 10, 20, 20)

# Hand-written rows the cross products do not contain: (window, n, verts).
# `n` is passed as the raw argument word, so -1 goes in as 0xffff and the
# routine's signed `jle` at 7fcf sees it as -1.
TAIL = [
    # n <= 0. Neither reads a vertex: 7fc8 loads i = 0 and 7fcf is a signed
    # jle, so the pass-1 loop never runs and every later count is 0.
    (SQUARE, 0, [(1, 2)]),
    (SQUARE, -1, [(3, 4)]),
    # a single vertex: prev == cur == v[0], so the "edge" is a point
    (SQUARE, 1, [(15, 15)]),          # inside
    (SQUARE, 1, [(4, 15)]),           # left of the window
    (SQUARE, 1, [(10, 10)]),          # exactly the top-left corner
    (SQUARE, 1, [(26, 26)]),          # outside on both axes
    # two vertices: the polygon is a segment walked twice, once each way
    (SQUARE, 2, [(4, 15), (26, 15)]),
    (SQUARE, 2, [(15, 4), (15, 26)]),
    (SQUARE, 2, [(15, 15), (15, 15)]),
    # all four coincident
    (SQUARE, 4, [(15, 15)] * 4),
    (SQUARE, 4, [(4, 4)] * 4),
    # the polygon IS the window, both windings
    (SQUARE, 4, [(10, 10), (20, 10), (20, 20), (10, 20)]),
    (SQUARE, 4, [(10, 20), (20, 20), (20, 10), (10, 10)]),
    # strictly containing the window: output must be the window's corners
    (SQUARE, 4, [(0, 0), (30, 0), (30, 30), (0, 30)]),
    (ROAD, 4, [(-100, -100), (400, -100), (400, 300), (-100, 300)]),
    # a triangle, both windings — the same shape must clip the same way
    (SQUARE, 3, [(5, 5), (25, 12), (12, 25)]),
    (SQUARE, 3, [(12, 25), (25, 12), (5, 5)]),
    # concave: crosses the left edge twice, so pass 1 lengthens the list
    (SQUARE, 6, [(4, 4), (25, 8), (4, 12), (25, 16), (4, 22), (25, 26)]),
    (ROAD, 6, [(-50, 20), (200, 30), (-50, 50), (200, 70), (-50, 90), (200, 99)]),
    # eight vertices — the widest poly_in this fixture declares
    (SQUARE, 8, [(2, 15), (7, 5), (15, 2), (23, 5),
                 (28, 15), (23, 25), (15, 28), (7, 25)]),
    # negative coordinates through every pass, with inexact slopes
    (ROAD, 4, [(-37, -11), (211, 7), (353, 143), (-3, 131)]),
    (ROAD, 4, [(-3, 131), (353, 143), (211, 7), (-37, -11)]),
    # a quad shaped like the ones the callers build (a road trapezoid):
    # narrow at the horizon, wide at the dash line, straddling both y edges
    (ROAD, 4, [(140, 10), (180, 10), (330, 130), (-10, 130)]),
    (ROAD, 4, [(-10, 130), (330, 130), (180, 10), (140, 10)]),
]

WORDS = ("clip_x0", "clip_y0", "clip_y1", "clip_x1")


def setup(mem):
    """Nothing is per-run: the window is a per-case input, the polygon
    buffers are per-case state, and the routine installs nothing."""
    return {
        "scratch": {
            "poly_in": "ds:0x%04x, %d vertices" % (POLY_IN, IN_CAP),
            "poly_out": "ds:0x%04x, %d vertices" % (POLY_OUT, OUT_CAP),
            "out_n": "ds:0x%04x" % POLY_N,
        },
        "vertex": "4 bytes: x at +0, y at +2",
        "sentinels": [SENTINEL, SENTINEL_ALT & 0xFFFF],
        "untouched": ["7e10", "7e1a", "c2f0", "c314", "c3f0", "c434",
                      "c4f0", "c4f6"],
        "road_window": dict(zip(WORDS, ROAD)),
        "callers": "22 sites, all `add sp, 8` then `or ax, ax`; all pass n = 4",
    }


def _case(win, n, verts):
    """One row. `verts` may be shorter than IN_CAP; the tail stays sentinel."""
    c = dict(zip(WORDS, win))
    c["in_ptr"] = POLY_IN
    c["out_ptr"] = POLY_OUT
    c["count_ptr"] = POLY_N
    c["n"] = n & 0xFFFF

    flat = []
    for i in range(IN_CAP):
        if i < len(verts):
            flat += [verts[i][0], verts[i][1]]
        else:
            flat += [SENTINEL, SENTINEL_ALT]
    c["poly_in"] = flat

    # Every output word carries a sentinel on entry, so the count, the
    # emitted vertices and "nothing beyond the count" are all readable.
    c["poly_out"] = [SENTINEL if (i % 2 == 0) else SENTINEL_ALT
                     for i in range(2 * OUT_CAP)]
    c["out_n"] = SENTINEL

    # Guards. Both sides of each scratch object and both sides of the clip
    # window: this routine writes nothing but poly_out and out_n.
    c["c2f0"] = SENTINEL
    c["c314"] = SENTINEL_ALT & 0xFFFF
    c["c3f0"] = SENTINEL
    c["c434"] = SENTINEL_ALT & 0xFFFF
    c["c4f0"] = SENTINEL
    c["c4f6"] = SENTINEL_ALT & 0xFFFF
    c["7e10"] = SENTINEL
    c["7e1a"] = SENTINEL_ALT & 0xFFFF
    return c


def _rects(xs, ys):
    for x_lo in xs:
        for x_hi in xs:
            for y_lo in ys:
                for y_hi in ys:
                    yield [(x_lo, y_lo), (x_hi, y_lo), (x_hi, y_hi), (x_lo, y_hi)]


def _oblique(cxs, cys, rs):
    """Diamonds and two asymmetric triangles per centre/radius. Every edge
    has both dx != 0 and dy != 0, so every helper call divides."""
    for cx in cxs:
        for cy in cys:
            for r in rs:
                yield [(cx - r, cy), (cx, cy - r), (cx + r, cy), (cx, cy + r)]
                yield [(cx - r, cy + r), (cx, cy - r), (cx + r, cy + r // 2)]
                yield [(cx + r, cy - r), (cx - r // 2, cy - 1), (cx - r, cy + r)]
                # Descending wedges: dx and dy of opposite sign, with odd
                # offsets so the quotient is negative AND inexact. This is
                # the shape that separates truncation-toward-zero from a
                # floor — nothing else here does it often.
                yield [(cx - r - 1, cy + r), (cx + r, cy - r - 1),
                       (cx + r - 1, cy + r + 2)]
                yield [(cx + r + 1, cy - r), (cx - r, cy + r + 1),
                       (cx - r + 2, cy - r - 1)]


def cases(rng, n):
    """Enumerated. `n` is ignored and `rng` is never consumed — the count is
    a property of the alphabets, so truncating it would drop whole vertex/
    window relations rather than trimming a sample."""
    for (win, xs, ys), (cxs, cys, rs) in zip(WINDOWS, OBLIQUE):
        for verts in _rects(xs, ys):
            yield _case(win, 4, verts)
        for verts in _oblique(cxs, cys, rs):
            yield _case(win, len(verts), verts)
    for win, cnt, verts in TAIL:
        yield _case(win, cnt, verts)


def normalize(case):
    """Keep a shrunk case legal.

    Three things are enforced and all three are real. The count is clamped to
    0..IN_CAP, because a larger one walks `poly_in` off its declaration and
    the row would be reading whatever the harness left there rather than
    anything the binary decides. Coordinates are clamped to +-4000, which
    keeps every difference the two helpers form inside i16 (they are 16-bit
    `sub`s) with room to spare. And the three pointer arguments are pinned:
    a mutated pointer does not shrink a divergence, it moves the buffers.

    Note what the count clamp costs: it means shrink cannot reach the
    overflow behaviour of a polygon whose intermediate list exceeds the
    16-vertex stack buffers. That path smashes `clip_poly`'s own locals and
    is a caller contract violation, not a behaviour a port should copy — but
    no row here catches a port that silently grows its output vector.
    """
    case["in_ptr"] = POLY_IN
    case["out_ptr"] = POLY_OUT
    case["count_ptr"] = POLY_N

    cnt = case["n"] & 0xFFFF
    if cnt >= 0x8000:
        cnt -= 0x10000
    case["n"] = max(0, min(IN_CAP, cnt)) & 0xFFFF

    def s16c(v):
        v &= 0xFFFF
        if v >= 0x8000:
            v -= 0x10000
        return max(-4000, min(4000, v))

    case["poly_in"] = [s16c(v) for v in case["poly_in"]]
    for k in WORDS:
        case[k] = s16c(case[k])
    case["poly_out"] = [v if -32768 <= v <= 32767 else 0
                        for v in case["poly_out"]]
    for k in ("c2f0", "c314", "c3f0", "c434", "c4f0", "c4f6", "7e10", "7e1a"):
        case[k] = case[k] & 0xFFFF
    return case
