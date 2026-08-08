"""Case generator for `string_pixel_width` (`FUN_2a21_1954`).

The proportional font's measuring tape. Nine callers, and everything the
game positions by measurement goes through it: `draw_text_clipped_to_width`
(`FUN_1001_ad36`) chops a caption a character at a time until this says it
fits, the message box centres each of its lines by it, `show_status_string`
centres the status line, and `line_edit_handle_key` (`FUN_2a21_5d5e`)
measures the glyph it is about to erase so backspace can back the pen up by
exactly one advance.

    string_pixel_width(s: near char*) -> int      far cdecl, one word arg

What it does, off the listing
-----------------------------
Twenty-seven instructions, four blocks, no memory writes at all:

    2a21:1958  si = [bp+6]              near pointer, DS-relative
    2a21:195b  cx = 0
    2a21:195d  if *si == 0: goto 1982   empty string -> 0, ES never loaded
    2a21:1962  es = 0x26e6              a runtime segment CONSTANT
  loop:
    2a21:1967  al = *si
    2a21:1969  cbw                      <-- ONE byte, 0x98. See below.
    2a21:196a  bx = ax
    2a21:196c  bx <<= 1 ; <<= 1 ; <<= 1
    2a21:1972  bx += ax                 bx = 9 * (int8)c
    2a21:1974  al = es:[bx - 0x11a]     byte 0 of the nine-byte record
    2a21:1979  ah = 0                   zero-extended: the ADD is unsigned
    2a21:197b  cx += ax
    2a21:197d  si++
    2a21:197e  if *si != ah: goto 1967  (ah is 0 here — the NUL test)
    2a21:1982  ax = cx ; retf

So: sum of byte 0 of the record at `0x26e6:[9*c - 0x11a]`, in a 16-bit
accumulator, stopping at the NUL. The record is nine bytes — advance, then
eight bitmap rows — and `0x26e60 - 0x11a` is load-module `0x26d46`, which is
where the port's `font.rs` bases its own decode. Two spellings of the same
address, derived independently, agreeing.

**`0x26e6` is the runtime segment; Ghidra spells it `36e6`** (`ghidra_base`
adds 0x1000 to every segment). Every address in this file is the runtime
spelling, because that is what the bytes say.

**`cbw`, not `cwde`.** The byte at `2a21:1969` is `0x98` and the next
instruction starts at `2a21:196a`, so it is one byte long: sign-extend AL
into AX. Capstone renders it `cwde` in 16-bit mode — that is the mnemonic
for the *two-byte* `0x66 0x98` form, a different instruction. B10: the size
is structure, the mnemonic is a rendering. The consequence is the whole
reason the out-of-table families below exist: a character byte `>= 0x80` is
a **negative** index, and the routine cheerfully reads the 0x26e6 segment at
an offset just under 64 KB.

The table's extent
------------------
Measured, not assumed. Reading byte 0 of every record from the load module:
`0x20..=0x7a` are all in `2..=7` — plausible pen steps for a 5x7 font. At
`0x7b` the values become 0, 118, 86, 233, 3 — code and data bytes, not pen
steps. So the table is 91 records, `' '..='z'`, and `'{'` onward are junk.
The port agrees (`sr2-sdl/src/font.rs`, `ADVANCE`, 91 entries).

What is swept, and the one thing that is not
--------------------------------------------
Every case string is NUL-terminated **inside the declared buffer**, and
`normalize` forces that back after any shrink mutation. A string with no
terminator is deliberately not swept: the routine would run off the buffer,
through the guard word, and keep going until it happened to find a zero byte
somewhere in DGROUP, so its answer would be a fact about unrelated globals
rather than about this routine. It is named here rather than left as a gap.

Three characters are deliberately excluded from the high-byte family:
`0xb3`, `0xba`, `0xe5`. Their advance byte lands on a byte of an MZ
**relocation** target (checked against the image's own 2721-entry relocation
table). binoracle maps the load module at linear 0 and applies no
relocations, so those three bytes hold the unrelocated value; under real DOS
they hold that value plus the load segment. Recording them would bake
binoracle's loading convention into a fixture. **No relocation falls inside
the font table itself** (`0x26e60..0x26e60+826`), so every `0x20..=0x7a` row
— the entire domain the game can actually reach — is exact.

Nothing here faults or reads outside the image. The full index range over
`c = 0x01..=0xff` is `0x0006..=0xFFFD` within segment `0x26e6`, i.e. linear
`0x26e66..=0x36e5d`, and the load module is `0x46890` bytes. That was
checked before the sweep, not after it.

The buffer
----------
The argument is a NEAR pointer to caller memory — at every call site a
caller local or a static message string — so, exactly as `clip_poly` does
for its vertex lists, it is modelled as a declared DGROUP scratch buffer and
the argument is that buffer's offset. Near pointers in a small-model 16-bit
program are plain DGROUP offsets, so this is an exact stand-in.

`str_buf` is `ds:0xc602:u8[40]`, with guard words at `ds:0xc600` and
`ds:0xc62a`, both in `in` and `out`. 0xc600..0xc62b is clear of every
scratch block already declared — [struct.fit] 0xc000..0xc050, [struct.rect]
/ [struct.src_desc] / [struct.dst_desc] 0xc100..0xc151, roll_x/roll_y
0xc160..0xc163, pal_src 0xc200..0xc210, clip_poly's 0xc2f0..0xc4f6 — sits
above the highest global the atlas has observed (`ds:0xbc4c`), below
[struct.carobj] at 0xd000, and far below the frame this call builds
(sp = 0xff00, i.e. ds:0xfe..). NONE of these offsets names anything in the
image (B9). Checked by grepping every `ds:0x[c-f]...` in oracle.toml.

**What the guards can and cannot prove (B8).** The listing contains no store
to memory outside the two pushes, so the write set is empty by construction
and the guards are the dynamic confirmation of that — they are read back
every case. They cannot observe a *read* overrun, because a read leaves no
trace and `UC_HOOK_MEM_READ` is not usable here (B8). That shortfall is
covered a different way: the buffer is padded past its NUL with `0x5b`,
whose advance is 7 — the only advance in the table that no letter or digit
has — so a consumer that reads one byte too far gets a number that cannot be
confused with a correct one.

40 bytes is chosen so that the accumulator's width is provable: 39 pad
characters at 7 each is 273, past 255, so a port with an 8-bit accumulator
fails. Nothing in the game comes near it; the ramp family exists to pin the
`cx` in the listing, not to model a caption.

The sweep
---------
Ten families, then a random fill. The interesting domain is small enough to
enumerate, so it is enumerated.

* **k0 — the empty string.** The only case that takes the `je` at 2a21:1960,
  and therefore the only one that proves ES is never loaded on that path.
* **k1 — every single character `0x20..=0x7a`.** 91 rows: the table, read
  out one entry at a time. This is the family that pins the 20 punctuation
  disagreements with ink-width-plus-gap.
* **k2 — every ordered pair drawn from one character of each advance**
  (2, 3, 4, 5, 6, 7). 36 rows proving the sum is a sum, at the extremes.
* **k3 — real captions, taken out of the image.** Not invented strings: the
  message-box and dialogue text at `0x3e2da` onward in the load module,
  which is what the callers actually measure. They carry the backquote
  (`0x60`, advance 2, blank glyph) the game uses as a narrow space before
  `!` and `?` — a character an ink-width model gets wrong by 2 every time.
* **k4 — length ramp, 1..39 copies of `0x5b`.** Crosses 255 at 37 characters.
* **k5 — every single character `0x01..=0x1f`.** Below the table: index
  `9c - 0x11a` is small and negative, wrapping to just under 64 KB.
* **k6 — `0x7b..=0x7f`.** Past `'z'`: still a positive index, reading the
  bytes immediately after the last record.
* **k7 — every single character `0x80..=0xff`** except the three relocation
  bytes. This is the `cbw` family: the index is negative and the read lands
  in the 0x26e6 segment near its top.
* **k8 — mixtures** of in-table and out-of-table characters, so that a port
  which handles a lone junk character but resets its accumulator, or stops
  early on one, is caught.
* **k9 — the random fill**, drawn only after every deterministic family, so
  a smaller `-n` still emits all of them.

The deterministic set is **376 cases after dedup** (two ramp lengths collide
with k1/k2 singles and pairs of `0x5b`). `-n 376` is exactly it and the seed
does not matter — checked, byte-identically, with `--seed 1` against
`--seed 99999`; anything larger is fuzz on top.

Coverage
--------
**4/4 blocks, 27/27 instructions**, on the deterministic 376 alone. Nothing
is unreached and there is no excused branch: k0 covers the entry block and
the epilogue with the loop skipped, every other family covers all four.

`probe` reports **0 DGROUP addresses touched** — the write set really is
empty — and prints the shortfall honestly: 7436 indexed reads at 2a21:1958,
195d, 1967, 1974 and 197e could not be resolved, because every read this
routine makes is register-relative. That is the B8 gap for this fixture and
it is why the model below is validated against the load module rather than
against the probe.
"""

