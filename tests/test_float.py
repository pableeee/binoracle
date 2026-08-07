"""Float state, float returns, and the tolerance policy (gaps.md G4, U4).

Every test here is about a value that a careless path would silently damage.
Ordinary floats survive almost any implementation; `-0.0`, denormals,
infinities and NaN are what separate an exact path from one that merely looks
exact, and they are exactly what a sweep of a physics routine will find.

The policy the last three tests pin (U4): **tolerance is permitted in `diff`
and forbidden in `emit`.** A 1990s binary computes intermediates at x87's 80
bits and a modern port at 64; both follow their specifications and the low
bits differ, so bit-exact live comparison would call a correct port broken.
A fixture is a different object — it records what the original did, and B1 is
stated in bytes.
"""
from __future__ import annotations

import math
import pathlib
import struct

import pytest

from binoracle import config, runner
from binoracle.diff import compare, ulps_apart
from binoracle.fixture import Fixture
from binoracle.state import StateMap, to_width

HARD = [0.0, -0.0, 1.0, -1.0, 0.1, 5e-324, 2.2250738585072014e-308,
        1e308, math.pi, float("inf"), float("-inf")]


class FakeMem:
    def __init__(self, size=64):
        self.buf = bytearray(size)

    def mem_read(self, lin, n):
        return bytes(self.buf[lin:lin + n])

    def mem_write(self, lin, data):
        self.buf[lin:lin + len(data)] = data


@pytest.mark.parametrize("value", HARD)
@pytest.mark.parametrize("ty", ["f32", "f64"])
def test_float_state_round_trips_exactly(value, ty):
    """Bit patterns in, bit patterns out — no decimal step anywhere."""
    sm = StateMap()
    sm.add_word("v", f"lin:0x8:{ty}", 0)
    mem = FakeMem()
    sm.write(mem, "v", value)
    got = sm.read(mem, "v")
    expect = to_width(value, 4 if ty == "f32" else 8)
    assert struct.pack("<d", got) == struct.pack("<d", expect), \
        f"{value!r} -> {got!r}: bit patterns differ"


def test_nan_survives_state_round_trip():
    sm = StateMap()
    sm.add_word("v", "lin:0x8:f64", 0)
    mem = FakeMem()
    sm.write(mem, "v", float("nan"))
    assert math.isnan(sm.read(mem, "v"))


def test_float_array_element_keeps_its_type():
    """Indexing an `f32[3]` must yield an f32, not a reinterpreted integer.

    The element type is rebuilt from the parent's, and dropping `is_float`
    there reads back a meaningless number with no error anywhere.
    """
    sm = StateMap()
    sm.add_word("xs", "lin:0x0:f32[3]", 0)
    mem = FakeMem()
    sm.write(mem, "xs", [1.5, -2.5, 0.25])
    assert sm.read(mem, "xs") == [1.5, -2.5, 0.25]
    assert sm.var("xs[1]").ty.is_float
    assert sm.read(mem, "xs[1]") == -2.5


def test_int_written_into_a_float_converts_rather_than_reinterprets():
    """`mem.set("x", 1)` must store 1.0f, not the bit pattern 0x00000001.

    Reinterpreting would let a generator that yields plain ints produce
    denormal garbage with nothing to notice it.
    """
    sm = StateMap()
    sm.add_word("v", "lin:0x0:f32", 0)
    mem = FakeMem()
    sm.write(mem, "v", 1)
    assert sm.read(mem, "v") == 1.0


# ---- declared float return value ------------------------------------------

def test_f64_return_value_is_decoded(synthetic32_project):
    """`ret = "f64"` pops ST(0). Unicorn's ST0 register reads back as a bare
    mantissa with no exponent, so the ABI makes the target store it the way a
    compiler would."""
    fx = runner.run(config.load(synthetic32_project), "fmul64", n=9, seed=1)
    for case, out in fx.rows:
        want = case["x"] * case["y"]
        if math.isnan(want):
            assert math.isnan(out["ax"])
        else:
            assert out["ax"] == want
        assert out["ax"] == out["prod"], "return value and memory disagree"


