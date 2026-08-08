"""Case generator for `forecourt_lane_autopilot` (`FUN_1001_d2a8`, called as
`1000:d2b8`).

The steering the game does *for* you on the last stretch of a mode-8
destination approach. `FUN_1dcb_12ca` calls it once per frame with where the
camera is and where the forecourt entrance is, and it answers with a single
signed lateral step -- how far to slide the camera sideways this frame --
which is why the fixture has one output column however large the input space
is.

The five stack arguments, in order:

| arg | meaning |
|---|---|
| `cam_x`    | the camera's lateral position now |
| `delta`    | the lateral step already requested this frame |
| `seg`      | the course segment the camera is on |
| `dest_x`   | the forecourt entrance's lateral position |
| `dest_seg` | the course segment the entrance is on |

plus two globals it reads as the destination's gate posts, `DS:0xb8be`
(`dest_l`) and `DS:0xbb8a` (`dest_r`) -- the same two words
`approach_gate_probe` (`FUN_1dcb_a2d8`) reads, which is not a coincidence:
the probe decides *whether* the entrance is ahead, and this decides how to
line up with it.

**The strip.** At `1001:d44d` the routine does `MOV ES,[0x871e]` and then
reads the hand-authored mode-8 flag strip through `ES`, one word per course
segment, to learn whether the segment it is on is forecourt, apron or open
road. So the strip is a real input and a sweep without it is a sweep of
zeros. `setup` installs it at `mode8.strip` (`course:0x4e62`) -- the real
offset in the real segment -- and the routine loads the linker's own `0x3726`
out of the image and reads it from there.

**Why the strip is a literal here.** It is `author_mode8_strip`'s
(`FUN_1dcb_33ac`) output, already oracled as `STRIP_VECTORS`, and a generator
cannot run another routine before its own: `setup(mem)` is handed a
`StateMap` and nothing else. So the 370 words are transcribed below with that
provenance. If they and `STRIP_VECTORS` ever disagree, `STRIP_VECTORS` is
right -- it is produced by the machine code, this is a copy of it.

**The DS:0x871e rewiring is deliberately NOT reproduced.** The legacy script
pointed `DS:0x871e` at DGROUP and wrote the strip at `DGROUP:0x4e62`, because
`sr2emu` could only read back what landed in DGROUP. That is a workaround for
the old harness rather than a fact about the routine, and it was not free: it
also stamped 370 words over whatever DGROUP holds from 0x4e62 to 0x5145.
Here the pointer keeps its image value and the strip goes where the game puts
it. The emitted values are identical either way, which is what makes the
deletion safe to assert rather than hope.

**The four words held clear** are in `setup`, not fixture columns, because
they are the same on every case: `DS:0x9730`, `DS:0x1f82`, `DS:0xad6a`,
`DS:0xb166`. They are what would divert the routine into teardown and into
the non-mode-8 arms; the frame this models has none of them set.

**The case grid is the legacy script's, exactly.** `cam_x` and `dest_x`
sample the road across the verges; `delta` is stationary and a full step
either way; `seg` walks the approach from its start (8) through the middle,
onto the apron (341) and one past the route end (342), because the route end
is where the arm changes; `dest_seg` is the start, the apron, and past the
end. 4x3x7x3x3x2x2 = 3,024 points. The grid is a fact about the function, so
`n` and the seed are ignored (B2 holds trivially).

**`STRIDE` is why there are 105 rows and not 3,024.** As with
`approach_probe`, the legacy script sweeps the whole grid for its assertions
and pins every 29th row as the Rust fixture. The fixture *is* the subsample,
so that is what is reproduced; 29 is coprime with every axis length
(2, 3, 4, 7), so the stride walks all of them instead of freezing one.
"""

# `author_mode8_strip` (`FUN_1dcb_33ac`) output, forward strip, 370 words.
# Oracled as `STRIP_VECTORS`; see generators/mode8_strip.py.
STRIP = [
    0x0000, 0x0001, 0x0000, 0x0002, 0x0012, 0x0022, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0040,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0002, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0020, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0002, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0020, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0012, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0040, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0022, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0082, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0040, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0200, 0x0100, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0002, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0040, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0002, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0020, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0002, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0020, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0012, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0040, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0002, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0040, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0082, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0200, 0x0100, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0002, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0012, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0020, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0000, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0002, 0x0402, 0x0002, 0x0001,
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0001, 0x0000, 0x0000,
    0x0008, 0x0004, 0x0000, 0x0001, 0x0000, 0x0000, 0x0040, 0x0000,
    0x0000, 0x0001, 0x0000, 0x0002, 0x0012, 0x0002, 0x0002, 0x0001,
    0x0000, 0x0000
]

CAM_X = (0x564, 0x820, 0xA00, 0xD5C)
DELTA = (0, 0x1E0, -0x1E0)
# The approach's start, three points along it, the apron (341), and either
# side of the route end (342).
SEG = (8, 120, 264, 316, 339, 341, 344)
DEST_X = (0x820, 0x898, 0xA60)
DEST_SEG = (8, 341, 344)
DEST_L = (0, 180)
DEST_R = (0, -90)

STRIDE = 29


def _grid():
    for cx in CAM_X:
        for d in DELTA:
            for seg in SEG:
                for dx in DEST_X:
                    for ds in DEST_SEG:
                        for dl in DEST_L:
                            for dr in DEST_R:
                                yield {"cam_x": cx, "delta": d, "seg": seg,
                                       "dest_x": dx, "dest_seg": ds,
                                       "b8be": dl, "bb8a": dr}


def setup(mem):
    """Install the mode-8 strip and clear the four diversion flags."""
    mem.set("mode8.strip", STRIP)
    mem.set("9730", 0)
    mem.set("1f82", 0)
    mem.set("ad6a", 0)
    mem.set("b166", 0)
    return {"strip_len": len(STRIP), "stride": STRIDE}


def cases(rng, n):
    yield from list(_grid())[::STRIDE]
