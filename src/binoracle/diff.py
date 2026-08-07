"""Live comparison: the original binary vs the port, case by case.

`binoracle diff` sweeps the generator's cases, runs each through both the
oracle (real machine code under the backend) and the port (via a shim), and
reports where they disagree. Unlike an emitted fixture — which proves the
port matched at the cases swept when it was generated — a diff run can sweep
as wide as you have patience for, and hand a divergence straight to `shrink`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .runner import Runner
from .shim import Shim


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
            lines.append(f"{indent}{name}: oracle={self.oracle[name]} "
                         f"port={self.port[name]}")
        lines.append(f"{indent}in: {self.case}")
        return "\n".join(lines)


@dataclass
class DiffReport:
    checked: int = 0
    skipped: int = 0
    divergences: list[Divergence] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.divergences

    def summary(self) -> str:
        n = self.checked
        bad = len(self.divergences)
        skip = f", {self.skipped} skipped" if self.skipped else ""
        if not bad:
            return f"{n}/{n} cases match{skip}"
        return f"{n - bad}/{n} cases match — {bad} divergent{skip}"


def compare(oracle_out: dict, port_out: dict, out_cols: list[str]) -> list[str]:
    """Names that disagree. A variable the shim omits counts as divergent —
    silence is not agreement."""
    return [name for name in out_cols
            if name not in port_out or port_out[name] != oracle_out[name]]


def diverges(runner: Runner, shim: Shim, case: dict) -> bool:
    """Single-case predicate, used by `shrink`. A skipped case is treated as
    non-divergent: shrinking must not wander into states the port declines."""
    answer = shim.eval(case)
    if answer.skip:
        return False
    return bool(compare(runner.eval(case), answer.out, runner.fn.out))


def run(runner: Runner, shim: Shim, n: int, seed: int,
        stop_after: int | None = None) -> DiffReport:
    """Sweep n cases through both sides.

    `stop_after` bounds how many divergences are collected before the sweep
    ends early — useful when a port is broken in a way that makes every case
    diverge and you only want the first few.
    """
    shim.open(runner.fn.name, runner.fn.in_cols, runner.fn.out,
              runner.setup_data)

    report = DiffReport()
    for i, case in enumerate(runner.cases(n, seed)):
        answer = shim.eval(case)
        if answer.skip:
            report.skipped += 1
            continue
        report.checked += 1
        oracle_out = runner.eval(case)
        fields = compare(oracle_out, answer.out, runner.fn.out)
        if fields:
            report.divergences.append(
                Divergence(i, dict(case), oracle_out, answer.out, fields))
            if stop_after is not None and len(report.divergences) >= stop_after:
                break
    return report
