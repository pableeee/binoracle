# Interrupt services

What a swept function is allowed to ask the machine for, how it is declared,
and — the part that matters more — what is deliberately not here.

Scoped by `sr2pc/docs/tier-d-scope.md` (2026-08-10), which measured the
problem on a real target before anything was built. This document implements
that scope and records where the measurement stopped.

## The headline: it is two capabilities, not one

A blocked function is usually catalogued as "`int 0x21` handling is missing".
That is true of the **direct** call sites and misleading about everything
else. The trampoline every C-level DOS call in a Borland-built DOS program
goes through — `int86`/`intr`, SR2's `FUN_44b0_17b0` — takes the interrupt
number as a **runtime parameter** and assembles the instruction on its own
stack frame:

```
44b0:17b8  mov byte ptr [bp - 0xa], 0xcd    ; opcode INT
44b0:17bc  mov ax, word ptr [bp + 6]        ; <- the interrupt number, an ARGUMENT
44b0:17bf  mov byte ptr [bp - 9], al
44b0:17ca  mov byte ptr [bp - 8], 0xcb      ; RETF, so the built stub returns
44b0:17df  lea ax, [bp - 0xa]
44b0:17fa  lcall [bp - 0xe]                 ; far-call into the stack
```

So there are two capabilities, and they fail differently:

1. **Trap an `INT n` for arbitrary `n`, wherever the instruction physically
   lives.** Nothing about this is DOS-specific — the same trampoline carries
   `int 0x10` and every other BIOS call the C library wraps, which is why a
   *drawing* routine dies on what looks like a DOS problem.
2. **Answer the specific `(interrupt, AH)` pairs the target issues.**

A stub with (2) and not (1) leaves every routine that reaches the machine
through the trampoline exactly where it was.

Capability (1) costs nothing here. Unicorn's `UC_HOOK_INTR` traps on the
*executed instruction*, not on an address, so an `INT` assembled onto the
stack a microsecond earlier is trapped like any other.
`tests/test_interrupts.py::test_stack_built_int` assembles the trampoline
above, in miniature, and services a call through it — no game data, so it
runs on any checkout. Capability (2) is the tables in `src/binoracle/intr.py`,
and they stop where the measurement did.

## What is serviced

Nothing, unless `[interrupts]` declares it. Families, matching the
cost-ordered grouping the scope document measured over the 64 direct `int 21h`
sites in SR2's load module:

| Family | `AH` | What it is |
|---|---|---|
| `constants` | `0x00` `0x06` `0x0b` `0x19` `0x2a` `0x2c` `0x30` `0x4c` | A fixed answer from the config: version, date, time, current drive, console, terminate. No host state at all. |
| `vectors` | `0x25` `0x35` | Set/get interrupt vector, in a 256-entry table. Nothing fires out of it — a sweep has no asynchronous anything — and set/get is the whole of what an installer routine needs. |
| `memory` | `0x48` `0x49` `0x4a` | A paragraph-granular bump arena over a declared region (`[interrupts.heap]`). |

Those three rows were **25 of the 64 measured sites** and need no filesystem.

Two implementation notes worth knowing before reading the code:

* **The vector table is a Python dict, not memory at linear 0.** binoracle
  maps the load module *at* linear 0 (see `architecture.md`), so the address
  range a real IVT occupies holds the target's own bytes. Writing vectors
  there would corrupt the image.
* **Every answer is a constant from the config.** `AH=0x2c` reads the
  declared clock, never `time.time()`. A fixture whose rows depend on when
  the sweep ran is not reproducible, and B2 makes reproducibility ABI.

## What is not serviced, and why that is a measurement

**DOS file I/O** — `0x3c` `0x3d` `0x3e` `0x3f` `0x40` `0x41` `0x42` `0x43`
`0x44`, 35 of the 64 measured sites — is not implemented. A call to one
raises and names itself; it never returns a plausible zero.

That is not laziness, it is the scope document's own conclusion. Three things
are still unknown, and each changes what the right implementation is:

* **Which of those sites the oracle actually reaches.** The histogram counts
  sites *in the image*, not sites a fixture enters. The follow-up measurement
  (sr2pc, same day) mapped 54 of the 64 to owning functions and found **every
  one in platform C-library code** — the game issues no DOS call itself, and
  file I/O concentrates so hard that three library routines own 26 of the ~35
  sites. So the open question is not "which game function needs a filesystem"
  but "which library entry points do the blocked functions reach", which is a
  call-graph question over a handful of named targets.
