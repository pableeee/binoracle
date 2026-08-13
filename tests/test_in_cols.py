"""A declared `in` column that no case carries is refused by the sweep.

`in` names the *generator's* case keys (docs/config-reference.md, `[fn.*]`).
A name that is not one of them used to survive the entire run and surface from
the emitter as a bare `KeyError: 'ad_page.ids'` — one command and several
layers away from the config line responsible, which is exactly the failure
mode the stray-key refusal exists to prevent. It is a config error, so it is
raised where the config is used and it says which name and which case.

Runs against the synthetic adder from conftest. No game data.
"""

import pytest

pytest.importorskip("unicorn")

from binoracle import config
from binoracle.emit import rust
from binoracle.runner import run

# `table` is the shape that caused this: a value a generator's `setup()` pins
# once, listed in `in` as if the sweep varied it.
PINNED = '''
[fn.add_pinned]
addr = "1000:0010"
call = "near-cdecl"
generator = "gen_add.py"
in = ["a", "b", "table"]
out = ["sum"]
'''

# A generator whose case keys are not the same on every row: `b` only appears
# while `a` is even. Row 0 defines the columns, so the omission cannot show up
# before row 1.
GEN_INTERMITTENT = '''
def cases(rng, n):
    for i in range(n):
        case = {"a": 2 * i}
        if i % 2 == 0:
            case["b"] = 1
        yield case
'''

INTERMITTENT = '''
[fn.add_intermittent]
addr = "1000:0010"
call = "near-cdecl"
generator = "gen_intermittent.py"
out = ["sum"]
'''


def project_with(project, block, **files):
    project.write_text(project.read_text() + block)
    for name, text in files.items():
        (project.parent / f"{name}.py").write_text(text)
    return config.load(project)


def test_a_pinned_name_in_in_is_refused(synthetic_project):
    cfg = project_with(synthetic_project, PINNED)
    with pytest.raises(ValueError) as e:
        run(cfg, "add_pinned", n=3, seed=1)
    msg = str(e.value)
    assert "add_pinned" in msg and "'table'" in msg
    assert "case 0" in msg
    # The message has to carry the way out, not just the complaint: the keys
    # the case does have, and where a setup-only value belongs instead.
    assert "a, b" in msg
    assert "setup" in msg


def test_a_key_missing_from_a_later_case_is_caught(synthetic_project):
    """Row 0 sets the columns when `in` is undeclared; row 1 drops one."""
    cfg = project_with(synthetic_project, INTERMITTENT,
                       gen_intermittent=GEN_INTERMITTENT)
    with pytest.raises(ValueError) as e:
        run(cfg, "add_intermittent", n=4, seed=1)
    assert "'b'" in str(e.value) and "case 1" in str(e.value)


def test_the_refusal_replaces_a_keyerror_from_the_emitter(synthetic_project):
    """The point of the guard: the old failure was three layers downstream.

    Without it the sweep completed, the fixture looked whole, and `emit` —
    a separate command — raised `KeyError` naming a column with no hint of
    which config line put it there.
    """
    cfg = project_with(synthetic_project, PINNED)
    fx = run(cfg, "add", n=2, seed=1)
    fx.meta["in"] = ["a", "b", "table"]          # what the sweep used to build
    with pytest.raises(KeyError):
        rust.emit(fx, cfg.fns["add"])


def test_a_valid_config_keeps_its_declared_column_order(synthetic_project):
    """The guard checks membership only; declared order still wins over the
    case's own key order (B1 — this is the byte order of every fixture)."""
    cfg = config.load(synthetic_project)
    assert run(cfg, "add", n=2, seed=1).meta["in"] == ["a", "b"]
