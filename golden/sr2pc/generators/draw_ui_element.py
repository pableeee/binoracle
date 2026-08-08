"""Case generator for `draw_ui_element` (`FUN_2a21_4b96`, runtime 1a21:4b96).

Address checked in both of sr2pc's docs: `sr2-data-map.md` line 1629 and
`sr2-symbols.md` line 537 both name `FUN_2a21_4b96`. They agree.

**24 call sites**, decoded from the image bytes rather than taken from the
atlas (which reports 22 — G10 says that is a floor): `9a 96 4b 21 1a` occurs
20 times and `push cs / call rel16` resolving to 0x4b96 four more times inside
segment 2a21. The argument each site pushes:

    6  x3     0 x2      4, 0x0a, 0x0c, 0x0d, 0x0e, 0x0f, 0x13, 0x14, 0x15,
                        0x16, 0x17, 0x1e   -- one site each
    and 6 sites push a run-time value: `push [bp+6]` at the three near
    forwarders (2a21:4cfc, 4ee6, 566d) and the two far ones (2a21:60dc,
    6117), plus `push [bx-0x478c]` at 2a21:4cd5 -- the pop routine
    (2a21:4cbc) re-drawing whatever element is under the top of the stack.

That histogram is the input domain: fourteen distinct constants, all in
0..0x1e, and nothing in the image passes a negative element index.

# The routine

Far cdecl (`retf` at 2a21:4caa; `abi` reports one stack argument at +4 above
the return address, i.e. `[bp+6]`, and ebp/edi/esi saved-and-restored). Four
words of locals: `[bp-2]` saves ds:ad26, `[bp-8]..[bp-4]` save the five bytes
at ds:ad28.

    elt = [bp+6]
    saved_ad26 = ds:ad26
    set_mouse_cursor_state(-3)                 # hide

    ds:elem_stack[ds:elem_sp] = elt ;  ds:elem_sp += 1     # an element STACK, pushed here
    ds:b87e = ds:b880 = ds:b882 = ds:b884 = -1 # hit-test state
    ptr = ds:3ad8[elt] ;  ds:b894 = ptr        # the element's record list
    ds:b888 = ds:b890 = ds:b88a = 0 ; ds:b892 = 0   (byte)
    ds:b886 = byte[ptr] & 0x20                 (byte)

    save ds:ad28..ad2c (5 bytes) into [bp-8]
    ds:8824 = ds:8826 = 0x3e8 ;  ds:8828 = ds:882a = -1   # bbox accumulator
    ds:ad26 = 0
    walk_ui_records(ptr)                       # 2a21:473e -- near, it runs
    restore ds:ad28..ad2c from [bp-8]

    set_mouse_cursor_state(-1)                 # show
    ds:ad26 = saved_ad26
    if saved_ad26 != 0 and (i16)ds:8828 >= 0:
        refresh_screen_rect(ds:ad14, ds:ad16, ds:ad10, ds:ad12,
                            ds:8824-3, ds:8826-3, ds:8828+6, ds:882a+6)
    bind_hotspot_keys()                        # 1000:1c6c
    invalidate_hotspot_hit_cache()             # 1000:1718
    if ds:9730 != 0 and elt != 4:
        choose_idle_cursor_target()            # 2a21:4806

`AX` is not a return value: every call site is `add sp,2` (or `mov sp,bp`)
followed by unrelated code, and the last thing written to AX is
`[bp+6]` reloaded at 4c9b or the return of 4806. It is absent from `out`.

# The callees, and why each is safe to let run

* `walk_ui_records` (2a21:473e, 38 instructions) calls `draw_ui_record`
  (2a21:44a8, 255) once per 0x12-byte record, folds `+8`/`+0xa`/`+0xc`/`+0xe`
  into ds:8824..882a **only when the callee returned non-zero**, and stops on
  flag bit `0x02`.
* `draw_ui_record` dispatches on `(flags & 0xffd8)` at 2a21:44d4. Read from
  the listing, not inferred:
      0x40, 0x08 -> 4522   draws, `lcall 0x1a21,0x3e84` + `0x3ff6` + `0x1954`
      0x10       -> 45c2   same, plus `lcall [0xa0ba]`
      0x80       -> 4666   pushes rec+2/+0xa/+8 and `lcall [0xa0ba]`, returns 1
      0x100      -> 4674   `lcall 0x1a21,0x1954` then `[0xa0ba]`, returns 1
      0x200      -> 46b0   ds:b892 = 1, falls into 46d0, returns 0
      0x400      -> 46d0   draws iff ds:b892 == 0; sets ds:b890; returns
                           1 iff ds:b892 was 0
      0x800      -> 46b8   ds:b88a++ and, on the first one, ds:b888 = rec;
                           returns 0
      anything else -> 46c8  `sub ax,ax / retf` -- nothing drawn
  This sweep uses **only** types 0 (nothing), 0x80 (draws through the DGROUP
  vector ds:a0ba, which is stubbed), 0x200, 0x400-after-0x200 and 0x800.
  Types 0x40 / 0x08 / 0x10 / 0x100 are the ones that reach the *hard-coded*
  `lcall 0x1a21,0x3e84` / `0x3ff6` / `0x1954`, which no stub can intercept.
  Skipping them costs this fixture nothing: `walk_ui_records` cannot tell
  them apart from 0x80 -- all four return 1 through the same `mov ax,1` at
  2a21:45b8, and the bbox fold is the only thing draw_ui_element sees.
* `refresh_screen_rect` (2a21:b028, 44 instructions) writes **no DGROUP word
  at all**; it clamps the rect into a 0x14-byte local frame and blits through
  `lcall [0xa0ae]`, a DGROUP vector. See "how the call is observed".
* `bind_hotspot_keys` (1000:1c6c) and `restore_key_bindings` (1000:1bfa)
  rewrite the scancode table ds:3b6e and the saved-pair list ds:1fbe -- both
  declared, both in `out`.
* `invalidate_hotspot_hit_cache` (1000:1718) is 8 instructions and
  `take_pending_key_byte` (1000:3178) is 6.
* `choose_idle_cursor_target` (2a21:4806) is 274 instructions behind an
  indirect `jmp word ptr cs:[bx+0x4ab6]` keyed on the element index. The
  table was decoded from the image (0x23 entries, 2a21:4ab6..4afb); the
  entries that land straight on the safe random-hotspot arm at 2a21:4afc are
  elements 4, 5, 8, 0x0a, 0x0b, 0x0d, 0x0f, 0x11, 0x12, 0x13, 0x15, 0x17,
  0x18..0x1a, 0x1c..0x1f. Element 4 is exactly the one the `cmp [bp+6],4`
  gate excludes, so the rows that reach 4806 use 0x0a, 0x0d, 0x0f, 0x13,
  0x15, 0x17, 0x1e and 0x23 (0x23 > 0x22, so `ja 0x4afc` skips the table
  outright). Elements 0, 6, 0x0c, 0x0e, 0x14, 0x16 route to arms that either
  spin in `FUN_2a21_0dca`'s tick/poll loop or walk the record list for a
  `+6` code with **no terminator test**; they are not swept, and that is
  stated as a limit, not hidden.

# The record buffer, and why it is where it is

The records are reached through a NEAR pointer (`mov cl, byte ptr [bx]` at
2a21:4bf4), so they must live in DGROUP. This sweep puts them at ds:0xff02 —
**above the sweep's initial sp**, which `[target.layout] sp` fixes at 0xff00.
Every push in a sweep goes down from 0xff00, so nothing can write there; that
is a hole by construction, not by hoping a data-map address is unused. 8
records x 0x12 bytes = 0xff02..0xff91, and the 5-byte-per-entry style table
`draw_ui_record` copies from follows at 0xff92.

`ds:0x3ad8[elt]` is overwritten with that buffer address for every element in
0..0x23, so the image's own element lists are never walked. Consequence,
stated plainly: **the image's real record data is not in this sweep.**

# How the refresh call is observed

`refresh_screen_rect` writes nothing in DGROUP, so its eight arguments are
the whole observation — and they do not survive: `bind_hotspot_keys`'s frame
at 2a21:4c8a overwrites every word from 0xfeea down to 0xfed4, which is the
entire argument block (0xfedc..0xfeea). What does survive is
refresh_screen_rect's *own* frame, which bottoms out below that.

With `sp` = 0xff00 and one argument, draw_ui_element's bp is 0xfef8, the
`lcall 0x1a21,0xb028` at 2a21:4c82 leaves refresh_screen_rect with
bp = 0xfed6 and `sub sp,0x14`, so:

    ds:feb0  q_ip   the `lcall [0xa0ae]` at 2a21:b091 return offset, 0xb095
    ds:feb2  q_cs   its CS, 0x1a21
    ds:fec2  q_w    [bp-0x14]  ((~ad24 + min(x1,0x13f) + 1) & ad24) - (ad24 & x0)
    ds:fec4  q_h    [bp-0x12]  min(y1, 0xc7) - y0 + 1
    ds:fec6  q_x0   [bp-0x10]  the x0 it was handed
    ds:fec8  q_y0   [bp-0x0e]  the y0 it was handed

`q_ip` is the discriminator: seeded 0xC0DE, and 0xb095 means the blit
happened. It is EXACT only while nothing else in the run reaches 0xfeb0, and
two callees do — `draw_mouse_cursor` (only when ds:3b3b lets the cursor
actually redraw) and `choose_idle_cursor_target` (only when ds:9730 != 0).
Every row that exercises the refresh therefore runs with `mouse_depth == 0`
and `9730 == 0`; the rows that do not are marked by those two input columns
and their `q_` cells are noise, deterministic but meaningless. That is a
limit of this fixture, and it is why `mouse_depth` and `9730` are in `in`.

Two words that were tried and dropped rather than shipped as pseudo-signal:
ds:0xfed6 (refresh_screen_rect's saved bp) is overwritten by
`restore_key_bindings`'s saved bp at the same depth, and ds:0xfeca / 0xfecc
(refresh's second copy of x0/y0) are overwritten by `draw_ui_record`'s saved
si/di on any row where a record drew.

# The cursor pair

`set_mouse_cursor_state` is reached by a hard-coded `lcall 0x1a21,0x2d90`
twice — -3 (hide) before the walk, -1 (show) after — so it cannot be stubbed
and it runs. Its nesting depth ds:3b3b is the witness that BOTH calls
happened: -3 decrements it, -1 increments it, so it must come back unchanged,
and a port that dropped either call is caught by that column alone.

With `mouse_depth == 0` the hide takes 3b3b to 0xff, `js` returns before the
draw, the show takes it back to 0 and `jle` returns before the draw — so
`draw_mouse_cursor` never runs and the deep stack stays clean. With
`mouse_depth == 1` or 2 both calls draw; `a2d8`, `a2da`, `a2dc`, `a2de` move,
and those four columns are the proof. The drawing environment is pinned the
way `set_mouse_cursor_state`'s own generator pins it (a0ae/a0be -> a bare
`retf`, ad1c = 0, b7ae = 0, ad20 = 3).

# The case set

Enumerated, not sampled: `rng` and `n` are unused. Every dimension has a
small exactly-enumerable boundary set, so the fixture is the same for every
seed and every -n.
"""

