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
