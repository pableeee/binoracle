"""Rust emitter: `const NAME: &[([i32; N], [i32; M])] = &[…];`

Byte-compatible with the const blocks sr2pc's check_*.py scripts printed, so
existing `for &(i, want) in VECTORS`-style tests keep working unchanged. The
provenance banner differs by design — it now names binoracle — which is why
golden comparisons anchor at the `const` line (see tests/test_golden_sr2pc.py).

**A lone output column can be emitted bare** — `([i16; 10], i16)` rather than
`([i16; 10], [i16; 1])` — with `rust_scalar_out`. A hand-written harness
naturally produces the scalar, because a one-element array is a degenerate
shape nobody writes on purpose; binoracle emitted the array unconditionally,
and that single pair of brackets was the *entire* difference between it and
`check_forecourt_autopilot.py` across 240 rows. It is opt-in rather than the
default because `rpm_to_speed` and the four projectors also declare one `out`
and their consumers are written to the array shape (B1).

**Array-valued columns take a different shape**, and only they do. A column
declared `u16[370]` cannot live in the flat `[T; ncols]` array above — its
element is not a `T`. When any column is an array the row becomes a *tuple
of per-column types* instead, `([u16; 370], [u16; 370])`, with the `in :` /
`out:` header lines saying where the boundary falls. A fixture whose columns
are all scalars is emitted exactly as before, so nothing already committed
can move (B1).

Column headers use *labels* (the last dot-segment of a name): the fixture
knows `powertrain.speed`, the emitted comment says `speed`, matching both the
old scripts and how the Rust side talks about the columns.

Float element types emit `f32::from_bits(0x…)` rather than decimal literals —
see `_lit`. No tolerance is applied here, ever: a fixture records what the
original binary did, exactly. Tolerance belongs in `diff`, where the
80-vs-64-bit mismatch between a 1990s binary and a modern port is structural
(docs/gaps.md U4).
"""

from __future__ import annotations

import struct

from ..config import FnCfg
from ..fixture import Fixture

_FLOAT_ELEMS = {"f32": ("<f", "<I", "f32"), "f64": ("<d", "<Q", "f64")}


def _label(name: str) -> str:
    return name.split(".")[-1]


def _lit(value, elem: str) -> str:
    """Render one value as a Rust literal.

    Floats are emitted as `f32::from_bits(0x…)`, never as decimal. A decimal
    literal is a re-parse: it round-trips for ordinary values and quietly does
    not for signed zero, denormals, and NaN payloads — the exact cases a sweep
    is most likely to find and the ones S0 measured the emulator disagreeing
    on. Bit patterns cannot lose anything, and B1 is stated in bytes.
    """
    spec = _FLOAT_ELEMS.get(elem)
    if spec is None:
        return str(value)
    fmt, ifmt, ty = spec
    bits = struct.unpack(ifmt, struct.pack(fmt, float(value)))[0]
    width = 8 if ty == "f32" else 16
    return f"{ty}::from_bits(0x{bits:0{width}x})"


def _vis(fn: FnCfg) -> str:
    return f"{fn.rust_vis} " if fn.rust_vis else ""


def _cell(value, elem: str) -> str:
    """One column's value: a scalar literal, or a nested Rust array."""
    if isinstance(value, list):
        return "[" + ", ".join(_cell(v, elem) for v in value) + "]"
    return _lit(value, elem)


def _col_type(value, elem: str) -> str:
    """The Rust type of a column, from the shape of its first row's value."""
    if isinstance(value, list):
        return f"[{_col_type(value[0], elem)}; {len(value)}]"
    return elem


def _emit_tuples(fx: Fixture, fn: FnCfg, indent: str, header: list[str]) -> str:
    """The array-column shape: one tuple element per column, typed."""
    # Resolve each column from the side it belongs to, not by looking the name
    # up in the inputs first. A variable that is both an input and an output —
    # which is most state a routine mutates in place — resolved to its INPUT on
    # both sides, so every such output column silently echoed its own input.
    # The fixture then said "output == input", which is vacuously true, and
    # `run` and `cov` both stayed green because neither reads the emitted text.
    # A fixture that records nothing while looking complete is the worst thing
    # this emitter can produce.
    cols = [(0, c) for c in fx.in_cols] + [(1, c) for c in fx.out_cols]
    first = fx.rows[0]
    value_of = lambda row, col: row[col[0]][col[1]]
    types = ", ".join(_col_type(value_of(first, c), fn.rust_elem) for c in cols)
    # A one-column row is a 1-tuple, which Rust spells with a trailing comma.
    if len(cols) == 1:
        types += ","
    lines = header + [
        f"{indent}{_vis(fn)}const {fn.rust_const}: &[({types})] = &[",
    ]
    for row in fx.rows:
        cells = ", ".join(_cell(value_of(row, c), fn.rust_elem) for c in cols)
        if len(cols) == 1:
            cells += ","
        lines.append(f"{indent}{indent}({cells}),")
    lines.append(f"{indent}];")
    return "\n".join(lines) + "\n"


def emit(fx: Fixture, fn: FnCfg, indent: str = "    ") -> str:
    meta = fx.meta
    banner = fn.banner or f"the real {meta.get('ghidra', fn.ghidra_name)} running under Unicorn."
    in_cols, out_cols = fx.in_cols, fx.out_cols

    lines = [
        f"{indent}// GENERATED by binoracle emit {meta['fn']} "
        f"--seed {meta['seed']} -n {meta['n']} --format rust",
        f"{indent}// Ground truth: {banner}",
        f"{indent}// in : " + ", ".join(_label(c) for c in in_cols),
        f"{indent}// out: " + ", ".join(_label(c) for c in out_cols),
    ]
    # Refuse a misconfigured scalar-out rather than quietly emitting the array
    # shape: the flag exists to make a fixture byte-match a consumer, so an
    # ignored one produces a file that looks right and does not compile.
    if fn.rust_scalar_out and len(out_cols) != 1:
        raise ValueError(
            f"{fn.name}: rust_scalar_out needs exactly one output column, "
            f"got {len(out_cols)} ({', '.join(out_cols)})"
        )

    if fx.rows and any(isinstance(v, list)
                       for row in (fx.rows[0],) for v in (*row[0].values(),
                                                          *row[1].values())):
        if fn.rust_scalar_out:
            raise ValueError(
                f"{fn.name}: rust_scalar_out does not apply to a fixture with "
                "array-valued columns — that shape is one flat tuple of typed "
                "columns, with no in/out bracketing for the flag to change"
            )
        return _emit_tuples(fx, fn, indent, lines)

    out_ty = (fn.rust_elem if fn.rust_scalar_out
              else f"[{fn.rust_elem}; {len(out_cols)}]")
    lines += [
        f"{indent}{_vis(fn)}const {fn.rust_const}: "
        f"&[([{fn.rust_elem}; {len(in_cols)}], {out_ty})] = &[",
    ]
    for i, o in fx.rows:
        a = ", ".join(_lit(i[c], fn.rust_elem) for c in in_cols)
        b = ", ".join(_lit(o[c], fn.rust_elem) for c in out_cols)
        out_cell = b if fn.rust_scalar_out else f"[{b}]"
        lines.append(f"{indent}{indent}([{a}], {out_cell}),")
    lines.append(f"{indent}];")
    return "\n".join(lines) + "\n"