# A bare `retf` inside the image: the tail of show_status_string, runtime
# segment 0x1a21 (Ghidra 2a21) offset 0x1df2. The same one credit_bankroll,
# show_message_box and set_mouse_cursor_state use.
RETF_SEG = 0x1A21
RETF_OFF = 0x1DF2

RECS = 0xFF02          # ds address of ui_recs[0]  (above sp == 0xff00)
REC_STRIDE = 0x12
STYLE_TAB = 0xFF92     # ds address of style_tab[0]

# Seeds for the refresh-call witness block, so "no call" is a value and not
# an absence. None of them can be mistaken for 0xb095 / 0x1a21.
Q_IP_SEED, Q_CS_SEED = 0xC0DE, 0xBEEF
Q_SEED = (0x7B01, 0x7B02, 0x7B03, 0x7B04)   # q_w q_h q_x0 q_y0
M_BLIT_SEED = 0x5AA5

# The 5-byte draw-style block, and the row draw_ui_record clobbers it with.
AD28, AD2A, AD2C, AD2D = 0x1111, 0x2222, 0x33, 0x44
STYLE_ROW = (0xAAAA, 0xBBBB, 0x00CC)
STYLE_ROW2 = (0x1357, 0x2468, 0x009B)

# Every constant any call site pushes (decoded from the image; see above).
REAL_ARGS = (0, 4, 6, 0x0A, 0x0C, 0x0D, 0x0E, 0x0F,
             0x13, 0x14, 0x15, 0x16, 0x17, 0x1E)
