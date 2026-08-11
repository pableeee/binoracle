# Architecture

binoracle is four small protocols and a run loop. Everything else is a
concrete implementation of one of the four, or a renderer of the loop's
output.

```
oracle.toml ──> Config ──┬──> Target    (binary bytes + address model)
                         ├──> StateMap  (names ↔ typed locations)
                         └──> FnCfg     (address, ABI, generator, in/out)

generator.py ──> setup(mem) / cases(rng, n) / apply(mem, case)

runner.run(cfg, fn, n, seed):
    backend = Backend(target, abi)        # Unicorn today; the pluggable seam
    setup(mem)                            # per-run constants (tables, course…)
    backend.snapshot()                    # pristine baseline INCLUDING setup
    for case in cases(rng, n):
        backend.reset()                   # restore snapshot
        apply(mem, case)                  # pokes, by name
        backend.call(fn)                  # via Abi (sentinel-return trick)
        read fn.out                       # peeks, by name, typed/signed
    ──> Fixture (JSONL: header + rows)
            ├──> emit.rust    → const tables for the port's test suite
            ├──> Fixture.save → canonical JSONL
            └──> (M3) shim diff / shrink
```

## The four protocols

### 1. `Target` — the address model (`target.py`)

Owns the load-module bytes and the segment math. The convention (inherited
from sr2pc, where it was verified against the real DGROUP tables):

* load module mapped at physical linear 0
* a *real* segment S addresses physical `S*16`
* Ghidra CODE segments carry an image base: `real = gseg - ghidra_base`
* DGROUP's segment is already real — **never** rebased

Getting these two conventions crossed is the classic first bug of every
hand-rolled harness; the arithmetic lives in exactly one place so it can only
be wrong in one place.

Two address models share this protocol, chosen by `arch`. A flat 32-bit
target declares `ghidra_base = 0` and addresses functions as `gseg = 0` with
a linear offset, which makes the arithmetic above the *identity* — the
segmented path degenerates rather than being bypassed, so both models run
the same code. Above `Target`, `lm` is one contiguous image indexed by
**linear** address in either case, which is why `cov`, `probe` and `atlas`
carried across to x86-32 needing nothing but their disassembly mode.

### 1b. `Loader` — what bytes go where (`loaders/`)

Returns an `Image`: a list of `Segment(base, data, vsize, perms)` plus an
entry point. Nothing else — it does not map memory, know the architecture,
or place the stack.

`vsize` may exceed `len(data)`; the difference is zero-fill the container
declares but does not store. A loader that sizes an object by its stored
pages silently drops its BSS, and the first write to an uninitialized global
lands outside the image, surfacing much later as something else entirely.

Relocations are applied here or counted here. `Image.applied` and
`Image.unapplied` (by reason) are both reported, because a container with
zero of each is either statically bound or misparsed, and those look
identical from above unless the numbers are printed (B8).

MZ is the degenerate case — one segment at base 0 — which is the test that
the generalization did not cost the older format anything.

### 2. `Backend` — reset / poke / call / peek (`backends/`)

The seam that decides what binoracle can generalize to. The protocol is
deliberately emulator-agnostic:

```python
snapshot()                  # capture pristine per-case baseline
reset()                     # restore it
mem_read(lin, n) / mem_write(lin, data)
call(fn, args) -> int       # raw unsigned return value
```

v1 ships `unicorn16` (x86-16 real mode). Two other backend *shapes* already
exist in the wild and are the generalization targets:

* **reference-build** — a known-good reimplementation compiled and called
  directly (the ReGameDLL oracle shape from decomp projects). No emulator at
  all; "the oracle" is a library.
* **trace** — a debugger-enabled emulator driven externally and scraped
  (the SkyRoads dosbox-x pty harness shape). For state too entangled to set
  up synthetically.

Neither is scheduled; the point of the protocol is that adding one touches
nothing above this seam.

#### Optional: interrupt services

A function that asks the machine for something — DOS, BIOS — has nothing to
ask. `Unicorn16Backend.install_interrupts(machine)` is the optional capability
that gives it an answer: a `UC_HOOK_INTR` in front of every `INT`, dispatching
to an `intr.Machine` built from the config's `[interrupts]`. Installed only
when a config declares the section.

The seam is placed at the *backend* rather than inside the ABI because the
trap is a property of the machine, not of the calling convention, and because
the hook has to see an `INT` **the program assembled at runtime** — Borland's
`int86` trampoline builds `INT n; RETF` on its own stack frame from an integer
argument, so no scan of the image can find the instruction. Trapping on the
executed instruction rather than on an address gets that for free.
`docs/interrupts.md` is the normative document: what is serviced, what is
deliberately absent, and the B8 measurement that justified the hook.

