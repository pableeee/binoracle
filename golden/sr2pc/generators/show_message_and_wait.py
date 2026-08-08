"""Case generator for `show_message_and_wait` (`FUN_1000_3dc4`).

`FUN_1000_3dc4` and `FUN_1001_3db4` are the SAME 29 bytes: a segment step of
1 is an offset step of 0x10, and 0x1001*0x10 + 0x3db4 == 0x1000*0x10 + 0x3dc4.
Everything below is written in the `1000:3dc4` spelling because that is what
`[map.function]` in oracle.toml carries. The routine is the modal message box:

    dwell = *(i32 *)DS:0x1f3a;        // save the caller's poll deadline
    draw_text_message(msgId);         // 2a21:2530  far
    draw_ui_element(6);               // 2a21:4b96  far  (push, id 6)
    frame_dwell_delay(*DS:0x1f4a);    // 1000:3d90  push cs; call  <-- WAITS
    end_element_draw();               // 2a21:27d2  far
    pop_ui_element(1);                // 2a21:4cac  far
    *(i32 *)DS:0x1f3a = dwell;        // put the deadline back

## STATUS: RUNS. 243 rows, 29/29 instructions, 1/1 blocks.

This file was parked BLOCKED (gaps.md G12): the routine's defining act is a
wait, and a sweep gave it nothing to wait for. All three exits of
`poll_input_with_timeout` (`FUN_1000_1d12`) are closed under emulation:

1. **keyboard** — `get_key` (1000:3178) drains the ISR byte at `DS:0x3bd7`,
   and it is already zero when the dwell starts, because
   `show_message_and_wait` calls `draw_ui_element(6)` first, which calls
   `FUN_1000_1718` unconditionally at 2a21:4c8f, and 1718 ends in
   `lcall 0, 0x3178`.
2. **mouse** — `DS:0x3b3e` / `DS:0x3b3f` are cleared by the same routine at
   1000:172b / 1000:172e.
3. **timeout** — needs the BIOS tick at `DS:0x1f66/0x1f68` to advance, and
   nothing in the image advances it: there is no INT 8 handler under the
   emulator.

Exit 3 is now supplied by a **poke** — `[fn.*].poke`, "write V to a declared
variable after N executed instructions", the timer interrupt the sweep does
not have. It is a claim about the *machine*, not about this routine: the DOS
box really did have a tick advancing behind the program's back, and the whole
of `show_message_and_wait` is written expecting it. Exits 1 and 2 are left
closed on purpose — a keyboard poke would prove the routine reacts to a key,
which is `poll_input_with_timeout`'s business, not this one's.

    poke = [{ after = 6000, var = "clock_lo", value = 2000 }]

### Why 2000, and why 6000

`DS:0x1f66/0x1f68` is pinned to 0 by `setup()` on every row, so the poked
value *is* the absolute tick and one constant serves all 243 cases. There are
two deadlines racing, both computed from that origin:

* the **dwell** deadline, `tick0 + *DS:0x1f4a` — at most 1999 here, which is
  what `DWELL_ENV` keeps every `dwell_ticks` under;
* the poll's **own** backstop, `tick0 + 0x7530` (30000 ticks, about 27
  minutes at 18.2 Hz), hard-coded at 1000:3dac.

A poked tick of 2000 sits between them, so the wait ends the way it ends in
the game — the dwell expiring, 1000:1f09, `ax = 0x3e8` — and never on the
backstop. Verified by direct sweep of 1000:1d12 (see NOTES.md): the exact same
poke placed above 30000 exits at 1000:200a instead. The two exits happen to be
indistinguishable from outside this routine (`frame_dwell_delay` discards the
poll's return and zeroes the deadline either way), so this choice buys
fidelity rather than a column — which is exactly why it has to be made
deliberately instead of falling out of a number that happened to terminate.

`after = 6000` must land past the last tick *read* that the poke could
corrupt. Three reads matter, all measured over the full grid:

    1000:3d97/3d9b   frame_dwell_delay computes the dwell deadline   <= 3577
    1000:1d1e/1d21   the poll's "already expired at entry" flag      <= 3590
    1000:1d41/1d45   the poll's own 30000-tick backstop              <= 3603

Poke before the first and the deadline moves with the tick and nothing is
gained (this is why seeding the deadline never worked). Poke before the
second and the flag reads 0, the dwell arm at 1000:1eee is skipped, and the
row hangs on the backstop. Measured threshold: **3590 fails, 3591 works**, and
the emitted fixture is byte-identical for every `after` from 3591 to 200000.
6000 sits on that plateau with ~1.7x headroom over the worst row; it is not a
tuned number, and a too-early poke fails loudly (a stall at 1000:1f1f or
1000:1f07), never quietly.

The columns, and what each pins
--------------------------------
* **`ax`** is NOT a return value. This routine returns void; `ax` is left
  holding `dwell_lo` by the last `mov` of the restore at 1000:3e07..3e16, and
  the fixture records it because that makes the restore observable twice
  (162 of 243 rows have a non-zero one).
* **`elem_cur`** (`DS:0x881a`) — the template `msgId` selects. The lookup is
  a 6-byte-per-entry table at `DS:0x11ea`: `elem_cur = 0x1e46 + 0x12 * word0`,
  with `word0` a layout class 0/1/2, so `elem_cur` is one of exactly three
  0x12-byte records::

      class 0 -> 0x1e46  id 1057  kind 1  rect (72,30)-(152,37)  frame 6
      class 1 -> 0x1e58  id 1058  kind 1  rect (80,30)-(232,37)  frame 6
      class 2 -> 0x1e6a  id 1059  kind 2  rect (80,20)-(232,46)  frame 6

  The table has 122 live entries (`msgId` 0..121); entry 122 is the ASCII
  `"SR2_data"` section marker, so 121 is the last id and the grid below covers
  every one of them. Measured distribution over the 243 rows: 91 / 90 / 62.
* **the sign of `msg_id`** — `draw_text_message` takes `|msgId|` (2a21:25cc /
  25db) and remembers the sign in `[bp-0xa]`; a negative id additionally runs
  `pool_bookkeeping_b(1)` at 2a21:2711. `show_message_and_wait` passes
  `[bp+6]` straight through, so the sign is genuinely part of its input
  domain. NOTE the parked draft also credited the negative arm with clearing
  `DS:0x1e7c/0x1e7e`. MEASURED, that is wrong: 60 of 60 positive rows with a
  non-null saved background clear it too, so the pair witnesses "the saved
  background is always released" (121 rows) and says nothing about the sign.
  A port that clamps msg_id at 0 is therefore caught on 76 of the 121
  negative rows by `elem_cur` alone, and the other 45 — whose |id| shares
  layout class 0 with id 0 — are not caught by any column here. See NOTES.md.
* **`dwell_lo` / `dwell_hi`** — the round trip, and the entire reason this
  exists as a function. `frame_dwell_delay` *clobbers* `DS:0x1f3a/0x1f3c`
  (sets them to `tick + *0x1f4a`, then zeroes them on the way out), so a
  message box nested inside a timed screen must not eat that screen's
  deadline. Out equals in on all 243 rows. Swept across the 32-bit word
  boundary in both directions because the restore is a two-word copy and a
  fixture that only ever saw a zero high word would not notice half of it
  going missing.
* **`dwell_armed`** (`DS:0x1f3e`) — must be 0 out; `frame_dwell_delay` arms it
  and clears it at 1000:3dbd.
* **`elem_sp`** (`DS:0xb87c`) — the push/pop balance. `draw_ui_element(6)`
  writes id 6 at `DS:0xb874 + 2*sp` and increments; `pop_ui_element(1)`
  (2a21:4cac) decrements, and if the result is non-zero AND its argument is
  non-zero it decrements *again* and re-pushes the element underneath via
  `draw_ui_element`, which increments back. Net: out == in, by two different
  routes — depth 0 takes 2a21:4ce2 (no redraw), depth >= 1 takes 2a21:4ccb.
  Rows enter at depths 0..2 so the fixture shows the balance rather than
  asserting it at one depth.
* **`elem_stack`** (`DS:0xb874`, **four** words) — where the 6 landed.
  The parked draft declared eight, which is wrong and was caught by this
  sweep: `DS:0xb87c` is the depth (index 4 of an 8-word array), and
  `DS:0xb87e/0xb880/0xb882/0xb884` are the current element's hit rectangle,
  written by `draw_ui_element` at 2a21:4bc4..4bd0 and read by the poll at
  1000:1f91..1fa4. Four is the largest length that does not overlap the depth
  word; nothing in the image states the true stack bound.
* **`key_latch` / `3b3e` / `3b3f`** — seeded non-zero on every row and back at
  zero on every row. That is the drain at `FUN_1000_1718` being observed,
  and it is the column that catches a port which waits without first
  consuming the pending input.
* **`key_result`** (`DS:0x1f40`) — where the poll parks whatever ended it.
  Zero on every row here: the dwell arm at 1000:1f09 does not write it.

Deliberately NOT declared
-------------------------
* **The pixels.** Everything between the table lookup and the element pop is
  glyph and rect blitting. No column observes a framebuffer and none should:
  the port draws with SDL and could not match a planar VGA write pattern.
  The video driver jump table (`vid_table`, `DS:0xa0ae`, 20 far slots) is
  stubbed in `setup()` at a bare `retf` inside the image, exactly as
  `credit_bankroll`, `draw_line_clipped` and `show_message_box` stub their
  slots. Left at its image value of 0000:0000 a sweep executes the interrupt
  vector table.
* **The message strings.** Static image data at `DS:0x11ec + 6*msgId`; a
  fixture would only have restated a lookup a static extractor already gets.
* **The tick origin.** `clock_lo`/`clock_hi` are held at 0 rather than swept.
  A varying origin would need a per-row poke value, and `poke` takes a
  constant — correctly, since it models a machine, not an input. The cost is
  named in NOTES.md: the carry out of `add ax,[0x1f66]` at 1000:3d97 is never
  exercised. It belongs to `frame_dwell_delay`, not to this routine, whose
  own arithmetic is a two-word copy.
* **`dwell_ticks = 0`.** It makes the "already expired" flag 0 and sends the
  routine to the 27-minute backstop instead of the dwell arm — a path whose
  outputs are identical from outside, so the row would add a second poke and
  no discrimination.
* **`DS:0xad1c != 0`.** It selects the video driver; -2 and -6 route the
  decode to two other far decoders and only the planar path is ported. This
  is the one block of `draw_text_message` the widened sweep does not reach
  (2a21:255f, which needs `ad1c == -2`).
* **`DS:0x9730 != 0`** (the demo/attract command-line switch) is pinned to 0,
  its played-game value. Non-zero routes 1000:1d4f into
  `choose_idle_cursor_target` (2a21:4806), which calls 2a21:0dca — itself a
  dwell on the same tick, and one this poke is not aimed at.
"""

