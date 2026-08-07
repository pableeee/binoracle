"""Fixtures: the canonical record of an oracle run.

A fixture is a metadata header plus rows of `(in, out)` dicts. On disk it is
JSONL — line 1 the header, one line per row after — so it diffs cleanly in
git and streams without a parser dance:

    {"binoracle": 1, "fn": "powertrain_step", "image_sha256": "…",
     "seed": 20260726, "n": 240, "in": […], "out": […], "setup": {…}}
    {"in": {"speed": 42, …}, "out": {"speed": 44, …}}
    …

`setup` carries whatever the generator's `setup()` returned (synthetic tables,
course data, …). That is deliberate: the port's test should read those values
FROM the fixture rather than re-deriving them with a duplicated recurrence
that a comment begs to keep in step.

Emitters (binoracle.emit.*) render fixtures into languages; this module is the
single source of truth they render from.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FORMAT_VERSION = 1


@dataclass
class Fixture:
    meta: dict[str, Any]
    rows: list[tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=list)

    @property
    def in_cols(self) -> list[str]:
        return self.meta["in"]

    @property
    def out_cols(self) -> list[str]:
        return self.meta["out"]

    def save(self, path: str | Path) -> None:
        with open(path, "w") as f:
            json.dump(self.meta, f, separators=(",", ":"))
            f.write("\n")
            for i, o in self.rows:
                json.dump({"in": i, "out": o}, f, separators=(",", ":"))
                f.write("\n")

    @classmethod
    def load(cls, path: str | Path) -> "Fixture":
        with open(path) as f:
            meta = json.loads(f.readline())
            if meta.get("binoracle") != FORMAT_VERSION:
                raise ValueError(f"{path}: not a binoracle v{FORMAT_VERSION} fixture")
            rows = [(r["in"], r["out"])
                    for r in (json.loads(line) for line in f if line.strip())]
        return cls(meta, rows)


def image_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
