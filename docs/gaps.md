# Known gaps and unverified assumptions

binoracle's commands print their own blind spots — `cov` lists the blocks a
sweep never entered, `probe` lists the addresses a function touched that
nothing declared, `map` reports the fraction of the image no known function
claims. B8 says a shortfall gets counted and reported, never dropped into a
denominator.

This document applies that discipline to the tool itself.

Two categories, and the second is the dangerous one:

* **Capability gaps** — things binoracle cannot do. Known, bounded, and
  mostly uninteresting: you find out immediately, because it raises.
* **Unverified assumptions** — things binoracle behaves as though it knows,
  which nobody has actually checked. These do not raise. They are how a
  differential tester ends up recording confident wrong answers, which is
  the exact failure it exists to prevent.

Every entry says what would close it, in a form that can come back false.
Closed entries stay, with what actually landed and — where it differs — what
the entry got wrong about itself. An unbroken record of correct predictions
would mean the register was written after the fact.

---

## Correctness defects found and closed

### D1 — Direct far calls were invisible, so the call graph had no cross-segment edges — ✅ closed (2026-08-07)

`atlas` matched capstone's *rendered text* for a far branch against
`0x1dcb:0x4322`. Capstone writes `0x1dcb, 0x4322`. The pattern therefore
matched nothing, ever, and every direct far call fell through to the
"cannot follow this" branch.

In a large-model DOS program **every** inter-segment call is a direct far
call, so on SR2 the consequences were total: 614 call edges, none of them
crossing a segment; 2,781 sites reported as unfollowable indirection when
most were plain direct calls; and gap mining — which attributes a found
function to the segment of its nearest *seeded* neighbour — filing an entire
undiscovered segment under the wrong chunk. A 10.9 KB sound driver was
reported as part of a race screen.

Nothing raised. The tool reported a coverage percentage and a chunk table
that were simply wrong, which is the exact failure mode this register exists
to catch, and it survived several rounds of me reading its output.

**What closed it:** read the target from capstone's structured operands — a
`ptr16:16` branch carries two immediates, segment first — never from the
rendering. Plus address canonicalisation: a real-mode address has many
`segment:offset` spellings (SR2 reaches its main code segment as both `0`
and `1`), so the same function found two ways became two functions in two
chunks. One spelling per linear address now, seeds registered first so a
project's own notation stays authoritative.

**Effect on SR2:** call edges 614 → 2,127, of which **903 cross a segment**;
reported indirection 2,781 → 543; functions 802 → 854; and the chunk table
gained the sound driver as its own chunk instead of 100 functions
misattributed to the drive-in race.

**Lesson, now B10:** parse structure, never rendering. A disassembler's text
output is a rendering choice that can differ by version, mode and vendor; the
operand list is the data. Where text must be parsed, the parse needs a test
that would fail if the rendering changed.

---

## Capability gaps

### G-fixture — One fixture cannot span several functions — ✅ closed by decision (2026-08-07)

`check_projection.py` swept four projectors into a *single* Rust table with
a function-name column, because they are the same shape at four addresses.
binoracle models one `[fn.*]` per function and emits one const per function,
so migrating that script reproduced every value (verified: all 1,920 rows
identical, keyed by input) but not the committed table's *shape*.

The proposed fix was an `[emit.group]` naming several functions to render as
one table with a discriminator column. **We did not build it, and should
not.** The thing being preserved was a `&str` column that the consuming test
`match`ed on — a type the compiler cannot check, standing between real
values and the tool that produces them. Four typed tables and a dispatch
closure are better Rust than one stringly-typed table, so the packaging
changed on the consumer's side and the tool stayed as it was.

The general rule this leaves: when a fixture's *shape* is the only thing
blocking a migration, look hard at whether that shape was good before
teaching the emitter to reproduce it. Reopen this if a case turns up where
the grouping is genuinely in the data rather than in one test's convenience.

### G-ax — The return value has no declared signedness — ✅ closed (2026-08-07)

`out = ["ax"]` recorded the raw unsigned word. Every consumer re-applied a
sign conversion by hand, which is precisely the trap declared signedness
closed for *state* (`i16` reads sign-extend). The projectors return signed
screen coordinates; the crawl curve does not.

It had started to cost something measurable: sr2pc's shim carried an `ax()`
helper whose only job was to fold the port's `i16` back through `u16` before
answering, so that a projector aimed left of screen was not reported as a
divergence at every negative X. That is the tool's conversion, written out
by hand, in a consumer.

**Closed by `out = ["ax:i16"]`.** The column keeps its plain name; the view
is applied where the accumulator is read. An undeclared `ax` still means the
raw unsigned register, so nothing already emitted moves — verified against
sr2pc's committed `CRAWL_CURVE`, which is byte-identical after the change.
A float return (`ret = "f32"/"f64"`) passes through untouched: it is decoded
off the x87 stack by the ABI and is not an accumulator at all.

Only `ax` takes a type in `out`. Every other column is a declared variable
that already carries its own view, and allowing a second spelling would let
the two disagree silently.

### G-esseg — Operands under a segment override were attributed to DGROUP — ✅ closed (2026-08-07)

`probe` and the atlas read a direct memory operand's displacement and filed
it as a DGROUP offset. A displacement is only half an address: which segment
it indexes is the segment register, and `es:[0x4e6a]` is not DGROUP's
`0x4e6a`. `probe`'s own docstring justified the shortcut — "segment
overrides other than CS resolve to DGROUP, which is exactly right for this
ABI (DS == ES == SS)" — which is true of the *default* state and false the
moment a routine reloads a segment register on purpose.

SR2's `author_mode8_strip` (`FUN_1dcb_33ac`) does exactly that: it points ES
at the far course segment and writes 370 words through it. The map credited
it with **29** DGROUP globals — `p_author_mode8_strip_rw1` at `ds:4e90` and
friends — at addresses that exist in DGROUP and mean something else there.
Naming them was worse than missing them, which is B9's concern reached by a
different route.

**Closed by resolving only DS-relative operands, and counting the rest.**
An operand under an override we cannot resolve increments a per-function
`foreign_slots` and is reported in the map's blind-spot row, never named
(B8). Doing it properly — following what was loaded into ES and resolving
against a declared `[region.*]` — is dataflow the walk does not do, and
guessing is what caused this.

Measured before changing anything, because excluding operands trades a
false-positive problem for a false-negative one: across SR2, **113 `es:` and
23 `ss:` operands against 9,336 plain ones**, in 26 functions of 854 — and
**23 of those 26 load ES themselves**, so the override really is pointing
elsewhere. Afterwards the map holds 1,139 globals instead of 1,198, and
`author_mode8_strip` is credited with `ds:870e`–`ds:8710`: the two words it
loads into ES, and nothing else.

### G1 — There is one address model, and it is 16-bit segmented — ✅ closed

`Layout` (`target.py`) is built entirely from x86-16 real-mode facts:
`ghidra_base` in paragraphs, a mandatory `dgroup`, a `sentinel` that is a
*segment*, and a `stack_seg` carrying the small-model near-pointer warning.
`Target.lin()` is `(gseg - ghidra_base) * 16 + off`.

A flat 32-bit target has none of these. There is no representation for one.

**Cost:** blocks every non-segmented target.

**What survives:** the naming layer (B4) needs no change. `state.py` already
accepts `lin:0x…` absolute locations alongside `ds:0x…`, so a flat target
declares state with the escape hatch as its *primary* form. That was not
designed for this and works anyway.

**Closed by** `Layout.flat`. The landing was smaller than expected and the
reason is worth recording: a flat target declares `ghidra_base = 0` and
`gseg = 0`, which makes `Target.lin()` — `(gseg - ghidra_base) * 16 + off` —
the *identity*, so the segment arithmetic degenerates rather than being
bypassed. One code path, exercised by both models, instead of a second one
only the newer target runs. `ds:` raises on a flat target, segmented
`[target.layout]` keys are rejected rather than ignored, and the sr2pc
goldens still reproduce byte-identically.

### G2 — A loaded binary is one lump of bytes at linear 0 — ✅ closed

`loaders.load()` returns `bytes`. `Target.__init__` rejects anything larger
than `mem_size` and the backend does `mem_write(0, target.lm)`.

That cannot express an image whose pieces load at separate addresses, and
every modern container has them. Measured on a real one (see Evidence): three
objects at `0x10000` / `0xf0000` / `0x100000`, one of which is 424 KB in
memory but 151 KB on disk — the rest is a zero-fill tail the loader must
conjure — plus a 238 KB relocation table that has to be applied before any of
it is executable.

