"""Case generator for `rand_below` (`FUN_2a21_6180`).

The game's only random source, and the one every other simulation oracle sits
downstream of: 28 callers, from the course generator's furniture rolls to the
challenge screen's accept test. Far-cdecl, one word argument `n`, returns AX.

What it touches is exactly two things — the argument, and the 32-bit LCG state
at `DS:0x4a84` (declared `rng_lo` / `rng_hi`). Registry entry:

    seed = seed * 0x015A4E35 + 1        (through the runtime's 32x32 helper
                                         FUN_44b0_2590, so plain mod 2^32)
    return (seed >> 16 & 0x7fff) % n

The state is both input and output. That is the reason this fixture is worth
having at all: a `rand()` oracle that only pinned the return value would let a
port drift on the state and stay green for one call.

**`n < 1` takes the other arm** — reseed from the DOS clock, return 0xffff.
That arm is deliberately not swept. It reads the wall clock, so it has no
fixed answer to pin; `FUN_1dcb_2866` uses it exactly once, on the way out of a
"replay the saved course" call, purely to make the *next* course
unpredictable; and the port seeds explicitly via `Sr2Rng::new` instead of
modelling it (`course.rs` even `debug_assert!`s `n >= 1`). Expect `cov` to
report the reseed block unreached — that is the deliberate one.

The `n < 1` test is signed, which is the trap worth naming: the argument is a
16-bit word, so `n = 0x8000` is *negative* and reseeds. Every `n` swept here
is therefore in `1 ..= 0x7fff`, and `0x7fff` is included because it is the
largest value that does not fall off that edge.

## The sweep

`n` is a curated list rather than a draw, because the callers' `n` values are
a curated list: the literals the game actually passes (2, 3, 5, 9, 0x40, 0x50,
100 — see docs/sr2-race-menu.md and docs/sr2-cruise-world.md) plus the
arithmetic ones like `(-(aggr - 0xf) >> 2) + 2`, which lands in 2..6. To those
are added the values that make the *arithmetic* interesting rather than the
game: `1` (the degenerate case — always 0, and a port that computed `% n` with
`n` unchecked would still pass, but one that special-cased it wrongly would
not), a power of two either side of the mask (`0x4000`, `0x8000` is excluded
as negative), and `0x7fff` / `0x7ffe`, where the modulo bias is at its most
extreme and `(seed >> 16) & 0x7fff` can equal `n` exactly or fall one short.

Seeds are half fixed and half drawn. The fixed ones are the states no draw
would produce and every off-by-one lives in: `0`, `1`, `0xffffffff`,
`0x7fffffff`, `0x80000000`, and `0x12345678` (the seed the port's existing
`RNG_SEQ` test uses, so the two fixtures overlap on at least one chain). Two
more are *derived*: seeds chosen so that the next state's high word has bit 15
set, which is the only way to prove the `& 0x7fff` mask is applied and not
merely decorative — with an unmasked high word the result would differ for
every `n` that is not a power of two. Because the recurrence is invertible
(0x015A4E35 is odd), those are computed exactly rather than searched for.

The random top-up draws full 32-bit seeds against the whole `n` list. Any
32-bit value is a legal state: the game never assigns the seed except through
the clock reseed, so there is no invariant among its bits to preserve, and
that is why this generator has no `normalize` — no field here is derived from
another.

The fixed grid is 8 seeds x 16 `n` values = 128 cases, so `-n 128` is exactly
the deterministic part and anything above it is top-up seeds (`-n 240`, the
project's usual width, adds seven).

## Coverage

`cov` reports 2/3 blocks, 27/40 instructions. The one unreached block is
`2a21:618e` — the fallthrough of the `jg` at the entry, i.e. the `n < 1`
clock-reseed arm described above. It is unreachable by construction and
should stay that way.
"""

MUL = 0x015A_4E35
INV = pow(MUL, -1, 1 << 32)     # the recurrence is invertible: MUL is odd

# Every literal the callers pass, plus the arithmetic edges of the modulo.
NS = (1, 2, 3, 4, 5, 6, 7, 9, 10, 0x40, 0x50, 100, 0x1000, 0x4000, 0x7FFE, 0x7FFF)


def _seed_yielding(hi_word):
    """The state whose *successor* has `hi_word` as its high 16 bits."""
    return ((hi_word << 16) - 1) * INV % (1 << 32)


FIXED_SEEDS = (
    0x0000_0000,
    0x0000_0001,
    0xFFFF_FFFF,
    0x7FFF_FFFF,
    0x8000_0000,
    0x1234_5678,            # the port's own RNG_SEQ chain starts here
    _seed_yielding(0xFFFF),  # next state's high word is all ones ...
    _seed_yielding(0x8000),  # ... and bit 15 alone: the mask, proved
)


def _case(seed, m):
    return {"rng_lo": seed & 0xFFFF, "rng_hi": (seed >> 16) & 0xFFFF, "n": m}


def cases(rng, n):
    emitted = 0
    for seed in FIXED_SEEDS:
        for m in NS:
            yield _case(seed, m)
            emitted += 1
    while emitted < n:
        seed = rng.getrandbits(32)
        for m in NS:
            yield _case(seed, m)
            emitted += 1
