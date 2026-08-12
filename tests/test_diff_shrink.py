"""End-to-end tests for `diff` and `shrink`.

Real emulation of a hand-assembled binary against a real subprocess shim —
no game data, so these run anywhere. See tests/conftest.py for the synthetic
project and tests/shims/adder_shim.py for the mock port.
"""

import json

import pytest

pytest.importorskip("unicorn")

from binoracle import config, diff, runner, shrink as shrink_mod
from binoracle.cli import main
from binoracle.shim import Shim, ShimError


def make(project, fn="add"):
    return runner.Runner(config.load(project), fn)


# --- diff -------------------------------------------------------------------

def test_matching_port_reports_no_divergence(synthetic_project, shim_cmd):
    run = make(synthetic_project)
    with Shim(shim_cmd) as shim:
        report = diff.run(run, shim, n=50, seed=1)
    assert report.ok
    assert (report.checked, report.skipped) == (50, 0)
    assert report.summary() == "50/50 cases match"


def test_buggy_port_is_caught(synthetic_project, shim_cmd):
    run = make(synthetic_project)
    with Shim(f"{shim_cmd} --bug-above 100") as shim:
        report = diff.run(run, shim, n=100, seed=1)

    assert not report.ok
    assert all(d.fields == ["sum"] for d in report.divergences)
    # The defect is exactly "a >= 100": every divergent case has a >= 100,
    # and every case with a >= 100 diverged.
    assert all(d.case["a"] >= 100 for d in report.divergences)
    expected = sum(1 for c in run.cases(100, seed=1) if c["a"] >= 100)
    assert len(report.divergences) == expected
    assert 0 < expected < 100, "seed should produce a mix of both"


def test_divergence_reports_both_sides(synthetic_project, shim_cmd):
    run = make(synthetic_project)
    with Shim(f"{shim_cmd} --bug-above 0") as shim:
        report = diff.run(run, shim, n=5, seed=7)
    d = report.divergences[0]
    assert d.port["sum"] == d.oracle["sum"] + 1
    assert d.oracle["sum"] == d.case["a"] + d.case["b"]
    assert "sum: oracle=" in d.describe()


def test_stop_after_ends_the_sweep_early(synthetic_project, shim_cmd):
    run = make(synthetic_project)
    with Shim(f"{shim_cmd} --bug-above 0") as shim:
        report = diff.run(run, shim, n=500, seed=1, stop_after=3)
    assert len(report.divergences) == 3
    assert report.checked == 3


def test_skipped_cases_are_not_divergences(synthetic_project, shim_cmd):
    run = make(synthetic_project)
    with Shim(f"{shim_cmd} --skip-above 100") as shim:
        report = diff.run(run, shim, n=100, seed=1)
    assert report.ok
    assert report.skipped > 0
    assert report.checked == 100 - report.skipped
    assert "skipped" in report.summary()


def test_describe_renders_an_omitted_column_instead_of_crashing():
    """A shim that answers a narrower column set than `compared_out` is a
    divergence compare() already reports — but describe() used to KeyError
    on the missing name, and the traceback read as a broken fixture rather
    than a count mismatch. The report must name the absent column itself."""
    d = diff.Divergence(index=3, case={"a": 1, "b": 2},
                        oracle={"sum": 3, "carry": 0},
                        port={"sum": 3}, fields=["carry"])
    text = d.describe()
    assert "carry" in text
    assert "<absent>" in text


def test_omitted_output_variable_counts_as_divergent(synthetic_project, shim_cmd):
    """Silence is not agreement — a shim that answers `{}` must not pass."""
    run = make(synthetic_project)
    with Shim(f"{shim_cmd} --misbehave empty-answer") as shim:
        with pytest.raises(ShimError, match="neither 'out' nor 'skip'"):
            diff.run(run, shim, n=5, seed=1)


@pytest.mark.parametrize("mode,msg", [
    ("refuse-header", "refused the header"),
    ("non-json", "non-JSON"),
    ("die-early", "closed stdout"),
])
def test_protocol_violations_raise_shim_error(synthetic_project, shim_cmd,
                                              mode, msg):
    run = make(synthetic_project)
    with Shim(f"{shim_cmd} --misbehave {mode}") as shim:
        with pytest.raises(ShimError, match=msg):
            diff.run(run, shim, n=5, seed=1)


def test_missing_shim_command_is_reported(synthetic_project):
    run = make(synthetic_project)
    with Shim("exit 9") as shim:
        with pytest.raises(ShimError):
            diff.run(run, shim, n=1, seed=1)


# --- shrink -----------------------------------------------------------------

