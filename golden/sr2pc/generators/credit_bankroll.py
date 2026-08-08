"""Case generator for `credit_bankroll` (`FUN_2a21_1df4`).

The money primitive. Eight callers — every purchase, sale, race payout and
police fine in the game — reach the bankroll only through here. It is a far
routine taking **one 16-bit signed argument** at `[bp+6]`:

    mov ax, [bp+6]          ; the delta, 16 bits
    cwd                     ; sign-extend into dx   (0x99, one byte)
    add word ptr [0xa9fc], ax
    adc word ptr [0xa9fe], dx

That is the whole computation, and its two facts are the ones worth pinning:
the bankroll is a **signed 32-bit** quantity spanning `DS:0xa9fc`/`0xa9fe`
with a real carry between the words, and the delta is only **16 bits wide,
sign-extended** — a caller cannot move more than ±32767 in one call. The port
(`Garage::credit`, sr2-core/src/car.rs) takes an `i32` delta, which is a
wider door than the binary has; nothing here contradicts it, but no fixture
row can exercise a delta outside i16 either, because the binary has nowhere
to put one.

Everything after the `adc` is the cash HUD being redrawn, and it is
*arithmetically inert*:

* `FUN_44b0_16f8` (`format_cash_string`) renders the new balance into a
  10-byte stack buffer at `[bp-0xa]`. Worst case `"-2147483648\0"` is 12
  bytes and runs to `[bp+1]` — it clobbers the saved `bp`, which is dead
  (`mov sp,bp` precedes `pop bp`), and stops one byte short of the return
  address. The i32 extremes below are therefore safe to sweep, not a crash.
* `FUN_2a21_1cde` (`show_status_string`) draws it. It is handed `ad3e` as its
  x-coordinate and a *stale* third argument — the `0x30` pushed at `2a21:1e05`
  for this call and left on the stack across the `ltoa`, which the compiler
  then reuses. Because that word is always `0x30` and never zero, the
  `[bp+0xa] == 0` arm at `2a21:1d04` is dead from this caller and `DS:0xad3a`
  is never read back.
* the three HUD words are then written unconditionally from `ad32` alone:
  `ad36 = ad32`, `ad3a = 0x140 - ad32`. `ad3c` is saved on entry, forced to 1
  for the duration (which is what keeps `show_status_string`'s
  `cmp [0xad3c],0` arm at `2a21:1d5e` permanently *not* taken) and restored
  on exit, so `ad3c` out must equal `ad3c` in no matter what the renderer did
  to it in between — `show_status_string` overwrites it with the first byte
  of the drawn string at `2a21:1d9d`.

## The one deliberate deviation

`show_status_string` puts glyphs on screen through `lcall [0xa0ba]`, video
driver slot 3. That slot is installed at runtime by whichever driver
`video_driver_select` chose; in the raw image it is `0000:0000`, so a sweep
that leaves it alone executes the interrupt vector table as code and dies in
an `int 21h` no emulator can service. (That is the fault
`sr2-car-economy.md` records as "the call always faults *after* the
arithmetic".) `setup()` points the slot at a bare `retf` instead.

This cannot reach any output column, and that is checkable rather than hoped
for: `bankroll` is final before the renderer is even entered, and `ad36`,
`ad3a` and `ad3c` are all written *after* it returns, from `ad32` and the
saved register. The stubbed callee is a leaf glyph blitter that touches
neither. `ad14`/`ad16` (the destination bitmap descriptor pointer) and
`ad26` (the second-blit gate) are pinned in `setup()` for the same reason —
not because they matter, but so the render path is the same one on every
case instead of whatever the image left lying around.

## What is swept

A grid, not a draw. Every branch in this routine is straight-line and the
arithmetic is exact, so the interesting inputs are the boundaries, and there
is nothing to sample:

* **bankrolls** straddling the 16-bit word boundary in both directions
  (`65535/65536/65537`, `±65536`), the fresh-game values the binary actually
  produces (`new_game_init` seeds `*(0x9730) * 40000 + 1200`, so `1200`,
  `41200`, `161200`), debts, and the i32 extremes where the add wraps.
* **deltas** at 0, ±1, realistic prices and payouts, and both i16 limits.
* **the cash-zeroing bug.** `cruise_chase`'s "can't afford the fine" path
  (`1001:b72e`) calls `credit_bankroll(-a9fc)` — it negates the *low word* of
  the bankroll, because that is all a 16-bit argument can carry. With under
  $65536 that zeroes the cash as intended; above it, it does not. Those rows
  derive the delta the way the caller does rather than inventing one, which
  is the only way the fixture shows the behaviour at all.

The HUD inputs (`ad32`, `ad3c`, `ad3e`) are cycled alongside the arithmetic
grid rather than crossed with it: they provably cannot affect `bankroll`, so
a cross product would buy nothing but rows. `ad3e`'s sign is the one real
branch among them (`>= 0` draws at that column, `< 0` centres via the string
measurer `FUN_2a21_1954`), and the cycle reaches both.

`n` and the seed are ignored: the case list is a fact about the function.
"""

