"""Case generator for `drive_frame_driver_interactive` (`FUN_2a21_9b0e`).

The arm `FUN_1001_8d9e` picks at `1001:8e74` when `b7ae == 0` and
`DS:0x1bc8 != 4` — the interactive drive rather than the race or the attract
loop (`sr2-symbols.md:857`). Eight instructions, one basic block, one read,
five stores, `retf`:

    2a21:9b0e  sub  ax, ax
    2a21:9b10  mov  [0xa31e], ax          ; 0
    2a21:9b13  mov  [0xbc4c], ax          ; 0
    2a21:9b16  mov  [0xb7ec], ax          ; 0
    2a21:9b19  mov  [0xa7d8], 0x3c        ; 60
    2a21:9b1f  mov  ax, [0xa0fe]
    2a21:9b22  mov  [0xb864], ax
    2a21:9b25  retf

No arguments, no return value, no branch. So the *only* state the result can
depend on is the single word `DS:0xa0fe`, and everything else in the fixture
is there to witness a negative.

## The five stores are not five scalars

This is the fact the atlas does not have, and the reason the destination
addresses look arbitrary. Two sibling routines index a word array:

    FUN_2a21_9b96 (2a21:9b96)   bx = [0xa7d8] * 2 ; ax  = [bx - 0x4814]
                                bx = [0xa31e] * 2 ; ax -= [bx - 0x4814]
    pool_bookkeeping_b (9b56)   bx = [0xa7d8] * 2 ; [bx - 0x4814] = ...
                                                    [bx - 0x4812] is bx's +1

`0x10000 - 0x4814 = 0xb7ec`, so the array is based at `DS:0xb7ec` and is
indexed by `pool2_depth` and by `pool1_depth`. Read the five stores through that:

    pool1_depth = 0                 index A := 0
    array[0]  = 0            ( = 0xb7ec, the element index A now names)
    bc4c = 0
    pool2_depth = 0x3c              index B := 60
    array[60] = [a0fe]       ( = 0xb7ec + 2*0x3c = 0xb864, index B's element)

`0xb7ec` and `0xb864` are element 0 and element 60 of one array, not two
unrelated globals — which is what `sr2-data-map.md` currently lists them as
(`p_menu_context_shared4_w1` at `ds:b7ec`, `p_menu_context_shared5_w2` at
`ds:b864`, no relation recorded). The relation is read off two other
routines' *addressing modes*, so it is structure, not purpose: what the
array holds is still unknown and the declarations keep bare DGROUP offsets
(B9). What it buys the fixture is the memset trap in the middle — see below.

## What a wrong port looks like, precisely

There are three near-identical routines in this cluster and 12 callers spread
across them. The obvious port mistake is to notice the similarity and write
one `reset()` helper. The three differ in exactly the words this fixture
declares:

| | `pool1_depth` | `bc4c` | `array[0]` | `pool2_depth` | `a0fe` | `array[60]` |
|---|---|---|---|---|---|---|
| `FUN_2a21_9940` (2a21:9940) | 0 | 0 | 0 | 0x3c | **:= 0xfde8** | 0xfde8 |
| **`FUN_2a21_9b0e`** (this) | 0 | **0** | **0** | 0x3c | *read only* | *[a0fe]* |
| `menu_context` (2a21:9b26) | 0 | *read only* | **:= bc4c** | 0x3c | *read only* | *[a0fe]* |

So the two discriminations this fixture is built around are:

1. **`a0fe` is read and never written.** It is declared in both `in` and
   `out` and every case seeds it with a value that is not `0xfde8`. A port
   that fused this routine with `FUN_2a21_9940` writes `0xfde8` there and
   fails on the first row. This is also why `array[60]` is *not* a constant
   column: it must track `a0fe` bit for bit, and the 38-value bit sweep in
   phase A exists to prove all sixteen bits make the trip (a port that
   truncates to a byte, sign-extends, or masks a flag off the top is caught
   by the walking-ones and walking-zeros halves respectively).

2. **`bc4c` is written, `array[0]` gets zero and not `bc4c`.** A port that
   fused this with `menu_context` leaves `bc4c` alone and copies it into
   `array[0]`. Every case therefore seeds `bc4c` non-zero and distinct from
   `array[0]`'s seed, so the fused port's two columns are both wrong and the
   correct port's are both zero. With `bc4c` seeded zero — the state cold
   BSS is actually in — those two implementations are indistinguishable,
   which is the whole argument for seeding priors at all.

3. **Exactly five words move.** Twelve further columns are declared in both
   `in` and `out` and seeded with values no routine in this family produces:
   `a0fc`, `a31c`, `a320`, `a7d6`, `a7da`, `bc4a`, `bc4e` on either side of
   the three scalars, and `array[-1]`, `array[1]`, `array[29]`, `array[59]`,
   `array[61]` (`b7ea`, `b7ee`, `b826`, `b862`, `b866`) inside and around the
   array. The array probes are the ones with teeth: a port that models the
   reset as "clear the ring, then set the cursors" — the natural Rust
   spelling, `self.slots.fill(0)` — clobbers `array[1..60]` and fails on
   `b7ee`/`b826`/`b862` while every other column stays green. `probe`'s
   "set by the cases but never seen touched" line is the positive statement
   of the same fact. `a7d6` and `a7da` were already declared in `[words]`
   for other functions and are reused rather than duplicated.

## What this fixture does NOT discriminate against

Being blunt about it, since the routine is eight instructions long:

* **Store order.** The five destinations are distinct, so no case can
  observe that `pool1_depth` is written before `pool2_depth`. A port may store them in any
  order and this fixture cannot tell.
* **Anything about `array[1..59]` other than "not written here".** The
  memset trap proves this routine leaves them alone. It says nothing about
  what they hold or who fills them; `pool_bookkeeping_b` does that and needs
  its own fixture.
* **The meaning of `0x3c`.** It is swept as a constant, and the fixture pins
  the number. Whether 60 is a count, a midpoint, or a frame budget is not a
  question a sweep of this routine can ask, and nothing here answers it.
* **Whether the caller-visible effect is right.** This is a state reset with
  no return value. A port can pass every row here and still call it at the
  wrong point in the frame.

## The domain, and why it is not swept exhaustively

The read set is one word, so the domain in the sense that matters is the
65,536 values of `a0fe`, and unlike `set_target_speed`'s one-byte domain that
is too many rows to put in a Rust `const` for a routine whose dependence on
it is a `mov`/`mov` pair. What is swept instead is a **complete bit basis**:
all 16 walking ones and all 16 walking zeros, plus `0x0000`, `0xffff`,
`0xfde8` (the sibling's constant, the discriminator above), `0x003c` (the
other constant in the routine, so a port that crossed the two is caught),
`0x5aa5` and `0xa55a`. For a pure copy that is exhaustive in the only way
that can fail: any per-bit defect — mask, truncate, sign-extend, swap — shows
on at least one of those 38 rows. A defect that is *not* per-bit (a lookup
table keyed on the whole word) is not covered, and no realistic port has one.

The prior state is then swept exhaustively over a declared alphabet, the
`set_road_clip` shape: each of the five written words takes one of three
values — zero, the value the routine will write, and a sentinel — full cross
product, 3^5 = 243, de-duplicated. The "value the routine will write" entry
is the idempotence row: a port whose store is missing is invisible unless
some case enters with the wrong value there, and a port whose store is an
OR or an increment is invisible unless some case enters with the right one.

Neither phase consumes `rng`. Phases A, B and C are a fixed **286** cases
(38 + 243 + 5, no duplicates between them) and the fixture up to `-n 286` is
seed-independent, which is the strongest form of B2 there is. Above that a
top-up draws `a0fe` and the five priors uniformly over the full 16-bit range;
it adds no new kind of evidence, only volume.

## Measured, not asserted

286 rows replayed against the independent Python model above: 0 mismatches.
The four wrong ports named in this docstring, replayed against the same 286
rows: `FUN_2a21_9940`-fused disagrees on 284 (the two survivors are the
idempotence rows where `a0fe` already holds `0xfde8`), `menu_context`-fused
on 203, `slots.fill(0)` on 284 (the two survivors are the rows whose
neighbour profile is all-zero, which is exactly why there are two profiles),
`pool2_depth` not reset on 202. A byte-truncated copy of `a0fe` disagrees on 275 and
a sign-extended one on 268 — that pair is what the walking-ones/walking-zeros
split buys.

## Coverage

`cov` reports **1/1 blocks, 8/8 instructions**. That is the whole function
and it is not a credit: there is no branch, so a single case reaches every
block and the number says only that the routine was called. The evidence in
this fixture is the column-by-column agreement, not the coverage figure —
`screen_roll`'s point, and it applies here with even less to hide behind.
"""

