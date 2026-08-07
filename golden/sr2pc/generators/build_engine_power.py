"""Case generator for `build_engine_power` (`FUN_1001_c02c`).

The engine *power* scalar, and by the same arithmetic the car's resale
valuation. Two callers, both inside the powertrain builders, both near:
`1001:c34b` (in `build_powertrain`, `FUN_1001_c294`) and `1001:c81d`.

**Signature: one argument, not three.** Both call sites read

    mov ax, 0xa / cdq / push dx / push ax    ; the 32-bit constant 10 ...
    push <car>
    call c02c
    add sp, 2                                ; ... only the car is popped

and the pre-staged `10` is consumed several instructions *later* by
`lcall 44b0:24f6` (`LDIV`) computing `power * 13 / 10` — the clamped max-RPM
term. So `FUN_1001_c02c(car, 10, 0)` in sr2pc's `gearbox.rs` doc comment is a
misreading of a 32-bit constant staged for the next call; the routine body
references `[bp+4]` and nothing above it. `binoracle abi` reporting a single
stack argument is correct.

What it reads
-------------
Everything hangs off the one car-object near pointer (small model: a near
pointer *is* a DGROUP offset, so the generator lays the object out in scratch
memory and passes its offset as an ordinary integer argument — the technique
`fit_part.py` established).

Car object (offsets from sr2pc `docs/sr2-bodymod-bits.md` §2, confirmed here
against the machine code):

    +0x02  u16   packed used-car record id ("model")
    +0x06  u16   -> transmission part node      (1001:c0b7)
    +0x08  u16   -> engine part node            (1001:c03d, and its wear)
    +0x0a  u16   -> intake/manifold part node   (1001:c043)
    +0x0c  u16   -> carburettor-1 part node     (1001:c097)
    +0x20  u16   -> differential part node      (1001:c072)
    +0x23  i8    colour roll (`rand(9) - 5`)    (1001:c15f)
    +0x27  u8    high byte of the body-mod word at +0x26 (1001:c0d2/c0fc/c126)

A part node's `+4` is its index into the 10-byte parts catalog at `DS:0x4504`,
whose byte 0 is the part's performance *tier*; the engine node's `+2` is its
condition/wear (capped to 0x26ac elsewhere, by `FUN_1001_b584`).

DGROUP tables, all read-only here:

    DS:0x4504  parts catalog, 10-byte rows, byte 0 = tier   (initialised data)
    DS:0x4e6e  carb gate, words, indexed by intake tier     (initialised data)
    DS:0x5294  intake x carb power column, 9 wide           (initialised data)
    DS:0x52ca  engine-tier term, 3 words                    (initialised data)
    DS:0x52d0  transmission-tier term, 4 words              (initialised data)
    DS:0x52ec  weight term, 9 words                         (initialised data)
    DS:0xa810  car record byte 4 = weight byte, stride 0x14 (BSS - see below)
    DS:0xbaae  body-mod support row + 2, stride 10          (BSS - see below)

The last two live *above* DGROUP's file-backed extent (which ends at offset
0x8810), so in the image they are simply zero: the game fills them from
`SR2_DATA` at startup. A sweep that does not write them is not sweeping them,
it is sweeping zeros — so this generator installs both. `DS:0xbaae` is the
section-2 body row base `DS:0xbaac` plus 2, which is why the routine's three
reads at `+0`, `+4`, `+6` are the doc's row words `+2` (chop), `+6` (rear) and
`+8` (front) — the mapping that makes bit 0x20/0x40/0x80 line up with
chop/rear/front the way `sr2-bodymod-bits.md` §1.4 proves them.

What it computes
----------------
    chop  = (mods & 0x20) or bodyrow[model].chop  == 0
    front = (mods & 0x80) or bodyrow[model].front == 0
    rear  = (mods & 0x40) or bodyrow[model].rear  == 0
    carb' = carb if gate[intake] > 0 else 0
    styling = abs(colour) * 4 / -3 + 2                       (16-bit, idiv)
    base    = 15*(col[carb'][intake] + trans_term)
            + 10*(44*styling + weight_term)
            + 25*(((chop*2 + front)*4 + rear)*4 + engine_term)
                                                             (all 16-bit, wraps)
    p = sext32(base)
    p += p*5/100  if diff tier == 0                          (32-bit signed)
    p += p*5/-100 if diff tier == 2
    p /= 100
    p *= (10000 - engine_wear)          <- 16-bit subtract, then sign-extended
    p /= 10000
    p *= (8 if trans tier == 0 else 10)
    return p*3/100 + 70                                      (in DX:AX)

The 32-bit return matters: `build_powertrain` uses the full `DX:AX`. binoracle
only records `AX`, so this config also declares two words at the *abandoned
stack frame* — `1001:c288`/`c28b` store the final `AX`/`DX` into `[bp-4]` and
`[bp-2]` and nothing clears them before `ret`. With SS == DS and the harness's
fixed `sp = 0xff00`, one near argument puts `bp` at 0xfefa, so `[bp-4]` is
`DS:0xfef6` and `[bp-2]` is `DS:0xfef8`. `ret_lo` is therefore a *check* on the
address (it must equal `ax` on every case) and `ret_hi` is the otherwise
unobservable high word. If `ret_lo` ever disagrees with `ax`, the frame address
is wrong and `ret_hi` means nothing — suspect the instrument first.

Domains
-------
Tiers are the ones the game can actually produce, from the parts catalog's own
grouping (`DS:0x4504` rows 0..65) cross-checked against
`docs/sr2-bodymod-bits.md` §2 and `tools/oracle/capture_powertrain_tables.py`:

    engine  0..2  catalog 0,3,6            (DS:0x52ca has 3 rows)
    trans   0..3  catalog 9,12,15,18       (DS:0x52d0 has 4 rows)
    carb    0..2  catalog 21,22,23         (DS:0x5294 has 3 rows of 9)
    intake  0..8  catalog 24,27,..,45,48   (DS:0x5294 is 9 wide)
    diff    0..2  catalog 61,62,63         (`0x3d + s`, bodymod doc §2)
    weight  0..8                           (DS:0x52ec has 9 entries)
    colour  -5..3                          (`build_used_car`: rand(9) - 5)
    wear    0..0x26ac                      (capped by FUN_1001_b584)

Every one of those is a *table index* in the binary with no bounds check, so
going outside them reads a neighbouring table; the sweep deliberately stays
inside, except for one small block described below.

Why a grid and not a draw
-------------------------
The routine is branch-poor and table-rich: 21 basic blocks, of which the only
real decisions are the carb gate, three three-way body-mod terms and the
three-way differential class. Everything else is a lookup keyed by a tier of
at most nine values. A uniform random draw over that space spends most of its
cases re-testing the same table rows while leaving whole rows untouched; an
explanatory grid covers every row of every table by construction and says, in
the case list itself, which axis each case is about. So the sweep is four
grids plus a random tail:

  1. **column x class** - intake 0..8 x carb 0..2 x diff 0..2 (81). Covers the
     whole of `DS:0x5294`, both sides of the `DS:0x4e6e` gate (intake 7 and 8
     gate to 0), and all three differential branches.
  2. **body mods** - each of chop/front/rear taken three ways: mod bit set,
     bit clear with the model's support word zero, bit clear with it non-zero
     (3^3 = 27), crossed with two model ids (54). The two models also prove
     the stride-10 indexing of `DS:0xbaae` and the stride-0x14 indexing of
     `DS:0xa810`.
  3. **scalars** - engine 0..2 x trans 0..3 x weight 0..8 (108). Covers
     `DS:0x52ca`, `DS:0x52d0`, `DS:0x52ec` and the 8-vs-10 transmission
     multiplier.
  4. **styling and wear** - colour -5..3 x seven wear values including both
     ends of the 0..0x26ac range (63).
  5. **byte extremes** - colour at -128/-100/100/127 x weight 0..8 (36).
     *Outside* what the game rolls, but inside what the byte holds, and the
     only place the 16-bit wrap of `10 * (44*styling + weight)` is reachable
     at all: with colour in -5..3 that product stays around -1300 and nothing
     wraps, so the port's carefully modelled `as i16` truncations there are
     otherwise never exercised. Flagged here rather than quietly included.
  6. **random tail** - `n` cases drawn over the full in-domain product, to
     catch cross-terms no axis-at-a-time grid reaches.

`n` therefore sizes only the tail; the 342 grid cases are always present.
"""