Related, and already documented at `loaders/mz.py`: **MZ relocations are not
applied either.** The sr2pc convention makes that sufficient, but it is a
convention, not a general property. The symptom if a target violates it is a
fault at a nonsense CS:IP.

**Cost:** blocks LE, PE, ELF — everything except MZ and `flat`.

**Closed by** `loaders.Image` / `Segment` and `loaders/le.py`.

**The part of this entry that was wrong.** G2 claimed the memory model had to
change too. It did not. Linear addresses are absolute, so for a flat target
the linear address *is* the address space — `Target` still materializes one
contiguous byte image indexed by linear address, and `cov`, `probe` and
`atlas` needed nothing but their disassembly mode. The gap was in expressing
*placement*, not in representing memory.

Validated both ways: `tests/test_le.py` builds a container hand-crafted to
trip the three things that make LE parsers subtly wrong (a big-endian 24-bit
page number in a little-endian file, an object whose `vsize` exceeds its
stored pages, and fixups whose source offset is negative or straddles a page
boundary), and the same tests run against a real DOS/4GW binary when
`$CARMA_ROOT` is set — 3 objects, 27717 fixups applied, none unapplied,
entry landing on the Watcom C runtime startup. MZ relocations are still not
applied; that part of this entry stands.

### G3 — One ABI family, and the per-function `call` field is partly a lie — ✅ closed

`Config.abi()` returns `abi.make("near-cdecl")` unconditionally. The comment
says why — `cdecl16` handles near and far internally, so a single instance
covers every function in a v1 config — and it is honest about the debt:
*"Revisit when a second family lands."*

The consequence is that `[fn.x] call = …` selects near vs far *within*
cdecl16 and cannot select anything else. A config cannot mix conventions.

**Cost:** blocks register-based conventions (Watcom `__watcall`), pascal,
stdcall, and any target that mixes.

**Closed by** `Config.abi(fn)`. `backends.make()` now takes the function, and
`abi.make()` serves four conventions across two families. A config with two
functions under two different families sweeps correctly
(`tests/test_backend32.py`). What this does *not* fix is U3: resolving the
declared convention correctly is not the same as the declaration being
true.

### G4 — Every value in the system is an integer — ✅ closed

This is the deepest one, because it is not confined to a module.

* `state.py`'s type grammar is `^([ui])(8|16|32)((\[\d+\])*)$` — no `f32`,
  no `f64`, no 64-bit anything. `read`/`write` are `int.from_bytes` /
  `to_bytes` end to end.
* `Abi.call()` is typed `-> int` and returns AX. There is no `ret` field on
  `FnCfg`: a function's return value is always an integer register.
* `emit.rust`'s `rust_elem` is an integer type by construction.
* `fixture.py`, `diff.py` and `shrink.py` all compare with `==`, which is
  the right comparison for integers and an open question for floats (see
  **U4**).

Nothing here is wrong. It reflects every target the tool has ever swept.

**Cost:** blocks any function that takes, returns, or mutates floating-point
state — which on a 3D or physics target is most of the interesting ones.

**Closed by** float support through every layer named above, plus one the
entry missed: **float *arguments***. `FUN_000a2a46` in Carmageddon — Watcom's
rounding helper — takes its argument in ST(0) and returns there too, so a
tool that can read float state and decode float returns still cannot call it.
Declared `argtypes = ["f64"]`, never inferred from the value, because a
generator that happens to yield `1` for a float argument would otherwise
switch conventions mid-sweep.

Exactness is the whole point and every layer preserves bit patterns:

* `state.py` reads and writes with `struct`, no decimal step;
* the ABI decodes an x87 return by making the target execute the `fstp` a
  compiler would — Unicorn's `ST0` register reads back as a bare mantissa
  with no exponent, so it cannot be reconstructed from registers at all;
* fixtures carry finite floats as JSON numbers (shortest-round-trip repr is
  exact under IEEE 754) and non-finite ones as `"nan"`/`"inf"`/`"-inf"`,
  because `json` writes bare `NaN`/`Infinity` that a port's shim will refuse
  to parse;
* the Rust emitter writes `f64::from_bits(0x…)`, never decimal.

`trunc(-0.5) == -0.0` on the real routine, 400/400 cases — the single value
that proves the chain is exact rather than approximately right, since signed
zero survives only if argument, x87 stack, return decode and fixture all keep
bit patterns.

Two things this did *not* close: 64-bit integer returns (`ret` decodes
EAX only, so an `i64` return in EDX:EAX is unhandled), and float arguments
beyond the first, whose x87 ordering is implemented but unverified — flagged
at the line that would be wrong.

### G5 — Snapshot/reset copies all of memory

`snapshot()` reads `mem_size` bytes into a Python `bytes`; `reset()` writes
them back. At the 1 MB of a real-mode target this is fast enough to have been
the headline M1 win (three orders of magnitude over fresh-emulator-per-case).

It is linear in mapped memory, so it stops being free the moment a target
maps a heap.

**Cost:** none today. A latent performance cliff, not a correctness problem.

**Closed when:** reset is driven by the segment list, and — only if measured
numbers demand it — by dirty pages via the existing `UC_HOOK_MEM_WRITE` path.
Measure before building that.

### G9 — The atlas records addresses that are not functions — 🟡 partly closed

Two of SR2's 845 discovered "functions" are artefacts of the discovery walk,
and they cannot leave rung 0 because there is nothing to name:

* `FUN_1001_3f38` — disassembling here lands mid-instruction and resyncs into
  `alloc_part_node` at `1001:3f28`. A segment-wide near-call scan finds **zero**
  callers, where every real routine in the same sweep found at least one. It is
  five bytes of another instruction's tail.
* `FUN_1001_fff0` — the address aliases into another segment. The bytes are
  `1dcb:2350`, 0xce into `narrows`, and disassembling both yields the same 44
  instructions. The same code reached through a different segment register.

Both are recorded in sr2pc's symbol registry as non-routines, which is honest
but does not help: the registry's name scrape requires a backticked
`snake_case` name, so "not a routine" is correctly not a name, and the two sit
at rung 0 permanently. A ladder that cannot reach zero because two of its
entries are not functions is measuring the tool, not the binary.

**Closure criterion.** `discover` drops a candidate when *either* holds, and
counts what it dropped rather than silently shrinking the denominator (B8):
its entry point lies strictly inside an already-discovered function's extent
and it has no callers; or its linear address is already claimed by a function
in a different segment. Neither test is expensive — the extents and the
claimed-byte intervals are computed already, for the byte accounting.

Related and already closed: the six phantom functions at offsets past 0xFFFF,
where capstone's unwrapped near-call target produced a duplicate of a real
routine at `imm & 0xFFFF`. Same family — the discovery walk trusting an
address it should have checked — and the fix there was three characters.


**Closed for two of the three shapes (2026-08-08).** `discover` now drops a
candidate whose entry lies strictly inside an already-discovered function in
the same segment *with no callers*, and one whose linear entry is already
claimed by another function's entry. Both halves of the first test are
required: a real routine can begin inside another's byte range — this binary
has jump islands and shared epilogues — so overlap alone is not evidence.
Drops are printed with the reason, never subtracted silently (B8). On SR2 it
strikes `FUN_1001_3f38` and `FUN_44b0_02ba`.

Separately, and this one was self-inflicted: seeding is format-agnostic, so
*writing down that an address is not a function is what keeps it in the atlas*.
The registry's existing convention — a name column of `*(alias)*` or
`*(not a routine)*` — is now read as a denylist by `_load_seeds`. Without that,
the honest thing to write and the useful thing to write were opposites.

**Still open: `FUN_1001_fff0`.** The bytes are `1dcb:2350`, 0xce inside
`narrows`; the "entry" is `mov ds, ax` with no prologue, reading `[bp-6]` and
leaving through an epilogue for a frame it never built. Neither rule reaches
it. Not the claim rule, because no function's *entry* sits at that linear
address — it is mid-`narrows`. And not the no-callers rule, because it **has**
two: `video_options_menu` (`1001:00c0`) and `sound_options_menu` (`1001:01ea`).