`call()`'s return type stays a single int on purpose — every caller relies on
that. One optional extension exists alongside it: a backend may set
`last_regs` (a `dict[str, int]`) after `call()` returns, for the one case
that needs more than the accumulator — a routine that hands back a far
pointer in `AX:DX` rather than scalars (see `StateMap`'s `call:seg=..,off=..`
struct base, below). `unicorn16`'s far-cdecl path sets it; nothing reads it
unless a config declares a struct that needs it, and a backend that doesn't
set it fails loudly rather than silently, the same way `arm_pokes` and
`trace_calls` do for their own optional capabilities.

### 3. `Abi` — how to call one function (`abi/`)

Builds the stack frame, points CS:IP at the function, arranges the **sentinel
return**, extracts the return value. v1: 16-bit near/far cdecl.

The sentinel-return trick (see `abi/cdecl16.py` for the full story): you
can't breakpoint "the function returned", so you *choose* the return site —
a fake return address pointing at a trap location emulation is told to stop
at. Far calls trap on a whole reserved segment; near calls trap on offset
0xFFF0 of the callee's own segment.

A call that stops anywhere *other* than the sentinel (instruction budget
exhausted, runaway loop, wrong address, wrong convention) **raises** — it
does not return garbage AX. The hand-written predecessor silently returned
AX here; this port closes that trap, and
`tests/test_backend_synthetic.py::test_runaway_call_raises…` keeps it closed.

### 4. `StateMap` — names for state (`state.py`)

Resolves every declared variable (`[words]`, `[struct.*]`) to an absolute
linear address plus a type. Everything above it speaks names
(`powertrain.speed`), never addresses. Two properties worth calling out:

* **Signedness is a declared view, not a call-site decision.** `i16` reads
  sign-extend, writes mask. The predecessor scripts applied `s16()` by hand
  at each read — forget one and your fixture silently records 65531 for -5.
* **Arrays are first-class** (`u16[5][12]`, row-major, nested or flat
  values), because real targets keep tables (gear ratios, band tables) that
  cases must install.
* **Almost every base is fixed at load time — one isn't.** A struct declared
  `base = "call:seg=dx,off=ax"` cannot resolve when `StateMap` is built: the
  address is wherever the *next* call returns, and it moves every case. Its
  fields are parsed and held unresolved; `Runner.eval` calls
  `StateMap.resolve_dynamic` once per case, after `backend.call()` and before
  `out` is read, binding them to that case's own pointer. This is the one
  place state resolution isn't eager, and it stays that way only for structs
  that declare this base — everything else still resolves once, as before.
  See `docs/config-reference.md`'s "`call:seg=..,off=..`" section.

## The run loop's two non-obvious choices

**Snapshot-after-setup.** `setup()` writes per-run constants; the snapshot is
taken *after*, so every `reset()` restores binary image + constants in one
memcpy. Semantically identical to the predecessor's fresh-emulator-per-case,
and the reason a 240-case sweep runs in ~60ms instead of ~a minute. It also
reverts anything the swept function scribbled anywhere — not just the fields
someone remembered to re-poke.

**Lazy case consumption.** `cases(rng, n)` is drawn one case at a time, each
fully executed before the next — the same interleaving as the scripts this
replaces, so a shared seed reproduces their exact sequences. Nothing else in
the run touches the RNG. Reproducibility is the product; treat the RNG
discipline as ABI.

## Fixtures vs. live diff

Two ways to use the same oracle, with different reach:

* **Emitted fixture** — proves the port matches at the cases swept when the
  fixture was generated. Cheap, offline, lives in the port's test suite, no
  binary needed at test time. This is the default.
* **Live `diff`** — runs both sides on every case as it goes, so the sweep
  can be as wide as you have patience for, and a divergence can be handed
  straight to `shrink`. Needs the binary and a port shim.

Fixtures are the regression net; diff is the debugging tool. `shrink` is why
diff earns its keep: a random 26-field divergent state says *that* the port
is wrong, the minimal case usually says *why*.

## Design decisions with scars attached

These are inherited from the projects binoracle was extracted from; each one
cost real debugging time there. They're encoded in defaults and docstrings:

* **SS == DS by default** (`Layout.stack`). Small-model C passes near
  pointers to stack locals into helpers that dereference them via DS. A
  separate stack segment silently redirects those writes to DS:<offset>
  garbage. (Discovered in sr2pc while porting the engine-power scaler; the
  symptom was subtle value corruption, not a crash.)
* **No relocation in the MZ loader** — deliberate; the load-base-relative
  segment convention makes it unnecessary for calling functions. The failure
  mode if a function chases a stored absolute far pointer, and the fix, are
  documented in `loaders/mz.py`.
* **No INT handling.** Nine swept subsystems in sr2pc never needed it.
  When a target does, the hook belongs in the backend (an INT → handler
  table), post-v1.
