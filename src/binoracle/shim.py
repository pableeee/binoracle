"""Port shim driver — M3, interface typed ahead of implementation.

The shim is a small binary the *port* provides: it reads JSONL cases on stdin
and answers with JSONL outputs on stdout, mapping variable names onto the
reimplementation. One long-lived process per diff run, so process startup is
paid once, not per case. Full protocol: docs/shim-protocol.md.

Planned surface:

    class Shim:
        def __init__(self, cmd: str): ...          # spawns the process
        def open(self, fn: str, setup: dict): ...  # header line
        def eval(self, case: dict) -> dict: ...    # one case -> out dict
        def close(self): ...

    def diff_run(fixture, shim) -> list[Divergence]
"""

from __future__ import annotations

raise NotImplementedError("binoracle.shim lands in M3 — see docs/roadmap.md")
