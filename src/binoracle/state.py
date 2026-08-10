"""Named state variables: the bridge between "DS:0xa1e4" and `powertrain.speed`.

A `StateMap` resolves every variable declared in oracle.toml (loose words and
struct fields) to a `Var`: an absolute linear address plus a type. Generators
and the runner then speak in *names*; nothing outside this module does address
arithmetic on game state.

Type grammar (the string after the last ':' in a declaration):

    u8 | i8 | u16 | i16 | u32 | i32 | u64 | i64     integer scalar
    f32 | f64                                       IEEE binary32 / binary64
    u16[5]                                          1-D array (5 elements)
    u16[5][12]                                      2-D array, row-major

Floats are read and written as their exact bit patterns — no decimal
round-trip anywhere in the path — so -0.0, denormals, infinities and NaN
payloads survive unchanged. That is B2: same seed and n must give the same
bytes, and a value that loses its payload on the way through is a different
value.

Signedness is a *view*: an `i16` is stored as 16 little-endian bits like a
`u16`, but reads sign-extend and writes mask. Declaring output fields signed
replaces the ad-hoc `s16()` helpers the sr2pc oracle scripts applied by hand —
the signedness lives with the variable, once, and every consumer (fixtures,
diffs, emitters) sees the same value.

Location grammar (the part before the type):

    ds:0xNNNN        offset into DGROUP (resolved against target layout)
    <region>:0xNNNN  offset into a named [region.*] segment
    lin:0xNNNNN      absolute linear address (escape hatch)

A region form exists because not all state is in DGROUP: SR2's course arrays
live in a segment of their own, already declared once as `[region.course]`
for generators to write. Naming a variable inside it keeps that declaration
the single place the segment is written down — spelling the same address as
`lin:0x3c0c2` would hard-code a paragraph the config already knows and go
stale silently if the segment ever moved.

Struct fields declare only their offset ("0x0e:u16"); the base comes from the
struct's own `base` declaration.

A struct's base is usually one of the three forms above, fixed for the whole
run. One more form exists for the case a routine hands back its own answer as
a far pointer rather than as scalars — SR2's `scaled_size` computes a scaled
(w, h), allocates a header-prefixed block of that size, and returns a pointer
to it in AX:DX instead of the two numbers directly:

    call:seg=dx,off=ax   base = wherever *this case's own call* returned,
                         read as a real-mode far pointer (segment*16 + offset)

This base cannot be resolved at config-load time — it does not exist until
the call has run — so it is resolved once per case, by the runner, after
`backend.call()` returns and before any `out` field naming that struct is
read. See `StateMap.add_struct`/`resolve_dynamic`/`dynamic_structs` and
`Runner.eval`. Only `ax`/`off` and `dx`/`seg` are supported today, matching
the far-cdecl return convention `abi/cdecl16.py` already implements; a
backend that cannot report its own last registers cannot serve one.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from math import prod

_TYPE_RE = re.compile(r"^([uif])(8|16|32|64)((?:\[\d+\])*)$")
_INDEX_RE = re.compile(r"^(.*?)((?:\[\d+\])+)$")
_CALL_BASE_RE = re.compile(r"^call:seg=(\w+),off=(\w+)$")
_CALL_BASE_REGS = ("ax", "dx")

_SIZES = {"8": 1, "16": 2, "32": 4, "64": 8}
_FLOAT_FMT = {4: "<f", 8: "<d"}


def to_width(value: float, elem_size: int) -> float:
    """Round a Python float to the declared storage width, as hardware would.

    A double too large for an f32 becomes an infinity on real hardware;
    `struct.pack` raises `OverflowError` instead. Propagating that would make
    a generator explode on a legitimate input (1e308 into an f32 field) that
    the original program handles by saturating.
    """
    if elem_size == 8:
        return value
    try:
        return struct.unpack("<f", struct.pack("<f", value))[0]
    except OverflowError:
        return float("inf") if value > 0 else float("-inf")


@dataclass(frozen=True)
class VarType:
    signed: bool
    elem_size: int          # bytes per element
    dims: tuple[int, ...]   # () for scalars
    is_float: bool = False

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
    kind, width = m.group(1), m.group(2)
    elem_size = _SIZES[width]
    if kind == "f" and elem_size not in _FLOAT_FMT:
        raise ValueError(f"bad type spec {spec!r}: floats are f32 or f64 "
                         f"(there is no f{width})")
    dims = tuple(int(d) for d in re.findall(r"\[(\d+)\]", m.group(3)))
    return VarType(kind == "i", elem_size, dims, is_float=kind == "f")


def parse_loc(spec: str, dgroup_lin: int, flat: bool = False,
              regions: dict[str, int] | None = None) -> int:
    """"ds:0xa1e4" -> dgroup_lin + 0xa1e4; "lin:0x46096" -> 0x46096.

    A leading name that is neither `ds` nor `lin` is looked up in the declared
    `[region.*]` segments: "course:0x4e62" -> 0x3726 * 16 + 0x4e62.

    On a flat target `ds:` is refused rather than silently resolving against
    `dgroup_lin = 0`. Adding zero would "work", produce plausible addresses,
    and quietly encode a segmented mental model into a config that has no
    segments — the kind of wrong that surfaces as unexplainable fixtures.
    Regions are paragraph-based and refused for the same reason.
    """
    regions = regions or {}
    kind, _, off = spec.partition(":")
    if not off:
        raise ValueError(f"bad location spec {spec!r} (want 'ds:0x…', "
                         f"'<region>:0x…' or 'lin:0x…')")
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
    if kind in regions:
        if flat:
            raise ValueError(
                f"{spec!r}: a region is a real-mode segment, and this target "
                f"is flat (arch = 'x86-32') — use 'lin:0x…'.")
        return regions[kind] * 16 + value
    known = ", ".join(["ds", "lin", *sorted(regions)])
    raise ValueError(f"bad location kind {kind!r} in {spec!r} (have: {known})")


def parse_call_base(spec: str) -> tuple[str, str] | None:
    """"call:seg=dx,off=ax" -> ("dx", "ax"); any other spec -> None.

    `None` (rather than raising) lets a caller try this first and fall
    through to `parse_loc` for the ordinary forms without every ordinary
    struct paying a regex match it will never need.
    """
    m = _CALL_BASE_RE.match(spec)
    if not m:
        return None
    segreg, offreg = m.group(1), m.group(2)
    for reg in (segreg, offreg):
        if reg not in _CALL_BASE_REGS:
            raise ValueError(
                f"bad call: base {spec!r}: {reg!r} is not a register this "
                f"backend reports (have: {', '.join(_CALL_BASE_REGS)} — "
                f"the far-cdecl return convention in abi/cdecl16.py)")
    if segreg == offreg:
        raise ValueError(f"bad call: base {spec!r}: seg and off name the "
                         f"same register")
    return segreg, offreg


def _flatten(value) -> list:
    if isinstance(value, (int, float)):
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
        # Structs whose base is `call:seg=..,off=..` — not resolvable at
        # load time. name -> {field: (offset, VarType)}, populated by
        # `add_struct`; `resolve_dynamic` turns one of these into ordinary
        # `_vars` entries for the current case.
        self._dynamic: dict[str, dict[str, tuple[int, VarType]]] = {}
        # name -> (segreg, offreg), for the runner to know which registers
        # to read after a call.
        self._dynamic_regs: dict[str, tuple[str, str]] = {}

    def add(self, name: str, lin: int, ty: VarType) -> None:
        if name in self._vars:
            raise ValueError(f"duplicate variable {name!r}")
        self._vars[name] = Var(name, lin, ty)

    def add_word(self, name: str, spec: str, dgroup_lin: int,
                 flat: bool = False,
                 regions: dict[str, int] | None = None) -> None:
        """Declare a loose variable: "ds:0xa9c6:i16"."""
        loc, _, ty = spec.rpartition(":")
        self.add(name, parse_loc(loc, dgroup_lin, flat, regions), parse_type(ty))

    def add_struct(self, sname: str, base_spec: str, fields: dict[str, str],
                   dgroup_lin: int, flat: bool = False,
                   regions: dict[str, int] | None = None) -> None:
        """Declare `sname.field` for each field: {"speed": "0x00:u16", …}.

        A `call:seg=..,off=..` base cannot be resolved yet — it names a
        register pair the *next* call will return, not an address that
        exists now — so its fields are parsed and stashed, not added to the
        map. `resolve_dynamic` fills them in once per case.
        """
        dyn = parse_call_base(base_spec)
        if dyn is not None:
            if sname in self._dynamic or self._vars_prefix(sname):
                raise ValueError(f"duplicate struct {sname!r}")
            self._dynamic_regs[sname] = dyn
            self._dynamic[sname] = {
                fname: (int(off_s, 16), parse_type(ty_s))
                for fname, (off_s, _, ty_s) in (
                    (fname, fspec.partition(":")) for fname, fspec in fields.items())
            }
            return
        base = parse_loc(base_spec, dgroup_lin, flat, regions)
        for fname, fspec in fields.items():
            off_s, _, ty_s = fspec.partition(":")
            self.add(f"{sname}.{fname}", base + int(off_s, 16), parse_type(ty_s))

    def _vars_prefix(self, sname: str) -> bool:
        prefix = f"{sname}."
        return any(name.startswith(prefix) for name in self._vars)

    @property
    def dynamic_structs(self) -> dict[str, tuple[str, str]]:
        """Declared `call:`-based structs: name -> (segreg, offreg)."""
        return dict(self._dynamic_regs)

    def resolve_dynamic(self, sname: str, lin: int) -> None:
        """Bind a `call:`-based struct's fields to `lin` for the current case.

        Called once per `eval()`, after the call that produced `lin` and
        before any of `sname`'s fields are read — see `Runner.eval`. Each
        call overwrites the previous case's addresses; nothing about the old
        binding survives, which is correct, since the pointer the routine
        returned is itself only good until the next call touches its
        allocator.
        """
        try:
            fields = self._dynamic[sname]
        except KeyError:
            raise ValueError(
                f"{sname!r} is not a declared call:-based struct "
                f"(have: {', '.join(sorted(self._dynamic)) or 'none'})") from None
        for fname, (off, ty) in fields.items():
            name = f"{sname}.{fname}"
            self._vars[name] = Var(name, lin + off, ty)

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
        # Carry `is_float` too: an element of an f32[4] is an f32, and losing
        # that here would read the element back as a meaningless integer.
        scalar = VarType(base.ty.signed, base.ty.elem_size, (),
                         is_float=base.ty.is_float)
        return Var(name, base.lin + flat * base.ty.elem_size, scalar)

    def names(self) -> list[str]:
        return list(self._vars)

    # ---- typed access ----------------------------------------------------

    def read(self, mem, name: str):
        """Read a variable. Scalars -> int or float; arrays -> flat list."""
        v = self.var(name)
        raw = bytes(mem.mem_read(v.lin, v.ty.byte_size))
        if v.ty.is_float:
            fmt = _FLOAT_FMT[v.ty.elem_size]
            vals = [struct.unpack_from(fmt, raw, i)[0]
                    for i in range(0, len(raw), v.ty.elem_size)]
        else:
            vals = [int.from_bytes(raw[i:i + v.ty.elem_size], "little",
                                   signed=v.ty.signed)
                    for i in range(0, len(raw), v.ty.elem_size)]
        return vals[0] if not v.ty.dims else vals

    def write(self, mem, name: str, value) -> None:
        """Write a variable. Accepts a scalar, a flat list, or nested lists
        matching the declared dims (flattened row-major). Integers are masked
        to the element width, so -1 into a u16 stores 0xFFFF.

        A float variable accepts an int too, and converts — writing `1` into
        an `f32` stores 1.0f, not the bit pattern 0x00000001. The alternative
        (reinterpreting) would let a generator that yields plain ints silently
        produce denormal garbage.
        """
        v = self.var(name)
        vals = _flatten(value)
        if len(vals) != v.ty.count:
            raise ValueError(f"{name}: expected {v.ty.count} value(s), got {len(vals)}")
        if v.ty.is_float:
            fmt = _FLOAT_FMT[v.ty.elem_size]
            raw = b"".join(
                struct.pack(fmt, to_width(float(x), v.ty.elem_size))
                for x in vals)
        else:
            mask = (1 << (v.ty.elem_size * 8)) - 1
            raw = b"".join((int(x) & mask).to_bytes(v.ty.elem_size, "little")
                           for x in vals)
        mem.mem_write(v.lin, raw)
