"""Case generator for `set_road_clip` (`FUN_1dcb_36f0`).

The road view's clip window. Five instructions, one basic block, **zero
reads**, four writes, and a `retf`:

    ds:0x7e12 = 0x0000      left
    ds:0x7e14 = 0x0012      top
    ds:0x7e16 = 0x0065      bottom
    ds:0x7e18 = 0x013f      right

x 0..319, y 18..101 — the full screen width, from just under the roof line
down to the top of the dashboard. The port already has these four numbers as
`ClipWin::ROAD` (`port/crates/sr2-sdl/src/framebuffer.rs:695`) and they agree.

Field *roles* are not guessed from the address order, which is misleading:
0x7e14 is the top and 0x7e16 the bottom, established by `clip_poly`
(`FUN_1dcb_7f30`), whose four Sutherland-Hodgman passes are left 0x7e12,
right 0x7e18, top 0x7e14, bottom 0x7e16, and cross-checked against
`set_mirror_clip` (`FUN_1dcb_36d6`), which writes 0xf0/0x16/0x13f/0x2a for
its documented x 240..319, y 22..42. The two neighbours `7e10` and `7e1a`
keep offset names (B9): the sweep observes that this routine leaves them
alone, and observes nothing about what they are for.

## Why a fixture for a constant-store routine

Because the interesting facts here are all *negative*, and a naive fixture
records none of them:

1. **The stores happen.** A port whose `set_road_clip` is a no-op is
   indistinguishable from a correct one if every case is seeded with the
   window already installed — or with zeros, when three of the four values
   are non-zero anyway. So every case seeds a prior value and the fixture
   records it; the "in" columns are the evidence that the "out" columns were
   *written* rather than merely already right.
2. **Exactly four words move.** Five stores, four addresses, one `retf`: the
   routine must not disturb its neighbours. `7e10` and `7e1a` are declared
   in both `in` and `out` and carry sentinels no clip code produces, so a
   port that models the window as, say, a 6-word blit or an over-wide
   `memset` fails here instead of corrupting whatever lives next door in
   some later frame. This is the same shape of trap that caught sr2pc's
   `band_hi` bug on `set_target_speed`.
3. **It is unconditional.** There is no arm that skips a store, no read of
   the current window, no dependence on mode. That claim is checkable and
   the sweep checks it by varying the prior state widely and asserting the
   four outputs never move.

## The domain, and why this counts as covering it

The routine reads nothing — `probe` reports a read set of zero, `disas`
shows five `mov mem, imm16` and no operand that is not an immediate. So the
input domain in the sense that matters (state the result can depend on) is
**empty**, and a single case would pin the function. Everything below is
insurance against that claim being wrong, not sampling of a space.

Given that, the swept space is chosen small enough to enumerate completely
rather than drawn: a 4-value alphabet per word, full cross product,
4^6 = 4,096 cases, prefixed by a 5-case prologue of *coherent* prior windows
and de-duplicated against it — **4,098 vectors** (three of the five prologue
windows are also points of the cross product). Exhaustive over the declared
alphabet, and no RNG touched at all: `rng` is never consumed, which is the
strongest form of B2 there is — the fixture is seed-independent.

The per-word alphabets are real prior states first, adversarial second:

| word | values | why |
|---|---|---|
| `clip_x0` | 0x0000, 0x00f0, 0xffff, 0x5aa5 | 0 is the value this routine writes (idempotence: the no-op port must not hide here); 0xf0 is `set_mirror_clip`'s left edge, the actual prior at the `draw_other_car` sites |
| `clip_y0` | 0x0012, 0x0000, 0xffff, 0x5aa5 | 0x12 is the target; 0 is what `clear_clip_top` (`FUN_1dcb_36ce`) leaves, a real prior |
| `clip_y1` | 0x0065, 0x00c8, 0xffff, 0x5aa5 | 0x65 is the target; 0xc8 is the floor `draw_pump_counter` (`FUN_3925_1e08`) raises it to and is meant to restore |
| `clip_x1` | 0x013f, 0x0000, 0xffff, 0x5aa5 | 0x13f is the target *and* the mirror window's — the one word both setters agree on, so the only one whose store is invisible unless deliberately perturbed |
| `7e10`, `7e1a` | 0x0000, 0xffff, 0x5aa5, 0xa55a | not written; sentinels only |

`0xffff` appears in every alphabet on purpose: it is the only prior that
proves a store *clears* bits rather than OR-ing them, and 0xffff -> 0x0000
at `clip_x0` is the single most informative row in the fixture. `0x5aa5` /
`0xa55a` are values no clip window in the image contains (`set_road_clip`,
`set_mirror_clip`, `clear_clip_top`, `band_approach`'s roll-pivot floor and
`draw_pump_counter`'s 0xc8 are the complete set of writers).

The prologue's five windows are the states the routine is *actually* entered
from, kept coherent so the fixture shows them as windows rather than as six
independent words: cold BSS zeros; the road window already installed (the
`world_painter` re-entry); the mirror window (the `draw_other_car` restore,
which is the whole reason the routine has seven callers); the road window
with the pump counter's floor; and the road window with the top cleared.

## What is NOT swept, and why nothing here can be

Nothing is deliberately left unswept, because there is nothing to leave: one
block, no branches, no arms. The comparison worth naming is with the two
routines this one is easily confused for, neither of which this fixture
covers:

* `set_mirror_clip` (`FUN_1dcb_36d6`) — the same five stores with different
  immediates, and it ends in a **near** `ret`, entered `push cs ; call`.
  A separate `[fn.…]` block with `call = "near-cdecl"`, not this one.
* `clear_clip_top` (`FUN_1dcb_36ce`) — two instructions, writes 0x7e14 only.

`set_road_clip` itself is reached both ways: six sites use a real
`lcall 0x0dcb,0x36f0`, and two (`1dcb:5a33` in `FUN_1dcb_5a2c`, `1dcb:6b69`
in `world_painter`) build the far frame by hand with `push cs ; call 0x36f0`.
Same frame, so `far-cdecl` covers all eight sites.

## One presentation wrinkle a consumer must know

The four clip words are declared `i16` (the port's `ClipWin` is signed and
`clip_poly`'s compares are signed), but that declaration is **not exercised
by this fixture**: the `out` columns are always the four non-negative
immediates, and the `in` columns are echoed from the case dict rather than
read back through the type, so the 0xffff alphabet entry renders as `65535`,
not `-1`. Read every `in` column here as a 16-bit *bit pattern*. The
signedness claim rests on `clip_poly`, not on these rows, and the
declaration was left signed rather than adjusted to make the fixture look
tidier.

## Coverage

`cov` reports **1/1 blocks, 5/5 instructions** — the whole function. There
is no unreached arm to account for. `probe` reports 4 addresses touched,
0 reads, and names `7e10` / `7e1a` as "set by the cases but never seen
touched": that line is the negative result, not a gap.
"""

