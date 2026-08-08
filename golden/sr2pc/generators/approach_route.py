"""Case generator for `route_pair` (`FUN_1001_bc88`, called as `1000:bc98`).

The drive-mode router. Every leg the game can drive — the two county-line
travel legs, the two short drag strips, a mode-8 destination approach and the
Mulholland hill run — is a *range of course segments*, and this routine is
what installs that range. It switches on the drive mode `DS:0xadd6` and
writes the pair

    DS:0x9ae2   the segment the camera starts at
    DS:0xa2aa   the segment the route ends at

Its mode-8 arm is the only writer of an initial `DS:0x9ae2`, which is the
whole reason this function is oracled here: `approach_camera`
(`FUN_1dcb_0736`) copies that word into the live camera position `DS:0xa55e`
on a cold start, so "where does a mode-8 approach begin" is decided here and
nowhere else. It begins at 8 and ends at 342, and the hand-authored strip's
one apron flag sits at segment 341 — one before the end.

**The argument.** The sole call site passes the near pointer `0xa100`, the
player's powertrain struct (`[struct.player_pt]`). The routine stores it for
a later reader rather than dereferencing it on any arm reached here, so its
*value* cannot change the pair; it is passed anyway because omitting a
declared argument changes the stack frame, not because the pair depends on
it. It is a fixture column because the legacy script made it one.

**The case set is the whole domain, not a draw.** The switch has exactly six
live arms and `DS:0xadd6` only ever holds one of `{0, 1, 2, 4, 8, 0x10}` —
the mode word is a bit-per-mode flag, and the game never sets two. So six
cases is the complete function and `n` and the seed are ignored (B2 holds
trivially).

**Deliberately not declared.** Nothing else is an input. The routine reads no
other global on any of the six arms: the pairs are immediates in the switch
table. Declaring, say, `DS:0x1bc8` (the destination) as an input would invent
a dependency the machine code does not have — and the point of running this
is precisely that the mode-8 route is *destination-independent*, which
`approach_camera`'s sweep then confirms from the other side.

**Address spelling.** Declared `1000:bc98`, not `1001:bc88`. Ghidra placed
this chunk of game logic one paragraph high, so the program's own `CS` for it
is 0 and its offsets are 0x10 above Ghidra's. Same linear address either way,
but the routine's `switch (DS:0xadd6)` is a *CS-relative* jump table, so it
only lands correctly under the spelling the program uses. `[map.segment.1000]`
already documents the two spellings of this one region. This replaces the
legacy script's `_call_seg1` helper, which re-did the call by hand with
`CS = 0` because `sr2emu` could not express it.
"""

# The bit-per-mode values `DS:0xadd6` can hold, in the order the legacy script
# printed them.
MODES = (0, 1, 2, 4, 8, 0x10)

# `FUN_1001_bc88(0xa100)` — the near pointer to the player powertrain struct
# that the one call site passes.
PT_PTR = 0xA100


def cases(rng, n):
    for mode in MODES:
        yield {"add6": mode, "pt_ptr": PT_PTR}
