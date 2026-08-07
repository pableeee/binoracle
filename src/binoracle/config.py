"""oracle.toml -> typed configuration.

The config declares *facts* about the target — binary, memory layout, ABI,
function addresses, named state. Case generation (the domain knowledge) lives
in per-function Python generator modules; see docs/generators.md.

Full schema reference: docs/config-reference.md.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib  # 3.11+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

from .target import Layout, Target
from .state import StateMap
from . import loaders


@dataclass(frozen=True)
class TargetCfg:
    image: Path      # env vars expanded; relative paths resolve against the toml
    loader: str      # "mz" | "flat"
    arch: str        # "x86-16" (v1)
    layout: Layout


@dataclass(frozen=True)
class FnCfg:
    name: str
    gseg: int                    # Ghidra segment (FUN_<gseg>_<off>)
    off: int
    call: str                    # "near-cdecl" | "far-cdecl"
    generator: Path | None       # generator module, resolved against the toml
    in_cols: list[str]           # fixture input-column order (generator labels)
    out: list[str]               # state names read back after the call
    # Case keys handed to the call as arguments rather than written to
    # memory: many routines take their input on the stack, not in a global.
    arg_names: tuple[str, ...] = ()
    max_insns: int = 2_000_000
    rust_const: str = "VECTORS"  # emitted const name for --format rust
    rust_elem: str = "i32"       # element type of the emitted arrays
    banner: str | None = None    # emitted "Ground truth:" line override

    @property
    def ghidra_name(self) -> str:
        return f"FUN_{self.gseg:04x}_{self.off:04x}"


@dataclass
class Config:
    root: Path                              # directory of the toml
    target: TargetCfg
    regions: dict[str, int]                 # name -> real segment
    structs: dict[str, tuple[str, dict[str, str]]]  # name -> (base, fields)
    words: dict[str, str]                   # name -> "ds:0x…:i16"
    fns: dict[str, FnCfg] = field(default_factory=dict)
    # `[map]` — the whole-binary atlas (see atlas.py). Optional; only `map`
    # reads these.
    map_seeds: Path | None = None
    map_names: Path | None = None
    map_out: Path | None = None
    map_init: list[str] = field(default_factory=list)
    map_ported: Path | None = None
    map_labels: dict[int, str] = field(default_factory=dict)
    map_buckets: dict[int, str] = field(default_factory=dict)

    # ---- factories ---------------------------------------------------------

    def load_target(self) -> Target:
        lm = loaders.load(self.target.loader, self.target.image)
        return Target(lm, self.target.layout)

    def state_map(self, target: Target) -> StateMap:
        sm = StateMap()
        for name, spec in self.words.items():
            sm.add_word(name, spec, target.dgroup_lin)
        for sname, (base, fields) in self.structs.items():
            sm.add_struct(sname, base, fields, target.dgroup_lin)
        return sm

    def abi(self):
        from . import abi
        # v1: all fns in one config share one convention family (cdecl16
        # handles both near and far per-fn). Revisit when a second family lands.
        return abi.make("near-cdecl")

    def fn(self, name: str) -> FnCfg:
        try:
            return self.fns[name]
        except KeyError:
            raise KeyError(f"no [fn.{name}] in oracle.toml "
                           f"(have: {', '.join(self.fns) or 'none'})") from None


def _parse_addr(spec: str) -> tuple[int, int]:
    """"1001:cb98" -> (0x1001, 0xcb98). Ghidra convention, hex, no 0x."""
    seg, _, off = spec.partition(":")
    if not off:
        raise ValueError(f"bad fn addr {spec!r} (want 'gseg:off', hex)")
    return int(seg, 16), int(off, 16)


def _resolve(root: Path, p: str) -> Path:
    """Expand $VARs and resolve relative to the toml's directory."""
    expanded = Path(os.path.expandvars(p)).expanduser()
    return expanded if expanded.is_absolute() else root / expanded


def load(path: str | Path) -> Config:
    path = Path(path)
    root = path.parent.resolve()
    with open(path, "rb") as f:
        doc = tomllib.load(f)

    t = doc["target"]
    lay = t.get("layout", {})
    layout = Layout(
        ghidra_base=lay.get("ghidra_base", 0),
        dgroup=lay["dgroup"],
        stack=str(lay.get("stack", "dgroup")),
        sentinel=lay.get("sentinel", 0x9000),
        mem_size=lay.get("mem_size", 0x100000),
        sp=lay.get("sp", 0xFF00),
    )
    target = TargetCfg(
        image=_resolve(root, t["image"]),
        loader=t.get("loader", "mz"),
        arch=t.get("arch", "x86-16"),
        layout=layout,
    )

    regions = {name: r["seg"] for name, r in doc.get("region", {}).items()}
    structs = {name: (s["base"], dict(s["fields"]))
               for name, s in doc.get("struct", {}).items()}
    words = dict(doc.get("words", {}))

    fns: dict[str, FnCfg] = {}
    for name, f_ in doc.get("fn", {}).items():
        gseg, off = _parse_addr(f_["addr"])
        emit = f_.get("emit", {})
        fns[name] = FnCfg(
            name=name,
            gseg=gseg,
            off=off,
            call=f_.get("call", "near-cdecl"),
            generator=_resolve(root, f_["generator"]) if "generator" in f_ else None,
            in_cols=list(f_.get("in", [])),
            arg_names=tuple(f_.get("args", [])),
            out=list(f_.get("out", [])),
            max_insns=f_.get("max_insns", 2_000_000),
            rust_const=emit.get("rust_const", "VECTORS"),
            rust_elem=emit.get("rust_elem", "i32"),
            banner=emit.get("banner"),
        )

    m = doc.get("map", {})
    labels: dict[int, str] = {}
    buckets: dict[int, str] = {}
    for seg_text, spec in m.get("segment", {}).items():
        seg = int(seg_text, 16) - layout.ghidra_base
        labels[seg] = spec.get("label", "")
        buckets[seg] = spec.get("bucket", "unclassified")

    return Config(root=root, target=target, regions=regions,
                  structs=structs, words=words, fns=fns,
                  map_seeds=_resolve(root, m["seeds"]) if "seeds" in m else None,
                  map_names=_resolve(root, m["names"]) if "names" in m else None,
                  map_out=_resolve(root, m["out"]) if "out" in m else None,
                  map_init=list(m.get("init", [])),
                  map_ported=_resolve(root, m["ported"]) if "ported" in m else None,
                  map_labels=labels, map_buckets=buckets)
