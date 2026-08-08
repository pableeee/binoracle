"""Case generator for `set_mouse_cursor_state` (`FUN_2a21_2d90`).

**183 far call sites** — decoded from the bytes, not taken from a call graph:
`9a 90 2d 21 1a` occurs 183 times in the image, and the argument each one
pushes is `mov ax, imm16 / push ax` in 172 of them:

    -2  49 sites      -4  41 sites      -1  38 sites      -3  34 sites
     1  10 sites       2   3 sites       0   1 site
    and 2 sites push `[bp-0xc]`, i.e. a shape id computed at run time.

That histogram *is* the input domain: the hide/show pair is 162 of 183, the
shape ids the game actually uses are 0, 1 and 2, and nothing in the image
passes a value below -4.

# The routine

Far cdecl (`retf` at 2a21:2e09, 2e51, 2e91), **one** 16-bit signed argument at
`[bp+6]` — the body reads no other stack slot above `bp`, and every call site
is `... push ax ; lcall ; add sp,2`. One 2-byte local at `[bp-2]`.

    # -- clamp the pointer into the screen, into REGISTERS only --------------
    x = ds:3b32 (mouse_x);  if x < 0: x = 0   elif x > 0x13f: x = 0x13f
    y = ds:3b34 (mouse_y);  if y < 0: y = 0   elif y > 0x0c7: y = 0x0c7
    # 3b32/3b34 are NOT written back. The clamp is per-call and local.

    if n >= 0:                                    # select shape n
        ds:a2d6 = n
        ds:3b4a = word[n*4 + 0x200c]              # 4 bytes per entry
        ds:3b4c = word[n*4 + 0x200e]
        ds:a2d2 = cursor_phase_x_offset(n)        # FUN_2a21_28dc, read: it is
                                                  # six instructions and is
                                                  # exactly  ds:a2d4 * n
        draw_mouse_cursor(x, y)                   # 2a21:2dfe
        return

    elif n >= -2:                                 # SHOW
        ds:3b3b += 1                              # nesting depth, a BYTE
        if (i8)ds:3b3b <= 0: return               # `cmp byte,0 / jle`
        ds:a2d8 = 2 if n == -1 else 1             # `mov al,1|sub al,al; inc al`
        if ds:a2de >= 0: draw_mouse_cursor(ds:a2da, ds:a2dc)   # 2a21:2e41
        else:            draw_mouse_cursor(x, y)
        ds:a2d8 = 1
        return

    else:                                         # HIDE  (n <= -3)
        ds:3b3b -= 1                              # `dec byte / js`
        if (i8)ds:3b3b < 0: return
        ds:a2d8 = -2 if n == -3 else -1           # `sub al,0xff / neg al`
        if ds:a2de >= 0: draw_mouse_cursor(ds:a2da, ds:a2dc)   # 2a21:2e81
        else:            draw_mouse_cursor(x, y)
        ds:a2d8 = 0
        return

`AX` is not a return value: it is left holding the last `mov ax` / `mov al` of
whichever path ran, no caller reads it (all 183 sites are `add sp,2` followed
by unrelated code), and it is deliberately absent from `out`.

# How the call to draw_mouse_cursor is observed

`draw_mouse_cursor` (`FUN_2a21_2b44`, 204 instructions, 42 blocks) is reached
by `push cs / call 0x2b44` — a *direct* near call, so there is no vector to
stub the way `credit_bankroll` stubs `[0xa0ba]`. It runs.

What the fixture records instead is the **outgoing argument block**, read off
the stack after the fact, exactly as `draw_line_clipped`'s `d_x0..d_cs` do.
`SS == DGROUP` and `[target.layout] sp` is 0xff00, so with one argument
`bp == 0xfef8` and the frame is fixed:

    ds:fefe   the argument                (runner)
    ds:fefa   far return to the sentinel  (runner)
    ds:fef8   saved bp
    ds:fef6   the [bp-2] local (clamped y)
    ds:fef4   saved di      ds:fef2  saved si
    ds:fef0   c_y   <- pushed at 2df9 / 2e32 / 2e3c / 2e72 / 2e7c
    ds:feee   c_x   <- pushed at 2dfc / 2e36 / 2e3f / 2e76 / 2e7f
    ds:feec   c_cs  <- `push cs`                 == 0x1a21
    ds:feea   c_ip  <- the near call's return offset

`c_ip` is the discriminator, and it is exact: **0x2e01** means the shape
branch called, **0x2e44** the show branch, **0x2e84** the hide branch, and
the seeded sentinel surviving means *no call happened* (the depth guard bit).
`draw_mouse_cursor`'s own frame starts at `bp == 0xfee8` and grows down, so
it cannot reach any of the four.

The `cursor_phase_x_offset` call at 2a21:2df0 transiently writes ds:feec and
ds:fef0, and the draw call's own pushes then overwrite both — so the block is
clean on every path. (Checked, not assumed: `add sp,2` at 2df3 restores
sp to 0xfef2 before the draw pushes begin.)

# Pinning draw_mouse_cursor

Not to make it correct — only to make it *the same* on every case and to keep
it out of anything an emulator cannot service. `setup()` fixes:

* `ad1c = 0` (≠ -2), which routes 2a21:2bd8 to the 2c2e arm — the one that
  goes through `lcall [0xa0ae]`, a DGROUP vector, instead of the hard-coded
  `lcall 0x3298,0x83` at 2c23 that no stub can intercept.
* `a0ae` and `a0be` slots -> a bare `retf` at 1a21:1df2 (the tail of
  `show_status_string`), on the `credit_bankroll` / `show_message_box` /
  `draw_line_clipped` precedent. Both are 0000:0000 in the raw image, so
  leaving them alone executes the interrupt vector table as code.
* `ad26 = 0`, which shuts the 2d23..2d61 restore blit and with it the second
  hard-coded far call, `lcall 0x1a21,0xb028` at 2d61.
* `b7ae = 0`, the cold-start / in-drive gate: draw_mouse_cursor's 2b5d arm
  (which reads ad0c/ad0e/ada2/ada4 and forces ad26) is the in-drive HUD path
  and belongs to a different subsystem. **set_mouse_cursor_state has no block
  that depends on b7ae**, so pinning it costs this fixture no coverage of the
  function under test. Stated as a limit, not hidden: rows for `b7ae != 0` are
  not in this sweep.
* `ad14/ad16`, `a2ba/a2bc` -> null far pointers, so the two `les bx` /
  `es:[bx+6]` reads land on the same mapped, constant memory every time
  (`ad14`'s existing comment in oracle.toml records the same reasoning).
* `ad20 = 3` (EGA/VGA pixels-per-byte shift), `ad24 = 0` (the x-alignment
  mask, its image value).

# What each `out` column belongs to

Written by **set_mouse_cursor_state itself**: `cursor_hot_x`, `cursor_hot_y`,
`a2d6`, `a2d2`, `a2d8` (final), `mouse_depth`.

Written by **draw_mouse_cursor**: `a2da`, `a2dc`, `a2de`, `a2e0`, and the
stack word `blit_cs`. They are in `out` for one reason, and it is not
completeness: they are the *only* channel through which the **transient**
`a2d8` is observable.

`set_mouse_cursor_state` writes a2d8 twice per show/hide, and only the second
write — a flat 1 on show, a flat 0 on hide — survives into the `a2d8` column.
The +2/+1 and -2/-1 in between are what the callee actually reads, and they
are a real part of this routine's contract. `draw_mouse_cursor` reads a2d8 at
exactly four sites, and each one is a different amount of leverage:

    2a21:2b4c   `cmp a2d8,0 / jne`      is it zero
    2a21:2c66   `cmp a2d8,0 / jge`      its SIGN
    2a21:2c77   `cmp a2d8,0xff / jge`   -1 vs -2, negative side only
    2a21:2d23   `cmp a2d8,1 / jne`      1 vs anything else -- and this is the
                                        ONLY site that can see 2 vs 1

2c66 and 2c77 change whether a2da/a2dc/a2de/a2e0 are rewritten at 2d69, so
the **hide** transient (-2 for n == -3, -1 otherwise) is caught by those four
columns. The **show** transient (2 for n == -1, 1 for n == -2) is positive
either way, so 2c66 always falls the same way and 2c77 is unreachable: 2d23 is
its only witness, and 2d23 sits behind `cmp [0xad26],0 / je`.

# The one thing this fixture could not see, and what it cost to open

With `ad26` held at 0 — the obvious pin, because it shuts the second
hard-coded far call — the show transient is caught by **zero rows**. That was
measured against 18 hand-written mutants, not assumed.

Opening it is safe, and only after reading the callee: `FUN_2a21_b028` (44
instructions) clamps a rectangle and blits through `lcall [0xa0ae]`, the
vector already stubbed. It writes **no DGROUP state at all** — it reads
ds:ad24 and nothing else. So taking or skipping the restore blit changes no
declared word, and the only trace it leaves is on the stack.

`blit_cs` is that trace: ds:0xfebc, the CS half of the far return address the
`lcall 0x1a21,0xb028` at 2a21:2d61 pushes. It is three-valued, and the three
values are engineered rather than lucky:

    0xc0de   seeded in setup(); draw_mouse_cursor made no call at all
    0x5aa5   the pinned ds:a2d0, which the `lcall [0xa0be]` at 2d09 leaves on
             that exact word as its 9th pushed argument -- it drew, but the
             restore blit did not run
    0x1a21   the restore blit ran

ds:a2d0 is pinned to 0x5aa5 *for this reason*: it is a read-only input that
reaches nothing but a driver argument, and giving it a value nothing else in
the frame can produce is what makes the middle case unambiguous instead of an
accident of it being zero. Verified directly: with `ad26 = 1`, `n = -2` gives
0x1a21 and `n = -1` gives the non-run value; the roles reverse for `n = -4`
vs `n = -3` on the hide side, because 2a21:2c81 rewrites a2d8 to 1 on the
`-1` transient before 2d23 sees it.

CAVEAT, stated plainly: `blit_cs` is the most fragile column here. It depends
on draw_mouse_cursor's frame (`bp == 0xfee8`, `sub sp,0x16`) *and* on the
preceding `lcall [0xa0be]` pushing exactly 12 words. Both are facts about a
fixed binary, but a reader changing `[target.layout] sp` moves it, and a
reader who deletes the `a2d0` pin silently degrades it to a coincidence.

Must come back **unchanged** (B8 sentinels, seeded on both sides):
`mouse_x`, `mouse_y` (the clamp is register-local — a port that clamped in
place is caught here), `cursor_shapes` (the table is read-only), and the three
guards `3b48` / `3b4e` / `a2e2`, one below the 3b4a/3b4c pair, one above it,
one above a2e0. Per sr2-data-map.md none of the three is written by either
routine (3b48 is read-only even for its one toucher).

`a2be` is seeded but is NOT a sentinel and is not in `out`: it gates the
callee's path and the callee clobbers it (2a21:2ca4 forces it to 0x18).

# The case set

Enumerated, not sampled. `rng` and `n` are unused, and that is deliberate:
every dimension here has a small, exactly enumerable boundary set.

* **A. clamp lattice** — 8 x-values by 8 y-values, both straddling every
  edge (`-0x8000, -1, 0, 1, 0x13e, 0x13f, 0x140, 0x7fff` and the same shape
  around 0xc7). Run with `arg = 0` and `a2d8 = 0` on entry, which makes
  `draw_mouse_cursor` return at its own gate (2a21:2b4c `cmp a2d8,0 / jne`)
  so `c_x`/`c_y` are the clamp and nothing else. 64 rows.
* **B. shape table** — ids 0..3 crossed with three tables: the image's own
  (recorded in `meta.setup`), a ramp that makes the 4-byte stride visible,
  and the i16 extremes. 12 rows.
* **C. phase multiply** — ids 0..3 crossed with seven multipliers including
  both i16 limits, so `a2d2 = a2d4 * id` is pinned as a *truncating 16-bit*
  product. 28 rows.
* **D. index wrap** — three ids whose `id*4` overflows the 16-bit effective
  address: 0x4000 (bx = 0 -> reads entry 0), 0x4001 (bx = 4 -> entry 1) and
  0x7fff (bx = 0xfffc, and 0xfffc + 0x200c wraps to ds:0x2008, declared and
  seeded for exactly this). A port that indexes with a wide integer reads
  past the array on all three. 3 rows.
* **E. show / hide** — six arguments (-1, -2, -3, -4, -5, -0x8000) by nine
  depths by three (a2de, a2be, a2da, a2dc) configurations. The depths are the
  signed-byte boundaries, which is where this routine's genuinely surprising
  behaviour lives: showing at depth 0x7f increments to 0x80, which `jle`
  reads as -128 and **skips the draw**, and hiding at depth 0x80 decrements
  to 0x7f, which `js` reads as positive and **does** draw. 162 rows.
* **F. clamp under show / hide** — two arguments by the four screen corners
  with `a2de < 0`, proving the clamped pointer reaches the 2e3c / 2e7c push
  arms too and not only 2dfc. 8 rows.
* **G. ad26 open** — four show/hide arguments by two (a2de, a2be) settings,
  plus ids 0..2 by an entry `a2d8` of 1 and 2. The only rows in which the
  transient a2d8 leaves a trace; see above. 14 rows.

**291 rows, and the same 291 for every seed and every `-n`.** Checked, not
asserted: `emit --seed 1 -n 291` and `emit --seed 99 -n 40` are byte-identical
from the `const` line down.

Coverage: **29/29 blocks, 106/106 instructions.** No block is unreached, so
there is nothing to prove unreachable.

# Deliberately not swept, and what that costs

* `b7ae != 0` — draw_mouse_cursor's in-drive arm. No block of the function
  under test depends on it. Cost: nothing for this function; a port of
  draw_mouse_cursor gets no help from this fixture.
* `ad1c == -2` — the planar arm, `lcall 0x3298,0x83`. Same reasoning, plus
  the call is hard-coded and unstubbable.
* Non-negative ids 4..0x3fff — the table has three entries and the words from
  ds:0x2018 up are a different array, so any id above 3 reads memory this
  config does not declare. Ids 0x4000, 0x4001 and 0x7fff are swept *because*
  their wrapped address lands back inside declared memory.
* `AX`. See above.
"""