# Real arguments whose jump-table entry in choose_idle_cursor_target lands on
# 2a21:4afc, plus 0x23 which is past the table's 0x22 bound. 4 is excluded by
# the `cmp [bp+6],4` gate, which is what makes it the negative case.
IDLE_SAFE = (0x0A, 0x0D, 0x0F, 0x13, 0x15, 0x17, 0x1E, 0x23)

F_HOT, F_LAST, F_MARK = 0x01, 0x02, 0x20
T_NONE, T_TEXT, T_MARKER, T_LATCH, T_COUNT = 0, 0x80, 0x200, 0x400, 0x800


def _s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def _rec(flags=0, caption=0, style=0, code=0, rect=(0, 0, 0, 0), keys=-1):
    """One 0x12-byte UI record as 9 words. `keys` packs +0x10 | +0x11 << 8."""
    # ui_recs is declared i16, so every field is stored signed — otherwise a
    # case that writes 0x8180 reads back as -32384 and `run` calls the row
    # "changed" when nothing was written.
    return [_s16(v) for v in (flags, caption, style, code,
                              rect[0], rect[1], rect[2], rect[3], keys)]


def _list(*recs):
    """Pad to the declared 8 records; the physically last real record carries
    the 0x02 terminator, and the padding does too so a walk that overruns
    still stops."""
    out = [list(r) for r in recs]
    out[-1][0] |= F_LAST
    while len(out) < 8:
        out.append(_rec(flags=F_LAST))
    return out


