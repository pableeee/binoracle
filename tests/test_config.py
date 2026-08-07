"""Unit tests for oracle.toml parsing."""

import pytest

from binoracle import config

SAMPLE = """
[target]
image = "game.exe"
loader = "mz"
arch = "x86-16"

[target.layout]
ghidra_base = 0x1000
dgroup = 0x3e08

[region.course]
seg = 0x3726

[struct.pt]
base = "ds:0xa1e4"
[struct.pt.fields]
speed = "0x00:i16"

[words]
a9c6 = "ds:0xa9c6:u16"

[fn.step]
addr = "1001:cb98"
call = "near-cdecl"
generator = "gen/step.py"
in = ["speed"]
out = ["pt.speed"]

[fn.step.emit]
rust_const = "SPEED_VECTORS"
"""


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "oracle.toml").write_text(SAMPLE)
    return config.load(tmp_path / "oracle.toml")


def test_target(cfg, tmp_path):
    assert cfg.target.image == tmp_path / "game.exe"
    assert cfg.target.loader == "mz"
    assert cfg.target.layout.dgroup == 0x3E08
    assert cfg.target.layout.stack_seg == 0x3E08      # "dgroup" default
    assert cfg.target.layout.sentinel == 0x9000       # default


def test_fn(cfg, tmp_path):
    fn = cfg.fn("step")
    assert (fn.gseg, fn.off) == (0x1001, 0xCB98)
    assert fn.ghidra_name == "FUN_1001_cb98"
    assert fn.generator == tmp_path / "gen" / "step.py"
    assert fn.rust_const == "SPEED_VECTORS"
    assert fn.max_insns == 2_000_000                  # default
    with pytest.raises(config.UnknownFunction):
        cfg.fn("nope")


def test_a_bare_address_is_a_function(cfg):
    """The first question about an unidentified routine is what it touches,
    and that comes before there is anything to declare."""
    fn = cfg.fn("1001:c6f6")
    assert (fn.gseg, fn.off) == (0x1001, 0xC6F6)
    assert fn.name == "FUN_1001_c6f6"
    assert fn.generator is None and fn.out == ["ax"]
    assert fn.call == "near-cdecl"          # the segmented target's default
    # A declared name still wins over anything that looks like an address.
    assert cfg.fn("step").off == 0xCB98


def test_a_bad_name_is_not_silently_an_address(cfg):
    for bad in ("nope", "zzzz:0000", "1001:", ":cb98"):
        with pytest.raises(config.UnknownFunction):
            cfg.fn(bad)


def test_state_declarations(cfg):
    assert cfg.regions == {"course": 0x3726}
    assert cfg.structs["pt"][0] == "ds:0xa1e4"
    assert cfg.words["a9c6"] == "ds:0xa9c6:u16"


def test_env_expansion(tmp_path, monkeypatch):
    monkeypatch.setenv("GAME_DIR", str(tmp_path / "elsewhere"))
    (tmp_path / "oracle.toml").write_text(
        SAMPLE.replace('image = "game.exe"', 'image = "$GAME_DIR/game.exe"'))
    cfg = config.load(tmp_path / "oracle.toml")
    assert cfg.target.image == tmp_path / "elsewhere" / "game.exe"