That is the interesting part rather than an inconvenience. Both callers sit at
the very bottom of segment 1001 and the target is at the very top, so the
displacement is a backward one that wrapped — the same arithmetic that produced
the six phantom functions, arriving at a *valid* offset this time. Whether the
CPU really goes there (16-bit IP does wrap, so it might) or the two callers
have a mis-decoded instruction is the question, and it is a question about
those two routines rather than about this address. Answering it needs their
disassembly read at the call site, not another rule here.

One artefact in 471 port-surface functions, documented with its evidence, is
where this stops. A rule invented to make it disappear would be the kind that
deletes a real function later.

### G10 — A caller list is only as complete as the discovery walk — ✅ closed for tables (2026-08-08)

`Function.callers` counts the calls the worklist *reached*. It stops at an
indirect branch, so every call site in a block behind a jump table is invisible,
and the routine it calls reads as having fewer callers than it has — sometimes
zero.

Found 2026-08-08, by a triage agent that had been handed a dossier saying
`FUN_3925_1bba` has no callers. It is called twice, at `3925:2571` and
`3925:265e`, both inside blocks reachable only through the unfollowed jump table
at `3925:26fd`. The registry description was right and the caller table was
wrong — the reverse of the six cases that same batch found going the other way.

Two things follow, and the second is the expensive one.

**"0 callers" does not mean dead.** `cov.discover` already counts and names its
unresolved branches, and `disas` prints "blocks behind them are NOT listed" for
exactly this reason; the atlas's caller lists carry no such warning even though
they are built from the same walk. Anything that reads a zero here as evidence
of dead code is reading a limit of the walk as a fact about the binary.

**Ordering work by caller count inherits the bias.** The rung-1 triage sorted 243
functions most-depended-upon first, which is the right heuristic and was silently
computed from an undercount. Nothing was mis-triaged — every verdict came from a
listing — but the *order* was wrong wherever a function's callers hide behind a
table, and a batch that had stopped early would have stopped in the wrong place.

Closing this means following resolved indirect targets when building the graph
— the resolver already exists for indirect *calls*; jump tables are the missing
half.

**Half done, 2026-08-08.** The cheap half is in: both caller-ordered tables in
`binoracle map` now carry a note saying the count is *direct* callers only and
that a zero means "no direct caller found", never "dead".

Doing it also surfaced a sharper edge than the ordering. `_drop_non_functions`
does not merely *report* a zero-caller count, it **acts** on one: a discovered
address that starts inside another function's span and has no caller is
removed from the atlas entirely. A real routine reached only through a jump
table, which also happens to begin inside another's byte range, would be
dropped silently. Nothing is known to have been lost that way — which is not
the same as nothing having been. The drop reason now names which half fired.
The wording is a mitigation; following the tables is the fix.

**Closed for the `cs`-relative Borland switch, 2026-08-08.** `cov.discover`
now resolves `jmp word ptr cs:[reg + disp]`: it reads the bound from the
nearest preceding `cmp reg, imm` *by address* — the compare sits in the block
above the scale, so a per-block window misses it, which is how the first
version failed — and reads `bound + 1` words from the code segment.

Three things keep it from inventing edges. The shape is checked from
capstone's operand list rather than the rendered text (B10): a `cs` override,
a base register, no index, a positive displacement. Entry counts outside
`1..=256` are refused. And **every** target must decode, with a table that
yields even one that does not rejected whole rather than trusted in part.
Where it resolves, it says how many entries and what the bound was; where it
declines, it says which check failed, so a reader can tell a missing feature
from a wrong answer.

What it bought immediately: `gas_station_screen` (`3925:2104`) went from 10
blocks and 247 instructions to **82 and 527** — the pump arm, which
`sr2pc/docs/needs-you.md` had recorded as unreadable, including the fuel add
at `3925:23e4` and the bankroll arithmetic behind it.

Still open: register-indirect jumps with no table (`jmp bx`), tables reached
through `ds` rather than `cs`, and **the caller lists themselves**.

### Closed for caller lists too, 2026-08-08 — after one honest failure

`atlas.discover` now follows the same tables, and the containment test that
made the first attempt destructive was the real bug rather than the walk.

`_drop_non_functions` tested "is this entry inside another function" against
`(fn.lo, fn.hi)`, the **bounding box** of everything the walk reached. Follow a
switch and the arms sit anywhere in the segment, so the box swallows every
routine lying between them. The test now runs against `Function.claimed` — the
merged intervals of the bytes instructions actually occupy — so a gap between
two arms is no longer *inside* anything.

The numbers, with the tables followed: **847 functions and zero drops**, up
from 842 with 38 dropped on the first attempt, and image coverage 76% -> 78%.
`FUN_3925_1bba`, this gap's own worked example, carries `gas_station_screen`.
`save_game_screen`, `part_fits_car` and `car_condition_report` — the named
casualties of the first try — are all present.

Zero-caller functions rose from 97 to 121, which is not a regression: the
population grew and the walk now reaches code it never saw. Those counts still
mean "no direct caller found" and the printed note still says so.

Still open at that point: register-indirect jumps with no table (`jmp bx`),
and tables reached through `ds` rather than `cs`. Both are settled below.

### The 78% was partly invented — 2026-08-08

Two changes on the same day, one a fix and one a retraction, and the second is
the one worth reading.

**The fix.** A displacement's *sign* is a rendering. A 16-bit effective address
is computed modulo 2^16, so capstone's `jmp word ptr cs:[bx - 0x77e4]` is the
table at `0x881c` and nothing about it is negative. Five SR2 sites were being
declined as "non-positive displacement"; the operand is now masked before use
and the resolver went from 9 tables to 15. This is B10 again: the text said
minus, the operand said `0x881c`.

**The retraction.** Those six extra tables were then checked one by one, which
the previous nine never had been, and most of them are not tables at all.
`1001:51dc`'s "entries" include `0x8b55` — the byte pair `55 8b`, which is
`push bp ; mov bp, sp`, a function prologue. The resolver was reading **code
as offsets**, and the gate that should have caught it — *every entry must
decode* — is very nearly no test at all, because almost any 16-bit value is a
valid x86 instruction somewhere. It had been passing them since the day it was
written.

What separates a real table from a false one is not decodability but
**distance**, because an arm has to be a basic block of the function that owns
the switch. Every SR2 table whose entries are visibly arms keeps them within
`0x34a` of the table; every false one overshoots by an order of magnitude —
`0x9399`, `0xbd20`. The gate is now `_TABLE_REACH = 0x1000`, three times the
largest real arm and a seventh of the smallest false one, and the refusal
names the offending entry so a wrong threshold is visible rather than silent.

The cost of admitting it, honestly stated:

| | before | after |
|---|---|---|
| tables resolved | 9 (6 of them false) | 3 |
| functions | 847 | 845 |
| image claimed | 78% | 76% |
| `commit_video_mode` | 2,227 insns | 17 |
| `garage_hub_dispatcher` | 1,952 | 277 |
| `sell_spare_part` | 2,583 | 199 |
| `video_driver_select` | 692 | 58 |

So **the 76% -> 78% recorded above was mostly phantom**, and four functions
were carrying instruction counts an order of magnitude too high — a routine
credited with 2,227 instructions when it has 17 is not a rounding error, it is
a different routine. `FUN_44b0_1904` and `FUN_44b0_192c` are named here
because they were discovered *only* through an arm now believed false: if they
turn out to be real, this is the record of how they were lost.

The lesson is not "distance beats decoding". It is that the earlier entry
reported a coverage gain and a caller-list fix and never spot-checked a single
resolved table against the listing — the numbers moved the way the work was
supposed to move them, which is precisely when nobody looks.

### The declines are now in the document — 2026-08-08

`binoracle map` grew two summary rows and a **"Where the walk stopped"**
section listing every indirect jump the resolver declined, with the function,
the address, the instruction and the reason. Counting was not enough: a
caller list that is short and a caller list that is complete render
identically, which is the whole reason this gap survived as long as it did.
Fifteen sites in SR2, and the reason column separates "this resolver does not
handle `jmp dx`" from "this resolver refused something that is not a table".

**And the listing shows something next door to the next bug.** Several
declines read *"8 of 17 entries land more than 0x1000 from the table"* — 8
far, 9 near. A table of pure noise scatters entirely; one where two thirds of
the entries cluster next to the jump and the rest do not is a real table read
with too large a count.

