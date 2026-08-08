"""Case generator for `pool_bookkeeping_a` (`FUN_2a21_9b40`).

Pool 1's release half. Eleven instructions, three blocks, one word of
argument, one DGROUP word touched:

    > 2a21:9b40  push bp
      2a21:9b41  mov bp, sp
      2a21:9b43  mov dx, word ptr [bp + 6]      # n
      2a21:9b46  or dx, dx
      2a21:9b48  jne 0x9b50
    > 2a21:9b4a  mov word ptr [0xa31e], dx      # n == 0: reset to 0
      2a21:9b4e  pop bp
      2a21:9b4f  retf
    > 2a21:9b50  sub word ptr [0xa31e], dx      # n != 0: pop n frames
      2a21:9b54  pop bp
      2a21:9b55  retf

so, in one line, `depth = 0 if n == 0 else (depth - n) mod 2**16`. Far
cdecl (`retf`, first argument at `[bp+6]`); no return value — AX is whatever
`sub` left, and nothing reads it, so `ret` is not declared.

## What `DS:0xa31e` is, and why the range 0..60 is the whole domain

It is not "a pool counter" by inference; the sibling routines say what it
indexes. `heap_pool_alloc` (`FUN_2a21_99d2`) selects on its `mode`
argument, and mode 1 is this word's arm (`2a21:9a0c`):

    bx = a31e * 2
    si += [bx-0x4814]                 # = word[0xB7EC + 2*a31e]
    [bx-0x4812] = [bx-0x4814] + size  # = mark[a31e + 1]
    a31e++

`bx - 0x4814` with a small `bx` is `0xB7EC + bx` in 16-bit arithmetic, so
`a31e` is an index into a word table based at `DS:0xB7EC` holding
allocation watermarks, pushed one per mode-1 allocation.

Mode 2's arm (`2a21:9a28`) indexes **the same table** through `DS:0xa7d8`
and *decrements* it, and the heap initialiser `FUN_2a21_9940` sets
`a31e = 0`, `b7ec = 0`, `a7d8 = 0x3c` (60), `a0fe = b864 = 0xfde8`. Since
`0xB7EC + 2*60 == 0xB864`, the two pools are the two ends of one 61-word
table: pool 1 grows up from index 0, pool 2 grows down from index 60, and
`FUN_2a21_9b96` returns `mark[a7d8] - mark[a31e]`, i.e. the gap still free
between them. Nothing in the image bounds-checks either index, so **0..=60
is the legal range of `a31e`** and the sweep covers all 61 of them rather
than sampling.

`pool_bookkeeping_a` is pool 1's `free`; `pool_bookkeeping_b`
(`FUN_2a21_9b56`) is pool 2's, and it is a *different shape* — it adds
rather than subtracts, resets to `0x3c` rather than 0, and maintains
`DS:0xb864`. Two near-identical names, opposite arithmetic; see "what this
would catch".

## The callers, decoded from the bytes

All 19 direct call sites (`9A 40 9B 21 1A`, i.e. `lcall 0x1a21,0x9b40`,
scanned across the load image, not taken from a call graph) push one word:

| n | sites |
|---|---|
| 1 | `1001:4c3a`, `1001:4d4a`, `1dcb:3901`, `1dcb:394a`, `1dcb:3c49`, `1dcb:8a7a`, `1dcb:a61f`, `2a21:11de`, `2a21:15de`, `2a21:2299`, `2a21:2a8e`, `3925:0baa`, `3925:2a78`, `3925:2c1e` |
| 2 | `2a21:b282` |
| 3 | `2a21:8c67` |
| 6 | `2a21:b69e`, `2a21:b9ad` |
| computed | `3925:2e51` |

The computed one is the tail of `shop_entry_car_animation`
(`FUN_3925_2b26`) and is worth spelling out, because it is the only site
whose argument is not a literal:

    3925:2e46  mov ax, word ptr [0xad24]
    3925:2e49  sar ax, 1
    3925:2e4b  not ax
    3925:2e4d  add ax, 3
    3925:2e50  push ax

`~v + 3 == 2 - v`, so `n = 2 - (ad24 >> 1)` with an *arithmetic* shift.
`DS:0xad24` is the 8-pixel plane-alignment mask that `video_mode_init`
(`FUN_2a21_19f0`) sets to `0xfff8` on the EGA path, so `ad24 >> 1` is
`-4` and this site pushes **6** — the same value as the two `2a21:b6..`
sites. A narrower or wider mask would move it (`0xffff -> 3`,
`0xfff0 -> 10`); no mask value the image installs makes it 0 or negative.

**So no direct call site passes 0, and none passes a negative n.** The
reset arm at `2a21:9b4a` is one of the routine's three blocks and is not
reached by any of the 19; it is either entered through a path this scan
cannot see (an indirect call) or is dead in this image. It is swept anyway
— a block of the binary with no fixture behind it is a block a port is
free to get wrong — but the docstring should not pretend it was witnessed,
and this one was not.

## What is swept, and why those values

`n` is ignored: the case list is a fact about the function, not a draw
(the `career_eligibility` / `set_target_speed` precedent). `rng` is never
touched, so the fixture is seed-independent and B2 holds trivially.

1. **The complete legal domain, exhaustively:** every `depth` in `0..=60`
   (the full span between pool 1's floor and pool 2's ceiling, established
   above from `FUN_2a21_9940` and the two `heap_pool_alloc` arms) crossed
   with every `n` in `0..=61` — every pop count that is legal at some
   depth, plus one past the top of the table. 61 x 62 = 3,782 cases.
   Exhaustive rather than curated because the interesting boundary is
   `n == depth` and `n == depth + 1`, which sits at a different integer for
   each of the 61 depths; a curated list would have to re-derive the
   function inside its own generator.

2. **The residues an underflow leaves behind.** `sub` does not saturate,
   so popping past the floor puts a huge value in `a31e`, and the next
   call sees *that* as its input — a state the game can genuinely reach and
   then call this routine on again. Depths `0xFFFF`, `0xFFFA`, `0x8000`
   and `0x7FFF` (the sign boundary, which matters because a port holding
   the depth in `i16` diverges there and only there) are crossed with the
   boundary pops.

3. **Boundary and out-of-domain `n`:** `0`, `1`, `0x3D`, `0x7FFF`,
   `0x8000`, `0x8001`, `0xFFFA`, `0xFFFF`. The negative-looking ones are
   not witnessed at any call site — see above — and are swept for the wrap,
   not because the game produces them. `0xFFFF` is the one that makes the
   16-bit-ness visible from the other side: it *raises* the depth by one.

Nothing is deliberately left unswept.

## The sentinels, and what this fixture would catch

`pool1_depth` is in both `in` and `out` because the routine reads and
writes it; the seeded value is what makes the reset arm observable at all.
`n == 0` writing 0 is indistinguishable from `n == 0` writing nothing
unless the depth was nonzero first, which is why the exhaustive cross
pairs `n == 0` with all 60 nonzero legal depths rather than with 0 alone.

Two more words are seeded with values nothing produces and declared in
both `in` and `out`, so the fixture records them going in and coming back
untouched:

* **`pool2_depth` (`DS:0xa7d8`, sentinel `0x5AA5`)** — pool 2's index, the
  word `pool_bookkeeping_b` maintains. The two routines sit 22 bytes apart,
  have adjacent names, take the same one-word argument and both special-case
  zero; `b` *adds* `n`, resets to `0x3c` rather than 0, and also writes
  `DS:0xb864`. A port that wires `a` to the wrong pool, or that implements
  one of the pair by copying the other, writes this word. Every row says it
  did not.
* **`pool_mark0` (`DS:0xb7ec`, sentinel `0xA55A`)** — the watermark table's
  first entry. Popping frames does not erase them: `2a21:9b40..9b55` writes
  exactly one word and it is not this one. A port that "tidies up" the
  popped marks on release fails here rather than in a later allocation that
  silently gets a wrong base offset.

Concretely, the wrong ports this discriminates against — each of them a
thing a reader of the C-shaped decompilation would plausibly write. All
3,851 emitted rows were replayed against an independent Python transcription
of the two lines above and against four defective variants of it; the counts
are measured, not asserted (NOTES.md has the script and the command):

| model | rows disagreeing |
|---|---|
| `0 if n == 0 else (depth - n) & 0xffff` | **0 / 3851** |
| `depth -= n` — the zero test dropped | 64 / 3851 |
| `depth.saturating_sub(n)` / `if n > depth { depth = 0 }` | 1924 / 3851 |
| signed depth clamped at 0 | 1918 / 3851 |
| `u8` depth | 1940 / 3851 |

The 64 is the one that matters. A port written from the call sites alone
sees only `n` in 1..6 and writes `depth -= n`; it agrees with the binary on
3,787 of these rows and is wrong on exactly the 64 where `n == 0` and the
depth was nonzero going in — which is why those 64 rows only exist because
the depth is *seeded* rather than left at whatever the previous case left.
The other three variants are caught broadly, by the 1,924 underflow rows.

What this does **not** discriminate against is any port that gets the two
lines right — this is eleven instructions with no arithmetic subtler than a
16-bit subtract, and a correct one-liner passes all 3,851 rows on the first
try. The value here is not depth of behaviour; it is that 14 callers depend
on this word and nothing until now pinned what it holds afterwards.

## Coverage

`cov` reports **3/3 blocks, 11/11 instructions** — see NOTES.md for the
run. All three blocks are reached by construction: the entry block by every
case, `9b4a` by every `n == 0` case, `9b50` by every other. That is not a
credit. The routine has one two-way branch and the sweep would have to be
built out of a single value of `n` to miss an arm; a 3/3 here means the
sweep was not degenerate, nothing more. The evidence for this fixture is in
the section above it.
"""

