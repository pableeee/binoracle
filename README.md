# binoracle

**Differential testing for binaries you don't have source for.**

You are reverse-engineering a binary — a DOS game, a firmware blob, a codec —
and rewriting it as native code. How do you *prove* the rewrite matches, when
you can't diff source and the port will never be byte-matching ASM?

binoracle's answer: **the original binary is the specification, so execute
it.** Load the real machine code into an emulator, call the actual function
under test with thousands of controlled inputs, read back what it did, and
turn those runs into fixtures your reimplementation is tested against.

```
                      oracle.toml            generator (.py)
                 "what/where things are"   "what inputs matter"
                            \                   /
                             v                 v
  original binary ──> [ binoracle: load, call, sweep, record ] ──> fixture
                                                                      │
                                              your port's test suite ─┘
                                              (emitted Rust consts, JSONL,
                                               or a live diff via a shim)
```

This is strictly stronger than tracing a live run: a sweep covers the whole
input domain of a function in milliseconds, deterministically, headless.

## Status

Early but real, and in production use on [sr2pc](../sr2pc) (a *Street Rod 2*
reverse-engineering / native port):

* binoracle reproduces, **byte-identically**, both fixtures that sr2pc's
  hand-written oracle harnesses generate from the original DOS executable —
  the powertrain controller (`FUN_1001_cb98`) and the traffic mover
  (`FUN_1001_d4cc`). That parity is a permanent CI test
  (`tests/test_golden_sr2pc.py`).
* Via a shim, sr2pc's Rust port has been diffed live against the real machine
  code over **5000 fresh cases per function** — far beyond the 240 vectors
  its committed fixtures hold — and a deliberately injected off-by-one was
  caught and shrunk to a case that explains itself.
* On sr2pc's binary, `cov`/`map`'s static walk now follows the Borland switch
  (`jmp word ptr cs:[reg + disp]`) in every placement seen so far — at the
  displacement, biased, or inline with no guard at all — and refuses the rest
  whole rather than trusting part of a table: indirect jumps followed 4 → 11
  of 15, declined 15 → 8, with every remaining decline named as a shape this
  resolver does not attempt ([roadmap M11](docs/roadmap.md), [gaps G10](docs/gaps.md)).

| Area | State |
|---|---|
| x86-16 real mode (Unicorn), MZ loader, near/far cdecl | ✅ working |
| x86-32 flat (Unicorn), LE loader (DOS/4GW), cdecl32 + Watcom register ABI | ✅ working |
| Named state (structs, words, arrays + elements, signed views) | ✅ working |
| Sweeps → JSONL fixtures → Rust const emitter | ✅ working |
| `diff` / `shrink` against a live port shim | ✅ working ([protocol](docs/shim-protocol.md)) |
| Basic-block sweep coverage (`cov`), incl. Borland jump-table following | ✅ working — 11 of 15 indirect jumps followed on sr2pc; the rest are counted, not dropped ([gaps](docs/gaps.md) G10/G13) |
| State read/write tracing (`probe`) | ✅ working |
| Calling-convention determination (`abi`) | ✅ working |
| Whole-binary atlas (`map`) | ✅ working |
| Verified-byte share + CI baseline (`verified`) | ✅ working |
| Scheduled mid-call writes (`poke`), for state a sweep can't otherwise advance | ✅ working ([config](docs/config-reference.md#poke--the-timer-interrupt-a-sweep-does-not-have)) |
| Machine services for a swept function (`[interrupts]`) — `int 0x21` constants/vectors/memory, incl. an `INT` the target builds on its own stack | 🟡 partial — DOS file I/O and BIOS are deliberately absent and refuse loudly ([docs](docs/interrupts.md)) |
| Call-site tracing on fault (`--trace-calls`) — a fault names where it stopped, this says how it got there | ✅ working ([gaps](docs/gaps.md) G14) |
| Other architectures / loaders / ABIs | ELF/PE remain: one loader each ([architecture](docs/architecture.md)) |
| Float state, arguments, returns (f32/f64) | ✅ working — bit-exact end to end; x87 arithmetic measured against silicon, and the instructions that disagree are refused rather than recorded ([gaps](docs/gaps.md)) |

## Install

```sh
git clone <this repo> && cd binoracle
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest        # unit tests run anywhere; the golden test needs an sr2pc checkout
```

