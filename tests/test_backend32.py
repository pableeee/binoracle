"""The x86-32 flat path, end to end, with no game data.

Covers what S1 added: a flat address model, per-function ABI resolution
across two convention families (gaps.md G3), architectural state that cannot
leak between cases (U5), and the refusal of instructions the backend does not
compute like silicon (G8).
"""
from __future__ import annotations

import struct

import pytest

from binoracle import config, runner
from binoracle.denylist import DenylistedInstruction


def test_flat_target_addresses_are_linear(synthetic32_project):
    """A flat address is its own linear address — no segment arithmetic."""
    cfg = config.load(synthetic32_project)
    target = cfg.load_target()
    fn = cfg.fn("add32")
    assert (fn.gseg, fn.off) == (0, 0x10)
    assert target.lin(fn.gseg, fn.off) == 0x10
    assert target.layout.flat and target.layout.dgroup == 0


def test_cdecl32_passes_arguments_on_the_stack(synthetic32_project):
    cfg = config.load(synthetic32_project)
    fx = runner.run(cfg, "add32", n=20, seed=1)
    assert len(fx.rows) == 20
    for case, out in fx.rows:
        assert out["sum"] == case["x"] + case["y"] == out["ax"]


def test_watcall32_passes_arguments_in_registers(synthetic32_project):
    """The same computation, a different family, in the same config (G3).

    v1 could not express this: `Config.abi()` returned one convention for
    every function in the file regardless of what `[fn.x] call` said.
    """
    cfg = config.load(synthetic32_project)
    fx = runner.run(cfg, "watsum", n=20, seed=1)
    for case, out in fx.rows:
        assert out["sum"] == case["x"] + case["y"] == out["ax"]


def test_the_two_conventions_disagree_when_swapped(synthetic32_project):
    """U3, demonstrated: the wrong convention does not fault, it lies.

    `watsum` reads its arguments from EAX/EDX. Called as cdecl32 the
    arguments go on the stack instead, the registers hold what the ABI
    zeroed, and the function returns a clean, plausible, wrong 0. Every B6
    check passes. This is why convention selection has to be *determined*
    rather than declared.
    """
    text = synthetic32_project.read_text().replace(
        'addr = "0x30"\ncall = "watcall32"', 'addr = "0x30"\ncall = "cdecl32"')
    synthetic32_project.write_text(text)
    cfg = config.load(synthetic32_project)
    fx = runner.run(cfg, "watsum", n=5, seed=1)
    assert all(out["sum"] == 0 for _case, out in fx.rows)
    assert any(c["x"] + c["y"] != 0 for c, _o in fx.rows), "cases were nonzero"


def test_trusted_x87_runs_and_is_correct(synthetic32_project):
    """fmul is on the measured-exact list, so a sweep over it is allowed."""
    cfg = config.load(synthetic32_project)
    fx = runner.run(cfg, "fmath", n=15, seed=3)
    for case, out in fx.rows:
        a = struct.unpack("<d", struct.pack("<II", case["fa"], case["fa_hi"]))[0]
        b = struct.unpack("<d", struct.pack("<II", case["fb"], case["fb_hi"]))[0]
        assert out["sum"] == round(a * b)


def test_denylisted_instruction_is_refused_not_recorded(synthetic32_project):
    """G8. The whole point: a wrong fixture is worse than no fixture.

    `ftrans` executes `fsin`, which U1 measured as divergent from silicon
    even after rounding to f32. Without this refusal the sweep completes,
    reports cleanly, and emits a fixture that is confidently wrong — B6's
    silent-garbage-AX failure one layer up.
    """
    cfg = config.load(synthetic32_project)
    with pytest.raises(DenylistedInstruction) as exc:
        runner.run(cfg, "ftrans", n=1, seed=1)
    assert "fsin" in str(exc.value)
    assert "gaps.md" in str(exc.value)


