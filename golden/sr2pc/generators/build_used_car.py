"""Case generator for `build_used_car` (`FUN_1001_42aa`).

The used-car constructor. Three callers; 387 instructions; 53 basic blocks —
the largest routine in SR2's economy. Signature, settled from the machine
code rather than from `abi` (which only sees the paths a cold call happens to
take):

    near u16 build_used_car(u16 model, u16 price, u16 existing)
        model    [bp+4]  index into the used-car spec table, DS:0xa80c
                         stride 0x14. Multiplied by 0x14 with a *signed*
                         `imul`, so a negative model would read below the
                         table; the sweep keeps it non-negative.
        price    [bp+6]  stored raw into the car record's value word (+0).
                         The constructor does *not* add the fitted parts'
                         values to it — only `fit_part` / `pull_part` maintain
                         that invariant afterwards.
        existing [bp+8]  near pointer to a car record to rebuild in place, or
                         0 to allocate a fresh one. This argument is the
                         routine's one real mode switch: it is tested nine
                         times (1001:42b2, 4328, 4395, 43ee, 4446, 4579,
                         45bc, 4619, 4670, 46c7).
    returns          the car record pointer, in ax.

What it does, in order:

1.  `existing ? existing : alloc_car()` (`FUN_1001_423a` — pops the car
    freelist at `DS:0xaa06`, relinks through `+0x28`, bumps `DS:0xaa08`).
2.  record `+2 = model`, `+0 = price`, `+0x24 = 0x28`.
3.  record `+5 = spec[4]` — the body performance class byte.
4.  **quality roll** at `+4`: `q = rand(6)`; while `q == 5`, flip
    `rand(2)` and re-roll `rand(6)` unless the flip came up 1. So 0..4 are
    uniform at 1/6 and 5 is half as likely — the loop at 1001:42e4..4305.
5.  `+0x22 = 1` (engine in and seated).
6.  **appearance roll** at `+0x23`: `rand(9) - 5`, i.e. -5..3, stored as a
    signed byte.
7.  Eight part slots, each: take the node (`existing ? record[slot] :
    alloc_part_node()`, `FUN_1001_3f28` — pops `DS:0xaa0c`, relinks through
    `+6`, bumps `DS:0xaa0e`), write it back into the slot, then fill
    `node+4 = catalog id`, `node+0 = catalog[id].price` (the table at
    `DS:0x4500` stride 10, price at `+2`, hence the binary's `[bx+0x4502]`),
    `node+2 = ` the per-slot factory-wear word from `DS:0x478c..0x479a`
    (`[0, 0, -128, -128, 0, -128, -128, -128]`; -128 is the "brand new"
    sentinel), `node+6 = 0`.

    The catalog ids are bit-fields of spec words 4 and 5 (`+8` and `+0xa` in
    the record, the binary's `[bx-0x57ec]` / `[bx-0x57ea]`), with
    `m = (w4 & 0xe) >> 1` the make index (GM mask 1 -> 0, Ford 2 -> 1,
    Chrysler 4 -> 2):

        +0x06 transmission  w4 6-7    9  + s*3 + m     (catalog 9..20)
        +0x08 engine        w4 8-9    0  + s*3 + m     (catalog 0..8)
        +0x12 tyres         w4 4-5    50 + s           (catalog 50..52)
        +0x0a intake        w4 10-13  24 + s*3 + m,  minus 1 when
                                       s == 8 and m == 4  (1001:44ac)
        +0x0c/0e/10 carbs   w4 14-15  21 + s, one node per carburettor,
                            count = `DS:0x4e6e[intake_s]`
                            = [1,1,3,2,2,1,2,0,0,1,2,1,1,1,1,0]
        +0x1c exhaust       w5 0-4    53 + s*3 + m     (catalog 53..58)
        +0x1e muffler       w5 5-9    59 + s           (catalog 59..60)
        +0x20 differential  w5 10-15  61 + s           (catalog 61..63)

    The catalog is 64 records; subtypes past the ranges above index past the
    end of it and read whatever follows. The sweep does that deliberately in
    two profiles — the oracle's job is to record what the binary does, and a
    port that clamps (as `sr2-core` does) needs to know it is clamping.

8.  Condition bytes: `+0x19..+0x1b = 0` first, then `+0x16..+0x18 = 3`,
    `+0x14..+0x15 = 3`, and `+0x19 + i = 3` for each live carburettor `i`.
    Carb slots above the count are zeroed (`+0x0c + 2i = 0`).
9.  `+0x26 = 0` — no body mods; every listed used car ships unchopped.
10. Only when `existing == 0`: link the car into the owned-car list. If
    `DS:0xaa02` (the active car) is zero the new car becomes it; otherwise
    `record+0x28 = DS:0xaa04` and `DS:0xaa04 = record`.

## The RNG, and why this sweep is reproducible

`rand_below` (`FUN_2a21_6180`) is SR2's only RNG:
`state = state*0x015A4E35 + 1` in the 32-bit word at `DS:0x4a84`, returning
`((state >> 16) & 0x7fff) % n`. Its state is an ordinary pair of DGROUP words,
declared here as `rng_lo` / `rng_hi`, and every case sets both — so the
quality and appearance rolls are a pure function of the case, and B2 holds.
(`n < 1` would reseed from the DOS clock at `FUN_34b0_1f22`; the three call
sites here pass 6, 2 and 9, so that path is unreachable from this entry and
no clock ever enters the fixture.)

The seeds are not drawn at random. They were searched for the *shapes* of the
quality loop, which is the only control flow the RNG drives:

    0x2e / 0x0e / 0x01 : one `rand(6)`, quality != 5 — the common path,
                         chosen to span appearance -5, +3 and the middle.
    0x20               : quality == 5 accepted on the first `rand(2)`.
    0x0b               : one re-roll (1001:42f8 -> 42e4 taken once).
    0x2b               : two re-rolls.
    0x87d              : three re-rolls — the loop iterated, not just entered.

## The heap, and why no real allocator is needed

Both allocators are seven-instruction freelist pops off DGROUP words, so the
generator simply *is* the heap: it writes the car freelist head
(`DS:0xaa06`) and the part freelist head (`DS:0xaa0c`) to addresses in its own
scratch block and chains the nodes itself.

The scratch layout is chosen so the two modes land in the *same* addresses,
which is what makes one set of output columns describe both:

* the car record is always `0xf000` — passed directly as `existing`, or made
  the sole entry of the car freelist so the allocator returns it;
* each of the ten part nodes has a fixed address `0xf030 + 8*i`. In `existing`
  mode they are pre-written into the record's slot words; in allocate mode the
  freelist is chained *in the routine's own allocation order*
  (trans, engine, tyres, intake, carb[n]..carb[0], exhaust, muffler, diff), so
  the same node reaches the same slot either way.

Everything the routine does not write is pre-filled with `0xaaaa`, so a
surviving `0xaaaa` in the fixture is proof the binary left that word alone —
which is the point of sweeping the record as a block rather than field by
field.

## The case grid

An explanatory grid, not a draw: `n` and `rng` are ignored (a fixed grid is a
fact about the function, a sample is not). Three axes:

* **12 spec profiles** — the three makes at their real subtype ranges, plus
  the four carburettor counts the `DS:0x4e6e` table can produce (0, 1, 2, 3 —
  0 and 3 both matter, since a count of 3 skips the slot-clearing loop
  entirely and a count of 0 skips the carb loop entirely), the
  `s == 8 && m == 4` intake fixup at 1001:44ac, an all-zero record, and two
  saturated records whose subtypes run off the end of the 64-record catalog.
  Model indices are spread over 0..15 so the `imul 0x14` addressing is
  exercised rather than assumed.
* **7 RNG seeds**, as above.
* **3 modes** — rebuild in place (`existing = 0xf000`); fresh into an empty
  garage (`existing = 0`, `DS:0xaa02 = 0`, so the car becomes the active
  car); fresh into a garage that already has one (`DS:0xaa02 != 0`, so the
  car is prepended through `DS:0xaa04`).

12 x 7 x 3 = 252 cases, and they reach 53/53 blocks and 387/387 instructions.

The only state the routine reads that the sweep never varies is the
factory-wear table `DS:0x478c..0x479a`; it is an image constant, declared as
`factory_wear` so `probe` accounts for the whole read set, but it is not an
`in` column because a column that is the same in every row is not an input.

Each case also carries a `_mode` key. It is a label for `shrink` output, not
a fixture column — the `[fn.build_used_car] in` list decides what is emitted.
"""