* **Whether it needs to be writable.** `AH=0x40` (write) has 6 sites and
  `0x3c` (create) 1. If those are all save-game paths, a read-only virtual
  filesystem covers everything an oracle needs and is markedly less work.
  Nobody has checked.
* **What `tyre_swap_scene` actually issues.** It is *assumed* to need file
  I/O because it loads art. No trace confirms it. The scope document says in
  as many words: do not build the filesystem on the strength of that
  assumption.

**BIOS interrupts** — video, keyboard, mouse, timer — are not serviced
either. `int 0x10 AH=0x0d` reads a pixel; answering it means having a
framebuffer, and inventing one produces a fixture describing a machine that
never existed. What binoracle can do today is *reach* them and say precisely
which call, from where.

## `ignore`, and what it costs

`[interrupts] ignore = ["0x10"]` makes an interrupt perform no action and
return success. It exists because the alternative for an unimplementable
service is a hard stop, and a routine whose *only* obstacle is an `int 0x10`
that draws something the oracle does not read is genuinely sweepable without
video.

It is also the sharpest edge in this file. An ignored service that the
routine reads a **result** from returns whatever happened to be in the
registers, and the sweep records it as fact — the silent-garbage failure B6
exists to prevent, arriving through the front door with a declaration behind
it. Two properties keep it honest, and neither makes it safe:

* Ignored interrupts are counted **separately** from serviced ones, in the
  fixture header and in the line `run`/`emit` print. "Answered by
  declaration" and "deliberately did nothing" are different claims about a
  fixture and never share a number.
* It is per `(interrupt, AH)` if you write it that way (`"0x21/0x3d"`), so
  ignoring one call is not ignoring a family.

Ignore a call for its side effect. Never for its answer.

## Failure, when a service is missing

The old failure was a fault at a constant address that said nothing at all
(`gaps.md` G6). The new one is:

```
binoracle: openfile: unserviced int 0x21 AH=0x3d (DOS open file) at 1000:0092 (in the image)
  binoracle has no implementation of it. The DOS filesystem calls are
  deliberately absent — see docs/interrupts.md …
```

Every part of that is load-bearing: whose call it was, which service, the
site in Ghidra spelling, and whether the instruction was **in the image or
built at runtime**. The last one matters more than it looks — a reader who
greps the listing for the address of a stack-built `INT` finds nothing and
concludes the wrong thing. A missing *declaration* (a family that exists but
is not enabled) prints the config line that fixes it instead.

`--trace-calls` composes with all of this: an unserviced interrupt carries
the same call-site ring buffer a fault does.

## Two conventions the emulator does not give you for free

**The flags-still-pushed interrupts.** `int 0x25` and `int 0x26` return with
the flags left on the caller's stack rather than popped by an `iret`.
Borland's trampoline knows it and emits `inc sp; inc sp` after the built
`INT` for exactly those two (SR2 at `44b0:17d0`, writing `0x44 0x44 0xcb`).
An emulator that traps at `CD` never sees the difference; one that services
the built stub must push a flags word or leave SP two bytes high, after which
the `retf` pops the wrong word and the call dies somewhere unrelated to the
cause. `intr.LEAVES_FLAGS_PUSHED` is that list.

**Per-case reset.** The machine's state — vectors, arena, console — is
snapshotted and restored alongside emulator memory, so a vector one case
installs is invisible to the next. Without it, row 2 of a sweep would differ
from row 1 for a reason no input column explains (B2).

## The B8 check

`UC_HOOK_MEM_READ` corrupts x86-16 execution in Unicorn 2.1.4, which is why
every hook in this project has to be measured before it is trusted rather
than assumed clean.

Measured for `UC_HOOK_INTR`: the three golden SR2 sweeps —
`powertrain_step`, `traffic_mover`, `forecourt_autopilot`, 720 cases, none of
which issues an interrupt — produce **byte-identical** rows with the hook
installed and without it. It also costs nothing per instruction: unlike
`UC_HOOK_CODE`, it fires once per interrupt.

The hook is still installed only when a config declares `[interrupts]`.
binoracle services what a config declares and nothing else, and a target
without the section keeps exactly the behaviour it had.

## Adding a service

`src/binoracle/intr.py`, and it should be a small diff: a handler taking
`(machine, cpu)`, an entry in `DOS` naming its family, and a test on the
synthetic image in `tests/conftest.py` (`dos_project`). A handler may read
and write registers, read and write memory, set CF/ZF and push a word — it
cannot move the instruction pointer, because servicing an interrupt is not a
place to redirect control flow.

A new *family* is a new name in `intr.SERVICES` and a row in the table above.
An unknown family name in a config is refused at load time: a misspelling
that silently left the family unserviced would look enabled.
