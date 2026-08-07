"""Sweep coverage — M4, interface typed ahead of implementation.

A sweep that never reaches half the function's branches is quietly lying
about being exhaustive. Plan: hook basic-block entry (UC_HOOK_BLOCK) during
`runner.run`, collect block start addresses within the swept function, and
report blocks-hit — plus, when Ghidra function bounds are provided
(ghidra_out/*_functions.json ingestion, also M4), the addresses NOT hit, which
is the actionable list: each one is a branch the generator never exercises.
"""

from __future__ import annotations

raise NotImplementedError("binoracle.cov lands in M4 — see docs/roadmap.md")
