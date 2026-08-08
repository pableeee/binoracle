"""Case generator for `approach_gate_probe` (`FUN_1dcb_a2d8`).

The lookahead probe a mode-8 approach steers by. `FUN_1001_cee0` — the
per-frame approach controller — calls it once per frame and gates on the
answer: it asks "is the thing I am aiming at inside the box in front of me
right now", where the box is the destination's gate posts and the probe plane
is a fixed distance ahead of the camera. The answer is a flag in `AX`, not a
distance; everything the caller does with it is a branch.

The routine is far and takes one stack argument, `flags`, which selects
*which* probe the caller wants — 0x10 and 0x80 are the two bits `cee0` ever
passes.

What it reads, and what each one means:

| state | column | meaning |
|---|---|---|
| `DS:0xaa9c` | `plane_y` | the probe plane's world Y |
| `DS:0xb8be` | `dest_l`  | destination box, left edge |
| `DS:0xbb8a` | `dest_r`  | destination box, right edge |
| `DS:0xb8e6` | `verge_y` | the verge the box is measured against |
| `DS:0x986a` | `lift`    | camera lift |
| `DS:0xba8e` | `bend`    | road bend at the probe plane |
| `DS:0xa564` | `cam_x`   | the camera's lateral position |

**The six words the caller pins, and why they are `setup` and not columns.**
`FUN_1001_cee0` sets `DS:0xadd6 = 8` (drive mode is mode 8, by construction —
this probe is only reached from a mode-8 approach), `DS:0xa560 = 0x38` and
`DS:0xa566 = 0x76c` (the camera sub-segment and height it pins before every
call), and holds `DS:0x9a56`, `DS:0xad6a` and `DS:0xb166` clear. They are the
same on every case, so they belong in the baseline snapshot rather than in
seven identical fixture columns. They are inputs to the *routine*; they are
not inputs to the *sweep*.

**The case grid is the legacy script's, exactly.** Every value in it is
either a boundary of the routine's own comparisons or a real game constant:
`cam_x` 0x564 / 0xa00 / 0xd5c are the left verge, the centre line
(`approach_camera_reset` writes 0xa00) and the right verge; `dest_l` /
`dest_r` straddle zero and a wide box; `lift` and `bend` are off / on. The
grid is a fact about the function, so `n` and the seed are ignored (B2 holds
trivially).

**`STRIDE` is why there are 124 rows and not 864.** The legacy script sweeps
the full 864-point grid, checks that both answers occur, and pins every
seventh row as the Rust fixture. The subsample is reproduced here rather than
the full grid because the fixture *is* the subsample: emitting all 864 would
be a different table. 7 is coprime with every axis length in the grid
(2, 3), so the stride walks all of them rather than freezing one.
"""

# The two probe selectors `FUN_1001_cee0` passes.
FLAGS = (0x10, 0x80)

PLANE_Y = (0, 120)
DEST_L = (0, 45, 180)
DEST_R = (0, -90, 180)
VERGE_Y = (0, 200)
LIFT = (0, -3)
BEND = (0, 12)
# Left verge, centre line, right verge.
CAM_X = (0x564, 0xA00, 0xD5C)

STRIDE = 7


def _grid():
    for f in FLAGS:
        for py in PLANE_Y:
            for dl in DEST_L:
                for dr in DEST_R:
                    for vy in VERGE_Y:
                        for lift in LIFT:
                            for bend in BEND:
                                for cx in CAM_X:
                                    yield {"flags": f, "aa9c": py,
                                           "b8be": dl, "bb8a": dr,
                                           "b8e6": vy, "986a": lift,
                                           "ba8e": bend, "a564": cx}


def setup(mem):
    """What `FUN_1001_cee0` has already pinned when it calls this.

    Constant across the whole sweep, so it belongs in the pristine baseline
    every case is reset to rather than in the case dicts.
    """
    mem.set("add6", 8)        # mode 8: the only mode that reaches this probe
    mem.set("a560", 0x38)     # camera sub-segment, pinned before the call
    mem.set("a566", 0x76C)    # camera height
    mem.set("9a56", 0)        # horizon offset
    mem.set("ad6a", 0)
    mem.set("b166", 0)
    return {"stride": STRIDE}


def cases(rng, n):
    yield from list(_grid())[::STRIDE]
