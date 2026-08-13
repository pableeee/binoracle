# oracle.toml reference

One file per target binary, conventionally at the project root (the CLI's
`-c/--config` defaults to `./oracle.toml`). Relative paths resolve against
the toml's own directory; `$ENV_VARS` and `~` are expanded in the image and
generator paths.

A worked, syntactically-complete example: [`golden/sr2pc/oracle.toml`](../golden/sr2pc/oracle.toml)
— though as of 2026-08-08 that file is binoracle's own frozen regression
fixture (seven functions, scoped to what `tests/test_golden_sr2pc.py` and
`tests/test_abicheck.py` need), not a live project's config. A real
production-scale example — the sr2pc port's actual day-to-day oracle,
63 functions and 34 generators — lives in that project's own repo, at
`sr2pc/oracle/oracle.toml`, and isn't linkable from here since it's a
separate checkout.

## `[target]`

| Key | Required | Default | Meaning |
|---|---|---|---|
| `image` | yes | — | Path to the binary. Env vars expanded (`"$SR2PC_ROOT/build/GAME.EXE"`), so copyrighted binaries can stay out of the repo. |
| `loader` | no | `"mz"`, or `"le"` when `arch = "x86-32"` | `"mz"` (DOS executable, header stripped, no relocation — see `loaders/mz.py` for why), `"le"` (Linear Executable: DOS/4GW, DOS32A, Watcom-linked 32-bit DOS — objects placed at their own bases, BSS reserved, internal fixups applied), or `"flat"` (raw bytes at linear 0). |
| `arch` | no | `"x86-16"` | Selects the backend and the address model. `"x86-16"` (real mode, segmented) or `"x86-32"` (flat). |

### Segmented vs flat

`arch` picks an address model, and the two do not mix keys. Under
`arch = "x86-32"` there are no segments, so `ghidra_base`, `dgroup` and
`sentinel` are **rejected** rather than ignored, `[fn.…] addr` is a single
linear value, and state is declared with `lin:` — `ds:` raises. Silently
resolving `ds:0x200` against a `dgroup` of 0 would produce plausible
addresses and quietly encode a segmented mental model into a config that has
no segments.

## `[target.layout]`

| Key | Required | Default | Meaning |
|---|---|---|---|
| `ghidra_base` | no | `0` | Paragraphs Ghidra adds to CODE segments (its image base). `FUN_1001_cb98` with base `0x1000` → real segment `0x0001`. Find it: entry-point `e_cs` vs Ghidra's entry segment. |
| `dgroup` | yes (segmented) | — | Real segment of the data group. Everything written `ds:0x…` resolves against it. **Not** rebased by `ghidra_base`. |
| `stack` | no | `"dgroup"` | SS for calls: `"dgroup"` (SS == DS — the right answer for small-model C, see architecture.md) or a hex segment string like `"0x8000"`. |
| `sentinel` | no | `0x9000` | Far-return trap segment. Must not contain anything executable. |
| `mem_size` | no | `0x100000` segmented, sized from the image when flat | Emulated memory. 1 MiB covers real mode; leave unset for a flat target, whose extent the loader already knows. |
| `sp` | no | `0xff00` | Initial SP, descending. Keep above the data your calls touch. Segmented only — a flat target's stack is placed above the image. |
| `stack_size` | no | `0x40000` | Flat only: bytes reserved above the image for the stack. |

## `[interrupts]`

What the swept function may ask the *machine* for. Absent — as it is in
almost every config — nothing is installed and an `INT` faults exactly as it
always did. Present, every interrupt the function issues is trapped, and
answered only if declared. x86-16 only; declaring it under `arch = "x86-32"`
is refused rather than ignored.

