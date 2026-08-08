"""Case generator for `install_palette_table` (`FUN_2a21_198a`).

Ten callers — every screen entry in the game. The whole routine:

    si = 0                          # 2a21:198f
    di = [bp+6]                     # the one near-pointer argument
    do:  [si + 0x1da6] = [si + di]  # 2a21:1994..199a
         si += 1
    while si < 0x11                 # signed compare, si starts at 0

That is a 17-byte forward `memcpy` into the EGA register shadow at
`DS:0x1da6`, and it is *all* of it. Nothing else is read, nothing else is
written, nothing is returned (`AX` is whatever the last `mov al` left).

**No host call.** This segment normally reaches the BIOS through Borland's
`int86x` rather than a literal `CD 10`, which is the trap next door —
`FUN_2a21_1b9a` pushes one register with `INT 10h / AX=1000h` that way. This
routine does not: there is no `call` anywhere in its 18 instructions. It
updates the shadow only; pushing the shadow at the hardware is somebody
else's job. So the fixture is pure memory and the emulator never leaves the
image.

# What the sweep is actually for

Proving a `memcpy` is a `memcpy` is worth two cases. The three facts here
that a port can get wrong, and that this fixture pins, are:

1. **The length is 17, not 16.** The port's `Framebuffer::install_palette`
   takes `&[u8; 16]` and the port's tables (`PAL_REGS_MENU`, `PAL_REGS_ROAD`)
   are 16 bytes. The binary copies a 17th byte — the EGA *overscan* /
   border register, `DS:0x1db6`. `pal_under` (`DS:0x1da5`) and `pal_over`
   (`DS:0x1db7`) are seeded to fixed sentinels (0x5a / 0xa5, recorded in
   `meta.setup`) and read back as output columns purely to pin that count
   from both ends: the copy must move 0x1da6..0x1db6 inclusive and not one
   byte further. See the divergence note below.

2. **It is byte-transparent.** EGA register values are 6-bit, but the loop
   moves bytes and never masks, so a table holding 0xff installs 0xff. The
   random cases draw the full 0..255 on purpose; a sweep restricted to legal
   EGA values could not tell a faithful copy from one that masked.

3. **The two authored tables are what the port says they are.** `setup`
   reads `DS:0x1dda` and `DS:0x1dc8` off the loaded image and feeds them
   back in as cases, so two rows of the fixture are the literal bytes of
   `PAL_REGS_MENU` and `PAL_REGS_ROAD` (plus each one's overscan byte) taken
   from the binary rather than restated from the port. Those bytes also land
   in `meta.setup`, so a test can assert the port's constants against them
   directly instead of trusting the two arrays were transcribed correctly.

# Deliberately not swept

* **Overlapping source and destination.** Passing `table = 0x1da6` (or any
  offset inside the shadow) is a legal machine state and the forward copy
  would smear, but no caller does it: the ten call sites pass either one of
  the authored tables or a caller's stack local, none of which can alias the
  shadow. Sweeping it would only record what a bug looks like.
* **The prior shadow as a *dependency*.** It is seeded (three ways, so a
  partial copy shows up as leftovers) but it cannot be read by this routine.
* **The return value.** `AX` holds the last byte copied by accident of the
  encoding, not by design, and no caller looks at it. Declaring `ax` as an
  output would invent a contract.
* **`table` as a fixture column.** It is the constant scratch offset for
  every case; it is in `meta.setup` instead, and outside the `u8` element
  type the rest of the columns share.

# The bug this fixture found

`pal_shadow` is declared on both sides — an input and an output — because that
is what a routine overwriting a buffer in place does. Writing it that way
originally produced a fixture asserting the shadow comes out holding whatever
it went in holding, which is the exact opposite of what the routine does, and
it compiled and passed. The emitter's array-column path resolved every cell by
looking the name up in the inputs first, so an output column that shared a
name with an input silently echoed it. `run` and `cov` both stayed green
because neither reads the emitted text.

Fixed in binoracle (`emit/rust.py`, columns now carry which side they came
from) with a regression test. The declaration here needs no second name for
the same address, and should not acquire one.
"""

SRC = 0xC200          # scratch source table; matches `pal_src` in oracle.toml
N = 17                # bytes the loop moves: si = 0 .. 0x10
UNDER = 0x5A          # sentinels either side of the shadow
OVER = 0xA5

# Filled by setup() from the loaded image, before any case is drawn.
_IMAGE = {}


def setup(mem):
    """Lift the game's own two palette tables out of the image.

    Runs before the snapshot, so what it reads is the pristine linker output:
    these are the bytes `FUN_1001_8d9e` and the menu screens install.
    """
    _IMAGE["pal_menu"] = list(mem.get("pal_menu"))
    _IMAGE["pal_road"] = list(mem.get("pal_road"))
    return {"table": SRC, "length": N, "guard_under": UNDER, "guard_over": OVER,
            "pal_menu": _IMAGE["pal_menu"], "pal_road": _IMAGE["pal_road"]}


def _patterns():
    """Source tables worth naming, as opposed to drawing."""
    yield [0x00] * N
    yield [0xFF] * N
    yield list(range(N))                          # index == value
    yield list(range(N - 1, -1, -1))
    yield [0x00 if i % 2 else 0xFF for i in range(N)]
    yield [0x3F] * N                              # every EGA bit set, legally
    # Only the overscan byte non-zero: if a port copies 16, this row is the
    # one whose output it cannot produce.
    yield [0x00] * (N - 1) + [0x0F]
    yield _IMAGE["pal_menu"]
    yield _IMAGE["pal_road"]


# Three prior shadows, so "the copy left something behind" is visible whether
# the leftover is 0, 0xff, or a value the source never contains.
PRIORS = ([0x00] * N, [0xFF] * N, [0xCC] * N)


def cases(rng, n):
    """The named patterns crossed with the three priors, then random tables
    to fill out `n`. Bounded: at most `max(n, 27)` cases."""
    fixed = [(src, prior) for src in _patterns() for prior in PRIORS]
    for src, prior in fixed:
        yield {"pal_src": src, "pal_shadow": prior,
               "pal_under": UNDER, "pal_over": OVER, "table": SRC}
    for _ in range(max(0, n - len(fixed))):
        yield {"pal_src": [rng.randrange(256) for _ in range(N)],
               "pal_shadow": [rng.randrange(256) for _ in range(N)],
               "pal_under": UNDER, "pal_over": OVER, "table": SRC}


def normalize(case):
    """Shrink mutates one field at a time; the only invariant is the shape of
    the two arrays and the pointer being the declared scratch buffer."""
    for key in ("pal_src", "pal_shadow"):
        v = list(case[key])[:N]
        case[key] = [x & 0xFF for x in v] + [0] * (N - len(v))
    case["table"] = SRC
    return case
