"""Case generator for SR2's four road projectors.

`proj_x` / `proj_y` (`FUN_1dcb_062c` / `0684`) and their backward, mirrored
twins (`06ba` / `070e`) are the whole basis of the driving view's geometry:
everything the road renderer draws is placed by them.

One generator serves all four — they take the same three stack arguments
(`z`, `world`, `bend`) against the same four camera globals, and differ only
in address. The `[fn.*]` entries in oracle.toml point at this same file.

The sweep is a *grid*, not a sample: every camera crossed with every depth,
world coordinate and bend. Ported from
sr2pc/tools/oracle/check_projection.py, whose choice of values each carries
a reason —

* cameras cover both arms of the mode-8 camera-x clamp,
* depths are ladder ends plus a middle slice plus the near strip,
* world values are the lane edges, road plane and far ground extents the
  pre-pass actually passes,
* bends include the ones that overflow 16 bits.
"""

# (mode, cam_x, cam_y, horizon) — mode 8 is the one that clamps cam_x.
CAMERAS = [
    (0x10, 2560, 1900, 0),
    (0x10, 2080, 1900, 4),
    (0x08, 2560, 1900, 0),
    (0x08, 1000, 1900, 0),   # below the mode-8 clamp (0x564)
    (0x08, 4000, 1900, 0),   # above the mode-8 clamp (0xd5c)
    (0x02, 2400, 1900, 0),
]
ZS = [4, 12, 44, 116]
WORLDS = [0x5DC, 0xCE4, 2000, 4900]
BENDS = [0, -0x30, 400, 3800, -3800]


def cases(rng, n):
    """Exhaustive over the grid; `n` and the seed are ignored, because the
    case list is a property of the function rather than a draw."""
    for mode, cam_x, cam_y, horizon in CAMERAS:
        for z in ZS:
            for world in WORLDS:
                for bend in BENDS:
                    yield {"mode": mode, "cam_x": cam_x, "cam_y": cam_y,
                           "horizon": horizon, "z": z, "world": world,
                           "bend": bend}


def apply(mem, case):
    # z / world / bend are call arguments (see `args` in oracle.toml); only
    # the camera is state. Seeded exactly as the pre-pass leaves it.
    mem.set("add6", case["mode"])
    mem.set("a564", case["cam_x"])
    mem.set("a566", case["cam_y"])
    mem.set("9a56", case["horizon"])
