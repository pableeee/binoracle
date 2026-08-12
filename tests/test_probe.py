"""Probe: which state does the function read and write?

The synthetic `add` reads ds:0x10 and ds:0x12 and writes ds:0x14, all through
direct operands, so every number here is exactly predictable. No game data.
"""

import pytest

pytest.importorskip("unicorn")
pytest.importorskip("capstone")

from binoracle import config, probe
from binoracle.cli import main

A, B, SUM, SPARE = 0x10, 0x12, 0x14, 0x16


@pytest.fixture
def cfg(synthetic_project):
    return config.load(synthetic_project)


def test_reads_and_writes_are_classified(cfg):
    r = probe.measure(cfg, "add", n=10, seed=1)

    assert sorted(r.accesses) == [A, B, SUM]
    assert r.accesses[A].kind == "r-"
    assert r.accesses[B].kind == "r-"
    assert r.accesses[SUM].kind == "-w"
    # One read of each operand and one write per case.
    assert r.accesses[A].reads == 10 and r.accesses[A].writes == 0
    assert r.accesses[SUM].writes == 10 and r.accesses[SUM].reads == 0


def test_sites_name_the_responsible_instruction(cfg):
    r = probe.measure(cfg, "add", n=3, seed=1)
    assert r.accesses[A].sites == {0x10}      # mov ax, [0x10]
    assert r.accesses[B].sites == {0x13}      # add ax, [0x12]
    assert r.accesses[SUM].sites == {0x17}    # mov [0x14], ax


def test_declared_names_are_attached(cfg):
    r = probe.measure(cfg, "add", n=5, seed=1)
    assert r.declared[A] == "a" and r.declared[SUM] == "sum"
    assert not r.undeclared                   # everything touched is declared


def test_undeclared_state_is_flagged(cfg):
    """The case probe exists for: the function reads state nobody declared,
    so the cases leave it at whatever the image held."""
    toml = cfg.root / "oracle.toml"
    toml.write_text(toml.read_text().replace('b = "ds:0x12:u16"\n', ""))
    (cfg.root / "gen_add.py").write_text(
        "def cases(rng, n):\n"
        "    for _ in range(n):\n"
        "        yield {'a': rng.randint(0, 9)}\n")
    r = probe.measure(config.load(toml), "add", n=5, seed=1)

    assert [a.off for a in r.undeclared] == [B]
    assert "NOT declared" in r.report()


def test_state_the_cases_set_but_the_function_ignores(cfg):
    """`spare` is declared and installed by the cases; `add` never reads it."""
    (cfg.root / "gen_add.py").write_text(
        "def cases(rng, n):\n"
        "    for _ in range(n):\n"
        "        yield {'a': rng.randint(0, 9), 'b': 1, 'spare': 7}\n")
    r = probe.measure(config.load(cfg.root / "oracle.toml"), "add", n=5, seed=1)

    assert r.unused_declared == ["spare"]
    assert SPARE not in r.accesses
    assert "never seen touched" in r.report()


def test_no_indexed_reads_in_a_direct_only_function(cfg):
    r = probe.measure(cfg, "add", n=5, seed=1)
    assert r.unresolved_reads == 0
    assert "indexed read" not in r.report()


def test_runs_without_a_generator(cfg):
    """The identify-an-unknown-routine path: one call on the image's state."""
    r = probe.measure(cfg, "add_nogen", n=100, seed=1)

    assert not r.had_generator
    assert r.cases == 1                        # n is ignored with no generator
    assert sorted(r.accesses) == [A, B, SUM]
    assert "no generator" in r.report()
    assert not r.unused_declared               # nothing was set, so nothing dead


def test_faults_are_tolerated_and_counted(cfg):
    """A routine called on arbitrary state may die; what it touched still counts."""
    r = probe.measure(cfg, "div", n=20, seed=1)
    assert r.faults == []                      # generator keeps b >= 1

    (cfg.root / "gen_div.py").write_text(
        "def cases(rng, n):\n"
        "    for i in range(n):\n"
        "        yield {'a': 5, 'b': 0 if i % 2 else 2}\n")
    r = probe.measure(config.load(cfg.root / "oracle.toml"), "div", n=10, seed=1)
    assert len(r.faults) == 5                  # the b == 0 half divides by zero
    assert r.cases == 5
    assert A in r.accesses                     # the reads before the fault count
    assert "faulted" in r.report()


def test_cli_probe(synthetic_project, capsys):
    assert main(["probe", "add", "-c", str(synthetic_project),
                 "-n", "5", "--seed", "1"]) == 0
    out = capsys.readouterr().out
    assert "add (FUN_1000_0010)" in out
    assert "ds:0010" in out and "ds:0014" in out


def test_sites_flag_dumps_every_site_untruncated(cfg, synthetic_project,
                                                 capsys):
    """The table truncates each site list at 3 with a `+N`, which downstream
    turned into a grep-the-disassembly exercise. `--sites` is the same data
    with the truncation off."""
    r = probe.measure(cfg, "add", n=5, seed=1)
    assert "sites, untruncated:" not in r.report()          # opt-in only
    detail = r.report(sites=True)
    assert "sites, untruncated:" in detail
    assert "ds:0014  -w  1000:0017" in detail               # mov [0x14], ax

    assert main(["probe", "add", "-c", str(synthetic_project),
                 "-n", "5", "--seed", "1", "--sites"]) == 0
    assert "sites, untruncated:" in capsys.readouterr().out


def test_declared_args_with_no_generator_says_so(synthetic_project):
    """`abi` and `probe` run a single empty case, which cannot satisfy a
    declared `args`. That has to read as a config problem, not a crash."""
    import dataclasses
    from binoracle.runner import Runner

    cfg = config.load(synthetic_project)
    name = next(iter(cfg.fns))
    cfg.fns[name] = dataclasses.replace(cfg.fns[name], generator=None,
                                        arg_names=("power",))
    runner = Runner(cfg, name, require_generator=False)
    with pytest.raises(ValueError, match="declared in `args`"):
        runner.eval({})


class _FakeTarget:
    """Just enough target for `_static_reads`: 16-bit mode and a byte image."""

    class _Layout:
        flat = False

    def __init__(self, code: bytes, base: int = 0x100):
        self.layout = self._Layout()
        self.lm = bytearray(base) + bytearray(code)
        self.base = base


def _reads_of(code: bytes):
    from collections import Counter
    t = _FakeTarget(code)
    return probe._static_reads(t, Counter({t.base: 1}), code_base=0)


def test_a_plain_operand_is_a_dgroup_slot():
    #  or byte ptr [0x4e6a], 0x10
    found, unresolved, _sites, foreign = _reads_of(b"\x80\x0e\x6a\x4e\x10")
    assert 0x4E6A in found and foreign == 0 and unresolved == 0


def test_a_segment_override_is_counted_not_named():
    """`es:[0x4e6a]` is an offset into whatever ES holds. SR2's
    `author_mode8_strip` points ES at the far course segment and writes 370
    words through it; attributing those to DGROUP named a dozen globals that
    mean something else there."""
    #  or byte ptr es:[0x4e6a], 0x10   (0x26 = ES override prefix)
    found, _unresolved, sites, foreign = _reads_of(b"\x26\x80\x0e\x6a\x4e\x10")
    assert 0x4E6A not in found, "must not be filed as a DGROUP global"
    assert foreign == 1, "and must not vanish silently either (B8)"
    assert sites, "the site is reported so it can be gone to"
