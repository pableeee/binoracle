"""Scheduled mid-call writes — the timer interrupt a sweep does not have.

gaps.md G12: a routine that spins on a counter something else advances never
returns under a sweep, because nothing else is running. `poke` supplies the
missing agent: write V into a declared variable after N executed
instructions.

Runs against the synthetic adder from conftest, whose four instructions are
known exactly, so "the write landed between instruction 1 and instruction 2"
is checkable rather than asserted:

    0x10  mov ax, [0x0010]     ; 1 — loads a
    0x13  add ax, [0x0012]     ; 2 — adds b
    0x17  mov [0x0014], ax     ; 3 — stores sum
    0x1a  ret

No game data.
"""

import pytest

pytest.importorskip("unicorn")
pytest.importorskip("capstone")

from binoracle import config
from binoracle.runner import Runner

POKED_FN = '''
[fn.add_poked]
addr = "1000:0010"
call = "near-cdecl"
generator = "gen_add.py"
in = ["a", "b"]
out = ["sum"]
poke = [{{ after = {after}, var = "b", value = {value} }}]
'''


def poked(project, after, value, var="b"):
    text = project.read_text() + POKED_FN.format(after=after, value=value)
    if var != "b":
        text = text.replace('var = "b"', f'var = "{var}"')
    project.write_text(text)
    return Runner(config.load(project), "add_poked")


def test_a_poke_lands_between_two_instructions(synthetic_project):
    """After instruction 1, `a` is already in AX and `b` has not been read.

    So the sum is `a + poked`, not `a + b` — which is the whole claim: the
    write happens *during* the call, at a point the config chose.
    """
    r = poked(synthetic_project, after=1, value=1000)
    assert r.eval({"a": 7, "b": 3})["sum"] == 7 + 1000


def test_the_timing_is_the_point_not_just_the_write(synthetic_project):
    """Poke after the store and the result is untouched.

    Without this, a poke that fired at the wrong moment — or unconditionally
    before the call — would pass the test above and be indistinguishable
    from a correct one.
    """
    r = poked(synthetic_project, after=3, value=1000)
    assert r.eval({"a": 7, "b": 3})["sum"] == 10


def test_every_case_gets_its_own_clock(synthetic_project):
    """A poke fires once per case, not once per sweep.

    The counter resets in `call`. If it did not, the first case would see the
    poke and every later one would not, and the rows of a sweep would not be
    comparable — which is worse than the poke never working, because it
    would be *inconsistently* wrong.
    """
    r = poked(synthetic_project, after=1, value=500)
    for a in (1, 2, 3, 4):
        assert r.eval({"a": a, "b": 9})["sum"] == a + 500


def test_a_poke_naming_an_undeclared_variable_is_refused(synthetic_project):
    """B4: a poke names a declared variable, never an address."""
    with pytest.raises(KeyError):
        poked(synthetic_project, after=1, value=1, var="nosuchword")


@pytest.mark.parametrize("bad, complaint", [
    ('poke = [{ after = 0, var = "b", value = 1 }]', "must be >= 1"),
    ('poke = [{ var = "b", value = 1 }]', "missing after"),
    ('poke = [{ after = 1, var = "b" }]', "missing value"),
    # A misspelt key reads as the real one being absent, which is the more
    # useful complaint of the two — so that is what it says.
    ('poke = [{ after = 1, vr = "b", value = 1 }]', "missing var"),
    ('poke = [{ after = 1, var = "b", value = 1, when = 2 }]', "unknown key"),
])
def test_a_malformed_poke_is_refused_rather_than_ignored(
        synthetic_project, bad, complaint):
    """A typo that is silently dropped produces a sweep that looks armed and
    is not — the same reason an unknown map bucket raises."""
    synthetic_project.write_text(
        synthetic_project.read_text()
        + '\n[fn.add_poked]\naddr = "1000:0010"\ncall = "near-cdecl"\n'
        + 'generator = "gen_add.py"\nin = ["a", "b"]\nout = ["sum"]\n'
        + bad + "\n")
    with pytest.raises(ValueError, match=complaint):
        config.load(synthetic_project)


def test_declaring_no_poke_changes_nothing(synthetic_project):
    """The feature is inert unless asked for — no hook, no counter."""
    r = Runner(config.load(synthetic_project), "add")
    assert r.eval({"a": 7, "b": 3})["sum"] == 10


def test_a_negative_value_pokes_the_declared_width(synthetic_project):
    """`b` is `u16` but a poke may name a signed variable and a real value.

    Passing the int through raw reaches `int.to_bytes` and dies with
    `OverflowError: can't convert negative int to unsigned` — an error about
    Python rather than about the config. `state` already wraps to the
    declared width on every write; the poke path did not.

    -1 into the adder's `b` is 0xFFFF, so the sum wraps: 7 + 65535 mod 2^16.
    """
    r = poked(synthetic_project, after=1, value=-1)
    assert r.eval({"a": 7, "b": 3})["sum"] == 6
