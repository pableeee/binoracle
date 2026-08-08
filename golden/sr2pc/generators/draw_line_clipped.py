"""Case generator for `draw_line_clipped` (`FUN_1dcb_7de4`).

Cohen–Sutherland line clipping against the clip window at `DS:0x7e12`,
followed by a tail call to the video driver's line primitive through the
far vector `DS:0xa0de`. 126 instructions, 34 blocks, two near helpers, and
a `retf`.

## What the listing says

`far-cdecl`, five words of arguments — every one of the 17 far call sites in
the image is `lcall 0x0dcb,0x7de4 ; add sp, 0x0a`, and the body reads
`[bp+6] [bp+8] [bp+0xa] [bp+0xc] [bp+0xe]`, so:

    draw_line_clipped(x0, y0, x1, y1, color)

`x0` goes to SI and `x1` to DI at 1dcb:7de9/7dec; `y0` and `y1` are worked
on **in the caller's own argument slots** (`[bp+8]`, `[bp+0xc]`) and are
written back there, which is legal for cdecl and is why nothing is returned.

`probe` over the sweep: **five DGROUP addresses touched, all of them reads,
zero writes anywhere.** Four are the clip window (`0x7e12` left, `0x7e14`
top, `0x7e16` bottom, `0x7e18` right — roles established by `clip_poly`,
see oracle.toml) and the fifth is the driver vector `0x0a0de`. This routine
has no global state of its own; its entire output is the call it makes.

The body, in the order the blocks run:

1. **Trivial reject** (7def..7e34). Four two-compare tests: both endpoints
   left of `clip_x0`, both right of `clip_x1`, both above `clip_y0`, both
   below `clip_y1`. Any one -> jump to the epilogue, no call, nothing
   written. All four compares are *signed* (`jle`/`jge`), which is what
   makes the i16 declaration on the window load-bearing.
2. **Sort by x** (7e37): if `x1 < x0`, swap SI/DI *and* the two y slots.
3. **Clip to the left edge** (7e4d) and **to the right edge** (7e6c) by
   calling `FUN_1dcb_0350`, which returns the y at a given x.
4. **Sort by y** (7e8b): if `y1 < y0`, swap again — both the x registers and
   the y slots.
5. **Clip to the top edge** (7ea4) and **the bottom edge** (7ec2) by calling
   `FUN_1dcb_0327`, the x at a given y.
6. **Final accept test** (7ee3..7f17): eight one-sided compares, both
   endpoints against all four edges. Any failure -> epilogue.
7. **Draw** (7f19): `push color; push y1; push x1; push y0; push x0;
   lcall [0xa0de]; add sp, 0xa`.

The two helpers were read, not inferred from push order (both are near
`ret`, five words of arguments, `add sp,0xa` at every site):

    FUN_1dcb_0350(a1,a2,a3,a4,a5) = a4                       if a3 == a1
                                  = a2 + (a5-a1)*(a4-a2)/(a3-a1)
    FUN_1dcb_0327(a1,a2,a3,a4,a5) = a3                       if a4 == a2
                                  = a1 + (a5-a2)*(a3-a1)/(a4-a2)

called as `(x0, y0, x1, y1, edge)`. Every subtraction is a 16-bit `sub`
(wraps), the multiply is one-operand `imul` (32-bit product in DX:AX) and
the divide is `idiv` (truncates toward zero, and **traps** if the quotient
does not fit in 16 bits — see "the fault", below).

## Observing a routine whose only output is a call

Nothing in DGROUP moves, so a naive fixture has no output columns at all.
Two things make the behaviour visible.

**The vector is stubbed.** `DS:0xa0de` is a slot in the 20-entry video
driver table at `DS:0xa0ae`, above DGROUP's file-backed portion, so in the
raw image it is `0000:0000` and a sweep would execute the interrupt vector
table. `setup()` points it at a bare `retf` inside the image, exactly as
`credit_bankroll` and `show_message_box` do (2a21:1df2, runtime 1a21:1df2).

**The five pushed arguments are read back off the stack.** SS == DGROUP in
this model and `[target.layout] sp = 0xff00` is fixed, so the argument block
the routine pushes for `lcall [0xa0de]` lands at a known DGROUP offset:

    ds:0xfee2 x0   ds:0xfee4 y0   ds:0xfee6 x1   ds:0xfee8 y1   ds:0xfeea color
    ds:0xfede / ds:0xfee0 — the far return address the `lcall` itself pushes

Those six words are declared in `[words]` and **seeded with a sentinel on
every case**, so a row that drew nothing shows the sentinel and is not
confusable with a row that drew a sentinel-shaped line.

Read the fixture with this rule and no other:

    the routine called the driver  <=>  d_ip == 0x7f26 and d_cs == 0x0dcb

0x7f26 is the instruction after the `lcall` and 0x0dcb is the routine's own
runtime segment; both are facts about the binary. When that holds,
`d_x0..d_c` are the five arguments. When it does not, `d_x0..d_c` are
**not** meaningful: they hold either the sentinel (rejected before any
helper ran) or the arguments of the last edge-clip helper call, because the
helpers push through the same five slots. That leak is deliberate — it is
also the only view a fixture gets of the intermediate clipping — but a
consumer must gate on `d_ip`/`d_cs` first.

The one soft spot in this arrangement, stated rather than hidden: the six
addresses are a function of `[target.layout] sp`, not of the program. Change
`sp` in oracle.toml and these columns silently become garbage. Nothing else
in this fixture depends on the harness.

## The fault, and therefore the domain

`idiv` traps on quotient overflow, and this routine reaches it. Minimal
repro, window (0,18,101,319):

    draw_line_clipped(-32768, 0, 32767, 200, 7)
      -> emulation fault at 0x0dcb:0x0372   (the `idiv cx` in FUN_1dcb_0350)

Cause: `sub cx, [bp+4]` computes `x1-x0 = 65535`, which wraps to -1, and the
division by -1 blows up. The routine is safe exactly while every difference
it forms — `x1-x0`, `y1-y0`, `edge-x0`, `edge-y0` — fits in i16; coordinates
inside +-16383 satisfy that unconditionally. **This is real binary
behaviour, not a harness artefact**, and it is a genuine constraint on the
callers: they must never hand this routine a span wider than 32767. A port
that computes in i32 will simply not reproduce it, which is fine — no row
here asserts the fault, because a faulting case aborts the sweep. The
faulting inputs are recorded in NOTES.md instead, and the sweep carries the
widest *non*-faulting spans (row `MAX_SPAN` below) right up against the
boundary.

## The swept space

Enumerated, not sampled, and `rng` is never consumed — the fixture is
seed-independent (B2 in its strongest form). `n` is ignored, on
`set_road_clip`'s grounds: the list is a fact about the function.

For each window, a six- (or three-) value alphabet per coordinate and the
full `x0 x y0 x x1 x y1` cross product. The alphabets are chosen by their
*relation to the window*, so the cross product enumerates every combination
of the four outside/on-edge/inside relations at both endpoints — which is
precisely what the trivial-reject, the two sorts and the eight accept
compares branch on.

| window | alphabet roles | cases |
|---|---|---|
| A = (10,10,20,20), a small square | below, on-min, inside, inside, on-max, above | 6^4 = 1296 |
| B = (0,18,101,319), the real road window | ditto, in real screen coordinates | 6^4 = 1296 |
| C = (15,15,15,15), a one-pixel window | below, exactly-on, above | 3^4 = 81 |
| D = (20,20,10,10), an inverted/empty window | below, between, above | 3^4 = 81 |

Windows C and D exist because the accept/reject compares are `<=`/`>=`
throughout, and a port that writes `<`/`>` anywhere agrees with the binary
on every ordinary row and disagrees on these. D is never produced by the
image's clip-window writers; it is here as an adversarial input, and what it
pins is that the routine has no special case for it.

Then a hand-written tail of 20 rows: degenerate segments (a point, a
horizontal, a vertical), both endpoint orders of the same segment, segments
that touch exactly one corner, and the widest spans that do not trap.

Colours cycle over (7, 0, 15, 0xffff) by row index. Colour is pure
passthrough — it is read once, at 7f19, and pushed — so it is varied to make
that claim falsifiable rather than sampled for its own sake.

**What this does NOT cover.** The window itself is four values, of which
this fixture visits four points; the endpoint alphabets are relative to the
window, so the *relations* are exhaustive but the *arithmetic* is not — the
interpolation `(edge-x0)*(y1-y0)/(x1-x0)` is exercised at whatever slopes
these 2,774 rows happen to produce, and a port whose rounding differs only
for slopes not in that set would pass. `idiv` truncates toward zero, and it
is window B's -40 column plus the negative coordinates in the tail (410 rows
carry a negative coordinate) that pin the rounding direction: swapping the
truncation for a floor moves 479 rows.

The fixture is also, by construction, **blind to the 16-bit wrap**. Every
row stays inside the non-trapping domain, so a port that does the same
arithmetic in i32 matches all 2,774 rows exactly — 0 caught. The only inputs
that separate the two abort the sweep (see "the fault"), so this is a real
hole and it cannot be closed from inside a fixture.

## Coverage

`cov` reports **34/34 blocks, 126/126 instructions** — the whole function,
on the enumerated set alone. There is no unreached arm to account for.
"""