*I then wrote that `_TABLE_LOOKBACK` must be picking up a compare that guards
something else, and that the fix was to require the compare be followed by
the conditional that jumps around the table. **That was wrong**, and the
listing disproves it in one look:*

    1001:50df  cmp ax, 0x16      1001:bd44  cmp ax, 0x10
    1001:50e2  ja 0x511a         1001:bd47  ja 0xbd74
    1001:50e4  shl ax, 1         1001:bd49  shl ax, 1
    1001:50e6  xchg bx, ax       1001:bd4b  xchg bx, ax
    1001:50e7  jmp cs:[bx+0x50fc]  1001:bd4c  jmp cs:[bx-0x429e]

The compare the lookback finds *is* the guarding compare, immediately above
its own `ja`, with nothing between them and the jump. The heuristic is doing
exactly what it was written to do.

**What the numbers actually say.** The decline message now reports where the
plausible run *stops* rather than how many entries are far, and that number
lines up with something else:

| site | table | entries near | `ja` default | `(default - table) / 2` |
|---|---|---|---|---|
| `1001:50e7` | `0x50fc` | 15 | `0x511a` | **15** |
| `1001:bd4c` | `0xbd62` | 9 | `0xbd74` | **9** |

Two for two: **the table ends exactly where the `ja` sends the out-of-range
case**, and the `cmp` bound says the table is longer than that — 23 entries
against 15, 17 against 9. Both readings cannot hold, and nothing here settles
which is wrong: either the bound is not the table's (some other normalisation
sits between them) or the compiler emitted a table shorter than its own guard
allows, which would be a latent overrun in the 1991 binary reached only by an
index the callers never pass.

Refusing them whole stays right either way — a half-read table is worse than
none. What changed is that the report now carries the evidence rather than a
count, and this entry no longer carries a confident wrong answer.

*Kept rather than deleted because the wrong version had been published for two
commits and read as settled. The failure was inferring a mechanism from a
symptom without opening the listing — this project's most reliable source of
wrong answers, and the sixteenth instance.*

### The first attempt, and why it looked like progress

`atlas.discover` builds the call graph with its own walk, so the obvious next
step was to give it the same resolver. It works, and it is wrong.

`FUN_3925_1bba` — this gap's own worked example — did gain its real caller,
`gas_station_screen`. But the same walk also computes `fn.hi`, the function's
byte span, and **a switch's arms sit anywhere in the segment**. Following them
stretches the span across every real routine lying between the arms, and
`_drop_non_functions` then removes those as "inside another function with no
caller". The atlas fell from 842 functions to 814, and among the 38 deleted
were named, ported routines: `save_game_screen`, `part_fits_car`,
`car_condition_report`, all "inside `FUN_1001_3f5a`".

The rung ladder moved while it happened — rung 1 from 219 to 191 — which is
exactly what real progress looks like from the outside. It was functions
vanishing.

So the fix is not in the walk. Either `fn.hi` must stop being the max over
everything reached (a function's *extent* and its *reachable set* are
different things, and only the second includes switch arms), or the "inside
another function" test must survive non-contiguous spans. Both are real
changes to what the atlas thinks a function is, and neither should be made
while a progress figure is being read off the result.

### G6 — No interrupt or syscall handling — 🟡 partly closed (2026-08-10)

Was: a swept function that issues `INT 21h` mid-call faults, at a constant
address that says nothing about which call got there.

Now: `[interrupts]` in oracle.toml installs an `intr.Machine` behind a
`UC_HOOK_INTR`, and the trap is per *executed instruction* — so an `INT` a
routine assembles on its own stack frame (Borland's `int86` trampoline, which
is how every C-level DOS **and BIOS** call in such a target is issued) is
serviced like one in the image. Three `int 0x21` families are implemented:
constants, vectors, and a memory arena — measured as 25 of the 64 direct
sites in SR2's load module. Everything else raises, naming the service, the
site, and whether the instruction was in the image or built at runtime.
See `docs/interrupts.md`.

**Still open:** DOS file I/O (the other 35 sites) and every BIOS interrupt.
Both are deliberate. The scope document's own conclusion is that the next
step is a *measurement* — mapping those sites to owning functions, to learn
how many are reachable from the functions anyone wants to sweep, and whether
a read-only virtual filesystem would cover them — not an implementation.

**Closed when:** that measurement exists and the services it justifies are
implemented, or the remaining families are shown to be unreachable from any
sweepable function.

### G7 — Nothing counts how much of the binary is actually verified — ✅ closed

`map` reports the fraction of the image claimed by known functions, on the
argument that you never know the true function count so bytes are the only
honest denominator (M6). That measures **discovery**.

Nothing measures **verification**. There is no answer to "what fraction of
this binary has been behaviorally validated," at any granularity. A project
can tell you it has swept `powertrain_step` and `traffic_mover`; it cannot
tell you what share of the target those two represent, or whether that share
went up or down this week.

Structural comparison tools solve this and make it their central artifact —
a per-function match percentage over the whole binary, aggregated to a JSON
baseline that CI fails against when it drops (see *Related work* in
[architecture.md](architecture.md)). It is a project-management artifact as
much as a technical one, and it is a large part of why decompilation projects
sustain momentum across years.

**The trap, and why this is not a copy job.** A function with a committed
fixture is not thereby verified. If its sweep reached 60% of its basic
blocks, 40% of that function has never executed under any test, and counting
its bytes as verified reproduces exactly the dishonest denominator B8 exists
to prevent — the same failure `cov` was built to expose, one level up.

**Closed by** `verified.py` / `binoracle verified`.

Bytes are counted **per reached block**, never per function, so the trap
above cannot be sprung: `branchy`'s generator never produces `a < 50`, and it
scores 27 of 34 bytes rather than 34. Two denominators are reported, because
either alone misleads — against the whole image the number mostly measures
how much of a binary is data, and against oracled functions only it flatters
by ignoring everything nobody has looked at.

The tiers are evidence-graded and never conflated:

| tier | what it means |
|---|---|
| `exercised` | a sweep executed these bytes. Says the original's behaviour was observed; says nothing about any port. |
| `fixture` | additionally, a committed fixture records that at a named seed and n, so a port's tests can be pinned to it. |
| `diffed` | additionally, a port answered identically on every case. The only tier that is evidence about the reimplementation. |

A function the backend refuses to oracle (G8) contributes zero verified bytes
and carries the reason, so it reads as a known gap rather than a mystery.
`--baseline` writes a JSON record and fails on regression — per function as
well as in total, because a steady total can hide one function's coverage
collapsing while another grows.

**The first number it produced.** Against sr2pc — the project binoracle was
extracted from, with two functions swept to byte-identical parity and diffed
live over 5000 cases each — **0.5% of the image is verified** (1514 of
288912 bytes), or 87.4% of the bytes in functions anyone has written cases
for. Both numbers are true and the gap between them is the point: the tool
has been used seriously on that binary for its entire existence, and the
honest denominator says how little of it that touches.

### G8 — Nothing refuses a function the backend cannot oracle — ✅ closed

**U1** established that a subset of x87 is untrustworthy on this backend.
That subset is currently a Python `set` in a test file. No code consults it.

Which means a swept function whose path executes `fsin` would be recorded,
emitted, committed, and used as a specification, with the tool reporting a
clean run. This is precisely the silent-wrong-answer failure mode the project
exists to prevent — the same shape as B6's silent garbage AX, one layer up.

The check is cheap and both halves already have a home. `cov` disassembles a
function statically; a denylisted opcode anywhere in its CFG is a warning at
config-load time. `probe` traces what actually executed; a denylisted opcode
on a *reached* path is a hard error on the run that reached it. Static
catches it early and may over-warn on unreachable blocks; dynamic is exact
but only for paths a sweep took. Both, reported separately, is the honest
answer — the same treatment `cov` gives indirect branches.

**Closed by** `denylist.py` plus both halves of the check:

* **dynamic** — `Unicorn32Backend` hooks execution and raises
  `DenylistedInstruction` on the run that reaches one, so a sweep cannot
  complete and be recorded;
* **static** — `Coverage.denylisted` flags every denylisted opcode in the
  discovered CFG, *including ones no case reached*, which is precisely what
  the dynamic half cannot see. `cov`'s report names them and says which.

Tested against a synthetic 32-bit function built to contain `fsin`. The
denylist itself is kept honest by `test_denylisted_ops_still_diverge`, which
fails if a future emulator computes one correctly.

---

### G10 closes on a census, not on a fix — 2026-08-08

The two items left open above were "tables reached through `ds` rather than
`cs`" and "register-indirect jumps with no table". Neither needed building,
because with the declines now listed by name it is possible to just count
them. Across SR2, nineteen indirect jumps:

