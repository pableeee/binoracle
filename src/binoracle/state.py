"""Named state variables: the bridge between "DS:0xa1e4" and `powertrain.speed`.

A `StateMap` resolves every variable declared in oracle.toml (loose words and
struct fields) to a `Var`: an absolute linear address plus a type. Generators
and the runner then speak in *names*; nothing outside this module does address
arithmetic on game state.

Type grammar (the string after the last ':' in a declaration):

    u8 | i8 | u16 | i16 | u32 | i32          scalar
    u16[5]                                   1-D array (5 elements)
    u16[5][12]                               2-D array, row-major

Signedness is a *view*: an `i16` is stored as 16 little-endian bits like a
`u16`, but reads sign-extend and writes mask. Declaring output fields signed
replaces the ad-hoc `s16()` helpers the sr2pc oracle scripts applied by hand —
the signedness lives with the variable, once, and every consumer (fixtures,
diffs, emitters) sees the same value.

Location grammar (the part before the type):

    ds:0xNNNN        offset into DGROUP (resolved against target layout)
    lin:0xNNNNN      absolute linear address (escape hatch)

Struct fields declare only their offset ("0x0e:u16"); the base comes from the
struct's own `base` declaration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from math import prod

_TYPE_RE = re.compile(r"^([ui])(8|16|32)((?:\[\d+\])*)$")
_INDEX_RE = re.compile(r"^(.*?)((?:\[\d+\])+)$")

_SIZES = {"8": 1, "16": 2, "32": 4}


@dataclass(frozen=True)
class VarType:
    signed: bool
    elem_size: int          # bytes per element
    dims: tuple[int, ...]   # () for scalars

    @property
    def count(self) -> int:
        return prod(self.dims) if self.dims else 1

    @property
    def byte_size(self) -> int:
        return self.elem_size * self.count


@dataclass(frozen=True)
class Var:
    name: str
    lin: int                # absolute linear address
    ty: VarType


def parse_type(spec: str) -> VarType:
    """"u16[5][12]" -> VarType(signed=False, elem_size=2, dims=(5, 12))."""
    m = _TYPE_RE.match(spec)
    if not m:
        raise ValueError(f"bad type spec {spec!r}")
    signed = m.group(1) == "i"
    elem_size = _SIZES[m.group(2)]
    dims = tuple(int(d) for d in re.findall(r"\[(\d+)\]", m.group(3)))
    return VarType(signed, elem_size, dims)


def parse_loc(spec: str, dgroup_lin: int, flat: bool = False) -> int:
    """"ds:0xa1e4" -> dgroup_lin + 0xa1e4; "lin:0x46096" -> 0x46096.

    On a flat target `ds:` is refused rather than silently resolving against
    `dgroup_lin = 0`. Adding zero would "work", produce plausible addresses,
    and quietly encode a segmented mental model into a config that has no
    segments — the kind of wrong that surfaces as unexplainable fixtures.
    """
    kind, _, off = spec.partition(":")
    if not off:
        raise ValueError(f"bad location spec {spec!r} (want 'ds:0x…' or 'lin:0x…')")
    value = int(off, 16)
    if kind == "ds":
        if flat:
            raise ValueError(
                f"{spec!r}: 'ds:' is segmented-model only. This target is "
                f"flat (arch = 'x86-32') — use 'lin:0x…' with the absolute "
                f"linear address.")
        return dgroup_lin + value
    if kind == "lin":
        return value
    raise ValueError(f"bad location kind {kind!r} in {spec!r}")


def _flatten(value) -> list[int]:
    if isinstance(value, int):
        return [value]
    out: list[int] = []
    for v in value:
        out.extend(_flatten(v))
    return out


class StateMap:
    """All declared variables of one target, resolved to absolute addresses.

    Built by the runner from oracle.toml's `[words]` and `[struct.*]` tables.
    `read`/`write` operate on anything exposing `mem_read(lin, n)` /
    `mem_write(lin, bytes)` — in practice, a Backend.
    """

    def __init__(self) -> None:
        self._vars: dict[str, Var] = {}

    def add(self, name: str, lin: int, ty: VarType) -> None:
        if name in self._vars:
            raise ValueError(f"duplicate variable {name!r}")
        self._vars[name] = Var(name, lin, ty)

    def add_word(self, name: str, spec: str, dgroup_lin: int,
                 flat: bool = False) -> None:
        """Declare a loose variable: "ds:0xa9c6:i16"."""
        loc, _, ty = spec.rpartition(":")
        self.add(name, parse_loc(loc, dgroup_lin, flat), parse_type(ty))

    def add_struct(self, sname: str, base_spec: str, fields: dict[str, str],
                   dgroup_lin: int, flat: bool = False) -> None:
        """Declare `sname.field` for each field: {"speed": "0x00:u16", …}."""
        base = parse_loc(base_spec, dgroup_lin, flat)
        for fname, fspec in fields.items():
            off_s, _, ty_s = fspec.partition(":")
            self.add(f"{sname}.{fname}", base + int(off_s, 16), parse_type(ty_s))

    def var(self, name: str) -> Var:
        """Resolve a variable, including a single element of a declared array.

        `powertrain.bands[1][5]` addresses one word of a `u16[5][12]` field
        without disturbing its neighbours — which matters when a case seeds a
        few words of a large struct and the rest must keep the values the
        binary's own image supplied. Writing the whole array instead would
        zero data nobody meant to touch.
        """
        try:
            return self._vars[name]
        except KeyError:
            pass
        m = _INDEX_RE.match(name)
        if m and m.group(1) in self._vars:
            return self._element(self._vars[m.group(1)], m.group(2), name)
        raise KeyError(f"undeclared variable {name!r} "
                       f"(declare it in oracle.toml [words] or [struct.*])")

    def _element(self, base: Var, index_spec: str, name: str) -> Var:
        idx = tuple(int(d) for d in re.findall(r"\[(\d+)\]", index_spec))
        dims = base.ty.dims
        if not dims:
            raise KeyError(f"{name}: {base.name} is a scalar, not an array")
        if len(idx) != len(dims):
            raise KeyError(f"{name}: {base.name} has {len(dims)} dimension(s) "
                           f"{dims}, got {len(idx)} index(es)")
        flat = 0
        for axis, (i, dim) in enumerate(zip(idx, dims)):
            if not 0 <= i < dim:
                raise KeyError(f"{name}: index {i} out of range on axis {axis} "
                               f"(0..{dim - 1})")
            flat = flat * dim + i
        scalar = VarType(base.ty.signed, base.ty.elem_size, ())
        return Var(name, base.lin + flat * base.ty.elem_size, scalar)

    def names(self) -> list[str]:
        return list(self._vars)

    # ---- typed access ----------------------------------------------------

    def read(self, mem, name: str):
        """Read a variable. Scalars -> int (sign-extended if declared signed);
        arrays -> flat list of ints."""
        v = self.var(name)
        raw = bytes(mem.mem_read(v.lin, v.ty.byte_size))
        vals = [int.from_bytes(raw[i:i + v.ty.elem_size], "little", signed=v.ty.signed)
                for i in range(0, len(raw), v.ty.elem_size)]
        return vals[0] if not v.ty.dims else vals

    def write(self, mem, name: str, value) -> None:
        """Write a variable. Accepts an int (scalar), a flat list, or nested
        lists matching the declared dims (flattened row-major). Values are
        masked to the element width, so -1 into a u16 stores 0xFFFF."""
        v = self.var(name)
        vals = _flatten(value)
        if len(vals) != v.ty.count:
            raise ValueError(f"{name}: expected {v.ty.count} value(s), got {len(vals)}")
        mask = (1 << (v.ty.elem_size * 8)) - 1
        raw = b"".join((x & mask).to_bytes(v.ty.elem_size, "little") for x in vals)
        mem.mem_write(v.lin, raw)