```toml
[interrupts]
services = ["constants", "vectors", "memory"]   # int 0x21 families to answer
version  = "6.22"                # AH=0x30
date     = "1996-04-01"          # AH=0x2a
time     = "12:00:00.00"         # AH=0x2c
drive    = "C"                   # AH=0x19 (a letter, or a 0-based number)
ignore   = ["0x10", "0x21/0x44"] # perform no action, return success

[interrupts.heap]                # the arena AH=0x48/0x49/0x4a allocates from
seg   = 0x8000
paras = 0x1000
```

| Key | Default | Meaning |
|---|---|---|
| `services` | `[]` | Families answered on `int 0x21`: `"constants"` (version, date, time, drive, console, terminate), `"vectors"` (set/get interrupt vector), `"memory"` (allocate/free/resize). An unknown name is refused — a misspelling would leave the family unserviced and look enabled. |
| `version` | `"6.22"` | Reported by `AH=0x30` as AL=major, AH=minor. |
| `date` | `"1994-01-01"` | Reported by `AH=0x2a`, day of week included. |
| `time` | `"12:00:00.00"` | Reported by `AH=0x2c`. |
| `drive` | `"C"` | Reported by `AH=0x19`. |
| `ignore` | `[]` | `"0x10"` (whole interrupt) or `"0x21/0x3d"` (that one `AH`): trapped, counted, and nothing done. Read the warning below. |
| `heap.seg` / `heap.paras` | — | Region `AH=0x48` allocates from, in real segments and paragraphs. Both or neither. It has to be memory nothing else uses, and only the config knows where that is. |

Declaring the section with no `services` at all is legitimate and does
something useful: interrupts are trapped, so an unanswered one raises with
the service, the site and the remedy named, instead of faulting at whatever
address the CPU wandered to.

**The declared clock is a constant, deliberately.** `AH=0x2c` never reads the
host's time. A fixture whose rows depend on when the sweep ran is not
reproducible, and B2 makes reproducibility ABI.

**`ignore` is the sharpest edge in this file.** An ignored service that the
routine reads a *result* from returns whatever the registers happened to hold,
and the sweep records it as fact — B6's silent-garbage failure, arriving with
a declaration behind it. Ignore an interrupt for its side effect (a video call
whose pixels the oracle does not read); never for its answer. Ignored calls
are counted apart from serviced ones everywhere they are reported, because
"answered by declaration" and "deliberately did nothing" are different claims.

The full picture — what is implemented, what is deliberately absent, and the
measurement that decides whether DOS file I/O is ever needed — is
[`docs/interrupts.md`](interrupts.md).

## `[region.<name>]`

Named segments outside DGROUP that generators write raw (course arrays,
level data, …).

```toml
[region.course]
seg = 0x3726          # real segment
```

Generators reach them as `mem.region("course").write_u16(off, v)` /
`.write_words(off, values)`.

A region name is also a **location kind** in `[words]` and `[struct.*]`, so
state living outside DGROUP can be a named variable like any other:

```toml
strip = "course:0x4e62:u16[370]"   # 0x3726 * 16 + 0x4e62
```

Prefer that over spelling the same address as `lin:0x3c0c2`: the segment is
already written down once, and a hard-coded linear address goes stale
silently if it ever moves.

## `[struct.<name>]` — named structured state

```toml
[struct.powertrain]
base = "ds:0xa1e4"                # or "lin:0x46096" (absolute escape hatch)

[struct.powertrain.fields]
speed  = "0x00:i16"               # offset : type
ratios = "0x34:u16[5]"            # arrays: row-major
bands  = "0x44:u16[5][12]"
```

Fields become variables named `<struct>.<field>` (`powertrain.speed`).

### Array elements

A declared array can be addressed one element at a time, without declaring
anything extra:

```python
mem.set("powertrain.ratios[1]", 1)        # DS:0xa21a
mem.set("powertrain.bands[1][5]", 30000)  # DS:0xa24a
```

Indices are row-major and bounds-checked; an element inherits its array's
signedness and width. Use this when a case seeds a few words of a large
struct — writing the whole array would overwrite neighbours with whatever
your generator invented, rather than leaving the binary's own image data in
place.