# The four immediates the routine stores, in address order. Kept here so the
# consuming port reads them out of the fixture header rather than restating
# them; they are also `ClipWin::ROAD` in framebuffer.rs.
ROAD_WINDOW = {"clip_x0": 0x0000, "clip_y0": 0x0012, "clip_y1": 0x0065, "clip_x1": 0x013F}

# set_mirror_clip (FUN_1dcb_36d6), the real prior state at the draw_other_car
# call sites: x 240..319, y 22..42.
MIRROR_WINDOW = {"clip_x0": 0x00F0, "clip_y0": 0x0016, "clip_y1": 0x002A, "clip_x1": 0x013F}

# Values no clip-window writer in the image produces, so an output that
# carries one is unambiguously a value the routine failed to overwrite, and a
# neighbour that carries one is unambiguously untouched.
SENTINEL = 0x5AA5
SENTINEL_ALT = 0xA55A

# Per-word alphabets: target value, a witnessed alternative, all-ones, sentinel.
ALPHABET = {
    "7e10": (0x0000, 0xFFFF, SENTINEL, SENTINEL_ALT),
    "clip_x0": (0x0000, 0x00F0, 0xFFFF, SENTINEL),
    "clip_y0": (0x0012, 0x0000, 0xFFFF, SENTINEL),
    "clip_y1": (0x0065, 0x00C8, 0xFFFF, SENTINEL),
    "clip_x1": (0x013F, 0x0000, 0xFFFF, SENTINEL),
    "7e1a": (0x0000, 0xFFFF, SENTINEL, SENTINEL_ALT),
}

