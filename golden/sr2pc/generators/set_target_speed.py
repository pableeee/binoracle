"""Case generator for `set_target_speed` (`FUN_1001_cb00`).

The rival's brake. SR2 has no deceleration ramp: every arm of
`powertrain_step` (`FUN_1001_cb98`) and of the cruise mover that wants the
other car *slower* snaps its speed with this routine, so all six call sites
are "go this fast, now". Far frame reached by `push cs ; call 0xcb00`
(`1001:cc1b`, `1001:cc7f`), two words of arguments: `target` at `[bp+6]` and
a **near** pointer to the powertrain struct at `[bp+8]`. Every observed call
site pushes `0xa1e4` — the *opponent's* struct ([struct.powertrain]), not the
player's `0xa100`; the routine is pointer-clean, but sweeping the address the
game actually passes is what the fixture is for.

What it does, in the struct's own field names:

    gear = 1
    loop:
        ratio = ratios[gear]                    -> +0x40
        rpm   = ratio * target                  -> +0x0e   (16-bit IMUL, AX only)
        if bands[gear][1].hi > rpm: goto pick
        if gear != gear_count: gear++; continue
        band = 2; accel = bands[gear][2].accel  # top gear, over the powerband
        goto store
    pick:
        band = (rpm >= bands[gear][1].lo)       -> +0x42 and DS:0x9704
        accel = bands[gear][band].accel         -> +0x14
    store:
        speed = rpm / ratio                     -> +0x00   (IDIV, signed)

so it is a *search*, not a formula: the lowest gear from 2nd (index 1) whose
row-1 powerband ceiling is still above `ratio*target`. The band index lands
in two places, the struct field `+0x42` and the loose word `DS:0x9704`, and
both are in `out` because a port that updated only one would stay green on
this call and diverge on the next `powertrain_step`.

**`band_hi` (`+0x12`) is the negative result this fixture exists to pin.**
`cb68..cb8f` writes `+0x42`, `+0x14`, `+0x0e`, `+0x40` and `+0x00`, and
nothing else — the band *ceiling* keeps whatever the last integration left
there, which is why a snapped-down car steps its band again on the very next
tick. sr2pc's port got this wrong once (`race.rs::set_speed`, fixed by
`check_powertrain_step.py`). So `apply` seeds `+0x12` with `0x5AA5`, a value
no table produces, and `band_hi` is declared in both `in` and `out`: the
fixture records the sentinel going in and coming back out unchanged. A port
that writes the ceiling fails the vector instead of failing a later one.

## The tables

Not synthesised. The twelve tables below are the real output of
`build_powertrain` (`FUN_1001_c294`), captured with
`binoracle emit build_powertrain --format jsonl` and reduced to the plain
build — no bonus parts, stock axle, `weight=4`, `wear=0` — for the full
transmission-tier x engine-tier cross product (4 x 3). That cross product is
the whole domain of shapes the routine can ever see:

* trans tier 0/1 -> `gear_count = 3`, tier 2/3 -> `gear_count = 4`, which is
  the loop bound and therefore the only thing that decides whether the
  top-gear arm at `1001:cb42` is reached at gear 3 or gear 4;
* engine tier -> the powerband window, 2900-4500 / 2900-5000 / 2500-5200
  (`DS:0x5288`), which is what `[si+2] > cx` compares against;
* tier 3's ratio spread is the close-ratio one (`0x5242`), so gear 1 is
  ~162-179 where every other tier is ~200-232 — a different shift point.

`ratios[0]` and, on 3-gear boxes, `ratios[4]` are `28500`; the search starts
at gear 1 and stops at `gear_count`, so neither is ever indexed. Nothing here
seeds a zero ratio: the routine's last instruction is `idiv [bx+0x40]`, so
`ratios[gear] == 0` is a divide-error, not a divergence — a state the builder
cannot produce and the sweep must not invent. `normalize` re-derives the
table wholesale for the same reason.

## The sweep

`target` is swept exhaustively over `0 ..= 0xa2` against all twelve tables:
1,956 cases, the entire input domain. Exhaustive rather than sampled because
the domain is one byte wide and every interesting value is a *quotient*
boundary — the exact target at which `ratio*target` first reaches a gear's
`lo` or `hi` — and those boundaries sit at different integers for each of the
twelve tables. A curated list would have to re-derive them, i.e. re-implement
the function inside its own generator.

The bounds are the callers', not arbitrary. All seven `push cs ; call 0xcb00`
sites in the image (`1001:cc1a`, `cc7e`, `d11c`, `d1fe`, `d710`, `d885`,
`dbee` — decoded from the bytes, not from the call graph) push `0xa1e4` first
and then a target that is one of: the literal `0x3b`; `max(a100, 0x32)`;
`max(a1e4 - 0x0a, 0x0a)`; `max(a1e4 - 0x1e, 0x0a)`; `b8e4 - 3`; or `DI` at
`d885`, which is the only one not traced to a bound.

* `0` is the degenerate case — `rpm = 0`, below every `lo`, so band 0, accel
  from row 0, and `0 / ratio = 0`;
* the game's speed values are capped at `0x82` by the speed LUT
  (`max_rpm_metric` clamps to `0x82`, `DS:0x8016` is that long), so every
  traced target above is `<= 0x82`;
* the sweep runs to `0xa2 = 0x82 + 0x20` anyway, to cover the `a100 + 0x20`
  arm sr2-traffic.md documents in its mover pseudocode. **That arm was not
  found in the bytes** — no `add ax,0x20` sits near any of the seven call
  sites — so `0x83..0xa2` is headroom, not a witnessed domain. It is swept
  because it is cheap and because it is where the 16-bit overflow lives.

That overflow is the edge worth naming: `imul word ptr [bp+6]` keeps **AX
only**, so `ratio*target` is a 16-bit signed wrap, and the highest-ratio
table (trans 0 / engine 0, `ratios[1] = 232`) wraps at `target = 142`
(232*142 = 32944). The wrapped rpm is negative; every compare in the routine
is signed (`jg`, `jl`), so gear 1's ceiling "holds" it, band 0 is selected,
and `+0x00` comes back a *negative* speed (-140 at that case). 91 of the
1,956 vectors are in that regime. The `idiv` cannot fault there: `|rpm| <=
32767` and the smallest reachable ratio is 48, so the quotient always fits —
but a port doing this in `i32` will not reproduce it, which is exactly why
the rows are in the fixture rather than clipped out of it.

The literals the callers pass — `0x3b` (`1001:cc16`, the town clamp), `0x32`
(the mover's "hold at least 50") and `0x0a` (the two subtract-and-floor
arms) — are inside the swept range and need no special-casing.

## Coverage

Nothing is deliberately left unswept. Measured: **11/11 blocks, 61/61
instructions**. For a 3-gear table with `ratios[1] = 232`, `lo = 2900`,
`hi = 4500`, `ratios[3] = 58`:

| block | arm | reached by |
|---|---|---|
| `cb00` / `cb0d` / `cb82` | entry, loop head, store | every case |
| `cb5a` / `cb68` | rpm under this gear's ceiling | most cases |
| `cb66` -> `cb75` | rpm below `lo`: band 0 | `target <= 12` |
| `cb60` | rpm inside the band: band 1 | `target = 13..19` |
| `cb35` / `cb3d` | ceiling reached, gear remains | `target >= 20` (shift 1->2) |
| `cb42` | ceiling reached at top gear: band 2 | `target >= 78` |
"""

