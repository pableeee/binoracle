# The shim protocol

> Status: implemented on the tool side (`binoracle.shim`, used by `diff` and
> `shrink`). This document is normative — code implements it, not the other
> way around, and protocol changes edit this file first.
>
> A worked mock implementation, defects and all, lives in
> `tests/shims/adder_shim.py`. A **real** one — ~500 lines of Rust serving
> two functions of a DOS-era port, hand-rolled JSON and all — is
> `sr2pc/port/crates/sr2-sdl/src/oracle_shim.rs`.

## What a shim is

Fixtures emitted into a test suite prove the port matches the oracle *at the
cases swept when the fixture was generated*. A **shim** upgrades that to a
live loop: binoracle runs the original binary and the port side by side on
the same cases, so it can sweep much wider, react to divergences, and
**shrink** a failing case to its minimal form while re-checking both sides
at every step.

The shim is a small binary the *port* provides — the only per-project code
on the port side. Its whole job: read a case, run the reimplementation,
answer with the resulting state. For sr2pc it would be a ~50-line
`oracle-shim` bin target mapping variable names onto
`sr2_core::race::Engine`.

## Transport

JSONL over stdin/stdout of one long-lived child process (process startup is
paid once per diff run, not per case). stderr is the shim's own; binoracle
passes it through for debugging.

```
binoracle diff powertrain_step --shim 'cargo run -q -p sr2-core --bin oracle-shim'
```

## Messages

Line 1, tool → shim — the header:

```json
{"binoracle": 1, "fn": "powertrain_step",
 "in": ["table", "speed", "rpm", "…"],
 "out": ["powertrain.speed", "powertrain.rpm", "…"],
 "setup": {"tables": "…", "course": "…"}}
```

* `setup` is the generator's embedded data — read your tables from here, do
  not re-derive them.
* Variable names are the full declared names (`powertrain.speed`), not
  labels.

Line 1, shim → tool — the acknowledgement:

```json
{"ok": true}
```

(or `{"ok": false, "error": "unknown fn"}`, after which the tool stops.)

Then, per case, tool → shim:

```json
{"in": {"table": 0, "speed": 56, "rpm": 1288, "…": 0}}
```

and shim → tool, echoing every `out` variable:

```json
{"out": {"powertrain.speed": 67, "powertrain.rpm": 1553, "…": 0}}
```

A shim that cannot evaluate a case answers
`{"error": "…", "skip": true}` — the case is reported as skipped, not as a
divergence.

EOF on stdin means the run is over; exit 0.

### Writing one: what the real shim does

`sr2pc`'s shim (`sr2-race oracle-shim`) is worth copying the shape of:

* **It lives inside the crate under test**, dispatched from `main` before any
  asset loading, so it reaches crate-private types without widening their
  visibility and never initialises the graphics stack.
* **It builds its world from `setup`, not from a local copy.** The course
  segments and the synthetic powertrain tables arrive in the header, so that
  data exists once — in the generator — rather than as the same recurrence
  maintained in two languages.
* **It answers with the header's own `out` names**, zipping them against the
  values it computed, so renaming a variable in oracle.toml doesn't need a
  matching edit in the shim.
* **It declines rather than guessing.** A case that drives the port down a
  path with no comparable output (SR2's route-end teardown) answers `skip`,
  as does a case it cannot even construct — a malformed case is not a reason
  to abandon a 5000-case sweep.

## Semantics

* All values are integers in the *declared view* (signed variables arrive
  and return signed).
* One case is independent of the next: the shim must reset any internal
  state between cases (the oracle side gets this from its memory snapshot;
  the shim owes the same property).
* Order is request/response lockstep; no pipelining in v1.

## What `diff` reports

For each divergent case: the case, both `out` rows, and the per-variable
delta — then, if `--shrink` is passed, the minimal divergent case.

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

`diff` exits 0 when everything matches, 1 on divergence, 2 on a shim error —
so it works as a CI gate.

## Protocol violations

These are errors, never silent passes:

| Shim behaviour | Result |
|---|---|
| Header reply without `ok: true` | `ShimError` ("refused the header") |
| Non-JSON, or a non-object, on stdout | `ShimError` |
| Exits or closes stdout mid-run | `ShimError`, reporting the exit status |
| Answer with neither `out` nor `skip` | `ShimError` |
| Answer omitting one of the `out` variables | counted as a **divergence** — silence is not agreement |


## Floating-point values on the wire

Finite floats travel as JSON numbers. Shortest-round-trip decimal is exact
under IEEE 754, so any conforming parser reads back the same double and
nothing is lost.

Non-finite values travel as the **strings** `"nan"`, `"inf"`, `"-inf"`, in
both directions. `json` will happily write bare `NaN` and `Infinity`, which
is not JSON and which `serde_json`, `encoding/json` and most other parsers
refuse — a fixture or a case that looked fine on the binoracle side would be
unreadable by the port it exists for.

A shim must therefore accept those three strings wherever it expects a float,
and emit them rather than a bare literal. Everything else about a float value
is ordinary JSON.

Tolerance is applied on the binoracle side, from `[tolerance]` in
oracle.toml; a shim answers with its exact result and never rounds to help.
