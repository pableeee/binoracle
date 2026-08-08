"""Unit tests for the Rust emitter, without touching a binary."""

from binoracle.config import FnCfg
from binoracle.emit import rust
from binoracle.fixture import FORMAT_VERSION, Fixture


def make_fixture(**meta_over):
    meta = {
        "binoracle": FORMAT_VERSION, "fn": "step", "ghidra": "FUN_1001_cb98",
        "seed": 42, "n": 2, "in": ["speed", "ticks"],
        "out": ["pt.speed", "b18e"], "setup": {},
    }
    meta.update(meta_over)
    rows = [({"speed": 1, "ticks": 2}, {"pt.speed": 3, "b18e": -1}),
            ({"speed": 4, "ticks": 5}, {"pt.speed": 6, "b18e": 0})]
    return Fixture(meta, rows)


def fn(**over):
    base = dict(name="step", gseg=0x1001, off=0xCB98, call="near-cdecl",
                generator=None, in_cols=[], out=[])
    base.update(over)
    return FnCfg(**base)


def test_default_i32_and_row_format():
    text = rust.emit(make_fixture(), fn(rust_const="VECS"))
    lines = text.splitlines()
    assert lines[4] == "    const VECS: &[([i32; 2], [i32; 2])] = &["
    assert lines[5] == "        ([1, 2], [3, -1]),"
    assert lines[-1] == "    ];"


def test_elem_type_is_configurable():
    text = rust.emit(make_fixture(), fn(rust_const="MOVER", rust_elem="i16"))
    assert "const MOVER: &[([i16; 2], [i16; 2])] = &[" in text


def test_column_comments_use_labels():
    text = rust.emit(make_fixture(), fn())
    assert "// in : speed, ticks" in text
    assert "// out: speed, b18e" in text      # "pt.speed" -> label "speed"


def test_banner_defaults_to_ghidra_name_and_is_overridable():
    assert "the real FUN_1001_cb98 running under Unicorn." in rust.emit(
        make_fixture(), fn())
    assert "a reference build." in rust.emit(
        make_fixture(), fn(banner="a reference build."))


def array_fixture(in_cols=(), out_cols=("m.strip", "m.strip_rev"), rows=None):
    """A fixture with array-valued columns — the mode-8 strip's shape."""
    meta = {
        "binoracle": FORMAT_VERSION, "fn": "author_mode8_strip",
        "ghidra": "FUN_1dcb_33ac", "seed": 0, "n": 1,
        "in": list(in_cols), "out": list(out_cols), "setup": {},
    }
    if rows is None:
        rows = [({}, {"m.strip": [1, 2, 3], "m.strip_rev": [3, 2, 1]})]
    return Fixture(meta, rows)


def test_array_columns_become_a_typed_tuple():
    text = rust.emit(array_fixture(), fn(rust_const="STRIP", rust_elem="u16"))
    lines = text.splitlines()
    assert lines[4] == "    const STRIP: &[([u16; 3], [u16; 3])] = &["
    assert lines[5] == "        ([1, 2, 3], [3, 2, 1]),"
    assert lines[-1] == "    ];"


def test_array_and_scalar_columns_coexist():
    """Inputs come first, then outputs; the header lines say where the
    boundary is, because the tuple itself cannot."""
    fx = array_fixture(in_cols=("seg",), out_cols=("m.strip",),
                       rows=[({"seg": 5}, {"m.strip": [1, 2]})])
    text = rust.emit(fx, fn(rust_const="S", rust_elem="u16"))
    assert "const S: &[(u16, [u16; 2])] = &[" in text
    assert "        (5, [1, 2])," in text


def test_single_array_column_is_a_one_tuple():
    fx = array_fixture(out_cols=("m.strip",),
                       rows=[({}, {"m.strip": [4, 5]})])
    text = rust.emit(fx, fn(rust_const="S", rust_elem="u16"))
    assert "const S: &[([u16; 2],)] = &[" in text
    assert "        ([4, 5],)," in text


def test_scalar_only_fixtures_keep_the_original_shape():
    """B1: the array path must be reachable only when an array is present."""
    assert "&[([i32; 2], [i32; 2])]" in rust.emit(make_fixture(), fn())