| shape | n | what it is |
|---|---|---|
| `jmp word ptr cs:[reg + disp]`, followed | 4 | resolved |
| `jmp word ptr cs:[reg + disp]`, refused | 9 | 8 on the near/far split, 1 with no `cmp` in the window |
| `jmp word ptr [bp - 8]` | 3 | **not a table** |
| `jmp dx` | 4 | **not a table** |

**There are no `ds`-relative jump tables in this image.** The three that
looked like the case are `jmp word ptr [bp - 8]` in `draw_line` — a jump
through a *frame slot*, whose target is whatever the caller put there. That
is a category error, not a resolver gap, and the decline now says
"a computed target, not a table" instead of "the table is not in code", which
is what makes it countable rather than a permanent-looking hole.

The four `jmp dx` are the two unrolled masked blits dispatching into their own
ladders. Resolving them needs value tracking through a register, which is a
different capability from reading a table, and it buys two functions' internal
blocks rather than any caller edge — so it is not what this gap was about.

So: for jump tables, the work is done. Nine refusals remain and each one names
its reason in the map; seven of those are the near/far split whose cause is
recorded above as **unresolved**, with the `cmp` bound and the `ja` default
target disagreeing about the table's length.

### The near/far split, resolved by reading the bytes — 2026-08-08

It was neither of the two readings above. **The displacement is not always the
table's base.** When a switch's lowest case is not zero, the compiler folds the
bias into the displacement — `disp = table + 2 * (-low)` — so reading `count`
entries *from the displacement* starts partway into a table that began earlier
and runs off its end into code. That is the near/far split, exactly:

    1001:bd4c   jmp cs:[bx-0x429e]   disp 0xbd62, real table 0xbd52, ja 0xbd74
    1001:50e7   jmp cs:[bx+0x50fc]   disp 0x50fc, real table 0x50ec, ja 0x511a

Both biased by 8. Read from the displacement: 9 arms then 8 words of code, and
15 then 8 — the two runs the refusals had been reporting. Read from the real
base, every entry is an arm and the spread is `0x68` and `0x3a5`.

The second fact needed to place them was in the guard all along: Borland puts
the default arm *after* the table, so **the `ja` target is where the table
ends** and the base is `default - 2 * count`. Two for two, and the entries
either side prove it — `0xbd52` yields `bd46 bd46 bd38 bd84 …`, all arms of
`init_drive_bounds`.

The displacement is still tried first, so the four tables that already
resolved resolve the same way; the derived base is a fallback. A fix aimed at
three functions that quietly re-placed the other four would move the call
graph for reasons nothing recorded.

**Tables followed: 4 -> 7.** `sell_spare_part`, `garage_hub_dispatcher` and
`init_drive_bounds` recovered. Five `cs`-relative refusals remain, all with a
guard shape this does not reach — `1001:8806` jumps `jbe` *to* the scale and
reaches its default by a separate `jmp`, so there is no default target
adjacent to the compare.

Worth noting what this cost to find: nothing but dumping forty bytes around
the jump and looking at them. The two published readings before it were both
inferences from the *symptom*, and both wrong.

**And the `ja` rule was the special case.** Dumping the same forty bytes at
the five sites it could not reach showed the general form: **Borland emits the
table inline, immediately after the `jmp`, word-aligned.** The `ja` target
happens to mark its end; the jump instruction marks its start, and that needs
no guard shape at all.

| candidate | tables it places |
|---|---|
| the displacement | 4 |
| `ja` default `- 2 * count` | +2 |
| word-aligned after the `jmp` | +4 |

**Tables followed: 4 -> 10 of the fifteen indirect jumps**, and in every one
of the six recovered the displacement is exactly `0x10` past the real base —
the switch's lowest case is 8 in all of them, which is a fact about this
compiler's output rather than a coincidence worth trusting blindly, so all
three candidates are still tried in order and each names which one placed it.

Adding the inline candidate broke a synthetic test, and it was right to: a run
of **zeroed** bytes passes the distance test trivially, because every zero is
"near" a small base. An entry of 0 is not an arm — offset 0 of a code segment
is not a basic block of anything — so a candidate with any zero entry is now
refused. That gate exists because a test that was written to check something
else caught it.

Left over: `3c57:2bde`, where the base *is* the displacement and the **count**
is wrong, the three `jmp [bp-8]` frame slots and the four `jmp dx`. None of
those is a table-placement problem.

#### The count, too, is not always what the bound says — ✅ 2026-08-08

`3c57:2bde` was the last table-shaped refusal, and it needed no new base at
all. `cmp reg, n` bounds the *case* only because the usual shape doubles the
index on the way to the jump; SR2's sound driver arrives with the index
already doubled and Borland emits no `shl`:

    sub ax, 0x80 ; test al, 0xf ; je …    <- the low nibble must be zero
    mov cl, 3 ; shr ax, cl                 <- so ax lands on a multiple of 2
    cmp ax, 0xc ; jbe …
    xchg bx, ax ; jmp word ptr cs:[bx + 0x2be3]

`>>3` of a multiple of 16 is even by construction, so `bx` steps by two and
the reachable cases are `0,2,…,12` — **seven** entries, not thirteen. The
table runs `0x2be3`..`0x2bf1` and `0x2bf1` is a block the walk had already
reached by a direct `jmp`, so the overrun was visible from inside: entries 8+
were the bytes of `les bx, [0x986e]`, which is why the refusal named `0x986e`
as its first far entry.

The rule is structural rather than a pattern match on this one function. With
no doubling between the guard and the jump, consecutive cases would read
**overlapping words**; a well-formed table therefore requires an
already-scaled index, hence `bound / 2 + 1`. `_doubles_a_register` counts
`shl r, 1`, `sal r, 1` and `add r, r`, and deliberately does *not* count a
shift by `cl` — the amount is not in the instruction, and guessing it is the
register-tracking this resolver refuses to do badly.

**Tables followed: 10 -> 11.** The other ten are byte-identical in the map,
which is the check that matters for a change to a shared gate. The function
gains 18 blocks and 103 instructions and seven callees it never showed, and
the image's claimed fraction stays at 76% — new territory brings its own
gaps, and one arrives with it: `44b0:197e`, reached only through the newly
followed arms, declines for want of a `cmp` in its window.

The synthetic switch fixture had to grow a `shl ax, 1` to keep passing, and
that is the finding in miniature — the model of "the Borland shape" had been
missing the one instruction that gives the bound its meaning, and nothing
noticed while every real table happened to have it.

#### And a table with no guard at all ends at the prologue — ✅ 2026-08-08

The two remaining `no cmp reg, imm within 8 instructions` refusals,
`44b0:0a00` and `44b0:197e`, are twin `scanf`-family format parsers — the same
Borland routine at two addresses, and the map now credits both with an
identical 141 blocks and 410 instructions, which is its own corroboration.
Neither emits a bound, because the index is a nibble: `xlatb`, `shr al, cl`
with `cl` set to 4 two instructions earlier. Tracking `cl` is exactly the
register-following this resolver declines to do.

It does not have to. Both put the table in the sixteen bytes immediately
**below** their own entry point:

    0x191c  83 19 8e 19 a2 19 d6 19 02 1a 0a 1a 33 1a 65 1a   <- 8 arms
    0x192c  55 8b ec …                                        <- push bp; mov bp, sp

`0x192c - 0x191c` is 0x10, exactly eight word entries, and the ninth word
reads `0x8b55` — the prologue's own bytes. **The entry point ends the table
the way the `ja` default ends a biased one**: a layout fact, checkable from
two addresses the walk already holds, with no guess about a register in it.

`jump_table_targets` takes the function entry as a new optional argument and
uses it only in the no-guard case. A displacement at or past the entry leaves
no gap to measure and still refuses, so the four `jmp dx` dispatches, the
three `jmp [bp-8]` frame slots and `1001:51dc` are untouched.

**Indirect jumps declined: 10 -> 8**, functions 847 -> 862, image claimed
still 76%. Everything left in the declined table is a shape this resolver does
not handle rather than a table it is reading wrong, which is the first time
that has been true.

### G13 — One arm of `1001:51dc` is not an instruction boundary — 🔎 open (2026-08-08)

The last table-shaped refusal in SR2, and the resolver is now specific enough
about it to state the puzzle instead of hiding it.