### A runtime base: `call:seg=..,off=..`

The three bases above (`ds:`, `<region>:`, `lin:`) are all fixed at
config-load time. One routine's own answer doesn't fit that: it computes a
result, allocates a block for it, and returns a **far pointer to that block**
in `AX:DX` instead of handing the result back as scalars. The pointer only
exists after the call returns, and it moves every case (a fresh allocation
gets a fresh address), so no compile-time address can name it.

```toml
[struct.scaled_hdr]
base = "call:seg=dx,off=ax"       # DX = segment, AX = offset (far-cdecl return)

[struct.scaled_hdr.fields]
w = "0x00:u16"
h = "0x02:u16"
```

```toml
[fn.scaled_size]
addr = "1dcb:b7fa"
call = "far-cdecl"
out = ["scaled_hdr.w", "scaled_hdr.h"]
```

The runner resolves this base itself, once per case, right after
`backend.call()` returns and before any `out` field naming the struct is
read (`Runner._resolve_dynamic_out` in `runner.py`) — never at config-load
time, since the address doesn't exist yet then. `ax`/`dx` are the only
registers accepted today, matching the far-cdecl return convention
`abi/cdecl16.py` already implements (the far pointer's segment half in `DX`,
offset half in `AX`); a backend that cannot report its own last registers
(`Backend.last_regs`, an optional protocol extension — see
`backends/__init__.py`) raises rather than silently reading nothing.

Reading a `call:`-based struct's field before any case has run raises
"undeclared variable" like any other name that was never resolved — the
struct's fields genuinely don't exist until a call has produced their base.

### The type grammar

```
u8 | i8 | u16 | i16 | u32 | i32      scalar
<type>[N]                            1-D array
<type>[N][M]                         2-D array, row-major
```

Signedness is a **view** over the same bits: `i16` sign-extends on read and
masks on write; `u16` reads raw. Declare output-read fields signed once here
instead of remembering an `s16()` at every read site — the fixture, the
emitters and (M3) the diff all see the declared view.

## `[words]` — loose variables

```toml
[words]
a9c6      = "ds:0xa9c6:u16"       # location : type
shift_rpm = "ds:0x9706:i16"
strip     = "course:0x4e62:u16[370]"   # a named [region.*], not DGROUP
```

Locations are `ds:0x…` (offset into DGROUP), `<region>:0x…` (offset into a
declared `[region.*]` segment) or `lin:0x…` (absolute linear escape hatch).

Naming convention is yours; sr2pc names words by their DGROUP offset (so
they cross-reference `docs/sr2-symbols.md`) and gives friendly names only
where the port has one.

A declaration only counts inside the `[words]` table's span, which TOML ends
at the next `[...]` header. One placed below a `[fn.*]` header lands in that
function's table and is refused at load (see `[fn.<name>]` below) rather than
silently resolving to nothing.

## `[fn.<name>]` — one function under test