L_EMPTY = _list(_rec())
L_ONE = _list(_rec(flags=T_TEXT, caption=0x1234, rect=(10, 20, 30, 40)))
# One record per direction, each of which must win exactly one of the four
# compares at 2a21:4754 / 4762 / 4770 / 477e.
L_MINMAX = _list(
    _rec(flags=T_TEXT, rect=(100, 100, 110, 110)),
    _rec(flags=T_TEXT, rect=(20, 100, 110, 110)),
    _rec(flags=T_TEXT, rect=(100, 5, 110, 110)),
    _rec(flags=T_TEXT, rect=(100, 100, 300, 110)),
    _rec(flags=T_TEXT, rect=(100, 100, 110, 190)),
)
# The same five rects in the reverse order: the winner is now the FIRST
# record, so a port that folds with the wrong comparison direction diverges.
L_MINMAX_R = _list(*reversed([r[:] for r in L_MINMAX[:5]]))
# Drawn == 0 on every record: the bbox must stay at its 0x3e8/-1 seed even
# though the rects are perfectly plausible.
L_NODRAW = _list(
    _rec(flags=T_NONE, rect=(1, 2, 3, 4)),
    _rec(flags=T_NONE, rect=(5, 6, 7, 8)),
)
L_COUNT = _list(
    _rec(flags=T_COUNT, code=7, rect=(1, 2, 3, 4)),
    _rec(flags=T_COUNT, code=8, rect=(5, 6, 7, 8)),
    _rec(flags=T_COUNT, code=9, rect=(9, 10, 11, 12)),
)
# 0x200 sets ds:b892, which is what makes the following 0x400 take the
# no-draw arm of 2a21:46d0 instead of the hard-coded blit.
L_LATCH = _list(
    _rec(flags=T_MARKER, rect=(1, 2, 3, 4)),
    _rec(flags=T_LATCH, rect=(5, 6, 7, 8)),
)
L_HOT = _list(
    _rec(flags=T_TEXT | F_HOT, code=0x42, rect=(10, 20, 30, 40), keys=0x1103),
    _rec(flags=T_TEXT | F_HOT, code=0x50, rect=(50, 60, 70, 80), keys=0x05),
    _rec(flags=T_TEXT, rect=(11, 12, 13, 14)),
)
# +0x10 == 0xff means "no key" (2a21:1cae `inc al / je`) and, per the
# listing, it also skips the +0x11 slot: 1cae jumps past both.
L_HOT_NONE = _list(
    _rec(flags=T_TEXT | F_HOT, code=0x42, rect=(10, 20, 30, 40), keys=-1),
    _rec(flags=T_TEXT | F_HOT, code=0x33, rect=(1, 2, 3, 4), keys=0x0207),
)
# code - 0x32 as a BYTE: 0x00 - 0x32 wraps to 0xce.
L_HOT_WRAP = _list(
    _rec(flags=T_TEXT | F_HOT, code=0, rect=(1, 2, 3, 4), keys=0x0A09),
)
# The scancode index is SIGN-extended (`cbw` at 1000:1cb7 / 1cdc, rendered
# `cwde` by capstone in 16-bit mode). Scancode 0x80 therefore addresses
# ds:0x3b6e - 0x80 = ds:0x3aee, which is elt_table[11] - declared, in `out`,
# and the only way this fixture can tell a sign-extended index from an
# unsigned one. Scancode 0x74 runs off the other end of the declared keymap
# into ds:0x3be2 = keyq[1], which restore_key_bindings has just zeroed.
L_HOT_NEG = _list(
    _rec(flags=T_TEXT | F_HOT, code=0x42, rect=(1, 2, 3, 4), keys=0x8180),
)
L_HOT_HIGH = _list(
    _rec(flags=T_TEXT | F_HOT, code=0x42, rect=(1, 2, 3, 4), keys=0x7574),
)
# Two 0x800 records: ds:b888 must hold the FIRST, ds:b88a the count.
L_COUNT2 = _list(
    _rec(flags=T_COUNT, code=7, rect=(1, 2, 3, 4)),
    _rec(flags=T_TEXT, rect=(50, 50, 60, 60)),
    _rec(flags=T_COUNT, code=8, rect=(5, 6, 7, 8)),
)
# A second 0xff-key record, so "0xff ends the record" is not a one-row claim.
L_HOT_NONE2 = _list(
    _rec(flags=T_TEXT | F_HOT, code=0x42, rect=(1, 2, 3, 4), keys=0x02FF),
    _rec(flags=T_TEXT | F_HOT, code=0x44, rect=(5, 6, 7, 8), keys=0x040A),
)
# Two styled records with different style indices, so the clobber-then-restore
# of ds:ad28..ad2c is not a one-row claim either.
L_STYLE2 = _list(
    _rec(flags=T_TEXT, style=2, rect=(10, 20, 30, 40)),
    _rec(flags=T_NONE, style=1, rect=(1, 2, 3, 4)),
)
L_MARK = _list(_rec(flags=T_TEXT | F_MARK, rect=(10, 20, 30, 40)))
L_STYLE = _list(_rec(flags=T_TEXT, style=1, rect=(10, 20, 30, 40)))
L_EXTREME = _list(_rec(flags=T_TEXT, rect=(-0x8000, -0x8000, 0x7FFF, 0x7FFF)))
# y1 + 6 == 0xc7 exactly, vs one past it: the `cmp [bp+0x14],0xc7 / jg` clamp.
L_YEDGE = _list(_rec(flags=T_TEXT, rect=(3, 3, 100, 0xC1)))
L_YOVER = _list(_rec(flags=T_TEXT, rect=(3, 3, 100, 0xC2)))
# x1 + 6 == 0x13f exactly, vs one past: the `cmp [bp+0x12],0x13f / jle`
# clamp, which is only observable through q_w when ad24 != 0.
L_XEDGE = _list(_rec(flags=T_TEXT, rect=(3, 3, 0x139, 60)))
L_XOVER = _list(_rec(flags=T_TEXT, rect=(3, 3, 0x13A, 60)))
# 8828 lands exactly on -1 / 0: the `cmp [0x8828],0 / jl` gate on block 4c56.
L_NEG = _list(_rec(flags=T_TEXT, rect=(-30, -30, -1, -1)))
L_ZERO = _list(_rec(flags=T_TEXT, rect=(-30, -30, 0, 0)))
# Eight records, i.e. the terminator on the last declared slot.
L_FULL = _list(*[_rec(flags=T_TEXT, rect=(i, i, 100 + i, 100 + i))
                 for i in range(8)])