# --- real build_powertrain output, one plain build per (trans, engine) tier --
#
# capture: binoracle emit build_powertrain --format jsonl -n 24, rows with
#   axle=0 intake=4 carb=1 headers=0 muffler=-1 diff=0 weight=4 wear=0
#   appearance=0 chop=0 front=0 rear=0
# each `bands` row is 5 gears x 3 bands x (lo, hi, accel, accel2), flat.

TABLES = [
    {   # trans 0 (3-speed automatic), engine 0 — redline 4500, band 2900-4500
        "trans": 0, "engine": 0, "gear_count": 3,
        "ratios": [28500, 232, 116, 58, 28500],
        "bands": [
            [0, 2900, 380, 380, 2900, 4500, 380, 380, 4500, 5700, 380, 380],
            [0, 2900, 182, 114, 2900, 4500, 456, 114, 4500, 5700, 45, 114],
            [0, 2900, 45, 76, 2900, 4500, 228, 76, 4500, 5700, 22, 76],
            [0, 2900, 15, 38, 2900, 4500, 76, 38, 4500, 5700, 7, 38],
            [0, 2900, 10, 53, 2900, 4500, 53, 53, 4500, 5700, 5, 53],
        ],
    },
    {   # trans 0, engine 1 — redline 5000
        "trans": 0, "engine": 1, "gear_count": 3,
        "ratios": [28500, 223, 111, 55, 28500],
        "bands": [
            [0, 2900, 473, 474, 2900, 5000, 474, 474, 5000, 5700, 474, 474],
            [0, 2900, 220, 138, 2900, 5000, 553, 138, 5000, 5700, 55, 138],
            [0, 2900, 55, 92, 2900, 5000, 276, 92, 5000, 5700, 27, 92],
            [0, 2900, 18, 47, 2900, 5000, 94, 47, 5000, 5700, 9, 47],
            [0, 2900, 14, 71, 2900, 5000, 71, 71, 5000, 5700, 7, 71],
        ],
    },
    {   # trans 0, engine 2 — redline 5200, band floor drops to 2500
        "trans": 0, "engine": 2, "gear_count": 3,
        "ratios": [28500, 215, 107, 53, 28500],
        "bands": [
            [0, 2500, 491, 492, 2500, 5200, 492, 492, 5200, 5700, 492, 492],
            [0, 2500, 247, 155, 2500, 5200, 623, 155, 5200, 5700, 62, 155],
            [0, 2500, 62, 103, 2500, 5200, 311, 103, 5200, 5700, 31, 103],
            [0, 2500, 22, 57, 2500, 5200, 114, 57, 5200, 5700, 11, 57],
            [0, 2500, 14, 73, 2500, 5200, 73, 73, 5200, 5700, 7, 73],
        ],
    },
    {   # trans 1 (3-speed manual), engine 0
        "trans": 1, "engine": 0, "gear_count": 3,
        "ratios": [28500, 223, 111, 55, 28500],
        "bands": [
            [0, 2900, 394, 395, 2900, 4500, 395, 395, 4500, 5700, 395, 395],
            [0, 2900, 188, 118, 2900, 4500, 474, 118, 4500, 5700, 47, 118],
            [0, 2900, 47, 79, 2900, 4500, 237, 79, 4500, 5700, 23, 79],
            [0, 2900, 15, 39, 2900, 4500, 79, 39, 4500, 5700, 7, 39],
            [0, 2900, 11, 55, 2900, 4500, 55, 55, 4500, 5700, 5, 55],
        ],
    },
    {   # trans 1, engine 1
        "trans": 1, "engine": 1, "gear_count": 3,
        "ratios": [28500, 213, 106, 53, 28500],
        "bands": [
            [0, 2900, 496, 498, 2900, 5000, 498, 498, 5000, 5700, 498, 498],
            [0, 2900, 231, 145, 2900, 5000, 581, 145, 5000, 5700, 58, 145],
            [0, 2900, 57, 96, 2900, 5000, 290, 96, 5000, 5700, 29, 96],
            [0, 2900, 19, 49, 2900, 5000, 99, 49, 5000, 5700, 9, 49],
            [0, 2900, 14, 74, 2900, 5000, 74, 74, 5000, 5700, 7, 74],
        ],
    },
    {   # trans 1, engine 2
        "trans": 1, "engine": 2, "gear_count": 3,
        "ratios": [28500, 201, 100, 50, 28500],
        "bands": [
            [0, 2500, 521, 522, 2500, 5200, 522, 522, 5200, 5700, 522, 522],
            [0, 2500, 264, 165, 2500, 5200, 661, 165, 5200, 5700, 66, 165],
            [0, 2500, 66, 110, 2500, 5200, 330, 110, 5200, 5700, 33, 110],
            [0, 2500, 24, 60, 2500, 5200, 121, 60, 5200, 5700, 12, 60],
            [0, 2500, 15, 78, 2500, 5200, 78, 78, 5200, 5700, 7, 78],
        ],
    },
    {   # trans 2 (4-speed), engine 0 — first table with gear_count 4
        "trans": 2, "engine": 0, "gear_count": 4,
        "ratios": [28500, 219, 109, 73, 54],
        "bands": [
            [0, 2900, 399, 400, 2900, 4500, 400, 400, 4500, 5700, 400, 400],
            [0, 2900, 191, 120, 2900, 4500, 480, 120, 4500, 5700, 48, 120],
            [0, 2900, 48, 80, 2900, 4500, 240, 80, 4500, 5700, 24, 80],
            [0, 2900, 16, 40, 2900, 4500, 80, 40, 4500, 5700, 8, 40],
            [0, 2900, 11, 56, 2900, 4500, 56, 56, 4500, 5700, 5, 56],
        ],
    },
    {   # trans 2, engine 1
        "trans": 2, "engine": 1, "gear_count": 4,
        "ratios": [28500, 209, 104, 69, 52],
        "bands": [
            [0, 2900, 503, 504, 2900, 5000, 504, 504, 5000, 5700, 504, 504],
            [0, 2900, 233, 147, 2900, 5000, 588, 147, 5000, 5700, 58, 147],
            [0, 2900, 57, 98, 2900, 5000, 294, 98, 5000, 5700, 29, 98],
            [0, 2900, 20, 50, 2900, 5000, 100, 50, 5000, 5700, 10, 50],
            [0, 2900, 15, 75, 2900, 5000, 75, 75, 5000, 5700, 7, 75],
        ],
    },
    {   # trans 2, engine 2
        "trans": 2, "engine": 2, "gear_count": 4,
        "ratios": [28500, 200, 100, 66, 50],
        "bands": [
            [0, 2500, 527, 528, 2500, 5200, 528, 528, 5200, 5700, 528, 528],
            [0, 2500, 266, 167, 2500, 5200, 668, 167, 5200, 5700, 66, 167],
            [0, 2500, 66, 111, 2500, 5200, 334, 111, 5200, 5700, 33, 111],
            [0, 2500, 24, 61, 2500, 5200, 123, 61, 5200, 5700, 12, 61],
            [0, 2500, 15, 79, 2500, 5200, 79, 79, 5200, 5700, 7, 79],
        ],
    },
    {   # trans 3 (4-speed close ratio), engine 0 — gear 1 is 179, not ~220
        "trans": 3, "engine": 0, "gear_count": 4,
        "ratios": [28500, 179, 107, 67, 53],
        "bands": [
            [0, 2900, 409, 410, 2900, 4500, 410, 410, 4500, 5700, 410, 410],
            [0, 2900, 195, 123, 2900, 4500, 492, 123, 4500, 5700, 49, 123],
            [0, 2900, 49, 82, 2900, 4500, 246, 82, 4500, 5700, 24, 82],
            [0, 2900, 16, 41, 2900, 4500, 82, 41, 4500, 5700, 8, 41],
            [0, 2900, 11, 57, 2900, 4500, 57, 57, 4500, 5700, 5, 57],
        ],
    },
    {   # trans 3, engine 1
        "trans": 3, "engine": 1, "gear_count": 4,
        "ratios": [28500, 171, 102, 64, 51],
        "bands": [
            [0, 2900, 514, 516, 2900, 5000, 516, 516, 5000, 5700, 516, 516],
            [0, 2900, 240, 150, 2900, 5000, 602, 150, 5000, 5700, 60, 150],
            [0, 2900, 60, 100, 2900, 5000, 301, 100, 5000, 5700, 30, 100],
            [0, 2900, 20, 51, 2900, 5000, 103, 51, 5000, 5700, 10, 51],
            [0, 2900, 15, 77, 2900, 5000, 77, 77, 5000, 5700, 7, 77],
        ],
    },
    {   # trans 3, engine 2 — the fastest plain build in the game
        "trans": 3, "engine": 2, "gear_count": 4,
        "ratios": [28500, 162, 97, 60, 48],
        "bands": [
            [0, 2500, 539, 540, 2500, 5200, 540, 540, 5200, 5700, 540, 540],
            [0, 2500, 271, 171, 2500, 5200, 684, 171, 5200, 5700, 68, 171],
            [0, 2500, 68, 114, 2500, 5200, 342, 114, 5200, 5700, 34, 114],
            [0, 2500, 25, 63, 2500, 5200, 126, 63, 5200, 5700, 12, 63],
            [0, 2500, 16, 81, 2500, 5200, 81, 81, 5200, 5700, 8, 81],
        ],
    },
]