# --- scratch layout (see [struct.usedcar] in oracle.toml) -------------------
CAR = 0xF000            # the car record, 0x2a bytes
NODE0 = 0xF030          # ten 8-byte part nodes, 0xf030..0xf077
NODE_STRIDE = 8
FILL = 0xAAAA           # "the binary did not write here"

# Sentinels for the owned-car list. Never dereferenced by the routine — it
# only tests DS:0xaa02 against zero and copies DS:0xaa04 — so they need no
# backing memory, and they are outside the scratch block on purpose.
OTHER_CAR = 0xF200
OTHER_TAIL = 0xF280

# Node index per car slot; the index is also the node's address slot.
N_TRANS, N_ENGINE, N_INTAKE = 0, 1, 2
N_CARB0, N_CARB1, N_CARB2 = 3, 4, 5
N_TYRES, N_EXHAUST, N_MUFFLER, N_DIFF = 6, 7, 8, 9

# Car-record word index (offset / 2) for each slot pointer.
SLOT_WORD = {
    N_TRANS: 0x06 // 2, N_ENGINE: 0x08 // 2, N_INTAKE: 0x0A // 2,
    N_CARB0: 0x0C // 2, N_CARB1: 0x0E // 2, N_CARB2: 0x10 // 2,
    N_TYRES: 0x12 // 2, N_EXHAUST: 0x1C // 2, N_MUFFLER: 0x1E // 2,
    N_DIFF: 0x20 // 2,
}
NEXT_CAR_WORD = 0x28 // 2

