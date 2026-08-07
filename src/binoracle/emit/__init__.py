"""Emitters render a Fixture into a language for the port's test suite.

The canonical form is the JSONL fixture itself (binoracle.fixture); emitters
are views of it. v1 ships `rust` (const vector arrays, byte-compatible with
the format sr2pc's hand-written scripts emitted).
"""

from __future__ import annotations

from ..fixture import Fixture
from ..config import FnCfg
from . import rust


def emit(fx: Fixture, fn: FnCfg, fmt: str, indent: str = "    ") -> str:
    if fmt == "rust":
        return rust.emit(fx, fn, indent=indent)
    raise ValueError(f"unknown emit format {fmt!r} (have: rust; "
                     f"'jsonl' is Fixture.save())")
