"""The verified-byte denominator (gaps.md G7).

The number is only worth having if it cannot flatter. Three properties carry
that weight, and each has a test that fails loudly if it stops holding:

* a function whose sweep reached 4 of 5 blocks contributes 4 blocks' bytes,
  not the function,
* a function the backend refuses to oracle contributes nothing, and says why,
* the tier is evidence-graded — `exercised` (the oracle ran it) is not
  `diffed` (a port agreed), and the report never conflates them.
"""
from __future__ import annotations

import json

import pytest

from binoracle import config, verified


def test_partially_swept_function_counts_only_reached_bytes(synthetic_project):
    """The anti-flattery property, and the reason this isn't just `map`.

    `branchy`'s generator never produces `a < 50`, so its third arm is
    unreachable by construction. Counting the whole function would rebuild
    the dishonest denominator B8 exists to prevent — the same failure `cov`
    was built to expose, one level up.
    """
    report = verified.measure(config.load(synthetic_project), n=50, seed=1)
    branchy = next(f for f in report.fns if f.name == "branchy")
    assert branchy.blocks_reached < branchy.blocks_total
    assert 0 < branchy.verified_bytes < branchy.total_bytes
    assert "never executed" in report.render()


def test_fully_swept_function_counts_whole(synthetic_project):
    report = verified.measure(config.load(synthetic_project), n=20, seed=1)
    add = next(f for f in report.fns if f.name == "add")
    assert add.verified_bytes == add.total_bytes
    assert add.fraction == 1.0


def test_unverifiable_function_contributes_nothing_and_says_why(
        synthetic32_project):
    """G8 and G7 meeting: `ftrans` reaches `fsin`, so it cannot be oracled on
    this backend. Zero verified bytes is the correct contribution — and the
    difference between a gap and a mystery is the note."""
    report = verified.measure(config.load(synthetic32_project), n=4, seed=1)
    ftrans = next(f for f in report.fns if f.name == "ftrans")
    assert ftrans.verified_bytes == 0
    assert ftrans.total_bytes > 0
    assert "UNVERIFIABLE" in ftrans.note and "fsin" in ftrans.note
    assert ftrans.tier == "none"


def test_functions_without_a_generator_are_excluded_entirely(synthetic_project):
    """`add_nogen` shares an address with `add` and has no cases.

    It belongs to neither numerator nor denominator: "nobody has written
    cases for this yet" is a discovery fact, and `map` is where those live.
    Counting it as unverified would double-count `add`'s bytes as a deficit.
    """
    report = verified.measure(config.load(synthetic_project), n=10, seed=1)
    assert not any(f.name == "add_nogen" for f in report.fns)


def test_overlapping_functions_are_not_double_counted(synthetic_project):
    """Bytes are deduplicated across functions, so two entries at one address
    cannot inflate the total past the image."""
    report = verified.measure(config.load(synthetic_project), n=10, seed=1)
    assert report.verified_bytes <= report.oracled_bytes <= report.image_bytes
    assert report.verified_bytes == sum(
        f.verified_bytes for f in report.fns), "no overlap in this fixture"


def test_tiers_are_evidence_graded(synthetic_project, shim_cmd):
    """`exercised` means the oracle ran the bytes. `diffed` means a port
    agreed. Reporting one as the other is the whole failure mode."""
    cfg = config.load(synthetic_project)
    plain = verified.measure(cfg, n=20, seed=1)
    assert {f.tier for f in plain.fns} == {"exercised"}

    withshim = verified.measure(cfg, n=20, seed=1, shim_cmd=shim_cmd)
    add = next(f for f in withshim.fns if f.name == "add")
    assert add.tier == "diffed"


def test_a_diverging_port_does_not_earn_the_diffed_tier(synthetic_project,
                                                        shim_cmd):
    """A port that disagrees must not be able to raise its own tier — that
    would make the headline number a measure of how much has been *looked
    at*, not of how much agrees."""
    cfg = config.load(synthetic_project)
    report = verified.measure(cfg, n=20, seed=1,
                              shim_cmd=f"{shim_cmd} --bug-above 0")
    add = next(f for f in report.fns if f.name == "add")
    assert add.tier != "diffed"
    assert "NOT verified" in add.note or "divergence" in add.note


def test_baseline_detects_a_regression(synthetic_project, tmp_path):
    """The CI gate. A total that holds steady while one function collapses is
    still a regression, so functions are compared individually."""
    cfg = config.load(synthetic_project)
    report = verified.measure(cfg, n=50, seed=1)
    path = tmp_path / "baseline.json"
    verified.save_baseline(report, path)

    assert not report.regressions(verified.load_baseline(path))

    worse = json.loads(path.read_text())
    worse["fns"]["add"]["verified_bytes"] += 4
    bad = report.regressions(worse)
    assert any("add" in line and "fell" in line for line in bad)


def test_baseline_detects_a_tier_downgrade(synthetic_project, tmp_path):
    cfg = config.load(synthetic_project)
    report = verified.measure(cfg, n=20, seed=1)
    baseline = report.to_baseline()
    baseline["fns"]["add"]["tier"] = "diffed"
    bad = report.regressions(baseline)
    assert any("tier weakened" in line for line in bad)


def test_report_states_its_caveats(synthetic_project):
    """B8 again: the image denominator includes data and the weak tier is
    weak. Both have to be said, or the percentage is a claim it can't back."""
    text = verified.measure(config.load(synthetic_project), n=10, seed=1).render()
    assert "floor, not a target" in text
    assert "only `exercised`" in text


def test_cli_verified_writes_and_then_checks_a_baseline(synthetic_project,
                                                        tmp_path, capsys):
    from binoracle.cli import main

    path = tmp_path / "b.json"
    args = ["verified", "-c", str(synthetic_project), "-n", "20",
            "--baseline", str(path)]
    assert main(args) == 0
    assert "wrote baseline" in capsys.readouterr().out
    assert main(args) == 0
    assert "no regression" in capsys.readouterr().out

    inflated = json.loads(path.read_text())
    inflated["verified_bytes"] += 100
    path.write_text(json.dumps(inflated))
    assert main(args) == 1
    assert "regressed" in capsys.readouterr().err