# The spec table, DS:0xa80c stride 0x14; the generator declares 16 records.
SPEC_STRIDE = 0x14
SPEC_RECORDS = 16

# DS:0x4e6e — carburettors per intake subtype. Read from the image, repeated
# here only so the generator can pick intake subtypes for a wanted count and
# chain the freelist to the right length. Verified against the loaded image.
CARBS_PER_INTAKE = (1, 1, 3, 2, 2, 1, 2, 0, 0, 1, 2, 1, 1, 1, 1, 0)


def node_addr(i):
    return NODE0 + NODE_STRIDE * i


# --- spec profiles ---------------------------------------------------------
# (label, model, price, body_class, make_mask, engine, trans, tyre,
#  intake, carb, exhaust, muffler, diff)
#
# make_mask feeds the record's low nibble; the routine's make index is
# (mask & 0xe) >> 1, so 1 -> 0 (GM), 2 -> 1 (Ford), 4 -> 2 (Chrysler), and
# mask 8 -> 4, which is the only way to reach the 1001:44ac fixup.
PROFILES = (
    #                      model price class mask eng tr ty in cb ex mf df
    ("gm_v6_stock",            0, 1050, 0x00,   1,  0, 0, 0, 0, 0, 0, 0, 0),
    ("ford_v6",                1, 1200, 0x01,   2,  0, 1, 1, 1, 1, 0, 0, 1),
    ("chrysler_v8_tri",        2, 2500, 0x02,   4,  1, 2, 2, 2, 2, 1, 1, 2),
    ("gm_hot_dual",            3, 3200, 0x03,   1,  2, 3, 2, 3, 2, 1, 1, 2),
    ("ford_dual",              4, 1875, 0x01,   2,  2, 2, 1, 4, 1, 1, 0, 1),
    ("chrysler_fuel_inj",      5,  995, 0x02,   4,  1, 1, 0, 7, 0, 0, 1, 0),
    ("chrysler_blown",         6, 4000, 0x02,   4,  0, 0, 0, 8, 0, 1, 0, 1),
    ("blown_make4_fixup",      7, 4100, 0x04,   8,  1, 1, 1, 8, 1, 1, 1, 1),
    ("gm_twin_carb",           8, 2750, 0x05,   1,  2, 3, 2,10, 2, 1, 1, 2),
    ("all_zero",               9,    0, 0x00,   0,  0, 0, 0, 0, 0, 0, 0, 0),
    ("saturated_tri",         11, 9999, 0x80,   4,  3, 3, 3, 2, 3,31,31,63),
    ("all_ones",              15, 0xFFFF, 0xFF, 0xF, 3, 3, 3,15, 3,31,31,63),
)

# --- RNG seeds -------------------------------------------------------------
# (seed, why). See the docstring; found by exhaustive search over the LCG.
SEEDS = (
    0x0000002E,   # quality 0, appearance -5     (both extremes low)
    0x0000000E,   # quality 0, appearance +3     (appearance high)
    0x00000001,   # quality 4, appearance -1     (ordinary middle)
    0x00000020,   # quality 5, accepted first flip
    0x0000000B,   # quality 5 after one re-roll
    0x0000002B,   # two re-rolls
    0x0000087D,   # three re-rolls
)

# --- modes -----------------------------------------------------------------
# (label, existing, active_car_in)
MODES = (
    ("rebuild", CAR, 0),          # existing != 0: no allocation, no list link
    ("fresh_empty_garage", 0, 0),        # DS:0xaa02 == 0 -> becomes active car
    ("fresh_second_car", 0, OTHER_CAR),  # DS:0xaa02 != 0 -> prepend via 0xaa04
)