RECORD_LISTS = (
    ("empty", L_EMPTY), ("nodraw", L_NODRAW), ("one", L_ONE),
    ("minmax", L_MINMAX), ("minmax_rev", L_MINMAX_R),
    ("count", L_COUNT), ("latch", L_LATCH),
    ("hot", L_HOT), ("hot_none", L_HOT_NONE), ("hot_wrap", L_HOT_WRAP),
    ("hot_neg", L_HOT_NEG), ("hot_high", L_HOT_HIGH),
    ("count2", L_COUNT2), ("hot_none2", L_HOT_NONE2), ("style2", L_STYLE2),
    ("mark", L_MARK), ("style", L_STYLE), ("extreme", L_EXTREME),
    ("yedge", L_YEDGE), ("yover", L_YOVER),
    ("xedge", L_XEDGE), ("xover", L_XOVER),
    ("neg", L_NEG), ("zero", L_ZERO), ("full", L_FULL),
)

# A pre-existing (scancode, saved value) pair list for restore_key_bindings to
# unwind before bind_hotspot_keys installs the new set.
KEYSAVE_PRE = (0x14, 0x77, 0x03, 0x99, 0x00)


def setup(mem):
    """Pin the drawing environment and seed the refresh-call witnesses.

    Runs before the snapshot, so all of this is part of the baseline every
    case resets to.
    """
    # Every driver slot anything in this call tree blits through. All are
    # 0000:0000 in the raw image, so leaving them alone executes the
    # interrupt vector table as code.
    #   a0ba  draw_ui_record's text/blit vector (2a21:4596, 46a9, 471d)
    #   a0ae  refresh_screen_rect's blit vector (2a21:b091)
    #   a0be  draw_mouse_cursor's, on the mouse_depth != 0 rows
    for name in ("a0ba", "a0ae", "a0be"):
        mem.set(name + "_off", RETF_OFF)
        mem.set(name + "_seg", RETF_SEG)
    # draw_mouse_cursor's path pins, from set_mouse_cursor_state's generator:
    # not -2 (avoids the unstubbable lcall 0x3298,0x83), not the in-drive arm.
    mem.set("ad1c", 0)
    mem.set("b7ae", 0)
    mem.set("ad20", 3)
    # choose_idle_cursor_target's two thresholds, held below both so element 0
    # reaches the jump table rather than the "too many cars / parts" arms.
    mem.set("car_live", 0)
    mem.set("part_live", 0)
    mem.set("m_blit_cs", M_BLIT_SEED)
    mem.set("q_ip", Q_IP_SEED)
    mem.set("q_cs", Q_CS_SEED)
    for name, val in zip(("q_w", "q_h", "q_x0", "q_y0"), Q_SEED):
        mem.set(name, val)
    return {
        "retf_stub": [RETF_SEG, RETF_OFF],
        "recs_at": RECS, "rec_stride": REC_STRIDE, "style_tab_at": STYLE_TAB,
        "no_call": {"q_ip": Q_IP_SEED, "q_cs": Q_CS_SEED,
                    "q_w": Q_SEED[0], "q_h": Q_SEED[1],
                    "q_x0": Q_SEED[2], "q_y0": Q_SEED[3]},
        "refresh_called": {"q_ip": 0xB095, "q_cs": RETF_SEG},
        "m_blit_seed": M_BLIT_SEED,
        "style_row": [list(STYLE_ROW), list(STYLE_ROW2)],
        "pinned": {"ad1c": 0, "b7ae": 0, "ad20": 3,
                   "car_live": 0, "part_live": 0},
        "q_valid_when": "mouse_depth == 0 and 9730 == 0",
    }