# --- the DGROUP scratch buffer (mirrors the [words] lines in oracle.toml) ---
STR_BASE = 0xC602        # str_buf   = ds:0xc602:u8[40]
STR_CAP = 40
GUARD_LO_ADDR = 0xC600   # c600 = ds:0xc600:u16
GUARD_HI_ADDR = 0xC62A   # c62a = ds:0xc62a:u16   (0xc602 + 40)
GUARD_LO = 0xA5A5
GUARD_HI = 0x5A5A

# Padding past the NUL. 0x5b's advance is 7, which no letter or digit has,
# so a consumer that reads one byte too far produces a number that cannot be
# mistaken for a right one.
PAD = 0x5B

FIRST, LAST = 0x20, 0x7A          # the measured extent of the table

# One representative character per distinct advance in the table.
BY_ADVANCE = {2: 0x60, 3: 0x21, 4: 0x2C, 5: 0x41, 6: 0x42, 7: 0x5B}
#              '`'     '!'      ','      'A'      'B'      '['

# Their advance bytes are relocation bytes in the image; binoracle applies no
# relocations, so recording them would pin binoracle's load convention rather
# than the game's behaviour. See the docstring.
RELOC_TAINTED = (0xB3, 0xBA, 0xE5)

# Real captions, read out of the load module at 0x3e2da onward — the strings
# the callers of this routine actually measure.
CAPTIONS = (
    b"It's yours`!",
    b"Not until Wednesday`!",
    b"All parts gone`!",
    b"All cars gone`!",
    b"You must be kidding`!",
    b"No way`!",
    b"Get lost`!",
    b"No thanks`!",
    b"I'll take it`!",
    b"Here it is`!",
    b"You're gonna hafta sell one.",
    b"You're gonna hafta sell a part.",
    b"You're outta dough.",
    b"Where will you put it, speedy`?",
    b"Make some room first !",
    b"Paint ain't free`!",
    b"Can't tune that mess, klutz`!",
    b"Sell some cars first`!",
    b"What's his name`?",
    b"Give me a break`!",
    b"Get outta my face`!",
    b"Blow it out your ear`!",
    b"Forget it, geek`!",
    b"Cool !",
    b"Let's hit it`!",
    b"need to win more races`!",
    b"Grudge Night first`!",
    b"Aqueduct Races`!",
    b"  4 - Hercules monochrome",
    b"Esc - Back to DOS",
    b"Recommended mode: #",
    b"2 - Normal",
    b"STREET ROD II:  Sound Options",
    b"nomouse",
)