def test_visibility_prefix_is_emitted_on_both_shapes():
    assert "pub(super) const VECS: &[([i32; 2]" in rust.emit(
        make_fixture(), fn(rust_const="VECS", rust_vis="pub(super)"))
    assert "pub(super) const STRIP: &[([u16; 3]" in rust.emit(
        array_fixture(), fn(rust_const="STRIP", rust_elem="u16",
                            rust_vis="pub(super)"))
    # Absent by default, so nothing already committed gains a keyword (B1).
    assert "\n    const VECS:" in rust.emit(make_fixture(), fn(rust_const="VECS"))


# --- rust_scalar_out -------------------------------------------------------
#
# A lone output column emitted bare instead of as `[T; 1]`. The whole feature
# exists because that one pair of brackets was the only difference between
# binoracle and check_forecourt_autopilot.py across 240 rows.


def one_out_fixture():
    return Fixture(
        {"binoracle": FORMAT_VERSION, "fn": "autopilot",
         "ghidra": "FUN_1001_d2a8", "seed": 1, "n": 2,
         "in": ["car_x", "want"], "out": ["ax"], "setup": {}},
        [({"car_x": 2535, "want": 280}, {"ax": -1434}),
         ({"car_x": 0, "want": 0}, {"ax": 0})],
    )


def test_lone_out_column_is_an_array_by_default():
    """B1's guard: rpm_to_speed and the projectors depend on this shape."""
    text = rust.emit(one_out_fixture(), fn(rust_const="V", rust_elem="i16"))
    assert "const V: &[([i16; 2], [i16; 1])] = &[" in text
    assert "        ([2535, 280], [-1434])," in text


def test_scalar_out_drops_the_degenerate_array():
    text = rust.emit(one_out_fixture(),
                     fn(rust_const="V", rust_elem="i16", rust_scalar_out=True))
    assert "const V: &[([i16; 2], i16)] = &[" in text
    assert "        ([2535, 280], -1434)," in text
    assert "[-1434]" not in text


def test_scalar_out_still_honours_visibility_and_indent():
    text = rust.emit(one_out_fixture(),
                     fn(rust_const="V", rust_elem="i16", rust_scalar_out=True,
                        rust_vis="pub(super)"),
                     indent="")
    assert text.splitlines()[4] == "pub(super) const V: &[([i16; 2], i16)] = &["


def test_scalar_out_refuses_more_than_one_output_column():
    """Silently ignoring it would emit a file that looks right and does not
    compile — the flag's only purpose is to match a consumer's shape."""
    try:
        rust.emit(make_fixture(), fn(rust_const="V", rust_scalar_out=True))
    except ValueError as e:
        assert "exactly one output column" in str(e)
        assert "pt.speed" in str(e)          # names them, so it is actionable
    else:
        raise AssertionError("expected a ValueError")


def test_scalar_out_refuses_the_array_column_shape():
    """That shape is one flat tuple with no in/out bracketing, so the flag has
    nothing to act on. Erroring beats emitting something subtly different."""
    fx = Fixture(
        {"binoracle": FORMAT_VERSION, "fn": "strip", "ghidra": "FUN_1dcb_33ac",
         "seed": 1, "n": 1, "in": ["a"], "out": ["strip"], "setup": {}},
        [({"a": 1}, {"strip": [1, 2, 3]})],
    )
    try:
        rust.emit(fx, fn(rust_const="V", rust_scalar_out=True))
    except ValueError as e:
        assert "array-valued columns" in str(e)
    else:
        raise AssertionError("expected a ValueError")


def test_a_column_on_both_sides_emits_both_its_values():
    """A variable that is read AND written is most of what a routine mutates.

    The array-column shape resolved every column by looking the name up in the
    inputs first, so such a column emitted its input value on both sides and
    the fixture recorded `output == input` — vacuously true, and invisible:
    `run` reports the change correctly and `cov` reports 100%, because neither
    reads the emitted text. Caught by eye on a real function, which is not a
    method that scales.
    """
    fx = Fixture(
        {"binoracle": FORMAT_VERSION, "fn": "install", "ghidra": "FUN_2a21_198a",
         "seed": 1, "n": 1, "in": ["src", "shadow"], "out": ["shadow"],
         "setup": {}},
        [({"src": [7, 8, 9], "shadow": [0, 0, 0]},
          {"shadow": [7, 8, 9]})],
    )
    text = rust.emit(fx, fn(rust_const="V", rust_elem="i16"))
    assert "const V: &[([i16; 3], [i16; 3], [i16; 3])] = &[" in text
    # in.src, in.shadow (before), out.shadow (after) — the third must be the
    # written value, not a second copy of the second.
    assert "([7, 8, 9], [0, 0, 0], [7, 8, 9])," in text
