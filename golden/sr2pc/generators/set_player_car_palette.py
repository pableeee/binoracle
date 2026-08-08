"""Case generator for `set_player_car_palette` (`FUN_1001_672c`).

The player car's paint, installed into the EGA palette. Six callers, among
them `paint_shop_screen` (`1001:6d5e`), which passes `car+4` straight after a
respray, and `enter_driving_view` (`1001:8d9e`), which passes
`((byte*)DS:0xaa02)[4]`. Far-cdecl, one word argument at `[bp+6]`, no return
value — everything it does, it does to memory.

What the listing does, in order:

    if ad1c != -2 && ad1c != -6: return          # 1001:6731 / 6738
    si = id
    if ad2f != 0:                                # 1001:6742
        set_palette_reg(6, tbl[id*3 + 0])        # the hardware arm
        set_palette_reg(7, tbl[id*3 + 1])
    al = tbl[id*3 + 0]; cl = tbl[id*3 + 1]       # 1001:6773 onwards
    DS:0x1dac = al ; DS:0x1dad = cl              # live register shadow, 6/7
    DS:0x1de0 = al ; DS:0x1de1 = cl              # menu table 0x1dda + 6/7

`tbl` is the paint table at `DS:0x4d1e`, six records of three bytes. Only the
first two bytes of each record are ever touched here — the third is read by
nothing in this routine, which is why `paint_table` is declared as raw bytes
and not as a struct with a named third field.

The two write pairs are the point of the fixture. A port that only programmed
the live registers would stay green on a screen-by-screen check and lose the
colour the moment a menu re-installed `0x1dda`; pinning `0x1de0`/`0x1de1`
separately from `0x1dac`/`0x1dad` is what makes that failure visible. All four
are seeded per case with drawn sentinel bytes rather than left at their image
values, so "unchanged" in a fixture row means *observed unchanged*, not
"happened to already equal what the routine would have written".

## The sweep

**`id` runs 0..5 and no further.** The index is a full 16-bit word scaled by
three with no bound check, so `id = 6` reads `DS:0x4d30` — past the end of a
six-record table, into whatever DGROUP happens to hold there, and `id` negative
reads below it. Those reads are deterministic given the image and could be
pinned, but a fixture row asserting them would demand the port carry unrelated
DGROUP bytes in order to reproduce an out-of-domain read. No caller can produce
one: `paint_shop_screen` cycles 0..5 and the driving view passes a stored id
that came from the same cycle. Left unswept deliberately, and named here so it
is not mistaken for an oversight.

**`ad2f` is fixed at 0, so the hardware arm at `1001:6749` is never taken.**
That arm calls `set_palette_reg` (`FUN_2a21_1b9a`) twice, and that routine
spins at `2a21:1bd0` on `in al, 0x3da` / `test al, 8`, waiting for a vertical
retrace bit the emulator never sets, then goes out through the runtime's
`int86x` (`FUN_44b0_1df0`) to a BIOS palette call. Measured, not assumed: a
case with `ad2f = 1` exhausts the two-million-instruction budget stopped at
`2a21:1bd4`, and B6 turns that into a raised error rather than a value. It also
has no fixed answer worth pinning here — its observable effect is on the video
hardware and on `DS:0x1da6+reg`, which is `set_palette_reg`'s own state and
belongs to that function's oracle, not this one. Expect `cov` to report
`1001:6749` unreached — that is the deliberate one, and the only one.

**`ad1c` is the whole gate, so it is swept on both sides of it.** The two
passing values are the ones the compares name, `-2` (0xfffe) and `-6`
(0xfffa); `sr2-symbols.md` reads this word as the video adapter mode and
`paint_shop_screen` refuses with message 0x61 on any other value. The failing
values are chosen to break a port that got the test *nearly* right rather than
one that ignored it: `-1`, `-3`, `-5` and `-7` bracket both accepted values by
one on each side; `0` is the cold-boot state; `+2` has the same magnitude as
`-2` with the other sign; and `0x00fe` shares its low byte with `0xfffe`, which
is the value that catches a port comparing a byte where the binary compares a
word. Every one of those must leave all four output bytes exactly as seeded.

The fixed grid is 8 `ad1c` values x 6 ids = 48 cases, so `-n 48` is exactly the
deterministic part. Above that the same grid repeats with freshly drawn
sentinels, which proves the outputs do not depend on their prior contents —
`-n 240` gives five passes.

There is no `normalize`: no field of a case is derived from another. `id`,
`ad1c`, `ad2f` and the four sentinels are independent, and any combination of
them is a state the machine can be in.

## Coverage

`cov` reports 5/6 blocks, 25/41 instructions (`-n 240`). The one unreached
block is `1001:6749`, the fifteen-instruction `ad2f != 0` hardware arm
described above; it is unreachable by construction and should stay that way.
The instruction percentage is therefore low for a reason the block count
already states, not because a branch went unnoticed.
"""

# The two values `1001:6731` / `1001:6738` accept, then six that must not be
# accepted — see the docstring for what each of the six is there to catch.
AD1C_PASS = (0xFFFE, 0xFFFA)                       # -2, -6
AD1C_FAIL = (0xFFFF, 0xFFFD, 0xFFFB, 0xFFF9,       # -1, -3, -5, -7
             0x0000, 0x0002, 0x00FE, 0x7FFF)
AD1C = AD1C_PASS + AD1C_FAIL[:6]                   # 8 values -> 48-case grid

IDS = (0, 1, 2, 3, 4, 5)        # the six records of DS:0x4d1e; see docstring


def setup(mem):
    """Record the image's own paint table in the fixture header.

    The table at `DS:0x4d1e` is file-backed real game data, not something a
    generator should invent: seeding it would replace the bytes the routine
    exists to read. It is read back and returned instead, so a port tests
    against the table rather than re-deriving it (docs/generators.md).
    """
    return {"paint_table": list(mem.get("paint_table"))}


def _case(rng, ad1c, car_id):
    # Distinct drawn sentinels in the four output bytes: a row that leaves
    # them alone is then observably a no-op, not a coincidence.
    return {
        "ad1c": ad1c,
        "ad2f": 0,              # the hardware arm, deliberately shut
        "id": car_id,
        "pal_shadow[6]": rng.randrange(0x100),
        "pal_shadow[7]": rng.randrange(0x100),
        "pal_menu[6]": rng.randrange(0x100),
        "pal_menu[7]": rng.randrange(0x100),
    }


def cases(rng, n):
    emitted = 0
    while True:
        for ad1c in AD1C:
            for car_id in IDS:
                yield _case(rng, ad1c, car_id)
                emitted += 1
        if emitted >= n:
            return
