"""Unit tests for the state variable grammar and typed memory access."""

import pytest

from binoracle.state import StateMap, VarType, parse_call_base, parse_loc, parse_type


class FakeMem:
    """1 KiB of flat memory exposing the backend memory protocol."""

    def __init__(self):
        self.buf = bytearray(1024)

    def mem_read(self, lin, n):
        return bytes(self.buf[lin:lin + n])

    def mem_write(self, lin, data):
        self.buf[lin:lin + len(data)] = data


def test_parse_type_scalars():
    t = parse_type("u16")
    assert (t.signed, t.elem_size, t.dims, t.byte_size) == (False, 2, (), 2)
    assert parse_type("i16").signed
    assert parse_type("u8").elem_size == 1
    assert parse_type("i32").elem_size == 4


def test_parse_type_arrays():
    t = parse_type("u16[5]")
    assert (t.dims, t.count, t.byte_size) == ((5,), 5, 10)
    t = parse_type("u16[5][12]")
    assert (t.dims, t.count, t.byte_size) == ((5, 12), 60, 120)


@pytest.mark.parametrize("bad", ["u15", "word", "u16[", "f16", "f8", "16u", ""])
def test_parse_type_rejects(bad):
    with pytest.raises(ValueError):
        parse_type(bad)


def test_parse_type_floats():
    """`f32` used to be rejected — G4. There is no `f16`/`f8`, and refusing
    them matters more than it looks: a typo that parsed would be read back as
    a differently-sized integer with no complaint."""
    assert parse_type("f32") == VarType(False, 4, (), is_float=True)
    assert parse_type("f64").is_float
    assert parse_type("f32[3]").dims == (3,)
    assert parse_type("i64").elem_size == 8 and not parse_type("i64").is_float


def test_parse_loc():
    assert parse_loc("ds:0x10", dgroup_lin=0x100) == 0x110
    assert parse_loc("lin:0x46096", dgroup_lin=0x100) == 0x46096
    with pytest.raises(ValueError):
        parse_loc("es:0x10", dgroup_lin=0)
    with pytest.raises(ValueError):
        parse_loc("0x10", dgroup_lin=0)


def test_parse_loc_regions():
    regions = {"course": 0x3726}
    assert parse_loc("course:0x4e62", dgroup_lin=0x100,
                     regions=regions) == 0x3726 * 16 + 0x4E62
    # An undeclared region names itself in the error, alongside what is known.
    with pytest.raises(ValueError, match="have: ds, lin, course"):
        parse_loc("bank:0x10", dgroup_lin=0, regions=regions)
    # Segments do not exist on a flat target, so a region there is refused
    # rather than resolved against a paragraph that means nothing.
    with pytest.raises(ValueError, match="flat"):
        parse_loc("course:0x10", dgroup_lin=0, flat=True, regions=regions)


def test_region_variable_reads_back():
    sm = StateMap()
    sm.add_word("strip", "course:0x0004:u16[2]", dgroup_lin=0x1000,
                regions={"course": 0x10})
    mem = FakeMem()
    sm.write(mem, "strip", [7, 9])
    assert sm.var("strip").lin == 0x10 * 16 + 4
    assert sm.read(mem, "strip") == [7, 9]


def test_scalar_roundtrip_and_sign():
    sm = StateMap()
    sm.add_word("u", "ds:0x10:u16", dgroup_lin=0)
    sm.add_word("s", "ds:0x12:i16", dgroup_lin=0)
    mem = FakeMem()

    sm.write(mem, "u", 0xFFFB)
    assert sm.read(mem, "u") == 0xFFFB          # unsigned view

    sm.write(mem, "s", -5)                       # masked on write
    assert sm.read(mem, "s") == -5               # sign-extended on read
    assert mem.buf[0x12:0x14] == b"\xfb\xff"     # same bits either way


def test_array_write_nested_and_flat():
    sm = StateMap()
    sm.add_word("m", "ds:0x20:u16[2][3]", dgroup_lin=0)
    mem = FakeMem()

    sm.write(mem, "m", [[1, 2, 3], [4, 5, 6]])   # nested, row-major
    assert sm.read(mem, "m") == [1, 2, 3, 4, 5, 6]

    sm.write(mem, "m", [9, 8, 7, 6, 5, 4])       # flat is equivalent
    assert sm.read(mem, "m") == [9, 8, 7, 6, 5, 4]

    with pytest.raises(ValueError):
        sm.write(mem, "m", [1, 2, 3])            # wrong element count


def test_struct_fields_resolve_against_base():
    sm = StateMap()
    sm.add_struct("pt", "ds:0x100", {"speed": "0x00:i16", "rpm": "0x0e:u16"},
                  dgroup_lin=0x1000)
    assert sm.var("pt.speed").lin == 0x1100
    assert sm.var("pt.rpm").lin == 0x110E