# --- scratch layout ------------------------------------------------------
# Offsets into DGROUP, matching [struct.epw] in oracle.toml. 0xe000 is above
# the highest global the atlas has ever observed (ds:bc4c) and far below the
# harness stack (sp = 0xff00, and the deepest frame this call reaches is
# ~0xfec0), so nothing here is aliased by anything else. It is also clear of
# `fit_part`'s 0xc000 block.
CAR = 0xE000
P_ENGINE = 0xE040       # car +0x08
P_TRANS = 0xE050        # car +0x06
P_INTAKE = 0xE060       # car +0x0a
P_CARB = 0xE070         # car +0x0c
P_DIFF = 0xE080         # car +0x20

# Parts-catalog indices, one per tier, taken from the catalog's own grouping.
CAT_ENGINE = (0, 3, 6)
CAT_TRANS = (9, 12, 15, 18)
CAT_CARB = (21, 22, 23)
CAT_INTAKE = (24, 27, 30, 33, 36, 39, 42, 45, 48)
CAT_DIFF = (61, 62, 63)

# Body-mod term sources. 0: the mod is fitted (bit set in car +0x27).
# 1: not fitted, and the model cannot take it (support word == 0).
# 2: not fitted, and the model could have (support word != 0)  -> term 0.
BIT, UNAVAILABLE, ABSENT = 0, 1, 2
SOURCES = (BIT, UNAVAILABLE, ABSENT)