# --- the routine's own constants, so a consumer reads them out of the
# fixture header instead of retyping them (2a21:9b0e disassembly above) ---
CURSOR_B_RESET = 0x3C          # -> pool2_depth
CURSOR_A_RESET = 0x0000        # -> pool1_depth
ARRAY_BASE = 0xB7EC            # DS offset of array[0]; pool2_depth/pool1_depth index it
ARRAY_INDEX_OF_B864 = 0x3C     # (0xb864 - 0xb7ec) // 2

# FUN_2a21_9940's constant. Present in the a0fe alphabet on purpose: it is
# the value the *fused* port would write, so it must appear as an input that
# the correct port leaves alone.
SIBLING_CONSTANT = 0xFDE8

# Values no routine in this family produces.
SENT = 0x5AA5
SENT_ALT = 0xA55A

# The five words the routine writes, in store order, with what it writes.
# b864's value is a0fe and is filled per case.
WRITTEN = ("pool1_depth", "bc4c", "pool_mark0", "pool2_depth", "b864")

# Columns that must come back exactly as they went in. Distinct values so a
# store to the wrong neighbour names itself instead of just failing.
UNTOUCHED = {
    "a0fc": 0xD001,
    "a31c": 0xD002,
    "a320": 0xD003,
    "a7d6": 0x5D04,   # declared i16 elsewhere: kept positive so it reads sanely
    "a7da": 0xD005,
    "b7ea": 0xD006,   # array[-1]
    "b7ee": 0xD007,   # array[1]    \
    "b826": 0xD008,   # array[29]    > the fill(0) trap
    "b862": 0xD009,   # array[59]   /
    "b866": 0xD00A,   # array[61]
    "bc4a": 0xD00B,
    "bc4e": 0xD00C,
}