def _case(arg, recs=None, *, ad26=1, n9730=0, depth=0, head=None,
          ad24=0, elem_sp=0, keysave=(0,)):
    recs = recs if recs is not None else L_ONE
    head = RECS if head is None else head
    return {
        "arg": arg,
        "elt_table": [head] * 36,
        "ui_recs": [w for r in recs for w in r],
        "style_tab": list(STYLE_ROW) + [0x99] + list(STYLE_ROW2) + [0],
        "9dc6": (STYLE_TAB - 5) & 0xFFFF,     # style 1 -> STYLE_TAB
        "elem_stack": [0x9000 + i for i in range(4)],
        "elem_sp": elem_sp,
        # Seeded distinct so a missing reset shows which word did not move.
        "b87e": 0x0101, "b880": 0x0202, "b882": 0x0303, "b884": 0x0404,
        "b886": 0x55, "b888": 0x0505, "b88a": 0x0606, "b890": 0x0707,
        "b892": 0x77, "b894": 0x7777, "b898": 0x0808,
        # 8824..882a are seeded NON-sentinel on purpose: the routine
        # unconditionally overwrites all four, so any entry value must vanish.
        "8820": 0x0909, "8824": 5, "8826": 6, "8828": 7, "882a": 8,
        "881c": 0,
        "ad26": ad26, "ad24": ad24,
        "ad28": AD28, "ad2a": AD2A, "ad2c": AD2C, "ad2d": AD2D,
        "ad10": 0x0A0A, "ad12": 0x0B0B, "ad14": 0x0C0C, "ad16": 0x0D0D,
        "keymap": [(0x40 + i) & 0xFF for i in range(96)],
        "keysave": list(keysave) + [0] * (32 - len(keysave)),
        "keyq": [0x1234] * 8,
        "3b36": 0x1111, "3b38": 0x2222, "3b3e": 0x3333, "3bd7": 0x66,
        "9730": n9730,
        "20ea": 0x0C0C, "b196": 0x0D0D, "2166": 0x0E0E,
        "4a84": 0x1234, "4a86": 0x5678,
        "mouse_x": 0xA0, "mouse_y": 0x64, "mouse_depth": depth,
        "a2d8": 0, "a2da": 0, "a2dc": 0, "a2de": -1,
    }


