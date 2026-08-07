"""Case generator for SR2's FUN_1001_d4cc (the traffic mover).

Ported from sr2pc/tools/oracle/check_traffic_mover.py. `FUN_1001_d4cc` is the
one function that writes the rival car's position: it turns the rival's speed
into scroll units and integrates them, picks a lateral target from the segment
gap / curve ahead / road-pinch flag, and steps toward it — through the
town/country obstacle scan (FUN_1001_cf9a) in modes 1 and 0x10, or a plain
`>>3` otherwise. See the original script's docstring for the full anatomy.

Only ~60 of that script's 423 lines are domain knowledge; they are here. The
other ~200 were a Python re-implementation of the controller, written solely
so the script could diff itself — a mirror of the Rust port maintained in a
third language. binoracle does not need it: M2 emits the fixture the port's
test consumes, and M3's `diff` will compare against the real port rather than
a Python echo of it. See docs/roadmap.md.

Deliberately not covered (inherited from the original):
  * the route-end exit (a9c6 >= a2aa && DS:0x5148 && a100 < 1), which tears
    the drive down — every case keeps the player moving and 0x5148 clear;
  * mode 8, whose lateral step is the approach autopilot (FUN_1001_d2a8).
"""

from binoracle.gen import lcg16

SEGS = 990

# Per-segment course columns, by offset within the region "course".
COL = {"left": 0x27B6, "right": 0x2F72, "road_x": 0x372E,
       "flags": 0x3EEA, "counter": 0x665A}

# The mover's own DGROUP state and the drive state it branches on. Fixture
# column order — matches the committed MOVER_VECTORS in traffic.rs.
CASE_KEYS = ["a9c6", "a9c8", "a9cc", "a9ca", "a55e", "a560", "a564", "a562",
             "a100", "a1e4", "a2aa", "add6", "a7d4", "b7b4", "985c", "a558",
             "a7da", "b8d2", "9702", "8012", "b19c", "a7d6"]

# `a1e4` IS the powertrain struct's speed field; the config declares it once
# as a struct field, so the case key maps onto that name rather than a second
# declaration of the same address.
DECLARED = {"a1e4": "powertrain.speed"}


def gen_course():
    """A synthetic course that hits every branch of the obstacle scan.

    Deliberately *not* a plausible SR2 course: the point is coverage of
    FUN_1001_cf9a's five obstacle kinds. The recurrence and field derivation
    must stay in step with traffic.rs's `fixture_course()` (which rebuilds
    these 990 rows from the same LCG rather than reading them).
    """
    c = {n: [0] * SEGS for n in COL}
    nxt = lcg16(0x1234_5678)
    for seg in range(SEGS):
        r = nxt() % 10
        if r == 0:
            c["flags"][seg] = 0x80
        elif r in (1, 2):
            c["flags"][seg] = 0x0004 if r == 1 else 0x1000
            c["counter"][seg] = nxt() % 27 - 6
        elif r in (3, 4):
            c["left"][seg] = 0x0010 if r == 3 else 0x1000
        elif r in (5, 6):
            c["right"][seg] = 0x0010 if r == 5 else 0x1000
        r2 = nxt()
        if r2 % 5 < 2:
            c["road_x"][seg] = r2 % 1201 - 600
    return c


def setup(mem):
    """Per-run constants: the course, a cut-down powertrain, and the words
    that keep the route-end teardown out of reach.

    The powertrain is trimmed so FUN_1001_cb00(v) reduces to `a1e4 = v` and
    returns — one gear, final ratio 1, an unreachable shift point — which is
    exactly what the port models. Note these are *element* writes into the
    declared arrays: the surrounding words keep whatever the binary's image
    supplied, as in the original harness.
    """
    course = gen_course()
    region = mem.region("course")
    for name, off in COL.items():
        region.write_words(off, course[name])

    mem.set("powertrain.gear_count", 1)      # DS:0xa200
    mem.set("powertrain.ratios[1]", 1)       # DS:0xa21a — final ratio 1
    mem.set("powertrain.bands[1][4]", 0)     # DS:0xa248
    mem.set("powertrain.bands[1][5]", 30000)  # DS:0xa24a — unreachable shift point

    for w in ("5148", "b168", "7fce"):
        mem.set(w, 0)

    return {"course": course}


def cases(rng, n):
    for _ in range(n):
        yield gen_state(rng)


def gen_state(rng):
    seg = rng.randint(20, 850)
    return {
        "a9c6": seg + rng.randint(-8, 16),
        "a9c8": rng.randint(0, 0x3F),
        "a9cc": rng.randint(1200, 3600),
        "a9ca": 0,
        "a55e": seg,
        "a560": rng.randint(0, 0x3F),
        "a564": rng.randint(1500, 3300),
        "a562": rng.randint(0, 90),
        "a100": rng.randint(1, 0x82),    # never 0: keeps the route-end exit shut
        "a1e4": rng.randint(0, 0x82),
        "a2aa": 0x3C0,
        "add6": rng.choice([0x01, 0x10, 0x02]),
        "a7d4": rng.randint(0, 12),
        "b7b4": rng.choice([2, 9]),
        "985c": rng.choice([0x5DC, 2000]),
        "a558": rng.choice([0xCE4, 0xAF0]),
        "a7da": 0x5DC,
        "b8d2": 0xCE4,
        "9702": rng.randint(1200, 3600),
        "8012": rng.randint(0, 1),
        "b19c": rng.randint(0, 1),
        "a7d6": rng.randint(0, 1),
    }


def apply(mem, case):
    for key, value in case.items():
        mem.set(DECLARED.get(key, key), value)
