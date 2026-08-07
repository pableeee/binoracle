# The shim protocol (M3 — spec ahead of implementation)

> Status: this documents the protocol `binoracle diff` and `binoracle shrink`
> will speak. The tool side is not implemented yet (see
> [roadmap](roadmap.md)); the spec exists now so a port can grow its shim
> whenever convenient, and so the design is reviewable before it hardens.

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

## Semantics

* All values are integers in the *declared view* (signed variables arrive
  and return signed).
* One case is independent of the next: the shim must reset any internal
  state between cases (the oracle side gets this from its memory snapshot;
  the shim owes the same property).
* Order is request/response lockstep; no pipelining in v1.

## What `diff` reports

For each divergent case: the case, both `out` rows, and the per-variable
delta — then, if `shrink` is invoked, the minimal divergent case
(docs/architecture.md and `shrink.py` describe the strategy and its
`normalize()` dependency).