# Mixtures of in-table and out-of-table characters (k8). Each is a byte list
# rather than a literal because most of these bytes are not printable.
MIXED = (
    [0x41, 0x00 + 0x7B, 0x42],            # 'A' '{' 'B'  — junk in the middle
    [0x7B, 0x41],                          # junk first
    [0x41, 0x7B],                          # junk last
    [0x41, 0x80, 0x42],                    # negative index in the middle
    [0x80, 0x41],
    [0x41, 0xFF],
    [0x41, 0x01, 0x42],                    # below the table, in the middle
    [0x01, 0x02, 0x03],                    # three below-table in a row
    [0x7C, 0x7D, 0x7E],                    # 118 + 86 + 233 = 437 > 255
    [0x8E, 0xB6, 0xBB],                    # three 255s = 765 > 255
    [0x20, 0x8E, 0x20],                    # a 255 between two spaces
    [0x5B, 0x5C, 0x5D, 0x5E],              # the four 7s, the widest run
    [0x60, 0x60, 0x60, 0x60, 0x60],        # the narrowest run, 2 each
    [0x41, 0x20, 0x42],                    # 'A B' — 6 + 5 + 6, the space case
    [0x7F, 0x20],                          # DEL then space
    [0xFF, 0xFE, 0xFD, 0xFC],              # the top of the byte range
)


