"""Case generator for SR2's FUN_1001_cb98 (other-car powertrain controller).

Ported from sr2pc/tools/oracle/check_powertrain_step.py — the domain
knowledge (synthetic powertrains, the course, the state generator) is kept
verbatim so that `binoracle emit powertrain_step --seed 20260726 -n 240`
reproduces the committed SPEED_VECTORS fixture byte-identically. See that
script's docstring for what the controller actually does; see
sr2pc/port/…/cruise/traffic.rs for the consuming test.

Contract notes (docs/generators.md):
* `cases(rng, n)` yields *logical* cases — keys are fixture column labels,
  including passthrough columns ("table", "ticks") that are not poked 1:1.
* `apply(mem, case)` maps a logical case onto declared state names. It exists
  because this case is not a 1:1 poke: "table" selects a synthetic powertrain,
  "band" lands in two places (powertrain.band AND word 9704), "ticks" becomes
  the a1be/523c tick delta.
* `setup(mem)` writes the per-run course arrays and returns the synthetic
  data so it is embedded in the fixture — the port can read it from there
  instead of re-deriving the LCG recurrence (which traffic.rs still does
  today; migrating that is optional and non-urgent).
"""

from binoracle.gen import lcg16

NGEARS = 5
BAND_TOP = 0x1644
SEGS = 990
COL = {"road_x": 0x372E, "flags": 0x3EEA}   # offsets within region "course"


# --- synthetic powertrains (must stay in step with traffic.rs
# fixture_tables() until the port reads them from the fixture) --------------

def gen_tables(k):
    nxt = lcg16((0xCB98_0000 + k * 0x9E37) & 0xFFFFFFFF)
    ratios = [[44, 30, 21, 16, 13][g] + nxt() % 7 for g in range(NGEARS)]
    bands = []
    for _ in range(NGEARS):
        lo0, hi0 = 0, 2400 + nxt() % 500
        lo1, hi1 = hi0, 4400 + nxt() % 700
        row = [lo0, hi0, 260 + nxt() % 340, 0,
               lo1, hi1, 480 + nxt() % 420, 0,
               hi1, BAND_TOP, 90 + nxt() % 210, 0]
        bands.append(row)
    return {
        "ratios": ratios,
        "bands": bands,
        "gear_count": 3 + k % 2,
        "redline": 4500 + (nxt() % 8) * 100,
        "auto_flag": 0,
    }


TABLES = [gen_tables(k) for k in range(3)]


def gen_course():
    """Road-x steps (the curve test) and event flags (the town 0x60 clamp)."""
    c = {n: [0] * SEGS for n in COL}
    nxt = lcg16(0x00CB_9801)
    for seg in range(SEGS):
        if nxt() % 5 < 2:
            c["road_x"][seg] = nxt() % 1201 - 600
        r2 = nxt() % 6
        if r2 == 0:
            c["flags"][seg] = 0x20
        elif r2 == 1:
            c["flags"][seg] = 0x40
        elif r2 == 2:
            c["flags"][seg] = nxt() & 0x1F
    return c


# --- binoracle generator hooks ---------------------------------------------

def setup(mem):
    """Per-run constants: course arrays into their segment, once, before the
    snapshot. Returns the synthetic data for the fixture header."""
    course = gen_course()
    region = mem.region("course")
    for name, off in COL.items():
        region.write_words(off, course[name])
    return {"tables": TABLES, "course": course}


def cases(rng, n):
    for _ in range(n):
        yield gen_state(rng)