The placement is not in doubt. The jump at `1001:51dc` is five bytes, a `nop`
pads to the word, and the table starts at `0x51e2`:

    51db  93              xchg bx, ax
    51dc  2e ff a7 f2 51  jmp word ptr cs:[bx + 0x51f2]
    51e1  90              (alignment)
    51e2  54 51 5a 51 74 51 7a 51 6a 51 94 51 50 4f 8c 51 50 4f
    51f4  8b e5 5d c3     mov sp, bp ; pop bp ; ret

`0x51f4` is the function's epilogue and the target of a direct `jmp 0x51f4`
from `1001:4eaa`, so the table runs from the jump to exactly there: **nine
words**, matching `sub ax, 9 ; cmp ax, 8 ; jbe ; shl ax, 1` precisely. The
displacement `0x51f2` is `0x10` past the base, the same "lowest case is 8"
bias six other SR2 tables have.

**Eight of the nine entries decode. `0x517a` does not** — it lands two bytes
into `e9 48 fe` (`jmp 0x4fc3` at `0x5178`), and `fe /2` is not an encoding.
Two others, `0x5154` and `0x5174`, decode but are not instruction boundaries
under the natural walk either; the remaining six are clean arms.

So this is not a table the resolver is reading wrong, and refusing it whole is
still the right call (partial trust is the failure this gate exists to avoid).
What is unexplained is why a table whose placement is provable holds an entry
that cannot be a block leader. Possibilities not distinguished by anything
read so far: the arms are correct and the *surrounding* decode is misaligned
because the walk has not reached `0x5142`..`0x516f` from any leader; or the
compiler emitted a table longer than the switch and the tail is dead; or these
addresses are reached with a different alignment than the file's.

**What would settle it:** a walk seeded at each of the nine arms
independently, reporting which ones reach a `ret` without decoding garbage.
That is a `binoracle disas` invocation per arm and nothing new in the tool.

### G14 — A fault names where it stopped, never which call got it there — ✅ closed (2026-08-08)

Requested twice, independently, by two different sr2pc agents on the same
day, working on unrelated functions — the signal that made this demand-driven
work rather than speculative. `travel_to_destination` hit a runaway inside
`init_drive_bounds`'s CS-relative jump table with nothing to say why; the
fault or timeout message names only the CS:IP execution stopped at — often
the constant DOS-trap address on an `int 21h`, which says nothing about which
call reached it. `load_drive_assets` turned "did the fault move" into an
A/B-on-generator-edits exercise for the same reason: two different underlying
causes can produce the identical stopping address, and only the path there
distinguishes them.

**Closed by `--trace-calls [DEPTH]`** on `run`/`emit`/`diff` (`binoracle run
<fn> -n 1 --trace-calls 24`, meant for isolating one fault, not for reading
alongside a passing sweep). `Unicorn16Backend.trace_calls` arms a ring buffer
of the last `DEPTH` call/return sites, and a fault's `RuntimeError` carries it
appended, in Ghidra `seg:off` spelling. Classifies from the **static** image
(`target.lm`), the same assumption `cov`'s disassembly already makes
throughout this project — DOS real-mode code here does not self-modify — so
the per-instruction cost is a bytes index and a comparison, not an extra FFI
round-trip; only the rare call/ret hit pays for the two register reads that
place it. `UC_HOOK_CODE` is B8's already-vetted clean hook, the same one
`trace_instructions`/`trace_writes`/`arm_pokes` use — this installs nothing
`UC_HOOK_MEM_READ`-shaped.

**Found while testing it against a real fault, not assumed clean:** Unicorn
re-fires the code hook several times for the *single instruction that
ultimately faults* before the exception reaches Python — measured as 8
identical entries for one `lcall` on a controlled synthetic fault, zero
duplication anywhere in a clean run of the same shape. An unfiltered ring
buffer fills entirely with retries of the last instruction and loses every
real call that came before it — exactly the information the feature exists to
keep. Fixed by dropping a new entry equal to the buffer's last one, which
cannot discard genuine control flow: the instruction after any call/ret is
never that same call/ret again, since a call unconditionally transfers
control elsewhere. `tests/test_trace_calls.py` pins both the dedup and the
ring-buffer cap on hand-assembled images, and the fix was confirmed against
sr2pc's real `buy_loose_part` wall (`1001:11a2`, the DOS-trap fault at
`0x34b0:0x23ec` — see needs-you.md) before being called done: the same fault,
same command, produces the 12 preceding call sites instead of one bare
address, with no `int21`/allocator handling needed to observe them.

Opt-in, like `--check-abi` and the other optional trace capabilities: every
`UC_HOOK_CODE` installed costs a Python call per instruction, and most sweeps
never fault.

### G11 — One byte, two spellings, and only one of them counted — ✅ closed (2026-08-08)

**D1's canonicalisation was only half applied, and this is the other half.**
`discover` canonicalises every key it builds — one spelling per linear
address, because real mode writes each byte many ways and a segment step of 1
is an offset step of 0x10. The two sets it is compared *against* never went
through it:
`ported` is scraped out of a project's doc comments and `oracled` is read off
`oracle.toml`, both written by hand, and both were matched on the `(seg, off)`
pair.

So a project that cited `FUN_1001_c6f6` for a routine the atlas spells
`FUN_1000_c706` was told it had not ported it. Four sr2pc functions were
affected — `max_rpm_metric`, `freeze_drive_controls`, `show_message_and_wait`,
`poll_input_with_timeout` — and the failure runs one way only: it
**understates**, and it puts finished work back on the "not ported yet" list
that the porting front is ordered by. sr2pc's own `check_citations.py` found
it by cross-checking citations against the atlas, which is a check nothing
inside binoracle was doing.

Fixed by comparing `Function.linear` against linear sets. The map now carries
a **"Port citations matched under another segment spelling"** row, because a
project whose notes drift between two spellings for one routine has a problem
worth seeing rather than absorbing — the count going up is a signal, not a
success.

Worth stating that this moved a progress number without any porting being
done: sr2pc's ported count rose by three (the fourth is `platform`, outside
the denominator). That is the opposite of the cherry-picked-denominator
failure mode and the same lesson from the other end — a number that moves
when only the measurement changed has to say so.

### G12 — Nothing can advance time inside a sweep — ✅ closed (2026-08-08)

Found 2026-08-08 by the agent that tried to sweep `show_message_and_wait`
(`FUN_1000_3dc4` — the same 29 bytes as `show_message_box`, `FUN_1001_3db4`).
It is worth reading as the model of a *proven* block rather than a reported
difficulty: the agent removed the blocker its predecessor had recorded, then
demonstrated that the remaining one is structural.

The routine waits, and the wait has three exits, all closed under a sweep:

* Keyboard `DS:0x3bd7` and mouse `DS:0x3b3e`/`0x3b3f` are drained by
  `FUN_1000_1718`, called unconditionally by `draw_ui_element(6)` — by the
  routine itself, one call before it waits. Measured: both latches come back
  at zero.
* The timeout wants `DS:0x1f66`/`0x1f68` to advance, and nothing does. Seeding
  the deadline into the past does not help: `frame_dwell_delay` recomputes it
  from the same tick, and the already-expired flag comes from that tick too.
  Measured both ways — `ticks > 0` stalls at `1000:1e5c`, `ticks < 0` at
  `1000:2002`.

Everything around it already works: with resident LIB records for the frame
ids, pool-2 heap state seeded and `DS:0xad24` set, the draw path reaches 21 of
22 blocks and 189 of 196 instructions.

**What would close it:** an asynchronous poke — write value V to a declared
variable after N instructions — through `UC_HOOK_CODE`, which B8 already
records as one of the hooks that does *not* corrupt x86-16 execution. That is
precisely the timer ISR the DOS machine had, and it is the general shape, not
a special case: any routine that spins on a counter something else advances is
unsweepable without it, and a DOS game is full of them.

Rejected on the way: patching a `retf` over `frame_dwell_delay`. It is reached
by `push cs ; call`, so there is no vector slot to stub, and stubbing the
dwell deletes the behaviour the routine is named for — a fixture that proves
the wait works by removing the wait proves nothing.

**Landed the same day: `poke`.** `[fn.<name>].poke = [{ after, var, value }]`
writes a declared variable after N *executed* instructions — timed in
instructions rather than wall time so B2 survives, reset per call so a poke
fires once per row, refused by any backend that cannot serve it rather than
silently skipped. Documented in `config-reference.md`.