def test_shrink_finds_the_threshold(synthetic_project, shim_cmd):
    """The defect is `a >= 100`; the minimal divergent case must say so."""
    run = make(synthetic_project)
    with Shim(f"{shim_cmd} --bug-above 100") as shim:
        report = diff.run(run, shim, n=200, seed=1, stop_after=1)
        big = report.divergences[0].case
        result = shrink_mod.shrink(run, shim, big, opened=True)

    assert result.case == {"a": 100, "b": 0}
    assert result.evaluations < 60, "shrinking should be cheap"
    assert "a" in result.changed or big["a"] == 100
    assert "-> 100" in result.describe() or big["a"] == 100


def test_shrink_refuses_a_non_divergent_case(synthetic_project, shim_cmd):
    run = make(synthetic_project)
    with Shim(shim_cmd) as shim:
        with pytest.raises(ValueError, match="does not diverge"):
            shrink_mod.shrink(run, shim, {"a": 5, "b": 5})


def test_shrink_respects_generator_invariants(normalized_project, shim_cmd):
    """With `normalize` declared (b == a // 4), every shrink candidate is put
    back inside the domain — so the minimal case satisfies the invariant
    rather than being an unreachable state."""
    run = make(normalized_project)
    with Shim(f"{shim_cmd} --bug-above 100") as shim:
        report = diff.run(run, shim, n=200, seed=1, stop_after=1)
        result = shrink_mod.shrink(run, shim, report.divergences[0].case,
                                   opened=True)

    assert result.case["b"] == result.case["a"] // 4   # invariant held
    assert result.case == {"a": 100, "b": 25}


def test_shrink_survives_candidates_the_oracle_cannot_run(synthetic_project,
                                                          shim_cmd):
    """Shrinking `b` to zero makes the *oracle* divide by zero and fault.

    That is a property of the candidate, not a finding: it must neither abort
    the search nor be reported as a smaller failing case. (Found for real
    against sr2pc's port, whose powertrain divides by the gear ratio.)
    """
    run = make(synthetic_project, fn="div")
    with pytest.raises(RuntimeError, match="emulation fault"):
        run.eval({"a": 5, "b": 0})              # the fault is real

    with Shim(f"{shim_cmd} --bug-above 100") as shim:
        report = diff.run(run, shim, n=200, seed=1, stop_after=1)
        result = shrink_mod.shrink(run, shim, report.divergences[0].case,
                                   opened=True)
        assert diff.diverges(run, shim, result.case)

    assert result.case["b"] != 0, "shrink kept a state the oracle can execute"
    assert result.case == {"a": 100, "b": 1}


def test_shrink_result_is_still_divergent(synthetic_project, shim_cmd):
    run = make(synthetic_project)
    with Shim(f"{shim_cmd} --bug-above 100") as shim:
        report = diff.run(run, shim, n=200, seed=1, stop_after=1)
        result = shrink_mod.shrink(run, shim, report.divergences[0].case,
                                   opened=True)
        assert diff.diverges(run, shim, result.case)


# --- CLI --------------------------------------------------------------------

def test_cli_diff_exit_codes(synthetic_project, shim_cmd, capsys):
    argv = ["diff", "add", "-c", str(synthetic_project), "-n", "60", "--seed", "1"]
    assert main(argv + ["--shim", shim_cmd]) == 0
    assert "60/60 cases match" in capsys.readouterr().out

    assert main(argv + ["--shim", f"{shim_cmd} --bug-above 100"]) == 1
    assert "divergent" in capsys.readouterr().out


def test_by_column_tallies_and_ranks_the_divergent_columns():
    """Three agents hand-rolled this histogram in one run; now it's data on
    the report. Widest column first, max ulps where both sides are floats,
    None where the disagreement isn't a float pair."""
    report = diff.DiffReport(checked=10)
    report.divergences = [
        diff.Divergence(0, {}, {"x": 1.0, "y": 2}, {"x": 1.0000000000000002,
                                                    "y": 3}, ["x", "y"]),
        diff.Divergence(1, {}, {"x": 1.0, "y": 2}, {"x": 1.0000000000000004,
                                                    "y": 2}, ["x"]),
    ]
    assert report.by_column() == [("x", 2, 2.0), ("y", 1, None)]
    text = report.by_column_report()
    assert "x: 2/10  (max 2 ulps apart)" in text
    assert "y: 1/10" in text


def test_cli_diff_prints_the_by_column_histogram(synthetic_project, shim_cmd,
                                                 capsys):
    """Unconditional on divergence, not behind a flag — a flag only helps
    the reader who already knows it exists."""
    assert main(["diff", "add", "-c", str(synthetic_project), "-n", "60",
                 "--seed", "1", "--shim", f"{shim_cmd} --bug-above 100"]) == 1
    out = capsys.readouterr().out
    assert "divergences by column:" in out
    assert "sum:" in out


def test_cli_diff_with_shrink(synthetic_project, shim_cmd, capsys):
    code = main(["diff", "add", "-c", str(synthetic_project), "-n", "200",
                 "--seed", "1", "--shim", f"{shim_cmd} --bug-above 100",
                 "--stop-after", "1", "--shrink"])
    out = capsys.readouterr().out
    assert code == 1
    assert "shrinking the first divergence" in out
    assert "a: " in out and "-> 100" in out