# A bare `retf` inside the image: the tail of show_status_string, runtime
# segment 0x1a21 (Ghidra 2a21) offset 0x1df2. Same one credit_bankroll uses.
RETF_SEG = 0x1A21
RETF_OFF = 0x1DF2

# The three guards, distinct so a stray write shows which one moved.
G_3B48 = 0x5A5A
G_3B4E = 0xA5A5
G_A2E2 = 0x1234

# ds:0xfebc seeds. See the `blit_cs` comment in oracle.toml.
NO_CALL = 0xC0DE
A2D0_PIN = 0x5AA5

# Seeds for the two words the id*4 wrap lands on (ds:0x2008 / ds:0x200a).
WRAP_LO = 0x0BAD
WRAP_HI = 0x0F00

# The image's own hot-spot table, lifted in setup().
_IMAGE = {}

# --- shape tables -----------------------------------------------------------
# A ramp: entry i is (10*i, 10*i+1). Any stride error picks the wrong pair.
# Flat, row-major: entry i is elements 2i, 2i+1.
RAMP = [v for i in range(4) for v in (10 * i, 10 * i + 1)]
EXTREME = [-0x8000, 0x7FFF, 0x7FFF, -0x8000, -1, 1, 0, -1]

XS = (-0x8000, -1, 0, 1, 0x13E, 0x13F, 0x140, 0x7FFF)
YS = (-0x8000, -1, 0, 1, 0xC6, 0xC7, 0xC8, 0x7FFF)