WEAR_VALUES = (0, 1, 100, 2500, 5000, 9900, 0x26AC)

# A mid-range build every one-axis grid varies around. Chosen so no term is
# zero: a baseline of zeros hides an axis that is being ignored.
BASE = {
    "model": 0,
    "engine_tier": 1, "trans_tier": 2, "intake_tier": 4, "carb_tier": 1,
    "diff_tier": 1, "weight": 4, "colour": 0, "wear": 0,
    "chop_src": ABSENT, "front_src": ABSENT, "rear_src": ABSENT,
}


def setup(mem):
    """Addresses a consuming test needs to make sense of the pointer column."""
    return {
        "car": CAR,
        "parts": {"engine": P_ENGINE, "trans": P_TRANS, "intake": P_INTAKE,
                  "carb": P_CARB, "diff": P_DIFF},
        "catalog": {"engine": CAT_ENGINE, "trans": CAT_TRANS,
                    "carb": CAT_CARB, "intake": CAT_INTAKE, "diff": CAT_DIFF},
    }


def _case(**over):
    c = dict(BASE)
    c.update(over)
    c["car"] = CAR          # the one argument; constant, but recorded
    return c


def cases(rng, n):
    # 1. the gated power column, crossed with the differential class
    for intake in range(9):
        for carb in range(3):
            for diff in range(3):
                yield _case(intake_tier=intake, carb_tier=carb, diff_tier=diff)

    # 2. body-mod terms, each source, on two models
    for model in (0, 3):
        for chop in SOURCES:
            for front in SOURCES:
                for rear in SOURCES:
                    yield _case(model=model, chop_src=chop,
                                front_src=front, rear_src=rear,
                                # a different weight per model, so a wrong
                                # stride on DS:0xa810 shows up as a wrong term
                                weight=2 if model == 0 else 7)

    # 3. engine / transmission / weight tables
    for engine in range(3):
        for trans in range(4):
            for weight in range(9):
                yield _case(engine_tier=engine, trans_tier=trans,
                            weight=weight)

    # 4. the styling term and the wear scaling
    for colour in range(-5, 4):
        for wear in WEAR_VALUES:
            yield _case(colour=colour, wear=wear)

    # 5. colour at the byte's extremes - out of the game's range, in to reach
    #    the 16-bit wrap of 10 * (44*styling + weight_term)
    for colour in (-128, -100, 100, 127):
        for weight in range(9):
            yield _case(colour=colour, weight=weight)

    # 6. random tail over the full in-domain product
    for _ in range(n):
        yield _case(
            model=rng.randrange(21),
            engine_tier=rng.randrange(3),
            trans_tier=rng.randrange(4),
            intake_tier=rng.randrange(9),
            carb_tier=rng.randrange(3),
            diff_tier=rng.randrange(3),
            weight=rng.randrange(9),
            colour=rng.randrange(-5, 4),
            wear=rng.randrange(0, 0x26AD),
            chop_src=rng.choice(SOURCES),
            front_src=rng.choice(SOURCES),
            rear_src=rng.choice(SOURCES),
        )


