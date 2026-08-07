"""Case generator for `build_powertrain` (`FUN_1001_c294`).

The garage-to-physics bridge. Three callers; ~327 instructions in 41 basic
blocks. It is `build_powertrain(car, dest)` — **near**-cdecl, two stack
arguments at `[bp+4]` and `[bp+6]`, both near pointers (small model, so a
near pointer is just an offset into DGROUP). The hub calls it
`FUN_1001_c294(*(DS:0xaa02), 0xa100)`: the player's heap car object, and the
player's powertrain struct. `build_opponent_powertrain` (`FUN_1001_c5d8`)
calls it with a car object faked on the stack.

What it reads off the car object
--------------------------------
Six part slots, each a near pointer to a part node whose word at +4 is a
catalog index; the routine sign-extends **byte 0** of the 10-byte catalog
entry at `DS:0x4504 + 10*index` and uses only that — the part's *tier*.

    car+0x06  transmission  -> T   ratio spread, gear count, auto flag
    car+0x08  engine        -> E   band RPM window, accel row, redline
    car+0x12  axle/rear end -> X   gear-2 multiplier, launch base
    car+0x1c  headers       -> H   tier 1 -> +5% accel
    car+0x1e  muffler       -> M   *nullable*; a zero slot becomes -1
    car+0x20  differential  -> D   tier 0 -> -5% accel, tier 2 -> +5%

`car+0x02` (the packed-model index) is used twice, at `1001:c590`: byte 0 of
`DS:0xa810 + 0x14*model` is the weight class, which drives the launch term.

Everything else it needs arrives through `build_engine_power`
(`FUN_1001_c02c`, called at `1001:c34b`), whose scalar return the whole
routine is built on. That callee additionally reads `car+0x0a`/`car+0x0c`
(intake and carburettor nodes), `car+0x20`, `car+0x23` (a signed styling
byte), `car+0x27` (three body-mod bits) and the engine node's condition word
at +2. Those are inputs to *this* function too — indirectly, but they are
the only thing that moves `power`, and `power` moves every gear ratio and
every accel number.

What it writes into `dest`
--------------------------
    +0x1a  1                                     (1001:c5ce)
    +0x1c  gear count, DS:0x52de[T]              (1001:c5cb)
    +0x1e  redline adjust, DS:0x52d8[E]          (1001:c58d)
    +0x20  = the auto flag                       (1001:c568)
    +0x22  auto only: top gear's band ceiling    (1001:c57e)
    +0x24  auto flag: 1 when T == 0              (1001:c565)
    +0x26  auto only: -1                         (1001:c575)
    +0x28  auto only: -1                         (1001:c572)
    +0x34  5 gear ratios, one word each          (1001:c4c1)
    +0x3e  launch term                           (1001:c5bf)
    +0x44  5 x 0x18-byte band records, each 3 rows of
           (rpm_lo, rpm_hi, accel, accel2)       (1001:c4d2 .. 1001:c443)

`+0x22`, `+0x26` and `+0x28` are written **only** on the automatic path, so
`apply` poisons them with 0xdead first: a field that starts at zero cannot
show that the manual path left it alone.

Why a grid and not a draw
-------------------------
The input domain is six small tiers and a handful of scalars, and the
routine's arithmetic is a chain of integer percentage adjustments selected by
equality tests (`M < 0`, `M == 1`, `H == 1`, `D == 0`, `D == 2`, `X == 2`,
`T == 0`, `g == 0`, `g == 1`). Sampling that uniformly would spend most of
its cases re-testing the same branch and would still miss combinations. So:

* **Grid A** is the full cross product of the six drivetrain tiers
  (3 x 4 x 3 x 4 x 3 x 3 = 1296), with the power-scalar axes pinned at a
  mid build. Every branch selector and every interaction between them.
* **Grid B** varies the power-scalar axes one at a time against that same
  mid drivetrain: intake x carb (the `DS:0x5294` column), weight class,
  engine condition, the styling byte, and the three body-mod flags. These
  cannot change *which* branch runs — they only change `power` — so a
  one-at-a-time sweep is the right shape and a cross product would be waste.
* **Grid C** is 24 hand-picked extremes: the lowest- and highest-power
  builds this domain can express, crossed with every engine and
  transmission tier, plus the muffler/differential corners on top of them.
  This is where the accel numbers are largest and smallest, and therefore
  where any 16-bit wrap would first appear.
* **Grid D** sweeps the signed styling byte over its whole domain. It is the
  one axis whose own arithmetic wraps at 16 bits, and the only way to reach
  the max-RPM clamp.

Together: 1296 + 66 + 24 + 256 = 1642 cases, plus the 8 aero combinations,
for 1650 vectors and 41/41 blocks.

Where the ranges come from
--------------------------
Dumped from the image's own initialised data, at the addresses the routine
indexes, and cross-checked against the catalog byte-0 column at `DS:0x4504`
(indices 0..0x36):

    idx 0x00..0x08  tiers 0,0,0,1,1,1,2,2,2   engine        -> 3 tiers
    idx 0x09..0x14  tiers 0..3, three each    transmission  -> 4 tiers
    idx 0x15..0x17  tiers 0,1,2               carburettor   -> 3 tiers
    idx 0x18..0x31  tiers 0..8, three each    intake         -> 9 tiers
    idx 0x32..0x34  tiers 0,1,2               axle/rear end -> 3 tiers

The table sizes agree: `DS:0x52de` and `DS:0x5242` have 4 transmission rows,
`DS:0x526a`/`DS:0x5288`/`DS:0x52d8` have 3 engine rows, `DS:0x5294` is
3 carb rows x 9 intake columns, `DS:0x52ec` is 9 weight entries. `DS:0x52e6`
has *four* launch entries but the axle slot's catalog range only spells
tiers 0..2, so axle tier 3 is never swept: `DS:0x52e6[3]` (= 46, wildly out
of line with 9/8/5) is unreachable unless the garage can put a non-axle part
in that slot, which is not recorded anywhere.

The engine condition domain (0..0x26ac) is the cap `drive_frame_and_settle`
(`FUN_1001_b584`) applies. The styling byte is a signed byte, so -128..127.

Which slot holds which part is `docs/sr2-powertrain-tables.md`; the catalog
*index* ranges for the three bonus slots (headers, muffler, differential)
are **not** recorded anywhere, so this generator installs an index whose
tier is the one it wants and notes that the routine cannot tell the
difference — byte 0 of the catalog entry is the only thing it reads.

Coverage
--------
Grids A-D together reach 41/41 blocks. The one that took work is
`1001:c387`, the max-RPM clamp: with a sane styling byte `power` never rises
past about 97, so `power*13/10` stays under 0x82 = 130 and the clamp is dead
code. It becomes live only through the 16-bit wrap described under Grid D,
which is why Grid D exists.

Scratch layout
--------------
The car object and its part nodes live at `ds:0xd000`. `fit_part` already
owns `ds:0xc000`; 0xd000 is the next clear block, still above the highest
global the atlas has observed (`ds:bc4c`) and far below the stack
(`sp = 0xff00`). Real car objects and part nodes are heap-allocated and have
no fixed address, so any disjoint layout is as faithful as any other.

The *destination* is not scratch: it is the real player powertrain struct at
`ds:0xa100`, the address the hub passes. The weight record (`ds:0xa810`) and
the body-mod availability words (`ds:0xbaae`/`0xbab2`/`0xbab4`) are real
addresses too, and they sit above DGROUP's file-backed portion (which ends
at 0x8810) — the image has them as zeros and the game fills them from
SR2_DATA, so the generator has to install them or the sweep would silently
be testing model record zero-filled.

Instrument note
---------------
Capstone 5 prints the one-byte opcodes 0x98 and 0x99 as `cwde`/`cdq` even in
16-bit mode; with no operand-size prefix they are `cbw`/`cwd`, and every use
in this routine is a 16-bit sign extension feeding a 16-bit `idiv`. Reading
them as 32-bit would misdescribe every percentage adjustment in the routine.
"""

