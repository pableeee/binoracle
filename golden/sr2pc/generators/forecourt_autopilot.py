"""Case generator for `forecourt_autopilot` (`FUN_1001_d2a8`).

Mode 8's autopilot. `FUN_1001_d4cc` (the other-car mover) hands the *lateral*
step to one of three routines picked off `DS:0xadd6`: `FUN_1001_cf9a` for
town/country (`& 0x11`), a plain `>>3` for the drive-in modes, and — in mode 8,
the destination approach — this one. The call site is `1001:d821`:

    d2a8(a9cc, 9702 - a9cc, a9c6, a564, a55e)

i.e. (car x, wanted move, car segment, camera x, camera segment). It is far
(`retf`, called `push cs; call near`), and it contains no call instructions at
all — every byte from `1001:d2a8` to its `retf` at `1001:d4cb` is arithmetic,
so a sweep of it is the whole function.

What it does, in five steps:

  1. build four forecourt anchors out of the destination geometry —
     `ad6a+0x438`, `b8be+0x5c8`, `b166+0xe88`, `bb8a+0xcf8` (`1001:d2b8`..);
  2. spread five waypoints across them into the frame slots `bp-0x20`..`bp-0x18`
     — or take five literal ones (0x514, 0x6a4, 0x884, 0xa3c, 0xbcc) when either
     command-line word `DS:0x9730` / `DS:0x1f82` is set (`1001:d2ea`);
  3. classify the approach into one of four directions (1/8/2/4) off the segment
     gap `car_seg - cam_seg` and the camera's side (`1001:d385`..);
  4. scan the eight segments from the car forward through the **mode-8 strip**
     for bits `0x10` then `0x80` (`1001:d459` / `d412`), and pick the waypoint
     the hit implies;
  5. return `((goal - car_x) * 6 / (steps + 1)) / 6` (`1001:d4a9`..).

Inputs, and what each means:

* `car_x`, `cam_x` — lateral world positions of the rival and the camera.
  Only their *difference* from a waypoint matters, but both are read.
* `want` — the move the mover asked for. Written back to `bp+8` at `1001:d4be`
  and then discarded; the routine's own answer is the `/6` in AX.
* `car_seg`, `cam_seg` — course segment indices. `car_seg` is where the strip
  scan starts; `cam_seg` only ever appears in the gap `car_seg - cam_seg`,
  which is what picks the direction. The sweep keeps them within a few
  segments of each other because that is the only way they occur.
* `ad6a`, `b8be`, `b166`, `bb8a` — the destination geometry.
* `9730` — the command-line waypoint switch.

**Deliberately not declared as inputs.** `DS:0x1f82` is read at `1001:d2f1`,
but only as the second half of the same `!= 0` test `9730` already covers, and
it is zero in the image and in a played game; `setup()` holds it at zero and it
gets no fixture column, exactly so a later reader does not invent a second
switch. Nothing else in the routine touches DGROUP: the seven DS-direct
operands are `ad6a`, `b8be`, `b166`, `bb8a`, `9730`, `1f82` and `871e`, and
`871e` is not state — it is the strip's segment (see below).

**The strip is not poked through a segment pointer any more.** The
hand-written harness this replaces read `DS:0x871e`, then wrote 370 words at
`seg*16 + 0x4e62` by hand, because `sr2emu` had no way to name memory outside
DGROUP. binoracle does: `DS:0x871e` holds 0x3726 in the image — the same value
the linker fixed up into `DS:0x870e`/`0x8710` — which is already
`[region.course]`, and `[struct.mode8].strip` already names the 370 words at
`course:0x4e62` that `FUN_1dcb_33ac` authors and that `d2a8`'s
`test byte ptr es:[bx+0x4e62]` reads. So the whole pointer-chase collapses to
one `mem.set("mode8.strip", …)` and the function writes and reads where it
really does.

The strip is **synthetic**, and that is the point: the sweep wants coverage of
the four directions x the two flag bits, not the real forecourt. It is
returned from `setup()` so it lands in the fixture's `meta.setup` — which
cures the disease `docs/generators.md` names, since the Rust side currently
keeps the same LCG in `fixture_strip()` under a comment begging it to stay in
step with this file.

The case set is a **draw**, not a grid: ten interacting inputs over a 16-bit
domain have no exhaustive form, and the branches that matter are the four
directions and the two bits, which random segments hit densely. It is
reproduced here verbatim from the harness it replaces so the fixture stays
byte-identical — including `rng.choice([0, 0, 0, rng.randint(-200, 200)])`,
which consumes **two** draws per call because the list is built before
`choice` runs. Rewriting that as a one-in-four test would shift every
subsequent value in the sequence (B2).
"""

STRIP_LEN = 0x172                 # 370 segments, the mode-8 strip's length


def gen_strip():
    """A synthetic mode-8 strip: the two bits `d2a8` scans, plus noise.

    Fixed-seed by construction (the LCG state is a literal), so it does not
    move when `n` does. Returned from `setup()` and therefore recorded in the
    fixture, so the port can read it instead of re-deriving it.
    """
    s = [0] * STRIP_LEN
    x = 0x0D2A_8000

    def nxt():
        nonlocal x
        x = (x * 1103515245 + 12345) & 0xFFFFFFFF
        return (x >> 16) & 0xFFFF

    for i in range(STRIP_LEN):
        r = nxt() % 12
        if r == 0:
            s[i] |= 0x10
        elif r == 1:
            s[i] |= 0x80
        elif r == 2:
            s[i] |= 0x90
        # noise in the bits d2a8 does not test, to prove it does not test them
        s[i] |= nxt() & 0x7F6F
    return s


def setup(mem):
    mem.set("mode8.strip", gen_strip())
    # The other half of the waypoint switch, held at its played-game value so
    # `9730` alone selects the arm. It is already zero in the image; writing it
    # says so out loud.
    mem.set("1f82", 0)
    return {"strip": gen_strip()}


def cases(rng, n):
    for _ in range(n):
        # `car_seg` leaves room for the eight-segment forward scan (+8) and
        # for `cam_seg`'s +8, so no case reads off the end of the strip.
        seg = rng.randint(4, STRIP_LEN - 12)
        yield {
            "car_x": rng.randint(0x300, 0x1000),
            "want": rng.randint(-1200, 1200),
            "car_seg": seg,
            "cam_x": rng.randint(0x300, 0x1000),
            "cam_seg": seg + rng.randint(-4, 8),
            # `ad6a` / `b166` are fixed zero in the shipped game
            # (`FUN_1001_8d9e` zeroes them and is their only writer), but
            # nothing in `d2a8` relies on that, so the sweep exercises them
            # anyway. The list is built before `choice` runs: two draws.
            "ad6a": rng.choice([0, 0, 0, rng.randint(-200, 200)]),
            "b166": rng.choice([0, 0, 0, rng.randint(-200, 200)]),
            "b8be": rng.randint(-400, 400),
            "bb8a": rng.randint(-400, 400),
            "9730": rng.choice([0, 0, 0, 0, 0, 1]),
        }