# --- the legal domain, straight out of FUN_2a21_9940 and FUN_2a21_99d2 -----
#
# a31e = 0 at init; heap_pool_alloc mode 1 increments it; pool 2's index
# (a7d8) starts at 0x3c and grows down through the same word table based at
# DS:0xB7EC. 0xB7EC + 2*0x3c == 0xB864, the word FUN_2a21_9940 also
# initialises — so index 60 is where the two pools meet.
POOL_TOP = 0x3C                     # 60

DEPTHS = tuple(range(POOL_TOP + 1))          # 0..=60, every legal depth
POPS = tuple(range(POOL_TOP + 2))            # 0..=61, one past the top

# The residues a previous underflow leaves in a31e, which the next call
# reads as its input. 0x7fff/0x8000 straddle the sign boundary: the only
# place an i16 depth and a u16 depth can be told apart.
WRAP_DEPTHS = (0x7FFF, 0x8000, 0xFFFA, 0xFFFF)

# Boundary pops. 0 and 1 are the two arms; 0x3d is one past the table; the
# rest are the 16-bit edges. 0xfffa/0xffff are negative words — no call site
# produces one, they are here for the wrap.
WRAP_POPS = (0, 1, 0x3D, 0x7FFF, 0x8000, 0x8001, 0xFFFA, 0xFFFF)

