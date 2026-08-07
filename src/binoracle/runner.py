"""The run loop: cases -> rows.

For one function:

    load target, build backend + state map
    import the generator module
    setup(mem)            # optional: per-run constants (tables, course, …)
    backend.snapshot()    # pristine baseline INCLUDING setup's writes
    for each case from cases(rng, n):
        backend.reset()
        apply(mem, case)  # or auto-poke every case key
        backend.call(fn)
        read cfg.out      -> out row

Ordering note for reproducibility: `cases()` is consumed lazily, one case
fully executed before the next is drawn — the same interleaving as the sr2pc
scripts it replaces, so a shared `random.Random(seed)` produces the same
sequence either way (the run itself never touches the RNG).
"""

from __future__ import annotations

import importlib.util
import random
from pathlib import Path
from typing import Any

from . import backends
from .config import Config, FnCfg
from .fixture import FORMAT_VERSION, Fixture, image_sha256
from .state import StateMap


class RegionView:
    """Raw write access to a named segment region ([region.*] in oracle.toml)."""

    def __init__(self, backend, seg: int) -> None:
        self._backend = backend
        self._base = seg * 16

    def write_u16(self, off: int, value: int) -> None:
        self._backend.mem_write(self._base + off,
                                (value & 0xFFFF).to_bytes(2, "little"))

    def write_words(self, off: int, values) -> None:
        """Contiguous little-endian u16s starting at `off`."""
        raw = b"".join((v & 0xFFFF).to_bytes(2, "little") for v in values)
        self._backend.mem_write(self._base + off, raw)


class MemView:
    """What a generator sees: named state plus named regions. No addresses."""

    def __init__(self, backend, state: StateMap, regions: dict[str, int]) -> None:
        self._backend = backend
        self._state = state
        self._regions = regions

    def set(self, name: str, value) -> None:
        self._state.write(self._backend, name, value)

    def get(self, name: str):
        return self._state.read(self._backend, name)

    def region(self, name: str) -> RegionView:
        try:
            return RegionView(self._backend, self._regions[name])
        except KeyError:
            raise KeyError(f"undeclared region {name!r} "
                           f"(declare it in oracle.toml [region.{name}])") from None


def load_generator(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import generator {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "cases"):
        raise AttributeError(f"generator {path} must define cases(rng, n)")
    return mod


def run(cfg: Config, fn_name: str, n: int, seed: int) -> Fixture:
    fn = cfg.fn(fn_name)
    if fn.generator is None:
        raise ValueError(f"[fn.{fn_name}] has no generator declared")

    target = cfg.load_target()
    state = cfg.state_map(target)
    backend = backends.make(cfg, target)
    mem = MemView(backend, state, cfg.regions)
    gen = load_generator(fn.generator)

    setup_data: dict[str, Any] = {}
    if hasattr(gen, "setup"):
        setup_data = gen.setup(mem) or {}
    backend.snapshot()

    apply_case = getattr(gen, "apply", None)
    rng = random.Random(seed)
    rows: list[tuple[dict, dict]] = []
    for case in gen.cases(rng, n):
        backend.reset()
        if apply_case is not None:
            apply_case(mem, case)
        else:
            for name, value in case.items():
                mem.set(name, value)
        result = backend.call(fn)
        out = {name: (result if name == "ax" else state.read(backend, name))
               for name in fn.out}
        rows.append((case, out))

    meta = {
        "binoracle": FORMAT_VERSION,
        "fn": fn_name,
        "ghidra": fn.ghidra_name,
        "image": str(cfg.target.image),
        "image_sha256": image_sha256(cfg.target.image),
        "seed": seed,
        "n": len(rows),
        "in": fn.in_cols or (list(rows[0][0]) if rows else []),
        "out": fn.out,
        "setup": setup_data,
    }
    return Fixture(meta, rows)


def summarize(fx: Fixture) -> str:
    """Generic run summary: for every output that shares a label with an
    input, how many rows changed it. (The old scripts printed hand-picked
    versions of exactly this: '240 vectors; 87 changed speed, 12 shifted gear'.)"""
    label = lambda name: name.split(".")[-1]
    in_by_label = {label(c): c for c in fx.in_cols}
    parts = []
    for out_name in fx.out_cols:
        in_name = in_by_label.get(label(out_name))
        if in_name is None:
            continue
        changed = sum(1 for i, o in fx.rows if o[out_name] != i[in_name])
        if changed:
            parts.append(f"{changed} changed {label(out_name)}")
    return f"{len(fx.rows)} vectors" + ("; " + ", ".join(parts) if parts else "")