import random

# A bare `retf` inside the image (the tail of show_status_string), runtime
# segment 0x1a21 / Ghidra 2a21, offset 0x1df2. See credit_bankroll.py.
RETF_SEG = 0x1A21
RETF_OFF = 0x1DF2

# DS:0x11ea holds 122 six-byte entries; entry 122 is the "SR2_data" marker.
MSG_COUNT = 122

# The three message-box frame resources, word 0 of the templates at
# DS:0x1e46 / 0x1e58 / 0x1e6a (read out of the image, not guessed).
FRAME_IDS = (1057, 1058, 1059)

# --- the resident-LIB machinery, lifted from generators/load_lib_sprite.py ---
SCRATCH_SEG = 0x5000    # mirrors [region.scratch]
STREAM_OFF = 0x0000     # the resident compressed buffer
POOL_OFF = 0x4000       # heap pool 2 carves downward from here
REC_STRIDE = 0x22       # runtime sprite record stride
SPR_W, SPR_H = 8, 8     # the smallest legal frame; the blit is stubbed anyway

RUN_COUNTS = (1, 1, 2, 3, 4, 2, 3, 5, 6, 6, 4, 7, 7, 5, 8, 8)
DICT = tuple(range(0x01, 0x11))
LITERALS = tuple(range(0x21, 0x41))

