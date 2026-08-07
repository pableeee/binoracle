"""Case generator for SR2's FUN_1001_ce9c — `rpm_to_speed`.

The crawl curve: turns the powertrain's mph-ish speed into the scroll units
the camera advances by each frame. Two curves, chosen by the CPU-speed class
word (`DS:0xb7b4`, "cpu_benchmark" in the data map): below 4 it is computed
arithmetically, at 4 and above it comes from a lookup table in the image.

Unlike the traffic generators this sweep is **exhaustive, not random**. The
whole input domain is one byte-ish speed and a two-valued class flag, so
there is no reason to sample it: every reachable input is covered, and the
fixture is the complete function. `n` and the seed are therefore ignored —
the case list is a fact about the function, not a draw.

The sweep runs past the 0x82 clamp deliberately, to pin the saturation
behaviour rather than assume it.
"""

MAX_MPH = 0x90          # past the 0x82 clamp, to cover saturation
CLASSES = (0, 4)        # DS:0xb7b4 < 4 = computed curve, >= 4 = table curve


def cases(rng, n):
    for cls in CLASSES:
        for mph in range(MAX_MPH + 1):
            yield {"mph": mph, "cpu_class": cls}


def apply(mem, case):
    # `mph` is not written anywhere — it is the call argument (see `args` in
    # oracle.toml). Only the class word is state.
    mem.set("b7b4", case["cpu_class"])