# The video driver slot this routine tail-calls, pointed at a bare `retf`
# inside the image (the tail of show_status_string, Ghidra 2a21:1df2 ->
# runtime segment 0x1a21). Uninstalled in the raw image; see the docstring.
RETF_SEG = 0x1A21
RETF_OFF = 0x1DF2

# The far return address the `lcall [0xa0de]` pushes when — and only when —
# the routine decides to draw. Both are facts about the binary: 0x7f26 is the
# `add sp, 0xa` after the call, 0x0dcb the routine's runtime segment.
DREW_IP = 0x7F26
DREW_CS = 0x0DCB

# Values no coordinate, colour or clip edge in this sweep takes, so a slot
# still holding one is unambiguously a slot nothing wrote.
SENTINEL = 0x5AA5
SENTINEL_ALT = 0xA55A

# Windows, as (clip_x0, clip_y0, clip_y1, clip_x1) — address order, which is
# left/top/bottom/right and NOT x0,y0,x1,y1. See oracle.toml.
WINDOWS = [
    # A: a small square, so the per-axis alphabet stays tight.
    ((10, 10, 20, 20), (4, 10, 14, 17, 20, 26), (4, 10, 14, 17, 20, 26)),
    # B: the real road window (set_road_clip's four immediates), swept in
    # real screen coordinates including negative x.
    ((0, 18, 101, 319), (-40, 0, 96, 200, 319, 360), (5, 18, 40, 77, 101, 130)),
    # C: one pixel. Separates <= from < at every edge.
    ((15, 15, 15, 15), (10, 15, 20), (10, 15, 20)),
    # D: inverted — left > right, top > bottom. Adversarial; no writer in the
    # image produces it. Pins that there is no special case for it.
    ((20, 20, 10, 10), (5, 15, 25), (5, 15, 25)),
]

