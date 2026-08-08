"""Case generator for `show_message_box` (`FUN_1001_3db4`).

## STATUS: BLOCKED — do not emit a fixture from this file yet

This generator is complete and correct as far as it goes, and it does not
work, for a reason no widening of the sweep can fix. Every case faults at

    show_message_box: emulation fault at 0x34b0:0x23ec
    (Ghidra 44b0:23e5 — `mov bx,[bp+6]; mov ah,0x3e; int 0x21`, DOS close)

reached unconditionally, on every `msgId`, down this call chain:

    1001:3db4 show_message_box
      2a21:2530 draw_text_message
        2a21:2641 lcall 2a21:ae2c        ; blit the box graphic
          2a21:ae3b lcall 2a21:6b04      ; LIB resource lock, handle 1057/8/9
            ... 2a21:683a / 652a / 6613 / 62c4 / 6352
              44b0:23e5  int 21h AH=3Eh  ; the LIB file, on disk

The message-box frames are **LIB resources loaded from disk on demand**, not
image data. `draw_text_message` locks handle `*(0x881a)[0]` — 1057, 1058 or
1059 — before it draws a single pixel, and the lock misses because nothing in
a cold image has ever read the LIB. The call at 2a21:2641 is straight-line:
there is no branch that skips it and no input that avoids it.

What is missing is therefore one specific thing: **INT 21h file I/O in the
backend** (AH = 3Dh/3Eh/3Fh/42h) backed by the real `SR2.LIB`, which
`backends/unicorn16.py` says by name it does not have ("Interrupts: there is
no INT handling ... explicitly post-v1"). With that, this generator should
run as written. Without it the only ways forward are to patch a `retf` over
2a21:ae2c, or to synthesize a resident resource, a heap and a destination
bitmap — and both amount to deleting or inventing the thing under test, so
neither is done here.

What *can* be had without the emulator is in "1." below: the `msgId` table is
static DGROUP data, and a static extractor gets all of it. A fixture would
only have restated the lookup.

The reusable modal dialog. 29 instructions, one basic block, one 16-bit
argument at `[bp+6]` — the message id:

    dwell = *(i32 *)0x1f3a;          // save the caller's poll deadline
    draw_text_message(msgId);        // 2a21:2530
    push_ui_element(6);              // 2a21:4b96 — the message-box frame
    frame_dwell_delay(*0x1f4a);      // 1001:3d80 — wait, with a timeout
    end_element_draw();              // 2a21:27d2 — present, restore cursor
    pop_ui_element(1);               // 2a21:4cac — pop, redraw what was under
    *(i32 *)0x1f3a = dwell;          // put the deadline back

Almost all of that is drawing, and this generator does not pretend otherwise
(see "What a fixture can and cannot see"). Three facts about it are real,
and they are what the columns pin.

## 1. `msgId` selects a box template, and the mapping is data

`draw_text_message` (2a21:2530) indexes a **6-byte-per-entry table at
DS:0x11ea** with `msgId` and multiplies word 0 by 0x12:

    2a21:25de  mov ax, 0x12
    2a21:25e1  mov bx, [bp+6]
    2a21:25e4..25ea  bx = msgId * 6
    2a21:25ec  imul word ptr [bx + 0x11ea]      ; ax = 0x12 * class
    2a21:25f2  add bx, 0x1e46
    2a21:25f6  mov [0x881a], bx                 ; the live element record

Word 0 of each entry is a **layout class**, 0/1/2, and the record it selects
is one of exactly three 0x12-byte templates at DS:0x1e46 / 0x1e58 / 0x1e6a:

    class 0 -> 0x1e46  id 1057  kind 1  rect (72,30)-(152,37)  frame 6
    class 1 -> 0x1e58  id 1058  kind 1  rect (80,30)-(232,37)  frame 6
    class 2 -> 0x1e6a  id 1059  kind 2  rect (80,20)-(232,46)  frame 6

Words 1 and 2 of the entry are near pointers to line 1 and line 2 of the
text (line 2 is 0 for the one-line classes 0 and 1). So the class is not
free: class 2 is exactly the two-line messages, and the tall rect is why.
`elem_cur` (`DS:0x881a`) is therefore the column that carries the answer —
one of three values, and which one is a per-`msgId` fact the port has to get
right to place the box.

The table has **122 live entries, `msgId` 0..121** (0x79). Entry 122 is the
ASCII `"SR2_data"` section marker, so the domain ends there and the sweep
covers all of it: this is a fixed grid, not a draw, and `n`/seed are advisory
for the secondary inputs only.

## 2. The deadline round-trip is the routine's own arithmetic

`frame_dwell_delay` (1001:3d80) *clobbers* `DS:0x1f3a/0x1f3c`: it sets them
to `now + *0x1f4a`, arms `0x1f3e`, polls, and zeroes all three on the way
out. The save/restore around it is the entire reason `show_message_box`
exists as a function rather than four inline calls — a message box nested
inside a timed screen must not eat that screen's deadline. `dwell_lo`,
`dwell_hi` out must equal in on every row; `dwell_armed` out must be 0.

This also contradicts `docs/sr2-symbols.md` and `docs/sr2-race-menu.md` §6,
both of which say the routine has "no wait of its own" and that the wait
belongs to the caller. It has one: `frame_dwell_delay(*DS:0x1f4a)`. The
fixture's `dwell_ticks` column is that argument. Not a port divergence —
the port has no callable equivalent to diverge from — but the docs are
wrong and should be corrected.

## 3. It is a *balanced* push/pop of the UI element stack

`push_ui_element(6)` writes id 6 at `DS:0xb874 + 2*sp` and increments
`DS:0xb87c`; `pop_ui_element(1)` decrements it, and — because the argument
is 1 — decrements again and redraws the element underneath. Net: `elem_sp`
out equals `elem_sp` in, with `elem_stack[in]` left holding the 6. Rows
enter at depths 0..2 so the fixture shows the balance rather than asserting
it at one depth.

## Making it terminate at all

Nothing advances the emulated BIOS tick at `DS:0x1f66/0x1f68`, so the poll
loop inside `frame_dwell_delay` (0000:1d12) can never time out: its
loop-back at 1000:1ff1 compares `now` against `now + 30000` forever. The
loop's *other* exits are real input. `get_key` (0000:3178) is a two-line
drain of the byte latch `DS:0x3bd7` that the keyboard ISR fills, and with
`0x1f3e` armed a nonzero key returns 0x3eb immediately:

    1000:1d72  or ax, ax ; jle .no_key
    1000:1d76  cmp word ptr [0x1f3e], 0 ; je .not_armed
    1000:1d7d  mov [0x1f40], ax ; mov ax, 0x3eb ; retf

So `key_latch` is seeded nonzero on **every** row. That is not a
convenience: it is the same thing the player does, and it is why
`poll_event` is a column (0x3eb, plus the scancode landing in `DS:0x1f40`).
`key_latch` out must be 0 — the drain consumed it.

## What is deliberately NOT declared, and what a fixture cannot see

* **The pixels.** Everything between the table lookup and the element pop is
  glyph and rect blitting. No column here observes a framebuffer, and none
  should: the port draws with SDL and could not match a planar VGA write
  pattern even if it wanted to. If you want the *strings*, read the table —
  they are static image data at `DS:0x11ec + 6*msgId`, not a computation.
* **The video driver jump table** (`vid_table`, DS:0xa0ae, 20 far slots) is
  stubbed in `setup()` to a bare `retf` inside the image, exactly as
  `credit_bankroll` stubs slot 3. It is installed at runtime by whichever
  driver `video_driver_select` picks; left at its image value of 0000:0000 a
  sweep executes the interrupt vector table. Stubbing it is what removes the
  drawing, which is the point — the columns that remain are the ones the
  drawing could not have reached.
* **The mouse arm of the poll loop** (`DS:0x3b3e`/`0x3b3f` edge latches,
  and the in-rect hit test at 1000:1e9c against `DS:0xb87e..0xb884`) is held
  clear. It is a second, redundant way to dismiss the same box; reaching it
  would add rows that differ only in which input device ended the dwell, and
  `poll_event` would then depend on the element rect table, which is
  renderer state this fixture has no business pinning. `cov` will report
  those blocks unreached: that is deliberate.
* **`DS:0x9730`** (the difficulty/advantage word) is pinned to 0 in
  `setup()`, its played-game value, so the poll loop takes the ordinary arm
  at 1000:1d4f/1d6b rather than the demo-recording one. Declared already for
  `forecourt_autopilot`; not given a column here for the same reason
  `0x1f82` has none there.
* **`b7ae`** (is a software cursor installed) *is* swept, because it gates
  the cursor save at 2a21:253f and the matching restore at 2a21:286d, and
  those write `ad10`/`ad12`/`ad26` — declared, cheap, and a genuine
  save/restore pair worth pinning.

## The port

`sr2-sdl/src/challenge.rs` names this address once, in a doc comment on
`ChallengeState::Msg { text: String, then: After }`. There is **no callable
equivalent**: the port models the dialog as a state-machine variant carrying
an already-rendered `String`, so there is no `show_message_box(id)` to
compare against and no message-id table in the port at all. This fixture is
therefore evidence for a port that does not yet exist — useful mainly as the
specification for extracting one.
"""