def gen_state(rng):
    k = rng.randrange(len(TABLES))
    t = TABLES[k]
    seg = rng.randint(20, 850)
    gear = rng.randint(0, t["gear_count"])
    speed = rng.randint(0, 0x82)
    ratio = t["ratios"][gear]
    rpm = ratio * speed
    row = t["bands"][gear]
    band = 2 if row[5] <= rpm else (0 if row[4] > rpm else 1)
    skill = rng.randint(8, 14)
    b7b4 = rng.choice([2, 9])
    shift = ((skill - 10) * 200 + t["redline"]) if gear < t["gear_count"] \
        else (0x1518 if b7b4 >= 4 else 0x14B4)
    top = rng.randint(60, 0x82)
    return {
        "table": k,
        # --- engine state ---
        "speed": speed, "rpm": rpm, "band": band,
        "band_hi": row[band * 4 + 1], "accel": row[band * 4 + 2],
        "gear": gear, "ratio": ratio, "shift_rpm": shift,
        # --- world ---
        "a9c6": seg + rng.randint(-8, 16),
        "a55e": seg,
        "a100": rng.randint(0, 0x82),
        "add6": rng.choice([0x00, 0x01, 0x01, 0x02, 0x04, 0x08, 0x10, 0x10]),
        "a2aa": rng.choice([0x3C0, seg + rng.randint(-4, 12)]),
        "b7b4": b7b4,
        "9700": skill,
        "a5f8": rng.choice([10, 0x10]),
        "a33c": top * 7 // 10,
        "a2b0": top * 8 // 10,
        "b8e4": top,
        "a56e": rng.choice([0, 0, 0, 1]),
        "ab2c": rng.choice([0, 0, 0, 3]),
        "8014": rng.randint(0, 1),
        # DS:0xad1c == -6 is the other way into the high top-gear ceiling;
        # the port keys that off high_class alone, so the sweep leaves it 0.
        "ad1c": 0,
        "ticks": rng.randint(0, 6),
        "b18e": 0,
    }


def normalize(case):
    """Re-derive the engine fields `gen_state` derives, so a shrunk case is
    still a state the game could be in.

    Without this, shrink is free to mutate one field and leave the rest
    inconsistent — and `ratio = 0` in particular is not merely implausible:
    the DOS powertrain divides by it, so the oracle faults on a state the
    program can never reach. Shrink tolerates that fault, but a case that
    keeps the invariants is a far better answer.
    """
    t = TABLES[case["table"] % len(TABLES)]
    gear = max(0, min(case["gear"], t["gear_count"]))
    row = t["bands"][gear]
    rpm = t["ratios"][gear] * case["speed"]
    band = 2 if row[5] <= rpm else (0 if row[4] > rpm else 1)

    case["gear"] = gear
    case["ratio"] = t["ratios"][gear]
    case["rpm"] = rpm
    case["band"] = band
    case["band_hi"] = row[band * 4 + 1]
    case["accel"] = row[band * 4 + 2]
    case["shift_rpm"] = (
        (case["9700"] - 10) * 200 + t["redline"] if gear < t["gear_count"]
        else (0x1518 if case["b7b4"] >= 4 else 0x14B4)
    )
    return case


ENGINE_FIELDS = ("speed", "rpm", "band_hi", "accel", "gear", "ratio", "band")

WORLD_WORDS = ("a9c6", "a55e", "a100", "add6", "a2aa", "b7b4", "9700",
               "a5f8", "a33c", "a2b0", "b8e4", "a56e", "ab2c", "8014",
               "ad1c", "b18e")


def apply(mem, case):
    """Map one logical case onto declared state (the old run_dos, minus the
    call/read-back — those are the runner's)."""
    t = TABLES[case["table"]]
    mem.set("powertrain.ratios", t["ratios"])
    mem.set("powertrain.bands", t["bands"])
    mem.set("powertrain.gear_count", t["gear_count"])
    mem.set("powertrain.redline", t["redline"])
    mem.set("powertrain.auto_flag", t["auto_flag"])
    mem.set("powertrain.auto_shift", 0)
    for f in ENGINE_FIELDS:
        mem.set(f"powertrain.{f}", case[f])
    mem.set("9704", case["band"])          # mirrored band word
    mem.set("shift_rpm", case["shift_rpm"])
    for w in WORLD_WORDS:
        mem.set(w, case[w])
    # elapsed = a1be - 523c: the BIOS-tick delta since the previous call.
    mem.set("523c", 0)
    mem.set("a1be", case["ticks"])