# A second neighbour profile: all zero. Proves the "untouched" result is not
# an artefact of the sentinels themselves being unusual, and covers the state
# cold BSS is really in.
UNTOUCHED_ZERO = {k: 0x0000 for k in UNTOUCHED}

# Column order == `in` / `out` in oracle.toml: address order, so the fixture
# reads as three scalars and an array with its neighbours around each.
COLUMNS = (
    "a0fc", "a0fe",
    "a31c", "pool1_depth", "a320",
    "a7d6", "pool2_depth", "a7da",
    "b7ea", "pool_mark0", "b7ee", "b826", "b862", "b864", "b866",
    "bc4a", "bc4c", "bc4e",
)


def _bit_basis():
    """All 16 walking ones, all 16 walking zeros, and the six named values.

    A pure 16-bit copy is proved by a basis, not by a range: every mask,
    truncation, sign-extension or byte swap changes at least one of these.
    """
    vals = [1 << b for b in range(16)]
    vals += [0xFFFF ^ (1 << b) for b in range(16)]
    vals += [0x0000, 0xFFFF, SIBLING_CONSTANT, CURSOR_B_RESET, SENT, SENT_ALT]
    seen, out = set(), []
    for v in vals:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return tuple(out)


A0FE_ALPHABET = _bit_basis()

# Per-word prior alphabet for phase B: zero, the value the routine writes
# there, and a sentinel. `b864`'s middle entry is the phase-B `a0fe` value,
# so "already correct" is a real row for it too.
PHASE_B_A0FE = SENT
PRIOR_ALPHABET = {
    "pool1_depth": (0x0000, 0x0001, SENT_ALT),   # 0 is both "zero" and "already right"
    "bc4c": (0x0000, 0x0001, SENT_ALT),
    "pool_mark0": (0x0000, 0x0001, SENT_ALT),
    "pool2_depth": (0x0000, CURSOR_B_RESET, SENT_ALT),
    "b864": (0x0000, PHASE_B_A0FE, SENT_ALT),
}

# Phase-A prior: every written word holds something the routine must change,
# so all five stores are visible on every one of the 38 bit-basis rows.
PHASE_A_PRIOR = {
    "pool1_depth": 0xBEEF,
    "bc4c": 0xCAFE,
    "pool_mark0": 0xFACE,
    "pool2_depth": 0x0001,        # not 0x3c
    "b864": None,          # filled with ~a0fe: always differs from the target
}


def _case(a0fe, prior, neighbours):
    case = dict(neighbours)
    case["a0fe"] = a0fe & 0xFFFF
    for k in WRITTEN:
        case[k] = prior[k] & 0xFFFF
    return {k: case[k] for k in COLUMNS}