# (b7ae, ad26, bg_lo, bg_hi) — the four renderer switches that gate the six
# optional blocks of draw_text_message. b7ae: is a software cursor installed
# (gates the cursor save at 2a21:253f and the restore at 2a21:272e). ad26:
# gates the shadow pass at 2a21:26d5. bg_lo/bg_hi: DS:0x1e7c/0x1e7e, the
# saved-background far pointer, non-null gating the free at 2a21:2599.
# Measured: this 4-cycle takes draw_text_message from 15/22 to 21/22 blocks.
RENDER_ENV = (
    (0, 0, 0x0000, 0x0000),
    (1, 0, 0x0000, 0x0000),
    (0, 1, 0x0040, SCRATCH_SEG),
    (1, 1, 0x0040, SCRATCH_SEG),
)

# (dwell_ticks, dwell_lo, dwell_hi, clock_lo, clock_hi, elem_sp).
# dwell_ticks 350 is the image value of DS:0x1f4a; 0 is a box with no dwell.
DWELL_ENV = (
    (350, 0x0000, 0x0000, 0),
    (350, 0x1234, 0x0000, 0),
    (800, 0xFFFF, 0x0001, 1),
    (1000, 0x0000, 0x0002, 2),
    (1, 0x8000, 0x7FFF, 1),
    (1999, 0x0001, -1, 0),
)