Requires Python ≥ 3.10 and [Unicorn](https://www.unicorn-engine.org/) ≥ 2.0
(installed automatically).

## Quickstart

Three pieces, three responsibilities:

**1. `oracle.toml` — the facts.** Which binary, how memory is laid out, where
the function lives, what the state is called:

```toml
[target]
image  = "build/GAME_UNPACKED.EXE"
loader = "mz"
arch   = "x86-16"

[target.layout]
ghidra_base = 0x1000     # Ghidra's image base, in paragraphs
dgroup      = 0x3e08     # the data segment everything is addressed against

[struct.powertrain]
base = "ds:0xa1e4"
[struct.powertrain.fields]
speed = "0x00:i16"       # i16 = stored as 16 bits, read back signed
rpm   = "0x0e:i16"

[words]
ticks = "ds:0xa1be:u16"

[fn.powertrain_step]
addr = "1001:cb98"       # Ghidra's FUN_1001_cb98
call = "near-cdecl"
generator = "generators/powertrain_step.py"
in  = ["speed", "rpm", "ticks"]
out = ["powertrain.speed", "powertrain.rpm"]
```

**2. A generator — the domain knowledge.** A small Python module that knows
what a *plausible* input state looks like (this is the one thing no tool can
know for you):

```python
def cases(rng, n):
    for _ in range(n):
        speed = rng.randint(0, 130)
        yield {"speed": speed, "rpm": 23 * speed, "ticks": rng.randint(0, 6)}

def apply(mem, case):                       # optional; default is 1:1 pokes
    mem.set("powertrain.speed", case["speed"])
    mem.set("powertrain.rpm", case["rpm"])
    mem.set("ticks", case["ticks"])
```

**3. The tool — everything else.**

```sh
binoracle run  powertrain_step -n 240 --seed 42          # sweep + summary
binoracle emit powertrain_step --format rust -o fx.rs    # fixture for your port's tests
binoracle emit powertrain_step --format jsonl -o fx.jsonl
binoracle emit author_mode8_strip --indent 0 -o fx.rs        # module-level const
```

The emitted Rust is a plain const table your test iterates over:

```rust
const SPEED_VECTORS: &[([i32; 26], [i32; 10])] = &[
    ([0, 56, 1288, /* … */], [67, 1553, /* … */]),
    // … one row per swept case: (inputs, what the real binary did)
];
```

## Live diff, and shrinking a failure

A fixture proves the port matched at the cases swept when it was generated.
To sweep as wide as you like — and to get a *small* failing case back — give
binoracle a **shim**: a little binary your port provides that reads cases on
stdin and answers with results ([protocol](docs/shim-protocol.md)).

```
$ binoracle diff add -n 200 --seed 1 --shim ./oracle-shim --stop-after 1 --shrink
case #1:
  sum: oracle=199 port=200
  in: {'a': 195, 'b': 4}
1/2 cases match — 1 divergent

shrinking the first divergence...
minimized in 2 round(s), 19 evaluations:
  * a: 195 -> 100
  * b: 4 -> 0
```

The random 2-field state that failed becomes the boundary case that explains
why. On a real function with 26 correlated fields, that difference is the
whole debugging session. `diff` exits non-zero on divergence, so it also
works as a CI gate.

## Is your sweep actually exhaustive?

A sweep that never enters half the function is quietly lying, and the fixture
it emits inherits the lie. `binoracle cov` disassembles the function, runs the
sweep with an instruction trace, and reports what never ran — plus the branch
guarding each unreached block:

```
$ binoracle cov powertrain_step -n 240 --seed 20260726
powertrain_step (FUN_1001_cb98) — 240 cases
  blocks:       72/79 (91%)
  instructions: 236/252 (94%)

7 block(s) never reached:
  1001:cdb0  mov ax, word ptr [0xa206]
      <- 1001:cda9 `je not taken` (reached)
  ...
```

That first one is real: `DS:0xa206` is the automatic-gearbox shift point, and
the generator pins automatic transmissions off — a documented gap the tool
found on its own. The rest of the list is the actionable part: branches of the
original binary that no fixture vector has ever executed, so nothing yet
proves the port implements them.

## What does this function even touch?

Before you can write a generator you have to know which globals a routine
reads and writes — and that is also the first question when the routine is
unidentified. `binoracle probe` runs it and reports:

```
$ binoracle probe powertrain_step -n 40 --seed 20260726
powertrain_step (FUN_1001_cb98) — 40 case(s)
  30 DGROUP address(es) touched; 451 stack write(s) filtered

DGROUP state:
  addr      r/w  reads  writes  site(s)              name
  ds:9706   rw     160       4  1001:cd58, 1001:cdb9 shift_rpm
  ds:a1e4   rw     106     121  1001:cb8f, 1001:cbc0 powertrain.speed
  ds:871c   r-      64       0  1001:cc97
  ...

2 touched but NOT declared in oracle.toml — cases leave these at whatever
the image held:
  ds:871a(r-), ds:871c(r-)
```

Those last two are a real finding: `DS:0x871a`/`0x871c` appear nowhere in the
project that owns this binary, yet the function reads them on every call.

It needs no generator and no `[fn.…]` entry at all — `binoracle probe
1001:c6f6` runs the routine on the image's own state, so an unidentified
routine can be placed in a subsystem in seconds.

One caveat, and the report states it rather than leaving you to notice: a
routine that takes **arguments** called without any reads whatever the stack
held, and often runs away and faults. Everything probe then shows is what
*ran*, not what that function does. When every case faults, reach for
`binoracle abi` to settle the convention before believing the address list.

## What's in here, and what haven't we looked at?

Every command above asks about a function you already know about. `binoracle
map` asks what the binary *contains* — because reading code only ever finds
what you went looking for, and nothing tells you what you've missed.

```
$ binoracle map
docs/sr2-data-map.md: 802 functions (+525 newly discovered), 1171 globals in
924 runs (34 named, 890 provisional), 75% of the image claimed
```

It seeds from your existing notes (any file mentioning `FUN_<seg>_<off>`),
closes the call graph, and writes a Markdown document your project commits:
every function with a **recorded disposition**, every global with its readers
and writers, and the unclaimed byte ranges that are your discovery leads.

Two design points worth knowing:

- **Seeding is mandatory, not a convenience.** A walk from SR2's entry point
  finds 7 functions and stops, because the C runtime reaches `main` through a
  pointer. Seeded from the project's notes, the same walk reaches 443.
- **Bytes are the denominator, not functions.** You never know the true
  function count — that's the problem. The file size is a fact, so the atlas
  reports what fraction of the image sits inside a known function, and lists
  the gaps.
- **Two discovery mechanisms, because one is not enough.** Following calls
  finds only what something calls directly. Dispatch tables are resolved by
  *running* the initialiser that fills them (they are empty in the file) and
  reading emulated memory; then unclaimed regions are mined for function
  prologues. On SR2 that took coverage from 51% to 75% and found 322
  functions nothing calls.

Unnamed globals get provisional names derived only from *who touches them*
(`p_move_other_car_shared3_r1`), never from what the code appears to mean.
Curated names live in your repo and are read back in.

## Documentation

| Doc | What's in it |
|---|---|
| [docs/architecture.md](docs/architecture.md) | The four protocols, data flow, design decisions and their scars |
| [docs/config-reference.md](docs/config-reference.md) | Every `oracle.toml` key |
| [docs/generators.md](docs/generators.md) | The generator contract, with the SR2 powertrain as the worked example |
| [docs/shim-protocol.md](docs/shim-protocol.md) | The live-diff protocol a port implements (M3, spec ahead of code) |
| [docs/roadmap.md](docs/roadmap.md) | Milestones with exit criteria |
| [docs/gaps.md](docs/gaps.md) | What the tool can't do, and what it assumes without having checked |

## What binoracle is not

- **Not for matching decompilations.** If your project proves equivalence by
  compiling to byte-identical ASM (SM64-style), you have a stronger tool
  already — [reccmp](https://github.com/isledecomp/reccmp) is the mature one,
  and a 100% instruction match beats any finite sweep. That approach needs
  your build to target the original's ISA with a compiler of the era, which
  is exactly when it isn't available; see
  [architecture.md](docs/architecture.md#related-work-where-this-sits) for
  the trade in full.
- **Not a whole-program tester.** It validates *functions*, one at a time.
  "Does the game feel right" is a different discipline (screenshot/pixel
  oracles — deliberately out of scope here).
- **Not a Ghidra replacement.** You still do the reverse engineering: finding
  the function, naming its state, knowing its domain. binoracle turns that
  knowledge into proof, it doesn't produce it.

## Provenance

Extracted from the validation machinery of [sr2pc](../sr2pc) (Street Rod 2 RE
/ native port), which built the same harness shape twice before this and got
tired of it — and informed by [SkyRoads-Codex](../SkyRoads-Codex)'s
dosbox-debugger oracle, whose job the trace backend will eventually absorb.
The lessons those projects paid for (SS==DS, the sentinel return, the Ghidra
segment rebase) are documented where the code enforces them.

No game data lives in this repository, ever. Golden tests locate a local
sr2pc checkout via `$SR2PC_ROOT` and skip cleanly when it's absent.

## License

MIT — see [LICENSE](LICENSE).