# A bare `retf` inside the image (the tail of show_status_string), runtime
# segment 0x1a21 / Ghidra 2a21, offset 0x1df2. See credit_bankroll.py.
RETF_SEG = 0x1A21
RETF_OFF = 0x1DF2

# DS:0x11ea holds 122 six-byte entries; 122 is the "SR2_data" marker.
MSG_COUNT = 122

# Scancodes the keyboard ISR leaves in DS:0x3bd7. Any nonzero byte ends the
# dwell; 0x7f is the one value the poll loop special-cases (1000:1d8a), and
# it is only reachable on the *unarmed* arm, so it is here to show that the
# armed check at 1d76 wins.
KEYS = (0x0D, 0x1B, 0x20, 0x7F, 0xFF)

# (dwell_ticks, dwell_lo, dwell_hi, clock_lo, clock_hi, b7ae, elem_sp).
# dwell_ticks 0x320 (800) is the value sr2-race-menu.md records the challenge
# sheet arming; 0 is a box with no dwell at all. The deadline being saved is
# swept across the 32-bit word boundary in both directions, because the
# restore is a two-word copy and a fixture that only ever saw a zero high
# word would not notice half of it going missing.
ENV = (
    (0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0, 0),
    (0x0320, 0x1234, 0x0000, 0x1000, 0x0000, 1, 0),
    (0x07D0, 0xFFFF, 0x0001, 0xFF00, 0x0001, 0, 1),
    (0x03E8, 0x0000, 0x0002, 0x0001, 0x0002, 1, 2),
    (0x0001, 0x8000, 0x7FFF, 0x7FFF, 0x7FFF, 0, 1),
    (0xFFFF, 0x0001, -1, 0xFFFE, -1, 1, 0),
)