MULTS = (0, 1, -1, 3, 0x100, 0x7FFF, -0x8000)

# Signed-byte boundaries of the nesting depth, as raw bytes.
DEPTHS = (0x00, 0x01, 0x02, 0x7E, 0x7F, 0x80, 0x81, 0xFE, 0xFF)

SHOW_HIDE_ARGS = (-1, -2, -3, -4, -5, -0x8000)

# (a2de, a2be, a2da, a2dc).
#   cfg0: a2de < 0  -> the clamped pointer is pushed; a2be <= 0 sends the
#         callee down 2c54, which forces a2de to -1 and returns early on hide.
#   cfg1: a2de >= 0 -> a2da/a2dc are pushed; a2be > 0 keeps a2de intact past
#         2c54, which is what lets 2a21:2c77 separate a2d8 == -1 from -2.
#   cfg2: same shape as cfg1 with different, partly negative coordinates.
CONFIGS = (
    (-1, 0, 100, 50),
    (0, 1, 100, 50),
    (7, 5, -3, 0x140),
)

CORNERS = ((-0x8000, -0x8000), (0x7FFF, -1), (-1, 0x7FFF), (0x7FFF, 0x7FFF))


def setup(mem):
    """Pin draw_mouse_cursor's environment and lift the image's shape table.

    Runs before the snapshot, so all of this is part of the baseline every
    case resets to.
    """
    # The two driver slots draw_mouse_cursor blits through: 0000:0000 in the
    # raw image, pointed at a bare `retf`.
    mem.set("a0ae_off", RETF_OFF)
    mem.set("a0ae_seg", RETF_SEG)
    mem.set("a0be_off", RETF_OFF)
    mem.set("a0be_seg", RETF_SEG)
    # Null far pointers -> the es:[bx+6] reads land on constant mapped memory.
    mem.set("ad14", 0)
    mem.set("ad16", 0)
    mem.set("a2ba_off", 0)
    mem.set("a2ba_seg", 0)
    # Path pins: not -2 (avoids the unstubbable lcall 0x3298,0x83), no restore
    # blit (avoids lcall 0x1a21,0xb028), not the in-drive arm.
    mem.set("ad1c", 0)
    mem.set("b7ae", 0)
    mem.set("ad20", 3)
    mem.set("ad24", 0)
    mem.set("ad10", 0)
    mem.set("ad12", 0)
    # The four composite offsets the callee adds before the driver call.
    for name in ("a2ca", "a2cc", "a2ce"):
        mem.set(name, 0)
    # a2d0 is pinned to a DISTINCTIVE value, not 0: it is the 9th word the
    # `lcall [0xa0be]` at 2a21:2d09 pushes, and it lands on ds:0xfebc — the
    # same word the restore blit's far return would land on. Giving it a
    # value nothing else can produce is what makes `blit_cs` a three-way
    # observation instead of an accident.
    mem.set("a2d0", A2D0_PIN)
    # The outgoing argument block, seeded so "no call happened" is a value and
    # not an absence. 0x2e01 / 0x2e44 / 0x2e84 are the three live c_ip values,
    # so these cannot be mistaken for any of them.
    mem.set("c_ip", 0xDEAD)
    mem.set("c_cs", 0xBEEF)
    mem.set("c_x", 0x7BCD)
    mem.set("c_y", 0x7DCB)
    mem.set("blit_cs", NO_CALL)
    # `mem.get` on an array hands back a FLAT, row-major list, and `run`'s
    # changed-count compares an `out` cell to the `in` cell of the same name
    # verbatim — so a case that yields [[1,1],[2,2],...] against a flat
    # readback reports "changed" on every row while every value is identical.
    # Keep the table flat on both sides.
    _IMAGE["shapes"] = list(mem.get("cursor_shapes"))
    return {
        "image_shape_table": _IMAGE["shapes"],
        "retf_stub": [RETF_SEG, RETF_OFF],
        "no_call_sentinel": {"c_ip": 0xDEAD, "c_cs": 0xBEEF,
                             "c_x": 0x7BCD, "c_y": 0x7DCB,
                             "blit_cs": NO_CALL},
        "blit_cs": {"no_call": NO_CALL, "drew_no_restore": A2D0_PIN,
                    "restore_blit_ran": RETF_SEG},
        "call_ip": {"shape": 0x2E01, "show": 0x2E44, "hide": 0x2E84},
        "call_cs": RETF_SEG,
        "pinned": {"ad1c": 0, "ad26": 0, "b7ae": 0, "ad20": 3, "ad24": 0,
                   "ad14": 0, "ad16": 0, "a2ba": 0, "ad10": 0, "ad12": 0,
                   "a2ca": 0, "a2cc": 0, "a2ce": 0, "a2d0": A2D0_PIN},
        "guards": {"3b48": G_3B48, "3b4e": G_3B4E, "a2e2": G_A2E2},
        "wrap_slot": {"2008": WRAP_LO, "200a": WRAP_HI},
    }