# --- scratch and fixed addresses -------------------------------------------
CAR = 0xD000        # the car object; matches [struct.carobj] in oracle.toml
NODES = 0xD040      # eight part nodes, stride 8 (matches carobj.nodes)
NODE_STRIDE = 8
DEST = 0xA100       # the player's powertrain struct — what the hub passes

# Part-node slots, in the order `apply` lays them out.
SLOTS = ("engine", "trans", "axle", "intake", "carb",
         "headers", "muffler", "diff")

# Catalog indices whose byte 0 is the tier we want, per slot. Verified
# against the byte-0 column of DS:0x4504 (see the docstring).
ENGINE_ID = (0x00, 0x03, 0x06)                      # tiers 0..2
TRANS_ID = (0x09, 0x0C, 0x0F, 0x12)                 # tiers 0..3
AXLE_ID = (0x32, 0x33, 0x34)                        # tiers 0..2
CARB_ID = (0x15, 0x16, 0x17)                        # tiers 0..2
INTAKE_ID = tuple(0x18 + 3 * t for t in range(9))   # tiers 0..8
BONUS_ID = CARB_ID                                  # tiers 0..2, any slot

COND_MAX = 0x26AC   # engine-condition cap (drive_frame_and_settle)

# The mid build Grids A and B hold the *other* axes at. Nothing special about
# it beyond being interior to every range, so a one-at-a-time sweep moves off
# a point that is not itself a corner.
MID = dict(engine=1, trans=2, axle=1, intake=4, carb=1, headers=1,
           muffler=1, diff=1, weight=4, wear=0, appearance=0,
           chop=0, front=0, rear=0)