def normalize(case):
    """Repair a shrunk case back into the domain the tables are sized for."""
    case["model"] = case["model"] % 21
    case["engine_tier"] = case["engine_tier"] % 3
    case["trans_tier"] = case["trans_tier"] % 4
    case["intake_tier"] = case["intake_tier"] % 9
    case["carb_tier"] = case["carb_tier"] % 3
    case["diff_tier"] = case["diff_tier"] % 3
    case["weight"] = case["weight"] % 9
    case["colour"] = max(-128, min(127, case["colour"]))
    case["wear"] = max(0, min(0x26AC, case["wear"]))
    for k in ("chop_src", "front_src", "rear_src"):
        case[k] = case[k] % 3
    case["car"] = CAR
    return case


def apply(mem, case):
    model = case["model"]

    # --- the car object ---
    mem.set("epw.model", model)
    mem.set("epw.trans_ptr", P_TRANS)
    mem.set("epw.engine_ptr", P_ENGINE)
    mem.set("epw.intake_ptr", P_INTAKE)
    mem.set("epw.carb_ptr", P_CARB)
    mem.set("epw.diff_ptr", P_DIFF)
    mem.set("epw.colour", case["colour"])

    bits = 0
    if case["chop_src"] == BIT:
        bits |= 0x20
    if case["front_src"] == BIT:
        bits |= 0x80
    if case["rear_src"] == BIT:
        bits |= 0x40
    mem.set("epw.mods", bits)

    # --- the five part nodes: catalog index at +4, engine wear at +2 ---
    mem.set("epw.engine_part", CAT_ENGINE[case["engine_tier"]])
    mem.set("epw.engine_wear", case["wear"])
    mem.set("epw.trans_part", CAT_TRANS[case["trans_tier"]])
    mem.set("epw.intake_part", CAT_INTAKE[case["intake_tier"]])
    mem.set("epw.carb_part", CAT_CARB[case["carb_tier"]])
    mem.set("epw.diff_part", CAT_DIFF[case["diff_tier"]])

    # --- the two BSS tables the loader leaves zeroed ---
    # weight: byte 4 of the 0x14-byte used-car record at DS:0xa80c.
    mem.set("weight_bytes[%d]" % (0x14 * model), case["weight"])
    # body-mod support row: 5 words per model, the routine reading words
    # 0 (chop), 2 (rear) and 3 (front) of each. Non-zero means "this body
    # supports the mod", which is what makes an *unfitted* mod score 0.
    row = 5 * model
    mem.set("bodymod_rows[%d]" % (row + 0),
            0 if case["chop_src"] == UNAVAILABLE else 7)
    mem.set("bodymod_rows[%d]" % (row + 2),
            0 if case["rear_src"] == UNAVAILABLE else 7)
    mem.set("bodymod_rows[%d]" % (row + 3),
            0 if case["front_src"] == UNAVAILABLE else 7)