def test_cli_shrink_prints_minimal_case(synthetic_project, shim_cmd, capsys):
    case = json.dumps({"a": 173, "b": 41})
    code = main(["shrink", "add", "-c", str(synthetic_project), "--case", case,
                 "--shim", f"{shim_cmd} --bug-above 100"])
    out = capsys.readouterr().out
    assert code == 0
    assert json.loads(out.split("minimal case:")[1]) == {"a": 100, "b": 0}


def test_cli_shim_error_exits_2(synthetic_project, shim_cmd, capsys):
    code = main(["diff", "add", "-c", str(synthetic_project), "-n", "5",
                 "--shim", f"{shim_cmd} --misbehave refuse-header"])
    assert code == 2
    assert "shim error" in capsys.readouterr().err


# --- call arguments ---------------------------------------------------------

def test_case_keys_named_in_args_are_passed_not_poked(synthetic_project):
    """`argsum` reads its inputs from the stack. Its case keys must reach the
    call as arguments — writing them to memory would leave the function
    reading whatever the image held."""
    run = make(synthetic_project, fn="argsum")
    assert run.fn.arg_names == ("x", "y")

    out = run.eval({"x": 7, "y": 5})
    assert out["ax"] == 12          # the return value
    assert out["sum"] == 12         # and what it stored

    assert run.eval({"x": 0, "y": 0})["ax"] == 0
    assert run.eval({"x": 100, "y": 1})["ax"] == 101


def test_arguments_are_not_written_to_state(synthetic_project):
    """The argument names are not declared variables at all; poking them
    would raise. That they do not is the proof they took the stack path."""
    run = make(synthetic_project, fn="argsum")
    run.eval({"x": 3, "y": 4})       # would KeyError if it tried to poke "x"


# --- no_port_state ----------------------------------------------------------
#
# `diff` is otherwise all-or-nothing per function: one column the port has no
# state for and the whole routine goes uncompared, however many real columns
# sit beside it. These pin the mechanism that lets the real ones be compared
# without letting the excused one be forgotten.
#
# The two entries live here rather than in `conftest`'s shared toml because
# they would share `add`'s address, and `test_verified.py` documents that
# fixture as having no overlap between generator-bearing functions.

TWO_COLUMN_FNS = """
[fn.add_ax]
addr = "1000:0010"
call = "near-cdecl"
generator = "gen_add.py"
in = ["a", "b"]
out = ["sum", "ax"]

[fn.add_ax_blind]
addr = "1000:0010"
call = "near-cdecl"
generator = "gen_add.py"
in = ["a", "b"]
out = ["sum", "ax"]
no_port_state = ["ax"]
"""


@pytest.fixture
def two_column_project(synthetic_project):
    """The synthetic project plus two functions whose second out column the
    mock shim never answers — one declaring `no_port_state`, one not."""
    with open(synthetic_project, "a") as f:
        f.write(TWO_COLUMN_FNS)
    return synthetic_project

#
# `diff` is otherwise all-or-nothing per function: one column the port has no
# state for and the whole routine goes uncompared, however many real columns
# sit beside it. These four pin the mechanism that lets the real ones be
# compared without letting the excused one be forgotten.

def test_a_column_the_shim_cannot_answer_is_divergent_without_the_declaration(
        two_column_project, shim_cmd):
    """The baseline the declaration exists to fix — and the property it must
    not weaken: silence is still not agreement for an undeclared column."""
    run = make(two_column_project, "add_ax")
    with Shim(shim_cmd) as shim:
        report = diff.run(run, shim, n=20, seed=1)
    assert not report.ok
    assert all(d.fields == ["ax"] for d in report.divergences)
    assert len(report.divergences) == 20


def test_declared_column_is_neither_asked_for_nor_compared(
        two_column_project, shim_cmd):
    run = make(two_column_project, "add_ax_blind")
    with Shim(shim_cmd) as shim:
        report = diff.run(run, shim, n=20, seed=1)
    assert report.ok
    assert report.checked == 20


def test_the_summary_says_so_on_a_passing_run(two_column_project, shim_cmd):
    """A partial comparison that reads like a total one is the failure this
    mechanism could introduce, so the count is on every line, not in a flag."""
    run = make(two_column_project, "add_ax_blind")
    with Shim(shim_cmd) as shim:
        report = diff.run(run, shim, n=20, seed=1)
    assert report.summary() == (
        "20/20 cases match [1/2 columns; no_port_state: ax]")


def test_a_declared_column_still_reaches_the_emitted_fixture(two_column_project):
    """`emit` records what the binary did, which stays true whatever the port
    can hold. Only `diff` narrows."""
    cfg = config.load(two_column_project)
    assert cfg.fns["add_ax_blind"].out == ["sum", "ax"]
    assert cfg.fns["add_ax_blind"].compared_out == ["sum"]