def test_array_element_access():
    sm = StateMap()
    sm.add_word("m", "ds:0x20:u16[5][12]", dgroup_lin=0)
    sm.add_word("v", "ds:0x100:i16[4]", dgroup_lin=0)
    mem = FakeMem()

    # row-major: [1][5] is flat index 17
    assert sm.var("m[1][5]").lin == 0x20 + 17 * 2
    assert sm.var("v[2]").lin == 0x100 + 4
    assert sm.var("v[2]").ty.dims == ()          # an element is a scalar
    assert sm.var("v[2]").ty.signed              # inheriting the base's view

    sm.write(mem, "m", [0] * 60)
    sm.write(mem, "m[1][5]", 30000)
    assert sm.read(mem, "m")[17] == 30000
    assert sm.read(mem, "m[1][5]") == 30000
    assert sum(sm.read(mem, "m")) == 30000       # neighbours untouched

    sm.write(mem, "v[2]", -5)
    assert sm.read(mem, "v[2]") == -5


@pytest.mark.parametrize("bad,msg", [
    ("m[1]", "dimension"),        # too few indices
    ("m[1][2][3]", "dimension"),  # too many
    ("m[5][0]", "out of range"),  # axis 0 is 0..4
    ("m[0][12]", "out of range"),
    ("s[0]", "scalar"),           # indexing a scalar
    ("nope[0]", "undeclared"),
])
def test_array_element_errors(bad, msg):
    sm = StateMap()
    sm.add_word("m", "ds:0x20:u16[5][12]", dgroup_lin=0)
    sm.add_word("s", "ds:0x0:u16", dgroup_lin=0)
    with pytest.raises(KeyError, match=msg):
        sm.var(bad)


def test_undeclared_and_duplicate():
    sm = StateMap()
    sm.add_word("a", "ds:0x0:u16", dgroup_lin=0)
    with pytest.raises(KeyError):
        sm.var("nope")
    with pytest.raises(ValueError):
        sm.add_word("a", "ds:0x2:u16", dgroup_lin=0)


# ---- call:-based struct bases (a routine that returns its own answer as a
# far pointer in AX:DX, rather than as scalars) ------------------------------

def test_parse_call_base():
    assert parse_call_base("call:seg=dx,off=ax") == ("dx", "ax")
    assert parse_call_base("call:seg=ax,off=dx") == ("ax", "dx")
    assert parse_call_base("ds:0x10") is None          # ordinary form: no match
    assert parse_call_base("lin:0x10") is None


@pytest.mark.parametrize("bad,msg", [
    ("call:seg=cx,off=ax", "cx"),          # unsupported register
    ("call:seg=ax,off=bx", "bx"),
    ("call:seg=ax,off=ax", "same register"),
])
def test_parse_call_base_rejects(bad, msg):
    with pytest.raises(ValueError, match=msg):
        parse_call_base(bad)


def test_dynamic_struct_unresolved_before_first_case():
    """A `call:`-based struct's fields don't exist until a case resolves
    them — the whole point is that the address isn't known any earlier."""
    sm = StateMap()
    sm.add_struct("hdr", "call:seg=dx,off=ax",
                  {"w": "0x00:u16", "h": "0x02:u16"}, dgroup_lin=0x1000)
    assert sm.dynamic_structs == {"hdr": ("dx", "ax")}
    with pytest.raises(KeyError, match="undeclared"):
        sm.var("hdr.w")


def test_dynamic_struct_resolves_per_case():
    sm = StateMap()
    sm.add_struct("hdr", "call:seg=dx,off=ax",
                  {"w": "0x00:u16", "h": "0x02:u16"}, dgroup_lin=0x1000)
    mem = FakeMem()

    sm.resolve_dynamic("hdr", 0x10)
    assert sm.var("hdr.w").lin == 0x10
    assert sm.var("hdr.h").lin == 0x12
    mem.buf[0x10:0x14] = (72).to_bytes(2, "little") + (35).to_bytes(2, "little")
    assert sm.read(mem, "hdr.w") == 72
    assert sm.read(mem, "hdr.h") == 35

    # A later case's pointer moves the same fields — nothing sticky from the
    # first resolution.
    sm.resolve_dynamic("hdr", 0x100)
    assert sm.var("hdr.w").lin == 0x100
    mem.buf[0x100:0x104] = (7).to_bytes(2, "little") + (9).to_bytes(2, "little")
    assert sm.read(mem, "hdr.w") == 7
    assert sm.read(mem, "hdr.h") == 9


def test_dynamic_struct_resolve_unknown_name():
    sm = StateMap()
    with pytest.raises(ValueError, match="not a declared call:-based struct"):
        sm.resolve_dynamic("nope", 0x10)


def test_dynamic_struct_name_collision_with_static():
    sm = StateMap()
    sm.add_word("pt.speed", "ds:0x10:u16", dgroup_lin=0)
    with pytest.raises(ValueError, match="duplicate struct"):
        sm.add_struct("pt", "call:seg=dx,off=ax", {"speed": "0x00:u16"},
                      dgroup_lin=0)