| Key | Required | Default | Meaning |
|---|---|---|---|
| `addr` | yes | — | Segmented: `"gseg:off"`, hex, Ghidra convention (`"1001:cb98"` ↔ `FUN_1001_cb98`). Flat: one linear value, `"0xd24b5"`. |
| `call` | no | `"near-cdecl"`, or `"cdecl32"` when flat | `"near-cdecl"`, `"far-cdecl"`, `"cdecl32"` (arguments on the stack), `"watcall32"` (Watcom register calling: EAX, EDX, EBX, ECX, then the stack). Resolved **per function**, so one config may mix families. |
| `generator` | for run/emit | — | Path to the generator module (docs/generators.md). |
| `in` | no | generator's keys | Fixture input-column order. List the *generator's* case keys, including passthrough columns that are never poked directly (`"table"`, `"ticks"`). A name no case carries is refused by the sweep, naming the column and the case — see below. |
| `out` | yes | — | State names read back after each call, in fixture column order. The reserved name `ax` records the return value, and takes a view: `"ax:i16"` reads the accumulator signed, `"ax"` alone leaves it as the raw unsigned register. Only `ax` takes a type here — every other output is a declared variable and carries its own, and a second spelling could disagree with it. |
| `args` | no | none | Call-argument names, in argument order; each call takes their values from the case by name. |
| `ret` | no | `"int"` | How to decode the return value: `"int"` (the accumulator) or `"f32"`/`"f64"` (the x87 stack). |
| `argtypes` | no | all `"int"` | Parallel to `args`. `"f32"`/`"f64"` entries are passed on the x87 stack, where Watcom puts floats and where a float-taking routine looks. Declared, never inferred from the value. |
| `max_insns` | no | `2000000` | Instruction budget per call. Exhausting it raises (never silent garbage). |
| `poke` | no | none | Scheduled mid-call writes — see below. An array of tables `{ after, var, value }`. |

The table above (plus `no_port_state` and the `emit` sub-table) is the
**complete** `[fn.*]` vocabulary, and anything else is refused at load time —
as is any unknown key inside `[fn.<name>.emit]`. A skipped key has two silent
failure modes: a typo (`no_port_stat`) that reads as configured while
configuring nothing, and a `[words]` declaration placed below a `[fn.*]`
header — TOML files it under that function, where it used to resolve to
nothing and surface one invocation later as `KeyError: undeclared variable`,
three layers from the cause. The refusal names each stray key's own line
(the containing header can sit far above it) and, when the stray is a
byte-identical duplicate of a live `[words]` declaration, says to delete it
rather than move it.

> **`call` is a claim about the binary, and a wrong one does not announce
> itself.** Arguments placed where the callee does not look mean it reads
> whatever was there, runs to completion, and returns a plausible number —
> every sentinel and budget check passes. Verified on real machine code:
> Carmageddon's `FUN_000d24b5` matches its predicted behaviour on 500/500
> cases as `cdecl32` and returns a clean, silent, wrong answer as
> `watcall32`. Run `binoracle abi <fn>` to determine it from the binary
> instead of asserting it, or sweep with `--check-abi` to have the
> contradiction refuse the run. See gaps.md U3.

### `in` names case keys, and only case keys

Every name in `in` must be a key of the case dict the generator yields — for
every case, not just the first. Dots are fine when the generator yields them
(`yield {"ad_page.ids": …}`); what is checked is membership, never spelling.
The sweep refuses a name no case carries, naming the column, the case index,
and the keys that case does have:

```
[fn.garage_screen_entry] in = 'ad_page.ids': case 0 carries no such key, so
the fixture would have a column with no values in it. …
```

The two mistakes it catches are a typo and a value the generator's `setup()`
pins once, listed in `in` as if the sweep varied it. A pinned value is not a
column: it reaches the port through the fixture's own `setup` block, which
exists so the consumer reads those numbers rather than re-deriving them.

Unchecked, either one survived the whole sweep and surfaced from a *later*
command as `KeyError: 'ad_page.ids'` inside the emitter — the same
several-layers-from-the-cause failure the stray-key refusal above exists to
prevent.

### `poke` — the timer interrupt a sweep does not have

```toml
[fn.show_message_box]
addr = "1001:3db4"
call = "far-cdecl"
poke = [{ after = 5000, var = "tick_lo", value = 1 }]
```

Write `value` into the declared variable `var` after `after` **executed
instructions**, counted from the entry of each call.

A DOS program shares its machine with a timer interrupt writing into DGROUP
behind its back. A sweep runs the function alone, so anything that spins
waiting for a counter it does not itself advance never returns — the sweep
hits `max_insns` and raises, and the routine is simply unsweepable. That is
gaps.md **G12**, found on SR2's `show_message_and_wait`, whose three exits are
all closed under a sweep: it drains its own keyboard and mouse latches one
call before it waits, and its timeout wants a tick nothing increments.