def _buf(data):
    """A case buffer: the bytes, a NUL, then PAD to capacity."""
    data = list(data)
    if len(data) >= STR_CAP:
        raise ValueError(f"string of {len(data)} does not fit {STR_CAP} bytes")
    return data + [0] + [PAD] * (STR_CAP - len(data) - 1)


def _case(kind, data):
    return {
        "kind": kind,
        "str_buf": _buf(data),
        "c600": GUARD_LO,
        "c62a": GUARD_HI,
        "str_ptr": STR_BASE,
    }


def _fixed():
    yield _case(0, b"")

    for c in range(FIRST, LAST + 1):                       # k1
        yield _case(1, [c])

    order = [BY_ADVANCE[a] for a in sorted(BY_ADVANCE)]     # k2
    for a in order:
        for b in order:
            yield _case(2, [a, b])

    for s in CAPTIONS:                                      # k3
        yield _case(3, s[:STR_CAP - 1])

    for n in range(1, STR_CAP):                             # k4
        yield _case(4, [PAD] * n)

    for c in range(0x01, FIRST):                            # k5
        yield _case(5, [c])

    for c in range(LAST + 1, 0x80):                         # k6
        yield _case(6, [c])

    for c in range(0x80, 0x100):                            # k7
        if c not in RELOC_TAINTED:
            yield _case(7, [c])

    for data in MIXED:                                      # k8
        yield _case(8, data)


# The alphabet the random fill draws from: mostly printable, because that is
# what the game measures, with a tail of out-of-table bytes so the fuzz can
# still stumble into the cbw path.
_ALPHABET = list(range(FIRST, LAST + 1)) * 4 + [
    c for c in range(0x01, 0x100)
    if not (FIRST <= c <= LAST) and c not in RELOC_TAINTED
]


def cases(rng, n):
    seen = set()
    emitted = 0
    for case in _fixed():
        key = tuple(case["str_buf"])
        if key in seen:
            continue
        seen.add(key)
        emitted += 1
        yield case
    while emitted < n:                                      # k9
        length = rng.randint(1, STR_CAP - 1)
        data = [rng.choice(_ALPHABET) for _ in range(length)]
        case = _case(9, data)
        key = tuple(case["str_buf"])
        if key in seen:
            continue
        seen.add(key)
        emitted += 1
        yield case


def apply(mem, case):
    # `kind` is a passthrough label; `str_ptr` is the call argument. Neither
    # is poked. Guards go in every case so "untouched" is observable.
    mem.set("c600", case["c600"])
    mem.set("str_buf", case["str_buf"])
    mem.set("c62a", case["c62a"])


def normalize(case):
    """Keep a shrunk case inside the domain: 40 bytes, terminated, guarded.

    Without this, shrink can drop the NUL and the routine runs off the end of
    the declared buffer into whatever DGROUP happens to hold — a divergence
    that is a property of the candidate, not of the routine.
    """
    buf = [int(b) & 0xFF for b in case.get("str_buf", [])][:STR_CAP]
    buf += [PAD] * (STR_CAP - len(buf))
    if 0 not in buf:
        buf[STR_CAP - 1] = 0
    case["str_buf"] = buf
    case["str_ptr"] = STR_BASE
    case["c600"] = GUARD_LO
    case["c62a"] = GUARD_HI
    case["kind"] = int(case.get("kind", 9))
    return case


def setup(mem):
    """Record the scratch layout in the fixture header, as clip_blit_rect
    does — the pointer column means nothing without it."""
    return {
        "str_base": STR_BASE,
        "str_cap": STR_CAP,
        "pad": PAD,
        "guard_lo": {"addr": GUARD_LO_ADDR, "value": GUARD_LO},
        "guard_hi": {"addr": GUARD_HI_ADDR, "value": GUARD_HI},
        "table_first": FIRST,
        "table_last": LAST,
        "reloc_tainted": list(RELOC_TAINTED),
    }
