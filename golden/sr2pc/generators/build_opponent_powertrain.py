"""Case generator for `build_opponent_powertrain` (`FUN_1001_c5d8`).

The opponent's half of the builder chain. `spawn_opponent` (`FUN_1001_ca28`)
calls it as `FUN_1001_c5d8(id, 0xa1e4)`; it takes a **packed 20-byte car
record** and turns it into the same thing the garage hands `build_powertrain`
(`FUN_1001_c294`) for the player — a car object with part-node pointers — and
then calls `c294` on it. So the opponent never has a heap car: `c5d8` fakes
one, 0x72 bytes of it, on its own stack frame.

    c5d8(id, dest)     near-cdecl, two stack arguments at [bp+4] and [bp+6]
                       (`binoracle abi 1001:c5d8`: stack arguments above the
                       return address at +0x2, 7/8 blocks reached cold)

The frame, and why there is nothing to declare
----------------------------------------------
`sub sp,0x72` at `1001:c5db`, and the car object it hands `c294` is
`lea ax,[bp-0x6c]` at `1001:c6e5`. So every car field is `bp-0x6c+off`, and
the eight-byte part nodes live just above it:

    bp-0x6c   car+0x00                        the fake car object
    bp-0x6a   car+0x02   = id                 (1001:c5e7)
    bp-0x66   car+0x06   -> node at bp-0x12   transmission (1001:c5ed)
    bp-0x64   car+0x08   -> node at bp-0x42   engine   \\  written by the
    bp-0x62   car+0x0a   -> node at bp-0x3a   intake    >  slot loop,
    bp-0x60   car+0x0c   -> node at bp-0x32   carb      /   1001:c655
    bp-0x5e   car+0x0e   = 0                            (1001:c606)
    bp-0x5c   car+0x10   = 0                            (1001:c603)
    bp-0x5a   car+0x12   -> node at bp-0x1a   axle     (1001:c5f3)
    bp-0x49   car+0x23   = 0                  styling  (1001:c5e0)
    bp-0x42   first part node; stride 8, +2 wear, +4 catalog index

None of that is DGROUP state, so there is nothing for `oracle.toml` to name
on the input side: the *whole* input is the two arguments plus the packed
record the routine reads out of `spec_table` (`DS:0xa80c`, stride 0x14),
which is already declared. That is the difference between this routine and
`build_powertrain`, whose generator has to lay a car object out by hand — here
the binary lays it out and the record is the only lever.

The bitfields, read off the instructions rather than off a sweep
----------------------------------------------------------------
Only record bytes 4, 8 and 9 are ever read. Bytes 8 and 9 are loaded together
as one word at `1001:c60b` and picked apart:

    rec[8] bits 1-3   `line`, the variant within a family. Used **twice**:
                      once for the transmission and once for the engine
                      (`di` at 1001:c69d survives into 1001:c6c5).
    rec[8] bits 4-5   axle family: catalog index 0x32 + v      (1001:c6b3)
    rec[8] bits 6-7   transmission family. Catalog index is
                      (v+3)*3 + line, plus 1 when v == 3       (1001:c68c)
    rec[9] bits 0-1   engine family: index (v)*3 + line        (1001:c6c5)
    rec[9] bits 2-5   intake: index 3*(8 + v) = 0x18 + 3v      (1001:c6dd)
                      *and* the slot count, via DS:0x4e6e[v]   (1001:c625)
    rec[9] bits 6-7   carburettor: catalog index 0x15 + v      (1001:c616)
    rec[4]            weight class — not read here, but `c294`/`c02c` reach
                      it as DS:0xa810 + 0x14*id because `car+0x02` is `id`.

The legacy script's docstring (`tools/oracle/capture_powertrain_tables.py`)
names bits 1-3 the "engine line" and bits 6-7 of byte 9 the "engine size".
Both are misfiled: bits 1-3 of byte 8 feed the transmission *and* the engine,
and 0x15..0x17 is the carburettor range. The instruction addresses above are
the evidence; the catalog's own tier column agrees (see the domains below).

The slot loop, and why `intake` is not just a tier
--------------------------------------------------
`DS:0x4e6e[(rec[9]>>2) & 0xf]` is [1,1,3,2,2,1,2,0,0,1,2,1,1,1,1,0], and
`di = table + 1` slots are filled, downward, from `car+0x08 + 2*di`. Every one
of them initially gets the *carburettor* index — then node 0 (`car+0x08`) is
overwritten with the engine index and node 1 (`car+0x0a`) with the intake
index. So the intake field chooses how many carburettor nodes the car carries
as well as which manifold it has, and `car+0x0c`/`+0x0e`/`+0x10` are the
extra-carb slots `build_used_car` also treats as three carb slots. The table
tops out at 3, so `di <= 4` and the loop never reaches `car+0x12`; the axle
pointer written at `1001:c5f3` is safe.

Domains: what the catalog actually spells
-----------------------------------------
Byte 0 of the 10-byte catalog entry at `DS:0x4504` is the tier, and it is the
only thing that reaches the physics. Its column, dumped from the image:

    0x00..0x08  0,0,0,1,1,1,2,2,2        engines,      3 tiers x 3 variants
    0x09..0x14  0,0,0,1,1,1,2,2,2,3,3,3  transmissions,4 tiers x 3 variants
    0x15..0x17  0,1,2                    carburettors
    0x18..0x31  0,0,0,1,1,1 … 8,8        intakes,      9 tiers x 3 variants
    0x32..0x34  0,1,2                    axles

So the sweep runs `line` over 0..2, not 0..7: `line` is the variant index
inside a three-wide family, and 3..7 walks the transmission index out of
9..0x14 into the carburettor range and the engine index out of 0..8 into the
transmissions. Same reasoning excludes engine family 3 (index 9..11 is a
transmission), carburettor 3 (0x18 is an intake), axle 3 (0x35, whose tier
byte is 0 — a duplicate of axle 0 by accident rather than by design) and
intake 9..15 (index 0x33..0x45, past the catalog's last entry at 0x36).
`DS:0x4e6e` has 16 entries, so the *field* is four bits wide; the catalog
says only 0..8 of them name a part. Records the game ships are not swept
because `spec_table` is above DGROUP's file-backed portion (which ends at
0x8810) and the image holds zeros there — the real records come from
SR2_DATA at runtime.

What is deliberately NOT declared
---------------------------------
* **`DS:0x4790`** (`factory_wear[2]`, = -128) is copied into every part
  node's +2 at `1001:c655`. It is image data, no caller varies it, and
  `c294` never reads a part's condition except the engine's — which here is
  that same constant on every case. Declared already, not swept.
* **`car+0x1c` (headers), `car+0x1e` (muffler), `car+0x20` (differential)
  and `car+0x27` (body-mod bits) are never initialised.** `c5d8` zeroes
  exactly one byte of the object, `car+0x23`, and `c294`/`c02c` read all four
  of those. They are stack residue from whatever ran before. binoracle resets
  memory to the pristine snapshot for every case, so the sweep sees them as
  zeros and the fixture is reproducible — but the port must not read that as
  "the opponent has no headers"; it is "the opponent's headers are whatever
  the DOS stack held". Recorded in the migration report rather than papered
  over here, because inventing a value would be worse than recording the
  binary's own indeterminacy.
* **The body-mod availability row** (`DS:0xbaae + 10*id`) *is* seeded, to
  (1,1,1), because leaving it at the image's zeros makes `c02c` force each
  aero flag on regardless of the (uninitialised) bit — the same flag by a
  different route, and it would hide the bits entirely.

Where the destination goes
--------------------------
`dest` is an argument, so the routine writes wherever it is pointed;
`spawn_opponent` points it at the opponent struct `DS:0xa1e4`. The sweep
passes `DS:0xa100` instead — the *player* struct — for one reason: it is the
same destination `build_powertrain`'s own entry uses, so `[struct.player_pt]`
already names all eleven fields `c294` writes, including `+0x1a`, `+0x3e`,
`+0x20`, `+0x26` and `+0x28` which `[struct.powertrain]` (0xa1e4) does not.
Reusing it records the complete write set and adds no declaration. The
address cannot matter: nothing in `c5d8` or `c294` compares `dest` against
anything.

Coverage
--------
Grid A is the full cross product of the six legal bitfield domains
(3 line x 4 transmission x 3 engine x 3 axle x 9 intake x 3 carb = 2916).
Grid B walks the weight byte 0..8 at a mid record, since weight reaches
`c294` by a different route (the record's byte 4, via `car+0x02`) and cannot
change which branch runs. Grid C installs sixteen distinct records and calls
the routine once per id, which is the only thing that proves the `imul 0x14`
at `1001:c5f6` indexes what the declaration says it does.
"""