* **Setup data goes into the fixture** (`meta.setup`). Synthetic tables used
  to exist as *the same LCG recurrence maintained in two languages*, with a
  comment begging them to stay in step. The fixture carrying the actual
  values lets the port read instead of re-derive.

## What lives where (module map)

| Module | Role |
|---|---|
| `config.py` | oracle.toml → typed `Config`; factories for Target/StateMap/Abi |
| `target.py` | `Layout` + `Target`: the address model |
| `state.py` | type/location grammar, `StateMap`, typed reads/writes |
| `loaders/` | binary file → load-module bytes (`mz`, `le` for DOS/4GW) |
| `backends/` | the Backend protocol; `unicorn16` (real mode), `unicorn32` (flat) |
| `abi/` | the Abi protocol; `cdecl16` (near + far), `flat32` (cdecl32 + Watcom register) |
| `intr.py` | machine services a swept function may ask for (docs/interrupts.md) |
| `runner.py` | `Runner` (evaluate one case) + the sweep loop; `MemView`/`RegionView` (what generators see) |
| `fixture.py` | canonical JSONL fixture format |
| `emit/` | fixture renderers; `rust` (const tables) |
| `gen.py` | tiny stdlib for generator modules (`lcg16`) |
| `shim.py` | drives a port shim (docs/shim-protocol.md) |
| `diff.py` | oracle vs port over a sweep; `Divergence`, `DiffReport` |
| `shrink.py` | minimize a divergent case |
| `cov.py` | static CFG discovery + sweep coverage |
| `probe.py` | which state a function reads and writes |
| `disas.py` | static disassembly of a function and its callees (the only command that runs nothing) |
| `abicheck.py` | determines the calling convention from the binary instead of trusting the config |
| `verified.py` | verified-byte share, tiers, and the CI baseline ratchet |
| `denylist.py` | instructions the emulator does not compute like hardware, so a run using one is refused rather than recorded |
| `atlas.py` | whole-binary inventory: call graph, globals, dispositions |
| `emit/datamap.py` | renders an atlas as the document a project commits |
| `cli.py` | `binoracle run/emit/diff/shrink/cov/disas/probe/abi/map/verified` |

## Observation must not change the result

`probe` reports reads and writes from *different* sources, and the asymmetry
is forced rather than chosen: **`UC_HOOK_MEM_READ` corrupts execution in
Unicorn 2.1.4's x86-16 mode.** With one installed, SR2's `FUN_1001_cb98` runs
away and faults on 6 of 40 cases that are clean without it — and clean with
`UC_HOOK_MEM_WRITE` or `UC_HOOK_CODE` installed instead. Writes are therefore
taken from the write hook (exact, indexed accesses included) and reads by
decoding the instructions that actually executed.

The general rule this instance of: an instrument that perturbs the thing it
measures is worse than a narrower instrument that does not. Where the narrow
instrument cannot see something — reads through a register, indirect branch
targets — the gap is *counted and printed*, never silently excluded from a
denominator.

## A fault names where it stopped; `--trace-calls` names how it got there