**Closed the same day it landed.** `show_message_and_wait` sweeps 243 rows at
29/29 instructions with `poke = [{ after = 6000, var = "clock_lo", value = 2000 }]`
and the tick origin pinned to zero.

**And the way it nearly closed wrong is the lesson.** The first poke set the
tick to 131072 and produced a *fully green* sweep — 243 rows, 100% coverage,
no faults — while modelling the wrong exit entirely. 131072 is past the
poll's own 30,000-tick backstop at `1000:3dac`, so every row left through
`1000:200a` having waited 27 emulated minutes and never touched the dwell it
was supposed to be waiting on. Nothing in the fixture could say so: from
outside the routine the two exits are indistinguishable, because
`frame_dwell_delay` discards the poll's return and zeroes the deadline
either way, and `value = 2001`, `29999` and `40000` all emit byte-identical
rows. It was caught only by sweeping `poll_input_with_timeout` *directly* and
running `cov` on it, where `1000:1f09` sat in the never-reached list.

So: **a poke's value is as much a modelling claim as its address**, and a
green sweep is not evidence that the claim is right. 2000 sits between the
dwell deadline (≤1999) and the backstop, so the wait ends the way it ends in
the game.

`after = 6000` is on a plateau rather than tuned — bisected at 3590 fails /
3591 works, byte-identical for every value in [3591, 200000]. The binding
constraint is not the deadline computation (≤3577) but the poll re-reading
the tick for its already-expired flag (≤3590), which is the second doc gap the
first user found: `after` must clear the **last** read of the poked variable,
not the first. Too early always stalls loudly and never answers wrongly.

One defect, fixed on report: a negative value on a signed declared variable
died with a bare `OverflowError` from `int.to_bytes`, because the poke path
did not wrap to the declared width the way every other write does.

One caution worth keeping with the feature rather than in a commit message: a
poke is a claim about the *machine*, not about the function — "something
outside this routine would have written here by now". Aimed at a tick or an
input latch it reproduces the world the code ran in. Aimed at a branch that is
merely inconvenient it manufactures a world that never existed, and the
fixture then proves the routine works given that world.

### G-struct — A generator cannot ask the tool to lay out a structure — ✅ closed as unnecessary (2026-08-07)

sr2pc's oracle plan filed this as the reason Phase B would "stall early":
`build_used_car`, `build_powertrain` and `build_engine_power` report zero
direct global reads and writes despite being 250-390 instructions long,
which means they work through a pointer to a structure — and binoracle can
pass integers on the stack, not lay out a structure and pass its address.

**The premise was wrong, and it was discouraging real work.** In a
small-model 16-bit program a near pointer *is* an integer offset into
DGROUP. A generator lays the records out through ordinary declared state — a
`[struct.*]` at a scratch address — and passes their offsets as ordinary
integer arguments. `fit_part` (`FUN_1001_715a`) takes two near pointers and
was oracled that way in an afternoon: 576 cases, 3/3 blocks.

Checked against the family the gap was actually filed for, now that `abi`
can read a 16-bit frame (D2):

| routine | arguments | shape |
|---|---|---|
| `build_powertrain` (`1001:c294`) | 2 | `[bp+4]` is a pointer; writes land at `+0x34`, `+0x44` — the powertrain struct's own field offsets |
| `build_used_car` (`1001:42aa`) | 3 | same |
| `build_engine_power` (`1001:c02c`) | 1 | same |

All near-cdecl stack arguments, all reachable with what exists today. What
is genuinely missing is the *convenience* of the tool doing the layout —
declaring a record type once instead of hand-computing offsets in both the
toml and the generator, and choosing a scratch address by hand. Worth
building when it starts costing more than it saves; it is not a blocker and
should never have been listed as one.

The general lesson, since it cost more than the gap did: **a gap is a
hypothesis about why something is hard. Test it before building for it, and
before letting it decide what does not get attempted.**

### D2 — `binoracle abi` could not fail on x86-16, and read its callees' frames — ✅ closed (2026-08-07)

Two defects in one command, found while testing whether G-struct was really
blocking the `build_*` family.

**Blind to x86-16 entirely.** Stack-argument detection matched the prologue
by rendered text (`op_str == "ebp,esp"`), compared a memory operand's base
against `"ebp"` when x86-16 renders it `"bp"`, and measured the frame with
32-bit constants (`disp >= 8`, `disp - 4`, `depth * 4`). None of that fires
on 16-bit code, so every 16-bit function reported `no-arguments` — and
`no-arguments` never contradicts a declaration, so `abi` on a segmented
target *always exited 0*. Verified against four functions in the golden
config with declared, swept, diffed arguments: `rpm_to_speed` (1),
`fit_part` (2), `proj_x` (3), `powertrain_step` (0). It reported none for
all of them.

The text comparison is B10 — "parse structure, never rendering" — violated
in the module that most needed it, and it is the second time that has cost
something (D1 was the call graph).

**The trace was not restricted to the function under test.** `[bp+4]` in a
subroutine is *its* first argument. Measured on SR2's `build_powertrain`:
857 of 1,786 traced instructions, 48%, belonged to callees — so three
unrelated `build_*` routines reported identical arguments and identical
saved registers, because they share helpers. Now counted by call depth and
analysed only at depth 0. **This affected x86-32 too**, so the Carmageddon
survey quoted under U3 (129 call targets, 25% with overflow arguments) was
measured with the defect present and should be re-run before being cited
again.

Register arguments are now reported only on flat targets. On a segmented
target every convention this tool implements passes on the stack, so a
live-in register is a routine reading whatever the caller left — it was
reporting `eax` as an argument to `build_used_car`. The registers still
surface under `other_live_in` rather than being discarded.

Coverage: every `abi` test used the 32-bit synthetic image, which is exactly
why the 16-bit half went unnoticed. x86-16 cases now cover the near frame
and the callee-pollution case, and `test_golden_sr2pc.py` asserts the far
frame against real routines with known argument counts — the synthetic
image has no far routine that takes any.

## Unverified assumptions

### U1 — That the emulator's floating-point arithmetic is correct — ✅ measured, and the answer is *partly*

**Measured 2026-08-07** (Unicorn 2.1.4, x86-64 host) against the host FPU,
4088 operand triples covering denormals, infinities, NaNs and rounding
boundaries. Enforced by `tests/test_x87_fidelity.py`; the reference is a
native C program (`tests/x87/reference.c`) executing the same instruction
sequences on silicon and storing every result with `FSTP m80`, so no output
rounding can hide a disagreement.

The reference deliberately is **not** Python floats. x87 keeps 80-bit
intermediates, so disagreeing with double arithmetic is x87 being x87; only
silicon settles the question.

| | result |
|---|---|
| `fadd` `fsub` `fmul` `fdiv` `fsqrt` `frndint`, and an 80-bit `a*b+c` chain | **bit-exact, 0/4088** |
| Condition codes C0/C2/C3 and TOP after `fcom` `fucompp` `fcompp` `ftst` `fxam` | **exact, 0 disagreements** |
| `fscale` | exact on every finite operand; NaN *payload* differs (1/4088) |
| `fpatan` `fyl2x` | ~1–2 ULP at f64 for ordinary values; **special cases wrong** (`fyl2x(0)` → 0, silicon gives −∞) |
| `fsin` `fcos` `f2xm1` `fprem` | **diverge even after rounding to f32**; `fprem` is functionally broken |
| Exception flags PE, C1, IE, DE, ZE | unreliable, including on operations whose values are exact |

The transcendental failure has a clear shape: Unicorn evaluates at roughly
double precision and widens, leaving ~12 mantissa bits zero.

**What this means.** The premise holds for the arithmetic 3D and physics code
is actually built from, which is the result that matters — and control flow
is faithful, which is the result that matters second, because a wrong
condition code is a wrong branch rather than a wrong digit. It does not hold
for transcendentals, and it does not hold for the status word's exception
flags.

So a float target is **conditionally** oracle-able, and the condition is
mechanical enough to enforce. That enforcement does not exist — see **G8**.

Two things this did not settle: whether the same holds in x86-16 mode (not
measured; no float target needs it yet), and whether `fldcw` to 53-bit or
24-bit precision control is honoured faithfully, which matters because a
Watcom-era binary may set it at startup.

### U2 — That the read-hook corruption is specific to x86-16