def test_float_sweep_is_reproducible(synthetic32_project):
    """B2 with floats in the loop."""
    cfg = config.load(synthetic32_project)
    a = runner.run(cfg, "fmul64", n=30, seed=7)
    b = runner.run(config.load(synthetic32_project), "fmul64", n=30, seed=7)
    assert [(i, o) for i, o in a.rows] == [(i, o) for i, o in b.rows]


# ---- fixtures and emission -------------------------------------------------

def test_fixture_round_trips_non_finite_floats(tmp_path):
    """`json` will write bare `NaN`/`Infinity`, which is not JSON and which a
    port's shim will refuse to parse — so a fixture that looked fine locally
    would be unreadable by the consumer it exists for."""
    meta = {"binoracle": 1, "fn": "f", "seed": 1, "n": 3,
            "in": ["x"], "out": ["y"]}
    rows = [({"x": v}, {"y": v}) for v in
            (float("inf"), float("-inf"), float("nan"), -0.0, 5e-324)]
    path = tmp_path / "fx.jsonl"
    Fixture(meta, rows).save(path)

    text = path.read_text()
    assert "NaN" not in text and "Infinity" not in text
    assert '"inf"' in text and '"nan"' in text

    back = Fixture.load(path)
    for (_i, orig), (_j, got) in zip(rows, back.rows):
        a, b = orig["y"], got["y"]
        assert (math.isnan(a) and math.isnan(b)) or \
               struct.pack("<d", a) == struct.pack("<d", b)


def test_rust_emitter_writes_bit_patterns_not_decimals(synthetic32_project):
    """A decimal literal is a re-parse. It round-trips for ordinary values and
    quietly does not for signed zero, denormals and NaN payloads."""
    from binoracle import emit
    from binoracle.config import FnCfg

    synthetic32_project.write_text(
        synthetic32_project.read_text()
        + '''\n[fn.fmul64.emit]\nrust_elem = "f64"\n''')
    cfg = config.load(synthetic32_project)
    fx = runner.run(cfg, "fmul64", n=4, seed=1)
    out = emit.emit(fx, cfg.fn("fmul64"), "rust")
    assert "f64::from_bits(0x" in out
    assert "-0.0" not in out and "inf" not in out


# ---- U4: where tolerance is allowed ---------------------------------------

def test_ulps_apart_is_scale_free():
    """A relative epsilon sane near 1.0 is meaningless near 1e300 and absurd
    near a denormal; a physics sweep visits all three."""
    assert ulps_apart(1.0, 1.0) == 0
    assert ulps_apart(1.0, math.nextafter(1.0, 2.0)) == 1
    big = 1e300
    assert ulps_apart(big, math.nextafter(big, math.inf)) == 1
    tiny = 5e-324
    assert ulps_apart(0.0, tiny) == 1


def test_ulps_apart_handles_signed_zero_and_non_finites():
    assert ulps_apart(0.0, -0.0) == 0, "+0.0 and -0.0 are the same number"
    assert ulps_apart(float("nan"), float("nan")) == 0
    assert ulps_apart(float("nan"), 1.0) == math.inf
    assert ulps_apart(float("inf"), float("inf")) == 0
    assert ulps_apart(float("inf"), 1e308) == math.inf, \
        "an infinity is not 'nearly' a finite number"


def test_tolerance_accepts_a_low_bit_difference_and_nothing_more():
    a = 1.0
    one_ulp = math.nextafter(a, 2.0)
    three_ulp = math.nextafter(math.nextafter(one_ulp, 2.0), 2.0)

    assert compare({"v": a}, {"v": one_ulp}, ["v"]) == ["v"], "no tolerance by default"
    assert compare({"v": a}, {"v": one_ulp}, ["v"], {"v": 2}) == []
    assert compare({"v": a}, {"v": three_ulp}, ["v"], {"v": 2}) == ["v"]


def test_tolerance_is_per_variable_never_global():
    tol = {"loose": 4}
    out = {"loose": 1.0, "strict": 1.0}
    port = {"loose": math.nextafter(1.0, 2.0), "strict": math.nextafter(1.0, 2.0)}
    assert compare(out, port, ["loose", "strict"], tol) == ["strict"]


