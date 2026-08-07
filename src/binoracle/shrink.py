"""Divergence minimizer — M3, interface typed ahead of implementation.

Given a case where oracle and port disagree, produce the smallest case that
still disagrees, so the human debugs `speed=1, ticks=1` instead of a 26-field
random state.

Design constraints already known (docs/architecture.md "Honest notes"):

* Case fields are correlated (rpm = ratio * speed; band derived from rpm).
  Naive per-field shrinking produces states the generator would never emit,
  and a divergence on an impossible state wastes the user's time. Generators
  therefore may export `normalize(case) -> case` re-deriving dependent fields
  after every mutation; without it, shrink only touches fields it was told
  are free (`shrink_free` in the fn config, TBD).
* Strategy: per-field step toward a declared "identity" case (zeros /
  case-minimums), then binary search on numeric fields, re-verifying the
  divergence against BOTH oracle and shim at every step.
"""

from __future__ import annotations

raise NotImplementedError("binoracle.shrink lands in M3 — see docs/roadmap.md")