# Legal depths worth crossing with the out-of-domain pops: empty, one deep,
# the two literals the callers actually push (1, 2, 3, 6 -> 2 and 6 stand in
# for the pair), and full.
CALLER_DEPTHS = (0, 1, 2, 6, POOL_TOP)

# Pops the callers really push, for the wrap depths.
CALLER_POPS = (1, 2, 3, 6)

# Values no pool state produces, parked in the two words the routine must
# leave alone. See the docstring: pool 2's index is the a/b confusion, the
# watermark base is the "tidy up on free" one.
POOL2_SENTINEL = 0x5AA5
MARK0_SENTINEL = 0xA55A


def setup(mem):
    """No per-run constants. The pool geometry goes into the fixture header
    so a port reads the 0..60 bound and the two sentinels from the fixture
    instead of re-deriving them from the disassembly."""
    return {
        "pool_top": POOL_TOP,
        "marks_base": 0xB7EC,
        "pool2_sentinel": POOL2_SENTINEL,
        "mark0_sentinel": MARK0_SENTINEL,
    }


def _case(depth, pop):
    return {
        "n": pop,                    # the stack argument at [bp+6]
        "pool1_depth": depth,        # DS:0xa31e, read and written
        "pool2_depth": POOL2_SENTINEL,
        "pool_mark0": MARK0_SENTINEL,
    }


def cases(rng, n):
    """3,851 cases: the complete legal domain plus the 16-bit boundary.

    `n` is ignored and `rng` is never drawn from — the case list is a
    property of the function (its whole legal input space), not a sample, so
    truncating it would silently drop the reset arm and the underflow rows.
    The fixture is therefore identical for every seed.
    """
    seen = set()

    def emit(depth, pop):
        key = (depth, pop)
        if key in seen:
            return None
        seen.add(key)
        return _case(depth, pop)

    # 1. the complete legal domain: 61 depths x 62 pops
    for depth in DEPTHS:
        for pop in POPS:
            c = emit(depth, pop)
            if c is not None:
                yield c

    # 2. out-of-domain pops at the depths the callers really reach
    for depth in CALLER_DEPTHS:
        for pop in WRAP_POPS:
            c = emit(depth, pop)
            if c is not None:
                yield c

    # 3. the residues an underflow leaves, called on again
    for depth in WRAP_DEPTHS:
        for pop in WRAP_POPS + CALLER_POPS:
            c = emit(depth, pop)
            if c is not None:
                yield c


def normalize(case):
    """Keep a shrunk case legal. Both sentinels are fixtures of the setup,
    not inputs to vary: letting `shrink` walk them turns "the routine left
    this word alone" into "the routine left some other word alone", which is
    a different and much weaker claim. `n` and `pool1_depth` are free —
    every 16-bit pair is a question the binary answers without faulting
    (there is no division, no memory indirection, no loop).
    """
    case["pool2_depth"] = POOL2_SENTINEL
    case["pool_mark0"] = MARK0_SENTINEL
    case["n"] &= 0xFFFF
    case["pool1_depth"] &= 0xFFFF
    return case