# The struct every observed call site pushes: the opponent's, at DS:0xa1e4.
STRUCT_PTR = 0xA1E4

# Highest target any caller can produce: powertrain_step's `a100 + 0x20`,
# with the player speed capped at 0x82 by the speed LUT.
TARGET_MAX = 0xA2

# A value no band table contains, parked in +0x12 so the fixture can prove
# the routine never writes the band ceiling.
BAND_HI_SENTINEL = 0x5AA5


def setup(mem):
    """No per-run memory constants — the tables are per-case. Returned so the
    twelve real powertrains land in the fixture header and the port reads
    them there instead of re-deriving `build_powertrain`."""
    return {"tables": TABLES, "band_hi_sentinel": BAND_HI_SENTINEL}


def cases(rng, n):
    """The complete domain: 12 tables x targets 0..=0xa2 = 1,956 cases.

    `n` is ignored, on the same grounds as `career_eligibility` — the case
    list here is a fact about the function (its whole input space), not a
    draw, so truncating it would silently drop the top-gear arm, which only
    the high targets reach. `rng` is untouched, which makes the fixture
    seed-independent.
    """
    for k in range(len(TABLES)):
        for target in range(TARGET_MAX + 1):
            yield {
                "table": k,
                "target": target,
                "struct_ptr": STRUCT_PTR,
                "band_hi": BAND_HI_SENTINEL,
            }


def normalize(case):
    """Keep a shrunk case legal. `table` must stay a real index (shrink is
    free to walk it out of range) because `apply` installs whole tables; a
    fabricated table could carry `ratio = 0`, and the routine's closing
    `idiv [bx+0x40]` divides by it — a CPU fault, not a divergence.
    `band_hi` is a sentinel, not an input to vary."""
    case["table"] = case["table"] % len(TABLES)
    case["struct_ptr"] = STRUCT_PTR
    case["band_hi"] = BAND_HI_SENTINEL
    return case


def apply(mem, case):
    """Install one whole powertrain. `table` is a passthrough column — it
    selects the tables rather than being poked anywhere; `target` and
    `struct_ptr` are stack arguments the runner pushes."""
    t = TABLES[case["table"]]
    mem.set("powertrain.ratios", t["ratios"])
    mem.set("powertrain.bands", t["bands"])
    mem.set("powertrain.gear_count", t["gear_count"])
    # +0x12 is the field under test *by omission*: seed it, expect it back.
    mem.set("powertrain.band_hi", case["band_hi"])
