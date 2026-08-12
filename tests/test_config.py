"""Unit tests for oracle.toml parsing."""

import pytest

from binoracle import config

_BASE = """
[target]
image = "game.exe"
loader = "mz"
arch = "x86-16"

[target.layout]
ghidra_base = 0x1000
dgroup = 0x3e08
"""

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


AX_SAMPLE = SAMPLE + """
[fn.signed]
addr = "1001:0100"
out = ["ax:i16", "pt.speed"]
"""

BAD_OUT_SAMPLE = SAMPLE + """
[fn.bad]
addr = "1001:0200"
out = ["pt.speed:i16"]
"""


def test_ax_takes_a_declared_view(tmp_path):
    (tmp_path / "oracle.toml").write_text(AX_SAMPLE)
    cfg = config.load(tmp_path / "oracle.toml")
    fn = cfg.fn("signed")
    assert fn.out == ["ax", "pt.speed"], "the column keeps its plain name"
    assert fn.ax_type == "i16"
    # Undeclared stays the raw unsigned register read, so nothing already
    # emitted can move.
    assert cfg.fn("step").ax_type == "u16"


def test_only_ax_takes_a_type_in_out(tmp_path):
    """Every other output is a declared variable and carries its own view;
    accepting a second spelling would let the two disagree silently. Refused
    at load, so the file is wrong rather than one command being wrong."""
    (tmp_path / "oracle.toml").write_text(BAD_OUT_SAMPLE)
    with pytest.raises(ValueError, match="only the reserved `ax` column"):
        config.load(tmp_path / "oracle.toml")


def test_no_port_state_must_name_a_real_out_column(tmp_path):
    """A typo would silently compare everything while reading as an excuse."""
    toml = tmp_path / "oracle.toml"
    toml.write_text(_BASE + '''
[fn.f]
addr = "1001:0010"
out = ["sum", "ax"]
no_port_state = ["sumn"]
''')
    with pytest.raises(ValueError, match="not one of this function's out"):
        config.load(toml)


def test_a_word_declared_below_a_fn_header_is_refused_at_load(tmp_path):
    """TOML files a `[words]`-style line placed below a [fn.*] header under
    that function, where it used to parse silently, resolve to nothing, and
    surface one invocation later as `undeclared variable` — three layers from
    the cause. Refused at load, with the stray's own line number in the
    message: the header can sit far above the stray with another function's
    prose in between, and naming the section alone sent a reader to the
    wrong block."""
    toml = tmp_path / "oracle.toml"
    body = _BASE + '''
[fn.f]
addr = "1001:0010"
ad34 = "ds:0xad34:i16"
'''
    toml.write_text(body)
    stray_line = body.splitlines().index('ad34 = "ds:0xad34:i16"') + 1
    with pytest.raises(ValueError,
                       match=rf"(?s)unknown key.*ad34.*line {stray_line}"
                             rf".*\[words\]"):
        config.load(toml)


def test_an_inert_duplicate_of_a_words_declaration_says_delete(tmp_path):
    """A stray that byte-identically duplicates a live [words] declaration is
    inert; telling its author to *move* it would collide with the original.
    The eight found in the wild were exactly this shape."""
    toml = tmp_path / "oracle.toml"
    toml.write_text(_BASE + '''
[words]
ad34 = "ds:0xad34:i16"

[fn.f]
addr = "1001:0010"
ad34 = "ds:0xad34:i16"
''')
    with pytest.raises(ValueError,
                       match="(?s)inert byte-identical duplicate.*delete"):
        config.load(toml)


def test_a_stray_that_contradicts_words_says_resolve(tmp_path):
    """Same key, different value: neither move nor delete is safe to
    prescribe — one of the two declarations is wrong."""
    toml = tmp_path / "oracle.toml"
    toml.write_text(_BASE + '''
[words]
ad34 = "ds:0xad34:i16"

[fn.f]
addr = "1001:0010"
ad34 = "ds:0xad34:u16"
''')
    with pytest.raises(ValueError, match="(?s)DIFFERENT value.*resolve"):
        config.load(toml)


def test_a_misspelled_fn_key_is_refused_at_load(tmp_path):
    """A typo'd key used to read as configured while configuring nothing."""
    toml = tmp_path / "oracle.toml"
    toml.write_text(_BASE + '''
[fn.f]
addr = "1001:0010"
out = ["sum", "ax"]
no_port_stat = ["sum"]
''')
    with pytest.raises(ValueError,
                       match="(?s)unknown key.*no_port_stat.*spelling"):
        config.load(toml)


def test_a_misspelled_emit_key_is_refused_at_load(tmp_path):
    """`rust_const_explicit` keys off the literal key name, so a misspelled
    `rust_const` silently stops promising the fixture it names."""
    toml = tmp_path / "oracle.toml"
    toml.write_text(_BASE + '''
[fn.f]
addr = "1001:0010"

[fn.f.emit]
rust_conts = "F_VECTORS"
''')
    with pytest.raises(ValueError, match="emit.*unknown key.*rust_conts"):
        config.load(toml)


def test_no_port_state_may_not_name_every_out_column(tmp_path):
    """Excusing every column leaves a diff that compares nothing and passes."""
    toml = tmp_path / "oracle.toml"
    toml.write_text(_BASE + '''
[fn.f]
addr = "1001:0010"
out = ["sum"]
no_port_state = ["sum"]
''')
    with pytest.raises(ValueError, match="compare nothing and pass"):
        config.load(toml)