def cases(rng, n):
    """The full enumeration. `rng` and `n` are unused — see the docstring."""
    # A. every element index any call site actually pushes, plus 0x23.
    #    ad26 = 1 so the refresh fires and q_ip is meaningful on all of them.
    for arg in REAL_ARGS:
        yield _case(arg, L_ONE)
    yield _case(0x23, L_ONE)

    # B. every record-list shape, at a fixed element index.
    for _name, lst in RECORD_LISTS:
        yield _case(6, lst)

    # C. the ds:ad26 latch: saved, zeroed across the walk, restored, and the
    #    gate on block 2a21:4c4f. 0xffff is there because the test is
    #    `or ax,ax / je`, not a comparison against 1.
    for ad26 in (0, 1, 0xFFFF):
        for lst in (L_EMPTY, L_ONE, L_NEG, L_ZERO):
            yield _case(6, lst, ad26=ad26)

    # D. ds:ad24, refresh_screen_rect's x-alignment mask. It is the ONLY way
    #    the 0x13f clamp at 2a21:b02f becomes visible in q_w.
    for ad24 in (0, 1, 3, 7, 0xFFFF):
        for lst in (L_ONE, L_XEDGE, L_XOVER, L_EXTREME):
            yield _case(6, lst, ad24=ad24)

    # E. the element stack: elem_stack[elem_sp] = elt at a non-zero depth, and the
    #    8820 latch bind_hotspot_keys reads back from elem_sp-1.
    for elem_sp in (0, 1, 2, 3):
        yield _case(0x15, L_HOT, elem_sp=elem_sp)

    # F. restore_key_bindings unwinding a pre-existing pair list, crossed
    #    with lists that do and do not install new bindings.
    for lst in (L_EMPTY, L_HOT, L_HOT_NONE):
        for ks in ((0,), KEYSAVE_PRE):
            yield _case(6, lst, keysave=ks)

    # G. the mouse-cursor pair actually drawing. q_ip / q_w..q_y0 are noise
    #    on these rows (draw_mouse_cursor's frame reaches 0xfeb0); ds:3b3b
    #    and a2d8/a2da/a2dc/a2de are the observation.
    for depth in (1, 2, 0x7F):
        for lst in (L_EMPTY, L_ONE):
            for ad26 in (0, 1):
                yield _case(6, lst, depth=depth, ad26=ad26)

    # H. choose_idle_cursor_target: reached only when ds:9730 != 0 and the
    #    element is not 4. L_HOT is used because 2a21:4b30 walks for a record
    #    with flag bit 0 and has no terminator test — a list without one
    #    never returns. ad26 = 0 keeps block 4c56 out of these rows, and the
    #    q_ columns are noise on them either way.
    for arg in IDLE_SAFE:
        yield _case(arg, L_HOT, n9730=1, ad26=0)
    # The negative case: 9730 set, element 4, so block 2a21:4c9b is entered
    # and block 4ca1 is not.
    yield _case(4, L_HOT, n9730=1, ad26=0)


