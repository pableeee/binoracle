"""Live comparison: the original binary vs the port, case by case.

`binoracle diff` sweeps the generator's cases, runs each through both the
oracle (real machine code under the backend) and the port (via a shim), and
reports where they disagree. Unlike an emitted fixture — which proves the
port matched at the cases swept when it was generated — a diff run can sweep
as wide as you have patience for, and hand a divergence straight to `shrink`.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from typing import Any

from .runner import Runner
from .shim import Shim


def ulps_apart(a: float, b: float, width: int = 8) -> float:
    """Distance between two floats in representable steps.

    Not a relative epsilon: an epsilon that is sane near 1.0 is meaningless
    near 1e300 and absurd near a denormal, and a physics sweep visits all
    three. Counting representable values is scale-free.

    NaN equals only NaN (payload ignored — a port is not obliged to reproduce
    one); infinities equal only the same infinity. Anything else paired with
    them is infinitely far apart, never "close enough".
    """
    if math.isnan(a) or math.isnan(b):
        return 0.0 if (math.isnan(a) and math.isnan(b)) else math.inf
    if math.isinf(a) or math.isinf(b):
        return 0.0 if a == b else math.inf
    fmt, ifmt = ("<d", "<q") if width == 8 else ("<f", "<i")
    ia = struct.unpack(ifmt, struct.pack(fmt, a))[0]
    ib = struct.unpack(ifmt, struct.pack(fmt, b))[0]
    # Map the sign-magnitude encoding onto a monotone integer line. The
    # negatives must reflect *through* zero: -0.0 has the most-negative bit
    # pattern, so a naive `top - i` puts it 2**64 steps from +0.0 rather than
    # 0. `-top - i` sends -0.0 to 0 and -5e-324 to -1, one step below +0.0's
    # neighbour, which is what they actually are.
    top = 1 << (width * 8 - 1)
    ia = -top - ia if ia < 0 else ia
    ib = -top - ib if ib < 0 else ib
    return float(abs(ia - ib))


@dataclass
class Divergence:
    index: int                       # position in the sweep
    case: dict[str, Any]
    oracle: dict[str, Any]
    port: dict[str, Any]
    fields: list[str]                # out variables that disagree

    def describe(self, indent: str = "  ") -> str:
        lines = [f"case #{self.index}:"]
        for name in self.fields:
            # A column the shim omitted is itself the divergence (silence is
            # not agreement — compare()); render it as absent. Indexing here
            # used to KeyError on exactly the report meant to explain it,
            # which read as a broken fixture rather than a missing column.
            lines.append(f"{indent}{name}: oracle={self.oracle[name]} "
                         f"port={self.port.get(name, '<absent>')}")
        lines.append(f"{indent}in: {self.case}")
        return "\n".join(lines)


@dataclass
class DiffReport:
    checked: int = 0
    skipped: int = 0
    divergences: list[Divergence] = field(default_factory=list)
    #: Columns declared `no_port_state`, and how many were declared out of.
    #: Carried on the report so the summary can say so on **every** run: a
    #: partial comparison that reads like a total one is the failure this
    #: whole mechanism exists to avoid.
    blind: tuple[str, ...] = ()
    out_total: int = 0

    @property
    def ok(self) -> bool:
        return not self.divergences

    def by_column(self) -> list[tuple[str, int, float | None]]:
        """Per-column tally of the divergences: (name, count, max_ulps),
        widest column first.

        Written because three separate agents hand-rolled exactly this
        histogram from the per-case output in one run. max_ulps is the widest
        disagreement seen where both sides were floats — the number a
        `[tolerance]` decision needs — and None where the disagreement is not
        a float pair (including a column the shim omitted).
        """
        counts: dict[str, int] = {}
        worst: dict[str, float | None] = {}
        for d in self.divergences:
            for name in d.fields:
                counts[name] = counts.get(name, 0) + 1
                a, b = d.oracle[name], d.port.get(name)
                if isinstance(a, float) and isinstance(b, float):
                    u = ulps_apart(a, b)
                    if worst.get(name) is None or u > worst[name]:
                        worst[name] = u
                else:
                    worst.setdefault(name, None)
        return [(name, count, worst[name])
                for name, count in sorted(counts.items(),
                                          key=lambda kv: (-kv[1], kv[0]))]

    def by_column_report(self) -> str:
        lines = ["divergences by column:"]
        for name, count, ulps in self.by_column():
            tail = ""
            if ulps is not None:
                tail = (f"  (max {ulps:.0f} ulps apart)" if ulps != math.inf
                        else "  (nan/inf mismatch)")
            lines.append(f"  {name}: {count}/{self.checked}{tail}")
        return "\n".join(lines)

    def summary(self) -> str:
        n = self.checked
        bad = len(self.divergences)
        skip = f", {self.skipped} skipped" if self.skipped else ""
        cols = ""
        if self.blind:
            cols = (f" [{self.out_total - len(self.blind)}/{self.out_total} "
                    f"columns; no_port_state: {', '.join(self.blind)}]")
        if not bad:
            return f"{n}/{n} cases match{skip}{cols}"
        return f"{n - bad}/{n} cases match — {bad} divergent{skip}{cols}"


def compare(oracle_out: dict, port_out: dict, out_cols: list[str],
            tolerance: dict[str, int] | None = None) -> list[str]:
    """Names that disagree. A variable the shim omits counts as divergent —
    silence is not agreement.

    **Tolerance is permitted here and nowhere else** (docs/gaps.md U4). A
    1990s binary computes float intermediates at x87's 80 bits; a modern port
    computes at 64. Both follow their specifications and the low bits differ,
    so bit-exact comparison would report a correct port as broken. Declaring
    `[tolerance] name = N` accepts a disagreement of up to N representable
    steps for that variable — per variable, never global, and never applied
    when emitting a fixture, where the record must stay exactly what the
    original did.
    """
    tolerance = tolerance or {}
    bad = []
    for name in out_cols:
        if name not in port_out:
            bad.append(name)
            continue
        a, b = oracle_out[name], port_out[name]
        if a == b:
            continue
        allowed = tolerance.get(name, 0)
        if allowed and isinstance(a, float) and isinstance(b, float):
            if ulps_apart(a, b) <= allowed:
                continue
        bad.append(name)
    return bad


def diverges(runner: Runner, shim: Shim, case: dict) -> bool:
    """Single-case predicate, used by `shrink`. A skipped case is treated as
    non-divergent: shrinking must not wander into states the port declines."""
    answer = shim.eval(case)
    if answer.skip:
        return False
    return bool(compare(runner.eval(case), answer.out, runner.fn.compared_out,
                        runner.cfg.tolerance))


def run(runner: Runner, shim: Shim, n: int, seed: int,
        stop_after: int | None = None) -> DiffReport:
    """Sweep n cases through both sides.

    `stop_after` bounds how many divergences are collected before the sweep
    ends early — useful when a port is broken in a way that makes every case
    diverge and you only want the first few.
    """
    # The shim is told the *compared* columns, not every declared one. Asking
    # for a column the port has no state for would leave the handler two bad
    # options — invent a value, or be reported divergent for staying silent —
    # so the protocol simply does not ask.
    cols = runner.fn.compared_out
    shim.open(runner.fn.name, runner.fn.in_cols, cols, runner.setup_data)

    report = DiffReport(blind=runner.fn.no_port_state,
                        out_total=len(runner.fn.out))
    for i, case in enumerate(runner.cases(n, seed)):
        answer = shim.eval(case)
        if answer.skip:
            report.skipped += 1
            continue
        report.checked += 1
        oracle_out = runner.eval(case)
        fields = compare(oracle_out, answer.out, cols, runner.cfg.tolerance)
        if fields:
            report.divergences.append(
                Divergence(i, dict(case), oracle_out, answer.out, fields))
            if stop_after is not None and len(report.divergences) >= stop_after:
                break
    return report