Two different underlying causes can produce the identical stopping address —
the constant DOS-trap address on an unhandled `int 21h`, or a jump table gone
wrong — and the bare CS:IP a fault reports cannot distinguish them (G14).
`trace_calls`, like `trace_instructions`, is an optional Backend capability:
`Unicorn16Backend.trace_calls(depth)` arms a ring buffer of the last `depth`
call/return sites over `UC_HOOK_CODE` (B8's vetted-clean hook), and
`cdecl16`'s fault path appends it, in Ghidra spelling, when armed. `binoracle
run/emit/diff --trace-calls [DEPTH]` wires it from the CLI; meant for `-n 1`,
isolating one fault, not for reading alongside a passing sweep.

Classification reads the **static** image (`target.lm`), the same assumption
`cov`'s disassembly already makes — this binary does not self-modify code —
so the common case (not a call/ret) costs a bytes index, not a live memory
read. On the rare instruction Unicorn is executing when it faults, the code
hook fires several times for that one address before the exception reaches
Python; a ring buffer that does not filter this fills entirely with retries
of the last instruction and loses everything before it, so consecutive
identical entries are dropped — safe, because a call/ret opcode occurring
twice in a row at the same address can only be that retry, never real control
flow (a call unconditionally transfers control elsewhere).

## Coverage is backend-specific, deliberately

`cov` asks the execution engine what it did, which no generic protocol can
abstract. It is therefore an *optional* Backend capability
(`trace_instructions`); `cov` checks for it and says so when a backend cannot
answer. A future reference-build backend would report through the same
`Coverage` shape but source it from gcov, not from CPU hooks.

The static half (`cov.discover`) is a capstone worklist disassembly from the
entry point — no Ghidra export, so no second source of truth to keep in sync.
Calls are not followed: a callee is its own function, and sweeping it is a
separate question (give it its own `[fn.…]` entry).

**Indirect branches are followed where the shape allows it, and counted where
it does not.** `jump_table_targets` (`cov.py`) recognises the Borland
`jmp word ptr cs:[reg + disp]` switch and tries three placements for the
table in order — at the displacement, biased when a `ja`/`jae`-style guard's
default arm marks where the table ends (the switch's lowest case need not be
zero), and inline immediately after the jump when there is no guard to derive
a bias from. The entry count itself is not always the guard's bound read
literally: it can count already-doubled index units rather than cases (a
`cmp` with no `shl` between it and the jump), and when there is no guard at
all — an index computed from a byte with no comparison in it — the table's
end is still the function's own entry point, which the walk already knows.
Every candidate is checked twice before it is trusted: every entry must land
within `_TABLE_REACH` of the table (an "arm" on the far side of the segment
is code read as an offset) and every entry must decode; a table with even one
bad entry is refused **whole**, and the refusal names how many entries failed
and which ones, not just the first — a table that is mostly right and a table
that was never one look identical if only the first failure is reported.
`jmp` through a frame slot (`[bp-8]`) is diagnosed separately: it is a
computed target, not a missing table, and no amount of table-following
resolves it. What remains genuinely unresolved — a jump through a bare
register, or a table shape not yet seen — is counted and reported rather
than dropped, because the denominator has to be honest or the percentage is
worse than useless (`docs/gaps.md` G10).

## Growth axes (in intended order of arrival)

1. ~~**Second ABI**~~ — landed (`cdecl32`, `watcall32`); ABI now resolves per
   function, so a config may mix families.
2. ~~**Second architecture/loader**~~ — landed (x86-32 flat + LE). ELF/PE
   remain, and are now a loader each rather than a redesign.
3. **Float state** (`f32`/`f64` in the type grammar, a declared return type,
   and a comparison policy) — the blocker for real physics targets.
4. **Reference-build backend** — the untested half of the Backend seam.

The first two required widening the `Loader` protocol and threading the
function through `backends.make()`; the run loop was untouched, which is
what B5 predicted and is the only real evidence the seams were in the right
places.

What each one is actually blocked on — and, more importantly, which of the
tool's current assumptions have never been tested — is enumerated in
[gaps.md](gaps.md). The short version: growth axis 1 needs the per-function
ABI resolution that `Config.abi()` currently short-circuits; axis 2 needs the
`Target` and `Loader` protocols to stop assuming "one lump at linear 0"; and
both need to know whether the emulator's floating-point arithmetic can be
trusted, which nobody has established, because no function swept to date
contains a single float instruction.

## Related work: where this sits

Verifying a reimplementation against a binary you have no source for splits
into two approaches, and which one is available to you is decided by the
target, not by preference.

**Structural — compare the code.** Build your reimplementation, disassemble
it alongside the original, and diff the instructions. A function is verified
when its assembly matches. [reccmp](https://github.com/isledecomp/reccmp)
(from the LEGO Island decompilation) is the mature example: functions are
matched by source annotations (`// FUNCTION: LEGO1 0x100b12c0`), and it
reports a per-function match percentage, plus vtable layout, global data
placement, stack frames and DLL exports.

**Behavioral — compare the results.** Execute the original, execute the
reimplementation, compare outputs over a swept input domain. binoracle.

The trade is stark, and worth stating plainly rather than defensively:

* Structural comparison is **much cheaper per function** — annotate, build,
  run, no human input beyond the annotation — and a 100% match is close to a
  proof of equivalence. A passing sweep is evidence, which is weaker.
* Structural comparison **requires your build to target the original's ISA
  with a compiler of the era** (reccmp: "C++ compiled to 32-bit x86 with old
  versions of MSVC… Other compilers, languages and architectures are not
  supported"). That is inherent to the approach, not a roadmap item.
* Structural comparison verifies **layout**, which is not a computation and
  has nothing to sweep. binoracle cannot see it at all, and shouldn't try.
* Behavioral comparison is the only option when the port is not a matching
  decompilation — a different language, a different architecture, a
  refactor — which is the case for every consumer binoracle has (sr2pc is
  Rust) and most non-decomp ports.

The two compose in one specific place. A structural project sitting at 94%
knows *that* the remaining functions differ, not whether the difference
matters — instruction scheduling versus a genuinely wrong answer. Sweeping
exactly the non-matching list separates cosmetic from semantic, which neither
approach does alone.

What binoracle takes from that side of the family is the **denominator
discipline**: reccmp's central artifact is a single number over the whole
binary, tracked against a baseline, and it is a project-management artifact
as much as a technical one. `map` already applies that instinct to
*discovery* (bytes claimed by known functions). Applying it to *verification*
is an open gap — see G7 in [gaps.md](gaps.md).
