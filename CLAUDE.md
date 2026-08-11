# CLAUDE.md — binoracle

Differential testing for binaries without source: load the original binary
into an emulator, sweep individual functions with controlled inputs, record
fixtures the reimplementation is tested against. Start with
`docs/architecture.md`; `docs/roadmap.md` has milestone status.

## Invariants

- **B1 — The golden tests are the specification.** `tests/test_golden_sr2pc.py`
  proves byte-identical parity with sr2pc's committed fixtures. Any change
  that moves those bytes is a bug by definition (the emitter's *banner* lines
  are the only sanctioned difference; comparisons anchor at the `const`
  line). New capability must never change existing fixture output.
- **B2 — Reproducibility is ABI.** Same seed + n ⇒ byte-identical fixture.
  The runner touches the RNG nowhere outside `cases(rng, n)`; cases are
  consumed lazily (one executed before the next is drawn). Documented in
  `docs/generators.md` "RNG discipline" — changing this breaks every
  downstream fixture silently.
- **B3 — Never commit target binaries or game data.** Golden configs reach
  binaries via env vars (`$SR2PC_ROOT`); golden tests skip cleanly when the
  checkout is absent. Generated fixtures containing only numbers are fine.
- **B4 — Names above, addresses below.** Nothing above `StateMap` does
  address arithmetic on game state; generators see `mem.set(name, …)` only.
  A generator that needs an address means a missing declaration in
  oracle.toml, not a new escape hatch.
- **B5 — New capability lands behind an existing protocol** (Backend, Abi,
  Loader, emitter — see `docs/architecture.md`). If it can't, the protocol
  gets redesigned *first*, in M2 while interfaces are still soft.
- **B6 — A call that doesn't reach the sentinel raises.** Never let
  `call()` return AX from a run that faulted or exhausted its budget
  (`abi/cdecl16.py`; the predecessor's silent-garbage trap).
- **B8 — Observation must not change the result, and gaps are printed.**
  `UC_HOOK_MEM_READ` corrupts x86-16 execution in Unicorn 2.1.4 (6 of 40 SR2
  powertrain cases fault with it, none without; `UC_HOOK_MEM_WRITE` and
  `UC_HOOK_CODE` are clean). Hence `probe` takes writes dynamically and reads
  by static decode. Before adding any hook, check it against a known-clean
  sweep. Where an instrument cannot see something (indexed reads, indirect
  branch targets) the shortfall is counted and reported; never let it vanish
  into a denominator.
- **B9 — Provisional names describe observation, never meaning.** `atlas`
  may name an unknown global after *who touches it* (`p_<fn>_r1`) and must
  mark it `p_`; it must never guess what a variable is *for*. A machine guess
  about purpose hardens into a wrong assumption exactly the way an invented
  symbol name does. Curated names live in the consuming project and are read
  back in; generated files carry a do-not-hand-edit banner.
- **B10 — Parse structure, never rendering.** A disassembler's text output
  is a rendering choice; its operand list is the data. `atlas.far_target`
  reads capstone's structured operands because the text form silently cost
  every cross-segment call edge in SR2 (gaps.md D1). Any parse of rendered
  text needs a test that fails when the rendering changes.
- **B7 — Docs move in the same commit.** Schema changes update
  `docs/config-reference.md`; generator-contract changes update
  `docs/generators.md`; milestone movement updates `docs/roadmap.md` and the
  README status table. The shim protocol doc is normative — code implements
  it, not the other way around, and protocol changes edit the doc first.

## Layout

| Path | What |
|---|---|
| `src/binoracle/` | the tool (see module map in `docs/architecture.md`) |
| `golden/sr2pc/` | binoracle's **own** frozen regression fixture (7 functions: 3 for `test_golden_sr2pc.py`'s byte-parity check, 4 more for `test_abicheck.py`'s ABI recovery). NOT sr2pc's live oracle config — that moved to `sr2pc/oracle/` on 2026-08-08 (see sr2pc's `CLAUDE.md` § "Oracle config: planned move out of binoracle"). This directory and sr2pc's oracle now change independently |
| `tests/` | unit tests (self-contained, incl. hand-assembled x86 in `test_backend_synthetic.py`) + golden parity |
| `docs/` | architecture, config reference, generator guide, shim protocol, interrupt services, roadmap |

## Working here

- Dev env: `.venv` (git-ignored): `python3 -m venv --system-site-packages .venv
  && .venv/bin/pip install -e '.[dev]'`. Run `.venv/bin/pytest` before
  committing; the golden tests need `~/git/sr2pc` (or `$SR2PC_ROOT`) with
  `build/SR_UNPACKED.EXE` present and skip otherwise — a skip is not a pass
  for changes touching runner/abi/state/emit, so run them for real.
- Python ≥ 3.10 (uses `tomli` fallback below 3.11). Plain stdlib +
  unicorn; don't add dependencies casually.
- diff/shrink/cov/probe tests use a synthetic project (`tests/conftest.py`: a
  hand-assembled binary + toml + generators in a tmp dir) and a mock shim
  (`tests/shims/adder_shim.py`) with switchable defects. Keep them
  game-data-free so they run everywhere — they are the only end-to-end
  coverage a contributor without an sr2pc checkout can run. The image holds
  three functions on purpose: `add` (plain), `div` (faults when a shrink
  candidate zeroes the divisor), `branchy` (a known 5-block CFG so coverage
  numbers can be asserted exactly). Adding a function means fixing up the
  offsets *and* the `jl` rel8 displacements. `dos_project` is a **second**,
  independent image for the interrupt services (`docs/interrupts.md`),
  deliberately separate: every offset in the adder is asserted somewhere, and
  a routine inserted into it is a fixup exercise with nothing to do with DOS.
- The sr2pc scripts this tool descends from
  (`sr2pc/tools/oracle/{sr2emu,check_powertrain_step}.py`) stay untouched in
  sr2pc until M2's deletion criterion; they are the reference for any parity
  dispute.
- Provenance comments citing sr2pc addresses (`FUN_1001_cb98`, `DS:0xa1e4`)
  follow sr2pc's convention: keep the address, it's the only way back to the
  binary to check a claim.