def _case(**over):
    c = dict(MID)
    c.update(over)
    c["car_ptr"] = CAR
    c["dest_ptr"] = DEST
    return c


def cases(rng, n):
    """A grid. `n` and the seed are ignored: the case list is a fact about
    the function's domain, not a draw from it."""
    # --- A: every drivetrain-tier combination (1296) -----------------------
    for engine in range(3):
        for trans in range(4):
            for axle in range(3):
                for muffler in (-1, 0, 1, 2):
                    for headers in range(3):
                        for diff in range(3):
                            yield _case(engine=engine, trans=trans, axle=axle,
                                        muffler=muffler, headers=headers,
                                        diff=diff)

    # --- B: the power-scalar axes, one at a time (66) ----------------------
    for intake in range(9):
        for carb in range(3):
            yield _case(intake=intake, carb=carb)
    for weight in range(9):
        yield _case(weight=weight)
    for wear in (0, 0x400, 0x800, 0x1000, 0x1800, 0x2000, 0x2400, COND_MAX):
        yield _case(wear=wear)
    for appearance in (-128, -64, -8, -4, -2, -1, 0, 1, 2, 3, 4, 8, 64, 127):
        yield _case(appearance=appearance)
    for bits in range(8):
        yield _case(chop=bits & 1, front=(bits >> 1) & 1, rear=(bits >> 2) & 1)

    # --- C: the extremes of `power`, crossed with the tier rows (24+) ------
    # Lowest power this domain can reach: no intake column, worn-out engine,
    # heaviest styling penalty, no body mods, automatic (x8 not x10).
    lo = dict(intake=0, carb=0, weight=0, wear=COND_MAX, appearance=127,
              chop=0, front=0, rear=0, diff=2)
    # Highest: full intake column, fresh engine, zero styling penalty, every
    # body mod, and the differential's +5% on the power sum.
    hi = dict(intake=8, carb=2, weight=8, wear=0, appearance=0,
              chop=1, front=1, rear=1, diff=0)
    for extreme in (lo, hi):
        for engine in range(3):
            for trans in range(4):
                yield _case(engine=engine, trans=trans, **extreme)
    # The percentage adjustments stacked on the largest and smallest accels.
    for extreme in (lo, hi):
        for muffler in (-1, 1):
            for headers in (0, 1):
                yield _case(engine=2, trans=3, axle=2, muffler=muffler,
                            headers=headers, **{k: v for k, v in
                                                extreme.items() if k != "diff"},
                            diff=extreme["diff"])

    # --- D: the styling byte across its whole domain (256) -----------------
    # `car+0x23` is a *signed byte*, and `build_engine_power` turns it into
    # `styling*0x2c + weight` scaled by ten — in 16 bits, at 1001:c181. Far
    # enough from zero that product wraps, and the wrapped value is a large
    # *positive*: an extreme styling roll paradoxically produces an enormous
    # power scalar. On the build below (whose unwrapped sum lands just under
    # 0x7fff) every |appearance| in 64..102 pushes `power*13/10` past 0x82
    # and takes the max-RPM clamp at 1001:c387 — the only route to that block
    # anywhere in the legal domain. The sweep is the full -128..127 rather
    # than the interesting window, because the shape of the wrap is the point.
    for appearance in range(-128, 128):
        yield _case(engine=0, trans=1, axle=1, intake=6, carb=2, weight=3,
                    diff=0, muffler=1, headers=1, wear=0,
                    appearance=appearance, chop=1, front=1, rear=1)