def _case(arg, *, x=0x9E, y=0x80, depth=0x01, shapes=None, a2d4=1,
          a2d2=0, a2d8=0, a2da=0, a2dc=0, a2de=-1, a2be=0, ad26=0):
    return {
        "arg": arg,
        "mouse_x": x, "mouse_y": y, "mouse_depth": depth,
        "cursor_shapes": list(shapes if shapes is not None
                              else _IMAGE["shapes"]),
        "2008": WRAP_LO, "200a": WRAP_HI,
        "a2d4": a2d4, "a2d2": a2d2, "a2d8": a2d8,
        "a2da": a2da, "a2dc": a2dc, "a2de": a2de, "a2be": a2be,
        "ad26": ad26,
        "3b48": G_3B48, "3b4e": G_3B4E, "a2e2": G_A2E2,
    }


def cases(rng, n):
    """The full enumeration. `rng` and `n` are unused — see the docstring."""
    # A. the clamp lattice, with the callee held inert by a2d8 == 0.
    for x in XS:
        for y in YS:
            yield _case(0, x=x, y=y, a2d8=0)

    # B. the shape table and its 4-byte stride.
    for table in (_IMAGE["shapes"], RAMP, EXTREME):
        for shape in range(4):
            yield _case(shape, shapes=table, a2d8=0)

    # C. the phase multiply, ds:a2d2 = ds:a2d4 * id, truncated to 16 bits.
    for mult in MULTS:
        for shape in range(4):
            yield _case(shape, a2d4=mult, a2d8=0)

    # D. the 16-bit effective-address wrap.
    for shape in (0x4000, 0x4001, 0x7FFF):
        yield _case(shape, shapes=RAMP, a2d8=0)

    # E. show / hide across the signed-byte depth boundaries.
    for arg in SHOW_HIDE_ARGS:
        for depth in DEPTHS:
            for a2de, a2be, a2da, a2dc in CONFIGS:
                yield _case(arg, depth=depth, a2de=a2de, a2be=a2be,
                            a2da=a2da, a2dc=a2dc, a2d8=1)

    # F. the clamp reaching the show / hide push arms (a2de < 0).
    for arg in (-1, -3):
        for x, y in CORNERS:
            yield _case(arg, x=x, y=y, depth=0x01, a2de=-1, a2be=0, a2d8=1)

    # G. ad26 open, which is the only configuration in which the TRANSIENT
    # ds:a2d8 leaves a trace. See "the one thing this fixture could not see".
    for arg in (-1, -2, -3, -4):
        for a2de, a2be in ((-1, 0), (0, 1)):
            yield _case(arg, depth=0x01, a2de=a2de, a2be=a2be,
                        a2da=100, a2dc=50, a2d8=1, ad26=1)
    for shape in (0, 1, 2):
        for a2d8 in (1, 2):
            yield _case(shape, a2d8=a2d8, ad26=1)


def _s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def normalize(case):
    """Shrink mutates one field at a time. The only invariants are widths:
    the argument and every word field are 16 bits, the depth is one byte, and
    the shape table is 4 entries of 2 words."""
    for key in ("arg", "mouse_x", "mouse_y", "a2d4", "a2d2", "a2da", "a2dc",
                "a2de", "a2be", "2008", "200a"):
        case[key] = _s16(case[key])
    case["mouse_depth"] &= 0xFF
    case["a2d8"] = _s16(case["a2d8"])
    case["ad26"] = case["ad26"] & 0xFFFF
    flat = [x for row in case["cursor_shapes"] for x in
            (row if isinstance(row, (list, tuple)) else [row])]
    case["cursor_shapes"] = [_s16(v) for v in (flat + [0] * 8)[:8]]
    for key, want in (("3b48", G_3B48), ("3b4e", G_3B4E), ("a2e2", G_A2E2)):
        case[key] = want
    return case