Three properties, each deliberate:

- **Timed in instructions, not wall time.** Same seed and `n` still give
  byte-identical output (B2). A wall-clock poke would make fixtures
  irreproducible, which is the one thing this tool may not do.
- **Reset per call.** The counter restarts for every case, so a poke fires
  once per row rather than once per sweep. Without that the first row would
  see it and no other would, and the rows of a sweep would not be comparable
  — worse than the poke not working, because it would be *inconsistently*
  wrong.
- **`var` is a declared name, never an address** (B4), and an undeclared one
  raises. So does `after = 0` — a write before the first instruction is an
  input, and belongs in `in`.

A backend that cannot serve a poke refuses the run rather than ignoring it: a
declared poke that silently does not happen produces a sweep that looks armed
and is not.

**A poke is a claim about the machine, not about the function.** It says
"something outside this routine would have written here by now". Use it for
what the hardware or another task really did — a tick, an input latch, a DMA
completion — and not to steer a routine past a branch you find inconvenient.
The second kind produces a fixture that proves the routine works given a
world that never existed.

### `[fn.<name>.emit]`

| Key | Default | Meaning |
|---|---|---|
| `rust_const` | `"VECTORS"` | Name of the emitted `const`. |
| `rust_elem` | `"i32"` | Element type of the emitted arrays (`"i16"`, `"i32"`, …). Must hold every value in the fixture. |
| `rust_vis` | `""` | Visibility prefix on the `const` (`"pub"`, `"pub(super)"`, `"pub(crate)"`). A fixture usually lands in a module of its own, and adding the keyword by hand would be a hand-edit to a file whose banner says not to. |
| `rust_scalar_out` | `false` | Emit a lone output column bare — `([i16; 10], i16)` — instead of as the degenerate one-element array `[i16; 1]`. |
| `banner` | `"the real FUN_<seg>_<off> running under Unicorn."` | The "Ground truth:" comment line. |

**On `rust_scalar_out`.** A hand-written harness naturally emits the scalar,
because a one-element array is a shape nobody writes on purpose. binoracle
emitted the array unconditionally, and that single pair of brackets was the
*entire* difference between it and `check_forecourt_autopilot.py` across all
240 rows — every value, sign and order already matched.

It is opt-in rather than the default because `rpm_to_speed` and the four
projectors also declare exactly one `out` and their consumers are written to
the array shape; flipping the default would move committed fixtures, which B1
forbids. Set it where the consumer wants a scalar.

Two misconfigurations are refused rather than ignored, because an ignored flag
emits a file that looks right and does not compile: more than one output
column, and a fixture with array-valued columns (that shape is one flat tuple
of typed columns, with no in/out bracketing for the flag to act on).

## `[tolerance]` — per-variable ULP slack for `diff`

```toml
[tolerance]
"powertrain.speed" = 2      # accept up to 2 representable steps
```

A 1990s binary computes float intermediates at x87's 80 bits; a modern port
computes at 64. Both follow their specifications and the low bits differ, so
bit-exact live comparison reports a correct port as broken.

**This is honoured by `diff` and ignored by `emit`.** A fixture records what
the original binary did, exactly — B1 and B2 are stated in bytes, and the
slack lives only where the mismatch is structural (docs/gaps.md U4).

Measured in ULPs rather than a relative epsilon, because an epsilon
calibrated near 1.0 is meaningless near 1e300 and absurd near a denormal.
Integers are never tolerated; a missing variable is never tolerated.

## `no_port_state` — output columns `diff` must not ask the port for

```toml
[fn.course_generator]
out = ["course_flags", "…", "9bc2", "9bc4", "ad0c", "ad0e", "ada2", "ada4"]
no_port_state = ["9bc2", "9bc4", "ad0c", "ad0e", "ada2", "ada4"]
```

