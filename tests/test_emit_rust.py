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