COLORS = (7, 0, 15, 0xFFFF)

# (window, x0, y0, x1, y1) rows the cross products do not contain.
# Every one of these was checked against the listing by hand; none traps.
ROAD = (0, 18, 101, 319)
TAIL = [
    # a single point, inside / on a corner / outside
    (ROAD, 160, 50, 160, 50),
    (ROAD, 0, 18, 0, 18),
    (ROAD, 319, 101, 319, 101),
    (ROAD, 320, 102, 320, 102),
    # horizontal: y1 == y0, so FUN_1dcb_0327's `a4 == a2` arm is the one taken
    (ROAD, -100, 60, 400, 60),
    (ROAD, 400, 60, -100, 60),
    (ROAD, 40, 200, 300, 200),
    # vertical: x1 == x0, FUN_1dcb_0350's `a3 == a1` arm
    (ROAD, 160, -50, 160, 300),
    (ROAD, 160, 300, 160, -50),
    (ROAD, -20, -50, -20, 300),
    # the same segment given both ways round — the two sorts must make these
    # produce identical output
    (ROAD, -50, 0, 400, 200),
    (ROAD, 400, 200, -50, 0),
    (ROAD, -50, 200, 400, 0),
    (ROAD, 400, 0, -50, 200),
    # exactly one corner touched
    (ROAD, -10, 8, 10, 28),
    (ROAD, 309, 91, 329, 111),
    # negative numerators: pin idiv truncating toward zero rather than
    # flooring. -1 and -3 chosen so the quotient is not exact.
    (ROAD, -3, 19, 317, 100),
    (ROAD, -1, 100, 318, 19),
    # the widest spans that do NOT trap: every difference formed is exactly
    # inside i16. One step wider and the sweep aborts at 0x0dcb:0x0372.
    (ROAD, -16384, -16384, 16383, 16383),
    (ROAD, -16384, 16383, 16383, -16384),
]