def test_tolerance_never_covers_a_missing_variable():
    """Silence is not agreement, tolerated or otherwise."""
    assert compare({"v": 1.0}, {}, ["v"], {"v": 1000}) == ["v"]


def test_tolerance_does_not_apply_to_integers():
    """An integer off by one is a bug, not a rounding difference."""
    assert compare({"v": 100}, {"v": 101}, ["v"], {"v": 8}) == ["v"]


def test_config_rejects_negative_tolerance(synthetic32_project):
    synthetic32_project.write_text(
        synthetic32_project.read_text() + '\n[tolerance]\nprod = -1\n')
    with pytest.raises(ValueError, match="must not be negative"):
        config.load(synthetic32_project)


def test_tolerance_is_declared_and_reaches_diff(synthetic32_project):
    synthetic32_project.write_text(
        synthetic32_project.read_text() + '\n[tolerance]\nprod = 2\n')
    cfg = config.load(synthetic32_project)
    assert cfg.tolerance == {"prod": 2}


# ---------------------------------------------------------------------------
# Against a real float routine, when a Carmageddon checkout is present. Gated
# like the sr2pc goldens (B3). A synthetic function proves the plumbing; only
# a real one proves the plumbing matches what a 1997 compiler emitted.

@pytest.fixture
def carma_trunc(tmp_path):
    import os

    root = os.environ.get("CARMA_ROOT")
    if not root:
        pytest.skip("set $CARMA_ROOT to a Carmageddon CARMA/ directory")
    if not (pathlib.Path(root) / "CARMA.EXE").exists():
        pytest.skip("CARMA.EXE not found")
    (tmp_path / "oracle.toml").write_text('''
[target]
image  = "$CARMA_ROOT/CARMA.EXE"
loader = "le"
arch   = "x86-32"

[fn.trunc]
addr = "0xa2a46"
call = "cdecl32"
ret  = "f64"
args = ["x"]
argtypes = ["f64"]
generator = "gen.py"
in  = ["x"]
out = ["ax"]
''')
    (tmp_path / "gen.py").write_text('''
import math
import pathlib
HARD = [0.0, -0.0, 1.0, -1.0, 0.5, -0.5, 1.5, -1.5, 2.5, -2.5,
        0.9999999999, -0.9999999999, 1e15 + 0.5, math.pi, -math.pi,
        1e300, -1e300, float("inf"), float("-inf")]

def cases(rng, n):
    for i in range(n):
        yield {"x": HARD[i] if i < len(HARD) else rng.uniform(-1e6, 1e6)}
''')
    return tmp_path / "oracle.toml"


def test_real_watcom_float_routine(carma_trunc):
    """`FUN_000a2a46` is Watcom's float rounding helper: it saves the FPU
    control word, forces round-toward-zero, `frndint`s, and restores. Both
    argument and result live in ST(0), so this exercises every float path at
    once — x87 argument passing, a declared `f64` return, and the exactness
    of the whole chain."""
    fx = runner.run(config.load(carma_trunc), "trunc", n=400, seed=20260807)
    for case, out in fx.rows:
        x, got = case["x"], out["ax"]
        want = math.trunc(x) if math.isfinite(x) else x
        assert got == want, f"trunc({x!r}) = {got!r}, expected {want!r}"


def test_real_routine_preserves_signed_zero(carma_trunc):
    """`trunc(-0.5)` is -0.0, not 0.0.

    The single value that proves the path is exact rather than merely
    approximately right: it survives only if the float argument, the x87
    stack, the return decode and the fixture all keep bit patterns.
    """
    fx = runner.run(config.load(carma_trunc), "trunc", n=6, seed=1)
    by_input = {c["x"]: o["ax"] for c, o in fx.rows}
    assert struct.pack("<d", by_input[-0.5]) == struct.pack("<d", -0.0)
    assert struct.pack("<d", by_input[0.5]) == struct.pack("<d", 0.0)
