"""Coverage: static CFG discovery and what the sweep actually reached.

Uses the synthetic `branchy` function from conftest, whose block structure is
known exactly, so the assertions are about real numbers rather than "it ran".
No game data needed.

    0x50  mov ax,[0x10]; cmp ax,100; jl 0x5f
    0x58  mov [0x14],1; ret            (a >= 100)
    0x5f  cmp ax,50; jl 0x6b
    0x64  mov [0x14],2; ret            (50 <= a < 100)
    0x6b  mov [0x14],3; ret            (a < 50 — the generator never gets here)
"""

import pytest

pytest.importorskip("unicorn")
pytest.importorskip("capstone")

from binoracle import config, cov
from binoracle.cli import main

ENTRY, BIG, MID_TEST, MID, TINY = 0x50, 0x58, 0x5F, 0x64, 0x6B


@pytest.fixture
def cfg(synthetic_project):
    return config.load(synthetic_project)


# --- static CFG -------------------------------------------------------------

def test_discovers_every_block(cfg):
    target = cfg.load_target()
    blocks, unresolved, disasm = cov.discover(target, cfg.fn("branchy"))

    assert sorted(blocks) == [ENTRY, BIG, MID_TEST, MID, TINY]
    assert not unresolved
    assert disasm[ENTRY].startswith("mov ax")
    assert blocks[BIG].terminator == "ret"


def test_block_extents_and_predecessors(cfg):
    target = cfg.load_target()
    blocks, _, _ = cov.discover(target, cfg.fn("branchy"))

    # entry = mov(3) + cmp(3) + jl(2)
    assert blocks[ENTRY].insns == [0x50, 0x53, 0x56]
    assert blocks[ENTRY].end == BIG
    # mov(6) + ret(1)
    assert blocks[BIG].insns == [0x58, 0x5E]

    assert [p for p, _ in blocks[BIG].preds] == [ENTRY]      # jl not taken
    assert [p for p, _ in blocks[MID_TEST].preds] == [ENTRY]  # jl taken
    assert [p for p, _ in blocks[TINY].preds] == [MID_TEST]
    assert "jl" in blocks[TINY].preds[0][1]
    assert not blocks[ENTRY].preds                            # nothing jumps to entry


def test_calls_are_not_followed(cfg):
    """`add`'s block ends at its own ret, not somewhere inside a callee."""
    target = cfg.load_target()
    blocks, unresolved, _ = cov.discover(target, cfg.fn("add"))
    assert sorted(blocks) == [0x10]
    assert blocks[0x10].terminator == "ret"
    assert not unresolved


# --- dynamic measurement ----------------------------------------------------

def test_unreached_arm_is_reported(cfg):
    result = cov.measure(cfg, "branchy", n=200, seed=1)

    assert len(result.blocks) == 5
    assert result.hit == {ENTRY, BIG, MID_TEST, MID}
    assert [b.off for b in result.missed] == [TINY]
    assert result.cases == 200


def test_report_names_the_block_and_its_guard(cfg):
    text = cov.measure(cfg, "branchy", n=200, seed=1).report()

    assert "1 block(s) never reached:" in text
    assert "1000:006b" in text                 # the unreached block…
    assert "<- 1000:005f" in text              # …and what guards it
    assert "blocks:       4/5 (80%)" in text


def test_full_coverage_says_so(cfg):
    """A generator covering both arms leaves nothing unreached."""
    gen = cfg.root / "gen_branchy.py"
    gen.write_text("def cases(rng, n):\n"
                   "    for i in range(n):\n"
                   "        yield {'a': [10, 60, 150][i % 3]}\n")
    result = cov.measure(config.load(cfg.root / "oracle.toml"), "branchy",
                         n=30, seed=1)
    assert not result.missed
    assert "Every discovered block was reached." in result.report()


def test_instruction_counts_are_consistent(cfg):
    result = cov.measure(cfg, "branchy", n=100, seed=1)
    assert result.hit_insns < result.total_insns
    # The unreached block's two instructions are exactly what is missing.
    assert result.total_insns - result.hit_insns == len(result.blocks[TINY].insns)


# --- CLI --------------------------------------------------------------------

def test_cli_cov(synthetic_project, capsys):
    assert main(["cov", "branchy", "-c", str(synthetic_project),
                 "-n", "200", "--seed", "1"]) == 0
    out = capsys.readouterr().out
    assert "branchy (FUN_1000_0050)" in out
    assert "never reached" in out