# Two arguments. `dest` is the player struct, for the reason in the docstring.
DEST = 0xA100

REC_STRIDE = 0x14
N_RECORDS = 16          # `spec_table` is declared u8[320] = 16 whole records

# Legal field domains — the catalog ranges, see the docstring.
LINE = (0, 1, 2)        # rec[8] bits 1-3: variant inside a three-wide family
TRANS = (0, 1, 2, 3)    # rec[8] bits 6-7
ENGINE = (0, 1, 2)      # rec[9] bits 0-1
AXLE = (0, 1, 2)        # rec[8] bits 4-5
INTAKE = tuple(range(9))    # rec[9] bits 2-5
CARB = (0, 1, 2)        # rec[9] bits 6-7

# The mid record Grids B and C hold the other fields at. Interior to every
# range, so a one-at-a-time sweep moves off a point that is not a corner.
MID = dict(line=1, trans=2, engine=1, axle=1, intake=4, carb=1, weight=0)


def _byte8(case):
    return ((case["line"] & 7) << 1) | ((case["axle"] & 3) << 4) \
        | ((case["trans"] & 3) << 6)


def _byte9(case):
    return (case["engine"] & 3) | ((case["intake"] & 0xF) << 2) \
        | ((case["carb"] & 3) << 6)


def _case(**over):
    c = dict(MID)
    c.update(over)
    c.setdefault("model_id", 0)
    c["dest_ptr"] = DEST
    return c