WORDS = ("clip_x0", "clip_y0", "clip_y1", "clip_x1")


def setup(mem):
    """Install the driver stub. Nothing else is per-run: the window is a
    per-case input, and the routine writes no DGROUP state at all."""
    mem.set("a0de_off", RETF_OFF)
    mem.set("a0de_seg", RETF_SEG)
    return {
        "vector": "ds:0xa0de -> %04x:%04x (a bare retf)" % (RETF_SEG, RETF_OFF),
        "drew_when": {"d_ip": DREW_IP, "d_cs": DREW_CS},
        "sentinels": [SENTINEL, SENTINEL_ALT],
        "untouched": ["7e10", "7e1a"],
        "road_window": dict(zip(WORDS, ROAD)),
    }


def _case(win, x0, y0, x1, y1, color):
    c = dict(zip(WORDS, win))
    c.update(x0=x0, y0=y0, x1=x1, y1=y1, color=color)
    # The five driver-argument slots and the two words the `lcall` pushes its
    # return address into. Seeded every case so "did not draw" is observable.
    c.update(d_x0=SENTINEL, d_y0=SENTINEL, d_x1=SENTINEL, d_y1=SENTINEL,
             d_c=SENTINEL, d_ip=SENTINEL, d_cs=SENTINEL_ALT)
    # Neighbours of the clip window: declared only so the sweep can show that
    # this routine writes nothing at all.
    c["7e10"] = SENTINEL
    c["7e1a"] = SENTINEL_ALT
    return c


def cases(rng, n):
    """2,774 enumerated vectors: four windows x their endpoint cross
    products, then 20 hand-written degenerate/boundary rows.

    `n` is ignored and `rng` is never consumed — see the docstring. The count
    is a property of the alphabets, so truncating it would drop whole
    coordinate relations rather than trimming a sample.
    """
    i = 0
    for win, xs, ys in WINDOWS:
        for x0 in xs:
            for y0 in ys:
                for x1 in xs:
                    for y1 in ys:
                        yield _case(win, x0, y0, x1, y1, COLORS[i % len(COLORS)])
                        i += 1
    for win, x0, y0, x1, y1 in TAIL:
        yield _case(win, x0, y0, x1, y1, COLORS[i % len(COLORS)])
        i += 1


def normalize(case):
    """Keep a shrunk case inside the domain.

    Two things are enforced, and both are real: every value is masked to 16
    bits (the declarations are i16/u16), and the four coordinates are clamped
    to +-16383 so that no mutation can hand the routine a span wider than
    32767 and trap the `idiv` at 0x0dcb:0x0372. A shrink that faults is not a
    smaller counter-example, it is a different bug.
    """
    for k in ("x0", "y0", "x1", "y1"):
        v = case[k] & 0xFFFF
        if v >= 0x8000:
            v -= 0x10000
        case[k] = max(-16383, min(16383, v))
    for k in WORDS:
        v = case[k] & 0xFFFF
        case[k] = v - 0x10000 if v >= 0x8000 else v
    for k in ("color", "d_x0", "d_y0", "d_x1", "d_y1", "d_c", "d_ip", "d_cs",
              "7e10", "7e1a"):
        case[k] = case[k] & 0xFFFF
    return case