def setup(mem):
    # The video driver table: 20 far slots, every one pointed at a `retf`.
    mem.set("vid_table", [RETF_OFF if i % 2 == 0 else RETF_SEG
                          for i in range(40)])
    # The two views of slot 3 must agree with the block write above.
    mem.set("a0ba_off", RETF_OFF)
    mem.set("a0ba_seg", RETF_SEG)
    # Played-game value: the poll loop's ordinary arm.
    mem.set("9730", 0)
    # Mouse held clear — the keyboard is the only way out of the dwell.
    mem.set("3b3b", 0)
    mem.set("3b3e", 0)
    mem.set("3b3f", 0)
    mem.set("3b32", 0)
    mem.set("3b34", 0)
    mem.set("881c", 0)
    mem.set("1f82", 0)
    return {"driver_table_stubbed": True, "msg_count": MSG_COUNT,
            "class_table": "ds:0x11ea, 6 bytes/entry",
            "templates": {0: 0x1E46, 1: 0x1E58, 2: 0x1E6A}}


def _case(i, msg_id):
    ticks, dlo, dhi, clo, chi, cursor, sp = ENV[i % len(ENV)]
    return {
        "msg_id": msg_id,
        "dwell_ticks": ticks,
        "dwell_lo": dlo,
        "dwell_hi": dhi,
        "clock_lo": clo,
        "clock_hi": chi,
        "key_latch": KEYS[i % len(KEYS)],
        "b7ae": cursor,
        "elem_sp": sp,
    }


def cases(rng, n):
    # A fixed grid: every live message id, with the environment cycled
    # alongside rather than crossed with it. The environment provably cannot
    # change which template `msg_id` selects (the lookup happens before any
    # of it is read), so a cross product would buy 122*6*5 rows of nothing.
    for msg_id in range(MSG_COUNT):
        yield _case(msg_id, msg_id)
    # Out-of-domain ids the callers cannot produce are NOT swept: the lookup
    # is an unchecked `[msgId*6]` into DGROUP and a large or negative id
    # reads whatever word happens to sit there, which is a fact about DGROUP
    # rather than about this routine.


def normalize(case):
    # The invariants a shrink can break: the id must stay in the table, and
    # the key latch must stay nonzero or the dwell never ends and the
    # candidate "diverges" only by running out of instructions.
    case["msg_id"] = case["msg_id"] % MSG_COUNT
    if not case["key_latch"] & 0xFF:
        case["key_latch"] = 0x0D
    return case