def cases(rng, n):
    """A grid. `n` and the seed are ignored: the case list is a fact about
    the packed record's bitfields, not a draw from them."""
    # --- A: every legal combination of the six bitfields (2916) ------------
    for trans in TRANS:
        for engine in ENGINE:
            for line in LINE:
                for axle in AXLE:
                    for intake in INTAKE:
                        for carb in CARB:
                            yield _case(trans=trans, engine=engine, line=line,
                                        axle=axle, intake=intake, carb=carb)

    # --- B: the weight byte, which reaches c294 by a different route (9) ---
    for weight in range(9):
        yield _case(weight=weight)

    # --- C: the record index (16) ------------------------------------------
    # Sixteen distinct records installed at once, one call per id. The only
    # case set that can catch a wrong stride.
    for model_id in range(N_RECORDS):
        yield _case(model_id=model_id, spread=1)


def _spread(i):
    """A distinct legal record per id, for Grid C. Deterministic, no rng:
    per-run constants must not move when `n` does (B2)."""
    return dict(line=i % 3, trans=i % 4, engine=(i // 2) % 3,
                axle=(i // 3) % 3, intake=i % 9, carb=(i // 5) % 3,
                weight=i % 9)


def apply(mem, case):
    table = [0] * (REC_STRIDE * N_RECORDS)
    if case.get("spread"):
        for i in range(N_RECORDS):
            r = _spread(i)
            table[REC_STRIDE * i + 4] = r["weight"]
            table[REC_STRIDE * i + 8] = _byte8(r)
            table[REC_STRIDE * i + 9] = _byte9(r)
    else:
        i = case["model_id"]
        table[REC_STRIDE * i + 4] = case["weight"]
        table[REC_STRIDE * i + 8] = _byte8(case)
        table[REC_STRIDE * i + 9] = _byte9(case)
    mem.set("spec_table", table)

    # The body-mod availability row for this model: 5 words per body from
    # DS:0xbaae, declared from +2, so row r is elements 5r+0 (chop),
    # 5r+2 (rear), 5r+3 (front). Set to "offered" — see the docstring.
    row = 5 * case["model_id"]
    for k in (0, 2, 3):
        mem.set(f"bodymod_rows[{row + k}]", 1)

    # Written only on the automatic path (1001:c56f..c57e); starting them at
    # zero would hide that the manual path leaves them alone.
    mem.set("player_pt.auto_shift", 0xDEAD)
    mem.set("player_pt.f26", 0xDEAD)
    mem.set("player_pt.f28", 0xDEAD)


def normalize(case):
    """Repair a shrunk case: every field is an index into a catalog range,
    and an out-of-range index reads a tier byte from an unrelated part."""
    case["line"] = max(0, min(case["line"], 2))
    case["trans"] = max(0, min(case["trans"], 3))
    case["engine"] = max(0, min(case["engine"], 2))
    case["axle"] = max(0, min(case["axle"], 2))
    case["intake"] = max(0, min(case["intake"], 8))
    case["carb"] = max(0, min(case["carb"], 2))
    case["weight"] = max(0, min(case["weight"], 8))
    case["model_id"] = max(0, min(case["model_id"], N_RECORDS - 1))
    case["dest_ptr"] = DEST
    return case