def _index(rid):
    """`FUN_2a21_629a`: resource id -> runtime record index."""
    if rid >= 0x7D0:
        return rid - 0x6F8
    if rid >= 0x3E8:
        return rid - 0x3E4
    return rid - 1


def _body(out_len):
    """A dictionary-RLE token body inflating to exactly `out_len` bytes.

    Fixed-seed, not the sweep's rng: it is a per-shape constant (B2).
    """
    rng = random.Random(0x11B + out_len)
    body, left = [], out_len
    while left:
        if left > 16:
            n = min(left, 0x20)
            body += [rng.choice((0x00, 0xFF)), n - 1]
            left -= n
            continue
        fits = [i for i in range(16) if RUN_COUNTS[i] <= left]
        pick = rng.randrange(3)
        if pick == 0 and fits:
            i = rng.choice(fits)
            body.append(DICT[i])
            left -= RUN_COUNTS[i]
        elif pick == 1 and left >= 2:
            n = rng.randint(2, left)
            body += [rng.choice((0x00, 0xFF)), n - 1]
            left -= n
        else:
            body.append(rng.choice(LITERALS))
            left -= 1
    return bytes(body)


def _words(raw):
    raw = raw + b"\0" * (len(raw) % 2)
    return [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw), 2)]


def setup(mem):
    """Per-run constants: the stubbed driver, the played-game switches, and
    the resident LIB records that take DOS off the draw path."""
    # The video driver table: 20 far slots, every one pointed at a `retf`.
    # This is what removes the drawing; the columns that remain are the ones
    # the drawing could not have reached.
    mem.set("vid_table", [RETF_OFF if i % 2 == 0 else RETF_SEG
                          for i in range(40)])
    # The two views of slot 3 must agree with the block write above.
    mem.set("a0ba_off", RETF_OFF)
    mem.set("a0ba_seg", RETF_SEG)

    # Played-game values. 9730/1f82 keep the poll loop on its ordinary arm;
    # the rest hold the mouse and the demo recorder out of it.
    for name in ("9730", "1f82", "1f60", "1f4c", "5300", "5304", "a2b2",
                 "20ea", "881c", "mouse_depth", "mouse_x", "mouse_y"):
        mem.set(name, 0)

    # Planar EGA/VGA driver constants (both zero in the image; the driver
    # installs them at init). ad24 is the recolour mask: 0xffff makes
    # `not ax` zero at 2a21:a9cb, which sends blit_sprite_clipped down its
    # no-recolour arm and away from a second heap allocation.
    mem.set("ad1c", 0)
    mem.set("ad20", 3)
    mem.set("plane_count", 4)
    mem.set("ad24", 0xFFFF)
    # Destination / cursor bitmap far pointers. Held null so the reads are
    # the same mapped, constant memory on every case.
    for name in ("ad10", "ad12", "ad0c", "ad0e", "ad14", "ad16"):
        mem.set(name, 0)
    # DS:0x9dc6 is the source of the 5-byte block draw_text_message copies to
    # DS:0xad28 at 2a21:2655. Parked in scratch DGROUP above every global the
    # atlas has observed (ds:bc4c), on [struct.fit]'s reasoning.
    mem.set("9dc6", 0xC300)

    # The BIOS tick origin, pinned at 0 on every row so that the single
    # constant in `poke` is an absolute tick. Nothing in the image advances
    # it; the poke is what does, at instruction 6000. See the STATUS note.
    mem.set("clock_lo", 0)
    mem.set("clock_hi", 0)

    # Heap pool 2 (`heap_pool_alloc`, 2a21:99d2, case 2): a far base at
    # DS:0x95f2 and a descending watermark array at DS:0xb7ec indexed by
    # DS:0xa7d8. 0x3c is the index FUN_2a21_9b0e resets that pool to, so
    # array[0x3c] is the declared word `b864`.
    mem.set("95f2", 0)
    mem.set("95f4", SCRATCH_SEG)
    mem.set("pool2_depth", 0x3C)
    mem.set("b864", POOL_OFF)

    # Resident LIB records for the three message-box frames. `ensure_resident`
    # (2a21:652a) returns 1 without touching the file system when the record's
    # +0x1e far pointer is non-null (2a21:6557); preloading the compressed
    # stream is the whole trick. The stream is synthesised, not shipped art,
    # so the fixture stays free of game data (B3).
    plane = ((SPR_W - 1) // 8 + 1) * SPR_H
    body = _body(plane * 4)
    mem.region("scratch").write_words(
        STREAM_OFF, _words(bytes([0xBC]) + body + bytes([0xBC])))
    lib = mem.region("libdir")
    for rid in FRAME_IDS:
        rec = [0] * (REC_STRIDE // 2)
        rec[0] = SPR_W                        # +0x00 w
        rec[1] = SPR_H                        # +0x02 h
        rec[2] = 0x04                         # +0x04 bpp, +0x05 masked = 0
        for i in range(8):                    # +0x06 dict[16]
            rec[3 + i] = DICT[2 * i] | (DICT[2 * i + 1] << 8)
        rec[0x1A // 2] = len(body) + 1        # +0x1a compressed size
        rec[0x1C // 2] = 0x00FF               # +0x1c plane mask: none
        rec[0x1E // 2] = STREAM_OFF           # +0x1e data far pointer
        rec[0x20 // 2] = SCRATCH_SEG
        lib.write_words(_index(rid) * REC_STRIDE, rec)

    return {
        "driver_table_stubbed": True,
        "msg_count": MSG_COUNT,
        "class_table": "ds:0x11ea, 6 bytes/entry",
        "templates": {0: 0x1E46, 1: 0x1E58, 2: 0x1E6A},
        "frame_ids": list(FRAME_IDS),
        "tick_origin": 0,
        "wait_ended_by": "poke: clock_lo = 2000 after 6000 instructions "
                         "(the dwell arm at 1000:1f09, not the 30000-tick "
                         "backstop at 1000:200a)",
    }


def _case(k, msg_id):
    ticks, dlo, dhi, sp = DWELL_ENV[k % len(DWELL_ENV)]
    cursor, shadow, bg_lo, bg_hi = RENDER_ENV[k % len(RENDER_ENV)]
    return {
        "msg_id": msg_id,
        "dwell_ticks": ticks,
        "dwell_lo": dlo,
        "dwell_hi": dhi,
        "elem_sp": sp,
        "b7ae": cursor,
        "ad26": shadow,
        "1e7c": bg_lo,
        "1e7e": bg_hi,
        # The two inputs that are supposed to end the dwell. They are seeded
        # on every row and they are ALSO the proof of the block: both are
        # zero by the time the poll reads them, drained by FUN_1000_1718.
        "key_latch": 0x0D,
        "3b3e": 1,
    }


def cases(rng, n):
    """A fixed grid: every live message id, both signs, with the environment
    cycled alongside rather than crossed with it.

    Seed and `n` are advisory. The environment provably cannot change which
    template `msg_id` selects — the lookup at 2a21:25de happens before any of
    it is read — so a cross product would buy 122 * 6 * 4 rows of nothing.
    The two cycle lengths (6 and 4) are coprime-ish enough that over 122 ids
    all 12 (dwell, render) combinations appear.

    Out-of-domain ids (>= 122) are NOT swept: the lookup is an unchecked
    `[msgId*6]` into DGROUP and a large id reads whatever word happens to sit
    there, which is a fact about DGROUP rather than about this routine. The
    negative half IS swept, because `draw_text_message` handles it explicitly
    (2a21:25c6..25db) and every caller passes its argument through unchecked.
    """
    for k, msg_id in enumerate(range(MSG_COUNT)):
        yield _case(k, msg_id)
    for k, msg_id in enumerate(range(-1, -MSG_COUNT, -1)):
        yield _case(k + MSG_COUNT, msg_id)


def normalize(case):
    """Keep a shrunk case inside the domain: the id must stay in the table,
    and both input latches must stay non-zero — with them zeroed a candidate
    "diverges" only by running out of instructions, which says nothing."""
    sign = -1 if case["msg_id"] < 0 else 1
    case["msg_id"] = sign * (abs(case["msg_id"]) % MSG_COUNT)
    if not case["key_latch"] & 0xFF:
        case["key_latch"] = 0x0D
    if not case["3b3e"] & 0xFF:
        case["3b3e"] = 1
    case["b7ae"] = 1 if case["b7ae"] else 0
    case["ad26"] = 1 if case["ad26"] else 0
    return case