`diff` is otherwise all-or-nothing per function: one column the port has no
state for and the entire routine goes uncompared, however many real columns
sit beside it. A named column is dropped from the shim header — so the port is
never asked for it — and from the comparison.

**Honoured by `diff` and `shrink`, ignored by `emit`.** A fixture records what
the original binary did, which stays true whatever the port happens to look
like; only the live comparison narrows.

**Every run says so.** The summary carries the count and the names:

```
240/240 cases match [12/18 columns; no_port_state: 9bc2, 9bc4, …]
```

A partial comparison that reads like a total one is the failure this key could
introduce, so the disclosure is not optional and not behind a flag.

### When it applies, and when it does not

A column belongs here when the port **has no state for it** — the mismatch is
structural and permanent. The originating case: a DOS routine leaves a far
pointer to the active draw surface in DGROUP, and the port passes its render
target as a parameter, so there is no variable anywhere holding that value and
never will be. Heap node addresses against Rust ownership are the same shape.

It does **not** apply because a column is noisy, or awkward, or because a run
is red. That is a divergence, and divergences are findings. The key is named
`no_port_state` rather than `ignore` for that reason: the claim it makes is
about the port's structure, and it should be uncomfortable to write when that
claim is false.

Two misuses are refused at load rather than honoured:

* a name that is not one of the function's `out` columns — a typo would
  otherwise read as "this column is excused" while excusing nothing;
* naming *every* `out` column — the resulting diff compares nothing and
  passes, which is worse than not wiring the function at all. Leave it to the
  fixture instead.

## Fixtures directory (convention, not configuration)

`binoracle verified` treats `fixtures/<fn>.jsonl`, beside the toml, as the
committed record that earns a function the `fixture` tier. Nothing else reads
it; `emit -o` chooses its own path. A file merely being present is weak
evidence, which is why the tier it earns is weak — it says a record exists,
not that anything agrees with it.

## `[map]` — the whole-binary atlas

Read only by `binoracle map`; every key optional except `seeds`.

| Key | Meaning |
|---|---|
| `seeds` | A file to scrape `FUN_<seg>_<off>` addresses from — typically the project's own symbol registry. Rows shaped `` | `FUN_1001_cb98` | `powertrain_step` | `` also contribute names. **Required**: a walk from the entry point alone stops as soon as the program dispatches through a pointer. |
| `names` | Curated variable names, read back in so regeneration never loses human work. |
| `out` | Where to write the generated document (overridden by `-o`). |

```toml
[map]
seeds = "$SR2PC_ROOT/docs/sr2-symbols.md"
names = "$SR2PC_ROOT/docs/sr2-data-names.toml"
out   = "$SR2PC_ROOT/docs/sr2-data-map.md"
```

### `[map.segment.<ghidra-seg>]`

What each 64 KB code chunk is for, and therefore how its functions must be
validated. Any chunk left undeclared shows up as `unclassified`, which the
report calls out — a function with no recorded policy is a gap, not a
detail.

```toml
[map.segment.1001]
label  = "game logic — hub, garage, economy, race sim, drive control"
bucket = "simulation"
```

| Bucket | Meaning |
|---|---|
| `simulation` | Sweepable logic; must be oracled |
| `renderer` | Validated by pixel comparison instead |
| `platform` | Talks to the OS/BIOS; replaced wholesale by the host |
| `runtime` | Language runtime; replaced by the host's standard library |

Behaviour overrides location: a function that executes an interrupt is
classified `platform` whatever chunk it sits in.

### The curated names file

```toml
[names]
"ds:871a" = "course_seg_ptr_0"   # evidence for the name goes in a comment
```

## Column labels

Emitted column headers use the *label* of a name — the part after the last
dot (`powertrain.speed` → `speed`; `8014` → `8014`). Keep labels unique
across `in`/`out` respectively; the (M3) shim protocol will speak full names.
