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

---

## Capability gaps

### G1 — There is one address model, and it is 16-bit segmented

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

**Closed when:** a flat `Layout` variant exists, `ds:` raises a clear error
on a flat target rather than silently adding `dgroup_lin = 0`, and the sr2pc
goldens still reproduce byte-identically (B1).

### G2 — A loaded binary is one lump of bytes at linear 0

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

**Closed when:** `Loader` returns a segment list (base, data, vsize, perms)
plus an entry point, `mz` is one segment at base 0, and a loader unit test
builds a multi-segment container with a hand-written fixup table and asserts
the fixups land.

### G3 — One ABI family, and the per-function `call` field is partly a lie

`Config.abi()` returns `abi.make("near-cdecl")` unconditionally. The comment
says why — `cdecl16` handles near and far internally, so a single instance
covers every function in a v1 config — and it is honest about the debt:
*"Revisit when a second family lands."*

The consequence is that `[fn.x] call = …` selects near vs far *within*
cdecl16 and cannot select anything else. A config cannot mix conventions.

**Cost:** blocks register-based conventions (Watcom `__watcall`), pascal,
stdcall, and any target that mixes.

**Closed when:** `Config.abi()` resolves per-function, and a config with two
functions under two different conventions sweeps correctly.

### G4 — Every value in the system is an integer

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

**Closed when:** the type grammar accepts `f32`/`f64`, `FnCfg` declares a
return type, the emitter writes float fixtures as bit patterns (never
decimal round-trips — B2), and **U4** has a written policy.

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

### G6 — No interrupt or syscall handling

Documented at `backends/unicorn16.py`. A swept function that issues `INT 21h`
mid-call will fault. sr2pc swept nine subsystems without ever needing one,
which is evidence that it's rare in the functions worth sweeping, not
evidence that it can't happen.

**Closed when:** a backend hook table maps interrupt → Python handler, driven
by a target that actually needs it.

### G7 — Nothing counts how much of the binary is actually verified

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

**Closed when:** a command reports verified bytes over image bytes with

* an explicit, documented definition of "verified" (a committed fixture at a
  recorded seed and n, or a passing `diff` against a shim, or both — the
  strength of the claim differs and the report should say which),
* the figure **weighted by `cov`**, or reported alongside it, so a
  half-swept function cannot count as a whole one,
* unverified bytes enumerated as leads, the way `map` lists unclaimed
  ranges, and
* a baseline file, so CI can fail on a regression rather than only on an
  outright divergence.

### G8 — Nothing refuses a function the backend cannot oracle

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

**Closed when:** the backend declares which instructions it cannot execute
faithfully, `run`/`emit` refuse a sweep that reached one, `cov` reports
denylisted opcodes in unreached blocks as a caveat on the fixture, and the
refusal is tested against a synthetic function built to contain one.

---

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

### U3 — That a wrong calling convention announces itself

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

**Closed when:** convention selection is *determined* rather than declared —
`probe` can do it, by calling with distinguishable sentinel values in
registers and on the stack and reporting which locations the callee actually
reads — and a mismatch between the determined and declared convention warns.

### U4 — That "the port matched" is a yes/no question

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

**Closed when:** that policy (or a better one) is written into
`config-reference.md` and `generators.md`, and enforced.

### U5 — That all mutable state lives in mapped memory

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

**Closed when:** the ABI zeroes or explicitly initializes the full
architectural state it does not otherwise define, including `FNINIT` for the
FPU, and a test asserts that running case *k* alone and running it after
*k−1* others give identical results.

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