# Column order == the `in` / `out` order in oracle.toml: neighbour, window,
# neighbour, so the fixture reads as "the four in the middle move".
COLUMNS = ("7e10", "clip_x0", "clip_y0", "clip_y1", "clip_x1", "7e1a")


def _window(win, neighbours=(0x0000, 0x0000)):
    case = dict(win)
    case["7e10"], case["7e1a"] = neighbours
    return {k: case[k] for k in COLUMNS}


# The coherent prior windows the routine is really entered from. Neighbours
# carry sentinels throughout: these are the rows a reader looks at first.
PRIOR_WINDOWS = [
    # cold BSS — every word zero, the state before anything has drawn
    _window({k: 0 for k in ROAD_WINDOW}, (0x0000, 0x0000)),
    # already installed: world_painter re-entering on the next frame
    _window(ROAD_WINDOW, (SENTINEL, SENTINEL_ALT)),
    # the mirror window: draw_other_car restoring after a mirrored pose
    _window(MIRROR_WINDOW, (SENTINEL, SENTINEL_ALT)),
    # the road window with draw_pump_counter's raised floor still in place
    _window({**ROAD_WINDOW, "clip_y1": 0x00C8}, (SENTINEL, SENTINEL_ALT)),
    # the road window after clear_clip_top zeroed the top row
    _window({**ROAD_WINDOW, "clip_y0": 0x0000}, (SENTINEL, SENTINEL_ALT)),
]


def setup(mem):
    """No per-run constants — every word is per-case. The two windows go into
    the fixture header so the port compares against the binary's own numbers
    instead of the ones somebody typed into `ClipWin`."""
    return {
        "road_window": ROAD_WINDOW,
        "mirror_window": MIRROR_WINDOW,
        "sentinels": [SENTINEL, SENTINEL_ALT],
        "untouched": ["7e10", "7e1a"],
    }


def cases(rng, n):
    """The five real prior windows, then the full 4^6 alphabet cross product
    with the three overlaps dropped: 4,098 cases.

    `n` is ignored, on `set_target_speed`'s and `career_eligibility`'s
    grounds — the list is a fact about the function (a complete enumeration
    of the declared prior-state alphabet), not a draw, and truncating it
    would silently drop whole words' worth of the cross product. `rng` is
    never consumed, so the fixture does not depend on the seed at all.
    """
    seen = set()
    for case in PRIOR_WINDOWS:
        seen.add(tuple(case[k] for k in COLUMNS))
        yield dict(case)

    def walk(i, acc):
        if i == len(COLUMNS):
            key = tuple(acc)
            if key not in seen:
                seen.add(key)
                yield dict(zip(COLUMNS, acc))
            return
        for v in ALPHABET[COLUMNS[i]]:
            yield from walk(i + 1, acc + [v])

    yield from walk(0, [])


def normalize(case):
    """Keep a shrunk case legal. There is nothing derived here — the six words
    are independent and the routine reads none of them — so any 16-bit value
    is a legal case and normalize only masks. It exists so `shrink` cannot
    hand the poker a value wider than the declaration."""
    for k in COLUMNS:
        case[k] = case[k] & 0xFFFF
    return case