def apply(mem, case):
    # --- the packed model record and the body-mod availability words -------
    # Model index 0, so the weight byte is DS:0xa810 (= 0xa80c + 4) and the
    # three availability words are the first record's. They are set non-zero
    # ("this model can take the mod") so the flags c02c derives are exactly
    # the body-mod bits; a zero word forces the flag on regardless of the
    # bit, which is the same flag by a different route and invisible here.
    mem.set("carobj.model", 0)
    mem.set("weight_byte", case["weight"])
    mem.set("gate_chop", 1)
    mem.set("gate_front", 1)
    mem.set("gate_rear", 1)
    bits = (0x20 if case["chop"] else 0) | (0x80 if case["front"] else 0) \
        | (0x40 if case["rear"] else 0)
    mem.set("carobj.bodymods", bits)
    mem.set("carobj.appearance", case["appearance"])

    # --- part nodes: word 1 = condition, word 2 = catalog index -----------
    tiers = {"engine": ENGINE_ID[case["engine"]],
             "trans": TRANS_ID[case["trans"]],
             "axle": AXLE_ID[case["axle"]],
             "intake": INTAKE_ID[case["intake"]],
             "carb": CARB_ID[case["carb"]],
             "headers": BONUS_ID[case["headers"]],
             "muffler": None if case["muffler"] < 0
                        else BONUS_ID[case["muffler"]],
             "diff": BONUS_ID[case["diff"]]}
    nodes = [0] * 32
    for k, slot in enumerate(SLOTS):
        pid = tiers[slot]
        if pid is None:
            continue
        # Only the engine's condition is read (c02c, 1001:c236); the rest are
        # left at zero so the fixture cannot be read as depending on them.
        nodes[4 * k + 1] = case["wear"] if slot == "engine" else 0
        nodes[4 * k + 2] = pid
        mem.set(f"carobj.{slot}", NODES + NODE_STRIDE * k)
    mem.set("carobj.nodes", nodes)
    if tiers["muffler"] is None:
        mem.set("carobj.muffler", 0)     # the nullable slot, empty

    # --- destination poison ------------------------------------------------
    # These three are written only when the transmission is automatic
    # (1001:c56f..c57e); starting them at zero would hide that.
    mem.set("player_pt.auto_shift", 0xDEAD)
    mem.set("player_pt.f26", 0xDEAD)
    mem.set("player_pt.f28", 0xDEAD)


def normalize(case):
    """Repair a shrunk case back into the domain: every tier is an index into
    a catalog range, and an out-of-range index would read a tier byte from
    whatever follows it in the image."""
    case["engine"] = max(0, min(case["engine"], 2))
    case["trans"] = max(0, min(case["trans"], 3))
    case["axle"] = max(0, min(case["axle"], 2))
    case["intake"] = max(0, min(case["intake"], 8))
    case["carb"] = max(0, min(case["carb"], 2))
    case["headers"] = max(0, min(case["headers"], 2))
    case["diff"] = max(0, min(case["diff"], 2))
    case["muffler"] = max(-1, min(case["muffler"], 2))
    case["weight"] = max(0, min(case["weight"], 8))
    case["wear"] = max(0, min(case["wear"], COND_MAX))
    case["appearance"] = max(-128, min(case["appearance"], 127))
    for k in ("chop", "front", "rear"):
        case[k] = 1 if case[k] else 0
    case["car_ptr"] = CAR
    case["dest_ptr"] = DEST
    return case