def normalize(case):
    """Shrink mutates one field at a time; the only invariants are widths and
    array lengths."""
    case["arg"] = case["arg"] & 0xFFFF
    case["elt_table"] = [v & 0xFFFF for v in
                         (list(case["elt_table"]) + [0] * 36)[:36]]
    flat = [x for r in case["ui_recs"] for x in
            (r if isinstance(r, (list, tuple)) else [r])]
    case["ui_recs"] = [_s16(v) for v in (flat + [0] * 72)[:72]]
    case["style_tab"] = [v & 0xFFFF for v in
                         (list(case["style_tab"]) + [0] * 8)[:8]]
    case["elem_stack"] = [v & 0xFFFF for v in (list(case["elem_stack"]) + [0] * 4)[:4]]
    case["keymap"] = [v & 0xFF for v in (list(case["keymap"]) + [0] * 96)[:96]]
    case["keysave"] = [v & 0xFF for v in
                       (list(case["keysave"]) + [0] * 32)[:32]]
    case["keyq"] = [v & 0xFFFF for v in (list(case["keyq"]) + [0] * 8)[:8]]
    case["mouse_depth"] &= 0xFF
    for key in ("b886", "b892", "ad2c", "ad2d", "881c", "3bd7"):
        case[key] &= 0xFF
    for key in ("b87e", "b880", "b882", "b884", "b88a", "b898",
                "8820", "8824", "8826", "8828", "882a",
                "20ea", "b196", "2166", "mouse_x", "mouse_y",
                "a2d8", "a2da", "a2dc", "a2de"):
        case[key] = _s16(case[key])
    for key in ("b888", "b890", "b894", "elem_sp", "ad26", "ad24",
                "ad28", "ad2a", "ad10", "ad12", "ad14", "ad16",
                "9dc6", "9730", "4a84", "4a86", "3b36", "3b38", "3b3e"):
        case[key] &= 0xFFFF
    return case