def _pack(p):
    """Spec words 4 and 5 from a profile row."""
    (_, _, _, _, mask, eng, tr, ty, intake, cb, ex, mf, df) = p
    w4 = ((mask & 0xF)
          | (ty & 3) << 4
          | (tr & 3) << 6
          | (eng & 3) << 8
          | (intake & 0xF) << 10
          | (cb & 3) << 14)
    w5 = (ex & 0x1F) | (mf & 0x1F) << 5 | (df & 0x3F) << 10
    return w4, w5


def setup(mem):
    """No per-run constants to write — the spec table is per-case. Returns the
    scratch addresses so a consuming test can index the pointer columns."""
    return {
        "car": CAR,
        "nodes": [node_addr(i) for i in range(10)],
        "node_slot_order": ["trans", "engine", "intake", "carb0", "carb1",
                            "carb2", "tyres", "exhaust", "muffler", "diff"],
        "fill": FILL,
        "other_car": OTHER_CAR,
        "other_tail": OTHER_TAIL,
    }


def cases(rng, n):
    """The grid; `rng` and `n` are ignored (see the module docstring)."""
    for pi, p in enumerate(PROFILES):
        w4, w5 = _pack(p)
        intake_s = (w4 >> 10) & 0xF
        for seed in SEEDS:
            for mode, existing, aa02 in MODES:
                yield {
                    "profile": pi,
                    "model": p[1],
                    "price": p[2],
                    "body_class": p[3],
                    "existing": existing,
                    "w4": w4,
                    "w5": w5,
                    "carbs": CARBS_PER_INTAKE[intake_s],
                    "seed": seed,
                    "aa02_in": aa02,
                    "aa04_in": OTHER_TAIL if aa02 else 0,
                    # not a fixture column, only a label for shrink output
                    "_mode": mode,
                }


def normalize(case):
    """Repair a shrunk case: the packed spec words and the carb count are
    derived, and `existing` is a mode flag rather than a free integer."""
    case["profile"] %= len(PROFILES)
    case["existing"] = CAR if case["existing"] else 0
    if case["existing"]:
        case["aa02_in"] = 0
    case["aa04_in"] = OTHER_TAIL if case["aa02_in"] else 0
    case["model"] %= SPEC_RECORDS
    case["w4"] &= 0xFFFF
    case["w5"] &= 0xFFFF
    case["carbs"] = CARBS_PER_INTAKE[(case["w4"] >> 10) & 0xF]
    return case


def apply(mem, case):
    carbs = case["carbs"]

    # --- the spec table: one record written, the rest left zero -------------
    spec = [0] * (SPEC_STRIDE * SPEC_RECORDS)
    base = SPEC_STRIDE * (case["model"] % SPEC_RECORDS)
    spec[base + 4] = case["body_class"] & 0xFF
    spec[base + 8] = case["w4"] & 0xFF
    spec[base + 9] = case["w4"] >> 8
    spec[base + 10] = case["w5"] & 0xFF
    spec[base + 11] = case["w5"] >> 8
    mem.set("spec_table", spec)

    # --- the car record ----------------------------------------------------
    # 0xaaaa everywhere, so any word the routine leaves alone is visible.
    rec = [FILL] * 21
    rec[NEXT_CAR_WORD] = 0      # so alloc_car sees the freelist end here
    if case["existing"]:
        # Rebuild mode: the slot pointers must already be live nodes.
        for i, w in SLOT_WORD.items():
            rec[w] = node_addr(i)
    mem.set("usedcar.rec", rec)

    # --- the ten part nodes ------------------------------------------------
    nodes = [FILL] * 40
    # Allocation order, exactly as the routine walks the slots:
    #   trans, engine, tyres, intake, carb[n]..carb[0], exhaust, muffler, diff
    order = [N_TRANS, N_ENGINE, N_TYRES, N_INTAKE]
    order += [N_CARB0 + i for i in range(carbs - 1, -1, -1)]
    order += [N_EXHAUST, N_MUFFLER, N_DIFF]
    # Chain the freelist through each node's +6 word (word index 4*i + 3).
    for a, b in zip(order, order[1:]):
        nodes[4 * a + 3] = node_addr(b)
    nodes[4 * order[-1] + 3] = 0
    mem.set("usedcar.nodes", nodes)

    # --- heap heads and counters -------------------------------------------
    mem.set("car_free", CAR)          # the record is the whole car freelist
    mem.set("car_live", 0)
    mem.set("part_free", node_addr(order[0]))
    mem.set("part_live", 0)
    mem.set("active_car", case["aa02_in"])
    mem.set("car_tail", case["aa04_in"])

    # --- the LCG state -----------------------------------------------------
    mem.set("rng_lo", case["seed"] & 0xFFFF)
    mem.set("rng_hi", (case["seed"] >> 16) & 0xFFFF)
