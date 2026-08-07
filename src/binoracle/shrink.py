"""Minimizing a divergent case.

A random 26-field state that disagrees tells you *that* the port is wrong.
The minimal case that still disagrees usually tells you *why*. `shrink` walks
each field toward zero — trying zero outright, then binary-searching for the
smallest magnitude that keeps the divergence — and repeats passes until
nothing moves.

Two honest caveats, by design:

* **Heuristic, not optimal.** The binary search assumes a field's
  divergence-preserving range is roughly contiguous toward zero. When it
  isn't, shrink stops early on that field; it never *invents* a divergence,
  because every candidate is re-checked against both sides.
* **Domain invariants are the generator's job.** Mutating `speed` without
  re-deriving `rpm` can produce a state the real program cannot reach.
  Generators that export `normalize(case) -> case` get every candidate put
  back inside their domain first (see `Runner.normalize`); without it, shrink
  is free to leave the domain, and the result should be read with that in
  mind.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .diff import diverges
from .runner import Runner
from .shim import Shim


@dataclass
class ShrinkResult:
    case: dict[str, Any]
    original: dict[str, Any]
    evaluations: int
    rounds: int

    @property
    def changed(self) -> dict[str, tuple[Any, Any]]:
        """field -> (original, minimized), for fields shrink moved."""
        return {k: (v, self.case[k]) for k, v in self.original.items()
                if self.case.get(k) != v}

    def describe(self) -> str:
        lines = [f"minimized in {self.rounds} round(s), "
                 f"{self.evaluations} evaluations:"]
        for k in self.original:
            before, after = self.original[k], self.case.get(k)
            mark = "  " if before == after else "* "
            lines.append(f"  {mark}{k}: {before}" +
                         (f" -> {after}" if before != after else ""))
        return "\n".join(lines)


def _candidate(case: dict, field: str, value: Any, runner: Runner) -> dict:
    cand = dict(case)
    cand[field] = value
    return runner.normalize(cand)


def shrink(runner: Runner, shim: Shim, case: dict[str, Any],
           max_rounds: int = 8, opened: bool = False) -> ShrinkResult:
    """Minimize `case`, which must already diverge.

    Set `opened` when the shim's header has already been sent (e.g. by a
    preceding `diff` run on the same process).
    """
    if not opened:
        shim.open(runner.fn.name, runner.fn.in_cols, runner.fn.out,
                  runner.setup_data)

    original = dict(case)
    start_evals = runner.evaluations
    current = runner.normalize(dict(case))
    if not diverges(runner, shim, current):
        raise ValueError(
            "case does not diverge — nothing to shrink "
            "(normalizing it may have moved it back inside the domain)")

    rounds = 0
    for rounds in range(1, max_rounds + 1):
        moved = False
        for field in list(current):
            value = current[field]
            if not isinstance(value, int) or value == 0:
                continue

            zeroed = _candidate(current, field, 0, runner)
            if diverges(runner, shim, zeroed):
                current, moved = zeroed, True
                continue

            # Zero is not enough; find the smallest magnitude that still
            # diverges. Invariant: `lo` does not diverge, `hi` does.
            lo, hi = 0, value
            while abs(hi - lo) > 1:
                mid = lo + (hi - lo) // 2
                if diverges(runner, shim, _candidate(current, field, mid, runner)):
                    hi = mid
                else:
                    lo = mid
            if hi != value:
                current, moved = _candidate(current, field, hi, runner), True
        if not moved:
            break

    return ShrinkResult(case=current, original=original,
                        evaluations=runner.evaluations - start_evals,
                        rounds=rounds)
