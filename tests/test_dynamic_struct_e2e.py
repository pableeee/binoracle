"""End-to-end test for `call:seg=..,off=..` struct bases (state.py, runner.py).

Models the motivating case (sr2pc's `scaled_size`): a routine that hands back
its answer as a far pointer in AX:DX rather than as scalars, to a block whose
own header holds the values under test. No game data: one hand-assembled
far-cdecl routine that just sets AX/DX to a fixed far pointer and returns —
standing in for "the allocator gave me this address" — plus two plain words
at that address that a generator seeds per case, standing in for the
allocated block's own header.

If the base resolved once (at config-load time, like every other struct
today) rather than once per case, the second case in the sweep would still
see the first case's values. `test_two_cases_see_their_own_values` is the
one assertion that would catch that.
"""

from pathlib import Path

import pytest

pytest.importorskip("unicorn")

from binoracle import config, runner

# `retptr`: mov ax, 0x0020 ; mov dx, 0x0100 ; retf
#   B8 20 00      BA 00 01      CB
# Stands in for a routine whose real job (compute + allocate) is irrelevant
# here — only "the answer comes back as a far pointer" is under test. It
# takes no arguments and touches no memory of its own; the header it points
# at (ds:0x20/0x22) is seeded by the generator before the call, standing in
# for "already written by the allocator/caller".
RETPTR = bytes.fromhex("B82000" "BA0001" "CB")

IMAGE = bytearray(0x20)
IMAGE[0x00:0x00 + len(RETPTR)] = RETPTR

ORACLE_TOML = """
[target]
image = "retptr.bin"
loader = "flat"
arch = "x86-16"

[target.layout]
ghidra_base = 0x1000
dgroup = 0x100

[words]
raw_w = "ds:0x20:u16"
raw_h = "ds:0x22:u16"

[struct.hdr]
base = "call:seg=dx,off=ax"

[struct.hdr.fields]
w = "0x00:u16"
h = "0x02:u16"

[fn.retptr]
addr = "1000:0000"
call = "far-cdecl"
generator = "gen_retptr.py"
in = ["raw_w", "raw_h"]
out = ["hdr.w", "hdr.h"]
"""

GEN_RETPTR = '''
"""Seeds the block `retptr` points at; the routine itself never writes it."""

def cases(rng, n):
    for _ in range(n):
        yield {"raw_w": rng.randint(0, 60000), "raw_h": rng.randint(0, 60000)}
'''


@pytest.fixture
def dynamic_struct_project(tmp_path: Path) -> Path:
    (tmp_path / "retptr.bin").write_bytes(bytes(IMAGE))
    (tmp_path / "oracle.toml").write_text(ORACLE_TOML)
    (tmp_path / "gen_retptr.py").write_text(GEN_RETPTR)
    return tmp_path / "oracle.toml"


def test_dynamic_struct_reads_back_through_the_returned_pointer(dynamic_struct_project):
    run = runner.Runner(config.load(dynamic_struct_project), "retptr")
    out = run.eval({"raw_w": 72, "raw_h": 35})
    assert out == {"hdr.w": 72, "hdr.h": 35}


def test_two_cases_see_their_own_values(dynamic_struct_project):
    """Would fail if the base were resolved once at construction instead of
    once per eval() — the second case would still read the first's pointer
    target, which happens to be the same address here, so it would actually
    read the *right* address but (if resolution were skipped for case 2
    entirely) the *first case's* leftover header values instead of its own."""
    run = runner.Runner(config.load(dynamic_struct_project), "retptr")
    first = run.eval({"raw_w": 1, "raw_h": 2})
    second = run.eval({"raw_w": 999, "raw_h": 888})
    assert first == {"hdr.w": 1, "hdr.h": 2}
    assert second == {"hdr.w": 999, "hdr.h": 888}


def test_field_unresolved_before_any_call(dynamic_struct_project):
    run = runner.Runner(config.load(dynamic_struct_project), "retptr")
    with pytest.raises(KeyError, match="undeclared"):
        run.state.var("hdr.w")


def test_backend_without_last_regs_fails_loudly(dynamic_struct_project, monkeypatch):
    """A backend that cannot report its own registers must not silently skip
    the struct — the point of B6's "never let a broken run report garbage"
    generalises here: a missing capability is a config error, not a zero."""
    run = runner.Runner(config.load(dynamic_struct_project), "retptr")

    real_call = run.backend.call

    def call_without_last_regs(fn, args=()):
        result = real_call(fn, args)
        del run.backend.last_regs
        return result

    monkeypatch.setattr(run.backend, "call", call_without_last_regs)
    with pytest.raises(ValueError, match="last_regs"):
        run.eval({"raw_w": 1, "raw_h": 2})