B8 records the finding precisely: `UC_HOOK_MEM_READ` makes SR2's
`FUN_1001_cb98` fault on 6 of 40 cases that are clean without it, in Unicorn
2.1.4's x86-16 mode, with `UC_HOOK_MEM_WRITE` and `UC_HOOK_CODE` clean. That
is why `probe` takes writes dynamically and reads by static decode, and why
indexed reads (`[bx+si]`) are reported as unresolved.

What is *not* known: whether the bug is mode-specific, and whether it
survives a Unicorn upgrade. Neither is pinned by a test. B8's rule — check
any new hook against a known-clean sweep — is a rule about hooks, not a
regression guard on this one.

**Cost, if it is mode-specific:** `probe` is carrying a real accuracy
limitation on other architectures for no reason.

**Closed when:** the elimination table is re-run per backend, and its result
recorded here per (arch, Unicorn version) rather than asserted globally.

### U3 — That a wrong calling convention announces itself — ✅ closed

B6 exists because the predecessor silently returned AX from runs that
faulted or ran away. `call()` now raises unless execution reaches the
sentinel.

That catches a call which *broke*. It does not catch a call that ran fine on
the wrong inputs. If arguments are placed where the callee doesn't look, the
callee reads whatever was lying there, executes normally, returns cleanly,
and produces a plausible number. Every B6 check passes.

This has never mattered, because there has only ever been one convention and
it was inherited from a working harness. The moment a second one exists, ABI
selection becomes an unchecked assumption sitting directly upstream of every
recorded fixture.

**Closed by** `abicheck.py` / `binoracle abi`, and by liveness rather than
the sentinel-value scheme this entry proposed. Sentinels need the function to
have an observable output that depends on the argument; liveness needs
nothing — **a register read before it is written is an incoming argument, and
nothing else can explain the read.** The same ordered trace resolves stack
arguments from frame-relative reads above the return address.

Three ways to get a false verdict, each handled and each pinned by a test:

* `push ebx` reads EBX and is preservation, not use — and EBX is *both*
  callee-saved and Watcom's third argument register, so identity cannot
  separate them. Push/pop pairing can.
* `xor eax, eax` is encoded as a read of EAX and is a write of zero.
* `add eax, edx` reads EAX *and* writes it; EAX is still an argument.
  Subtracting an instruction's writes from its reads loses exactly the case a
  register convention is made of.

`binoracle abi` exits 1 on a contradiction; `run`/`emit` take `--check-abi`
to refuse the sweep. Opt-in, because the check costs its own traced run and
the common case is a convention already settled.

**What the survey found, and what it means for G3.** Classifying all 129
direct call targets in Carmageddon: 36% register, 22% stack, 25% *both*
(Watcom's first four arguments in registers with the rest pushed), 17% no
arguments. **This build mixes conventions within one binary.** Per-function
resolution is therefore not a convenience — a single config-wide convention
would be wrong for at least a fifth of any real Watcom target, silently.

**What it still cannot see:** an argument read only on a path no case
executed. Reported as a caveat with the block count, never folded into the
verdict (B8).

### U4 — That "the port matched" is a yes/no question — ✅ closed

B1 is stated in bytes: the golden fixtures are the specification, and any
change that moves those bytes is a bug by definition. That rule is what makes
a fixture a spec instead of a suggestion, and it was written in a world where
every value was an integer.

Floating point breaks the premise rather than the rule. A 1990s binary
computes intermediates at 80 bits; a modern port computes at 64. Both follow
their specifications; the low bits differ. Bit-exact comparison reports a
correct port as broken. Tolerant comparison lets real bugs through.

There is currently no policy, no per-variable tolerance, and no place to put
one.

**Proposed** (recorded here so it is argued rather than absorbed): tolerance
is permitted in `diff` — the live comparison against a port, where the
80-vs-64-bit mismatch is structural and unavoidable — and **forbidden in
`emit`**, where fixtures record the original's exact bit patterns. B1 and B2
stay intact; the fuzziness is confined to the one place that structurally
needs it and is declared per variable, never global.

**Closed by** the proposed policy, implemented and enforced: `[tolerance]`
declares per-variable ULP slack that `diff` honours and `emit` never
consults. B1 and B2 stay stated in bytes; the slack lives only where the
80-vs-64-bit mismatch is structural.

The metric is **ULPs, not a relative epsilon.** An epsilon calibrated near
1.0 is meaningless near 1e300 and absurd near a denormal, and a physics sweep
visits all three; counting representable steps is scale-free. Three
properties fell out of getting it right, each now a test:

* `+0.0` and `-0.0` are zero ULPs apart. The obvious sign-magnitude mapping
  puts them 2⁶⁴ apart, because `-0.0` is the most negative bit pattern — the
  negatives have to reflect *through* zero, not around it. This was a real
  bug caught by the test.
* NaN equals only NaN, ignoring payload — a port is not obliged to reproduce
  one. An infinity equals only the same infinity; it is never "nearly" a
  finite number, however large.
* Tolerance never applies to integers (off by one is a bug, not rounding),
  never covers a variable the shim omitted (silence is not agreement), and is
  never global.

### U5 — That all mutable state lives in mapped memory — ✅ fixed on x86-32, still true of x86-16

`snapshot()`/`reset()` restore memory. They do not touch CPU state.

`Cdecl16.call` writes DS, ES, SS, SP, CS, IP on every call and leaves
everything else as the previous case left it: AX/BX/CX/DX/SI/DI/BP, the flags
register, and the entire x87 stack including its depth. Case *n+1* begins
with case *n*'s leftovers.

Under 16-bit cdecl this is benign — arguments arrive on the stack, so nothing
reads the stale registers, and no swept function has touched the FPU (**U1**).
Benign by circumstance is not the same as correct, and both circumstances
change together:

* A **register-passing convention** makes leftover registers live input. Any
  argument the ABI doesn't explicitly write is last case's value.
* **x87 has an eight-deep stack with wraparound.** A function that pushes
  without popping leaves it deeper each call; after eight cases `fld`
  overflows and the results change. That is a B2 violation — same seed, same
  n, different bytes, depending on nothing but case ordering.

**Fixed in `flat32.py`**, which zeroes the general registers and flags and
executes `FNINIT` before every call. Two synthetic functions pin it: one
stores ESI and then poisons it (every case must read 0), and one pushes
exactly eight values onto the x87 stack (fine forever when reset; from the
second case on, without the reset, the last push overflows and the store
yields the integer indefinite — same seed, same n, different bytes).

**Still true of `cdecl16`**, which writes DS/ES/SS/SP/CS/IP and leaves the
rest. Benign there for the same reason as before — arguments arrive on the
stack and no swept 16-bit function touches the FPU — and benign by
circumstance is still not correct. Closing it there is cheap; it has not
been done because no 16-bit target has needed it, and doing it would move
the golden fixtures' bytes, which needs its own justification (B1).

---

## Evidence

The register above is not speculative; most entries were found by trying to
point the tool at a target it wasn't built for.

**sr2pc** (Street Rod 2, x86-16 MZ) is the target every current invariant was
derived from, and the source of the read-hook finding (U2) and the
silent-garbage-AX scar (B6, and its limit in U3).

**Carmageddon** (1997, DOS) was parsed as a candidate second-architecture
target and produced the concrete numbers in G1/G2/G4:

```
CARMA.EXE — MZ/LE, DOS/4GW, Watcom C, no packer
  obj1  base=0x010000  vsize=0xd15e9  READ|EXEC|32BIT   210 pages
  obj2  base=0x0f0000  vsize=0x054a0  READ|EXEC|32BIT     6 pages
  obj3  base=0x100000  vsize=0x67a30  READ|WRITE|32BIT   37 pages on disk,
                                                         273 KB BSS tail
  fixup section 0x3a55e bytes    entry obj1:0xac1c0
```

It is a BRender 1.x title built for **floating-point**, not fixed-point
scalars — the code object is dense with `fld`/`fmul`/`fstp`/`fxch`. That is
what promoted U1 from a theoretical concern to the gating question for a
32-bit milestone, and prompted the measurement that answered it.

Which is the argument for keeping this file. U1 sat unexamined for as long as
every target happened to be integer-only; it took half a day to settle once
asked, and the answer was neither of the two everyone assumes — not "the
emulator is fine" and not "emulation can't be trusted", but a specific,
enforceable line through the instruction set, plus a new capability gap (G8)
that only exists because the question got an answer.

No Carmageddon data lives in this repository (B3). The measurements above
were taken from a local install and are reproducible from any copy.