def test_registers_do_not_leak_between_cases(synthetic32_project):
    """U5, first half.

    `regleak` stores ESI then sets it to a magic value. Every case must read
    0. Under a register-passing convention a leaked register is live input,
    so this is a correctness property, not hygiene.
    """
    cfg = config.load(synthetic32_project)
    fx = runner.run(cfg, "regleak", n=6, seed=1)
    assert [out["sum"] for _c, out in fx.rows] == [0] * 6


def test_fpu_stack_does_not_leak_between_cases(synthetic32_project):
    """U5, second half — the one that silently breaks B2.

    `fpu8` pushes exactly eight values, filling the x87 stack. Reset per
    call, every case stores 1. Without the reset the stack is already partly
    occupied from case 2 onward, the last push overflows, and the store
    yields the integer indefinite — same seed, same n, different bytes,
    depending only on case ordering.
    """
    cfg = config.load(synthetic32_project)
    fx = runner.run(cfg, "fpu8", n=10, seed=1)
    results = [out["sum"] for _c, out in fx.rows]
    assert results == [1] * 10, (
        f"x87 stack leaked between cases: {results} "
        f"(-2147483648 is the integer indefinite, i.e. an overflowed push)")


def test_same_seed_gives_identical_rows(synthetic32_project):
    """B2 on the new backend, stated directly."""
    cfg = config.load(synthetic32_project)
    a = runner.run(cfg, "add32", n=25, seed=99)
    b = runner.run(config.load(synthetic32_project), "add32", n=25, seed=99)
    assert a.rows == b.rows


def test_ds_locations_are_refused_on_a_flat_target(synthetic32_project):
    """Silently resolving `ds:` against dgroup 0 would 'work' and be wrong."""
    text = synthetic32_project.read_text().replace(
        'a   = "lin:0x200:u32"', 'a   = "ds:0x200:u32"')
    synthetic32_project.write_text(text)
    cfg = config.load(synthetic32_project)
    with pytest.raises(ValueError, match="segmented-model only"):
        cfg.state_map(cfg.load_target())


def test_segmented_layout_keys_are_refused_on_a_flat_target(synthetic32_project):
    text = synthetic32_project.read_text().replace(
        'arch = "x86-32"', 'arch = "x86-32"\n\n[target.layout]\ndgroup = 0x100')
    synthetic32_project.write_text(text)
    with pytest.raises(ValueError, match="segmented-model only"):
        config.load(synthetic32_project)


def test_coverage_works_on_a_flat_target(synthetic32_project):
    """`cov` needed only its disassembly mode: it indexes `target.lm` by
    linear address, and for a flat target linear *is* the address space."""
    from binoracle import cov

    result = cov.measure(config.load(synthetic32_project), "add32", n=5, seed=1)
    assert result.blocks and result.hit == set(result.blocks)
    assert not result.denylisted


def test_cov_names_denylisted_instructions_statically(synthetic32_project):
    """G8's static half — visible before any case is swept.

    Discovery alone flags `fsin`, and the report says whether the sweep
    actually reached it. A branch no case has taken yet is exactly what the
    dynamic check cannot see.
    """
    from binoracle import cov
    from binoracle.runner import Runner

    cfg = config.load(synthetic32_project)
    blocks, unresolved, disasm = cov.discover(
        Runner(cfg, "ftrans").target, cfg.fn("ftrans"))
    result = cov.Coverage(fn=cfg.fn("ftrans"), blocks=blocks, hit=set(),
                          executed=set(), unresolved=unresolved, cases=0,
                          disasm=disasm)
    assert [(m, reached) for _off, m, reached in result.denylisted] == \
           [("fsin", False)]
    assert "does not compute like real hardware" in result.report()


def test_probe_works_on_a_flat_target(synthetic32_project):
    """Same story as `cov`: linear addressing carried it across unchanged."""
    from binoracle import probe

    result = probe.measure(config.load(synthetic32_project), "add32", n=3, seed=1)
    assert result is not None