def setup(mem):
    """No per-run constants — every column is per-case. The routine's own two
    immediates and the array geometry go into the fixture header so the port
    compares against the numbers in the image rather than retyped ones."""
    return {
        "cursor_a_reset": CURSOR_A_RESET,
        "cursor_b_reset": CURSOR_B_RESET,
        "array_base": ARRAY_BASE,
        "array_index_of_b864": ARRAY_INDEX_OF_B864,
        "sibling_constant": SIBLING_CONSTANT,
        "written": list(WRITTEN),
        "untouched": sorted(UNTOUCHED),
        "sentinels": [SENT, SENT_ALT],
    }


def cases(rng, n):
    """286 fixed cases, then a top-up to `n`.

    Phase A (38) — the bit basis on `a0fe`, hostile priors on all five
    written words, sentinel neighbours: proves the copy and all five stores.
    Phase B (243) — the 3^5 prior cross product with `a0fe` fixed:
    proves the five outputs do not depend on prior state.
    Phase C (5) — the states the routine is really entered from, run against
    both neighbour profiles where it matters.

    `rng` is untouched until the top-up, so `-n 286` and below is seed
    independent.
    """
    seen = set()

    def emit(case):
        key = tuple(case[k] for k in COLUMNS)
        if key in seen:
            return None
        seen.add(key)
        return case

    # --- phase A: the bit basis -------------------------------------------
    for v in A0FE_ALPHABET:
        prior = dict(PHASE_A_PRIOR)
        prior["b864"] = v ^ 0xFFFF
        case = emit(_case(v, prior, UNTOUCHED))
        if case:
            yield case

    # --- phase B: the prior cross product ---------------------------------
    keys = WRITTEN

    def walk(i, acc):
        if i == len(keys):
            case = emit(_case(PHASE_B_A0FE, dict(zip(keys, acc)), UNTOUCHED))
            if case:
                yield case
            return
        for v in PRIOR_ALPHABET[keys[i]]:
            yield from walk(i + 1, acc + [v])

    yield from walk(0, [])

    # --- phase C: witnessed entry states ----------------------------------
    # cold BSS: every word zero, including the read. Everything the routine
    # writes is already zero except pool2_depth, so this row is the one that pins
    # the 0x3c on its own.
    yield from _yield(emit, _case(
        0x0000,
        {"pool1_depth": 0, "bc4c": 0, "pool_mark0": 0, "pool2_depth": 0, "b864": 0},
        UNTOUCHED_ZERO))
    # immediately after FUN_2a21_9940: the idempotence row. Output must equal
    # input in all six principal columns, 0xfde8 included.
    yield from _yield(emit, _case(
        SIBLING_CONSTANT,
        {"pool1_depth": 0, "bc4c": 0, "pool_mark0": 0,
         "pool2_depth": CURSOR_B_RESET, "b864": SIBLING_CONSTANT},
        UNTOUCHED))
    # immediately after menu_context (2a21:9b26): bc4c non-zero and copied
    # into array[0]. The correct routine zeroes both; the fused port zeroes
    # neither. Run on both neighbour profiles.
    for neigh in (UNTOUCHED, UNTOUCHED_ZERO):
        yield from _yield(emit, _case(
            0x1234,
            {"pool1_depth": 0, "bc4c": 0x7777, "pool_mark0": 0x7777,
             "pool2_depth": CURSOR_B_RESET, "b864": 0x1234},
            neigh))
    # mid-run: both cursors walked off their reset values by
    # pool_bookkeeping_a/b, array interior dirty.
    yield from _yield(emit, _case(
        0x0ABC,
        {"pool1_depth": 0x0007, "bc4c": 0x0042, "pool_mark0": 0x1111,
         "pool2_depth": 0x0039, "b864": 0x2222},
        UNTOUCHED))

    # --- top-up: volume, not new evidence ---------------------------------
    while len(seen) < n:
        prior = {k: rng.randrange(0x10000) for k in WRITTEN}
        case = emit(_case(rng.randrange(0x10000), prior, UNTOUCHED))
        if case:
            yield case


def _yield(emit, case):
    case = emit(case)
    if case:
        yield case


def normalize(case):
    """Keep a shrunk case legal. Nothing here is derived from anything else —
    the routine reads one word and branches on none — so any 16-bit value is
    a legal case for every column and `normalize` only masks. It exists so
    `shrink` cannot hand the poker a value wider than the declaration."""
    for k in COLUMNS:
        case[k] = case[k] & 0xFFFF
    return case