# A bare `retf` inside the image — the tail of show_status_string itself, at
# runtime segment 0x1a21 (Ghidra 2a21) offset 0x1df2. Used only to neutralize
# the uninstalled video driver slot; see the docstring.
RETF_SEG = 0x1A21
RETF_OFF = 0x1DF2

BANKROLLS = (
    0, 1, -1,
    1200,                 # fresh game, *(0x9730) == 0
    41200,                # *(0x9730) == 1
    161200,               # *(0x9730) == 4
    500, 60000, 65535, 65536, 65537, 70000, 123456,
    -1000, -65535, -65536, -65537,
    0x7FFFFFFF, 0x7FFFFFFE,          # add wraps to a debt
    -0x80000000, -0x7FFFFFFF,        # subtract wraps to a fortune
)

DELTAS = (
    0, 1, -1,
    50, -50,              # the flat police fine (0x32)
    500, -500,
    10000, -10000,        # a car-sized transaction; carries across the word
    4464, -4464,          # 70000 & 0xffff, straight through the boundary
    32767, -32768,        # the widest a 16-bit argument goes
)

# (ad32, ad3c, ad3e). ad32 is the status line's right edge; 0x140 is the
# screen width, so `ad3a = 0x140 - ad32` goes to zero there and negative past
# it. ad3c entry values include the "already drawing" state the race loop
# leaves behind (`sr2-race-menu.md`: `*DS:0xad3c = 1` around a race).
# Negative ad3e picks show_status_string's centring branch.
HUD = (
    (0x140, 0, 0),
    (0x100, 1, 0x20),
    (0x0A0, 0, -1),
    (0x000, 1, -1),
    (0x180, 0x41, 0x140),
)


def _s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def setup(mem):
    mem.set("a0ba_off", RETF_OFF)
    mem.set("a0ba_seg", RETF_SEG)
    mem.set("ad14", 0)
    mem.set("ad16", 0)
    mem.set("ad26", 0)
    return {"driver_slot_stubbed": True}


def _emit(i, bankroll, delta):
    ad32, ad3c, ad3e = HUD[i % len(HUD)]
    return {"bankroll": bankroll, "delta": delta,
            "ad32": ad32, "ad3c": ad3c, "ad3e": ad3e}


def cases(rng, n):
    i = 0
    for bankroll in BANKROLLS:
        for delta in DELTAS:
            yield _emit(i, bankroll, delta)
            i += 1
        # The chase's "pay the fine or lose everything" call: the delta is not
        # chosen, it is the negated low word of the bankroll itself.
        yield _emit(i, bankroll, _s16(-bankroll))
        i += 1


def normalize(case):
    # The only invariant a shrink can break: the delta is a 16-bit argument.
    # Every other field is a free-standing word and any value of it is legal.
    case["delta"] = _s16(case["delta"])
    return case
