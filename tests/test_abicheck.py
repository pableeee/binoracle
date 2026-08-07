"""Determining the calling convention from the binary (gaps.md U3).

The interesting tests here are the ones that could produce a *false* answer,
because a wrong verdict is worse than no verdict: it would authorise a sweep
that reads arguments from where the callee never looks, and that sweep
completes cleanly and records plausible garbage.

Three ways to be wrong, one test each:

* a callee-saved `push ebx` reads EBX and is not an argument,
* `xor eax, eax` reads EAX in its encoding and is not an argument,
* a register argument that is also overwritten by the instruction that
  reads it (`add eax, edx`) is still an argument.
"""
from __future__ import annotations

import pytest

from binoracle import abicheck, config

pytest.importorskip("capstone")


def _write(project, name, code_hex, call, extra=""):
    """Append a function to the synthetic 32-bit image and declare it."""
    img = bytearray((project.parent / "adder32.bin").read_bytes())
    off = len(img)
    code = bytes.fromhex(code_hex)
    img += code + b"\x00" * (16 - len(code) % 16)
    (project.parent / "adder32.bin").write_bytes(bytes(img))
    project.write_text(project.read_text() + f"""
[fn.{name}]
addr = "{hex(off)}"
call = "{call}"
generator = "gen32_empty.py"
out = ["sum"]
{extra}
""")
    return off


def test_stack_convention_is_recognised(synthetic32_project):
    cfg = config.load(synthetic32_project)
    f = abicheck.determine(cfg, "add32", n=4, seed=1)
    assert f.verdict == "cdecl32"
    assert f.stack_args == [0x4, 0x8]
    assert not f.reg_args
    assert f.agrees


def test_register_convention_is_recognised(synthetic32_project):
    """`add eax, edx` reads EAX *and* writes it — EAX is still an argument.

    Subtracting an instruction's writes from its reads would drop EAX here
    and report a one-argument function, which is exactly the case a register
    convention is made of.
    """
    cfg = config.load(synthetic32_project)
    f = abicheck.determine(cfg, "watsum", n=4, seed=1)
    assert f.verdict == "watcall32"
    assert f.reg_args == ["eax", "edx"]
    assert f.agrees


def test_a_contradiction_raises_with_the_evidence(synthetic32_project):
    text = synthetic32_project.read_text().replace(
        'addr = "0x30"\ncall = "watcall32"', 'addr = "0x30"\ncall = "cdecl32"')
    synthetic32_project.write_text(text)
    cfg = config.load(synthetic32_project)
    with pytest.raises(abicheck.AbiMismatch) as exc:
        abicheck.check(cfg, "watsum", n=4, seed=1)
    assert "declared `cdecl32`" in str(exc.value)
    assert "watcall32" in str(exc.value)
    assert "eax, edx" in str(exc.value)


def test_callee_saved_push_is_not_an_argument(synthetic32_project):
    """`push ebx … pop ebx` reads EBX and means nothing.

    EBX is both callee-saved and Watcom's third argument register, so this
    cannot be settled by register identity — only by pairing the push with
    its pop. Getting it wrong would make every function with a standard
    prologue look like it takes three register arguments.
    """
    # push ebx; mov ebx, 1; mov [0x208], ebx; pop ebx; ret
    _write(synthetic32_project, "saver",
           "53" "BB01000000" "891D08020000" "5B" "C3", "cdecl32")
    cfg = config.load(synthetic32_project)
    f = abicheck.determine(cfg, "saver", n=2, seed=1)
    assert "ebx" in f.preserved
    assert f.reg_args == []
    assert f.verdict == "no-arguments"


def test_zeroing_idiom_is_not_an_argument(synthetic32_project):
    """`xor eax, eax` is encoded as a read of EAX and is a write of zero."""
    # xor eax, eax; mov [0x208], eax; ret
    _write(synthetic32_project, "zeroer", "31C0" "A308020000" "C3", "cdecl32")
    cfg = config.load(synthetic32_project)
    f = abicheck.determine(cfg, "zeroer", n=2, seed=1)
    assert f.reg_args == []
    assert f.verdict == "no-arguments"


def test_no_argument_function_never_contradicts(synthetic32_project):
    """A function taking nothing looks identical under every convention.

    Reporting `cdecl32` for it would be inventing evidence, and reporting a
    contradiction would fail a config that is not wrong.
    """
    cfg = config.load(synthetic32_project)
    f = abicheck.determine(cfg, "regleak", n=3, seed=1)
    assert f.verdict == "no-arguments"
    assert f.agrees
    assert "not a check" in f.report()


def test_overflow_arguments_are_watcall_not_ambiguity(synthetic32_project):
    """Registers *and* stack is what a 5+ argument __watcall function looks
    like — Watcom fills EAX, EDX, EBX, ECX and pushes the rest. 25% of
    Carmageddon's direct call targets have this shape, so treating it as
    ambiguous would abstain on a quarter of the binary."""
    # push ebp; mov ebp,esp; add eax,edx; add eax,ebx; add eax,ecx;
    # add eax,[ebp+8]; mov [0x208],eax; pop ebp; ret
    _write(synthetic32_project, "five",
           "55" "8BEC" "01D0" "01D8" "01C8" "034508" "A308020000" "5D" "C3",
           "watcall32")
    cfg = config.load(synthetic32_project)
    f = abicheck.determine(cfg, "five", n=2, seed=1)
    assert f.reg_args == ["eax", "edx", "ebx", "ecx"]
    assert f.stack_args == [0x4]
    assert f.overflow_args
    assert f.verdict == "watcall32"
    assert f.agrees
    assert "overflow arguments" in f.report()


def test_report_names_unreached_blocks_as_a_caveat(synthetic32_project):
    """B8: an argument read only on a path no case took is invisible, and the
    report has to say so rather than present a verdict as complete."""
    # A branch the generator never takes: cmp ecx,0; jne +2; ret; <uses edx>
    _write(synthetic32_project, "branchy32",
           "83F900" "7502" "31C0" "C3" "01D0" "A308020000" "C3", "cdecl32")
    cfg = config.load(synthetic32_project)
    f = abicheck.determine(cfg, "branchy32", n=2, seed=1)
    if f.blocks_total > f.blocks_reached:
        assert "never ran" in f.report()
        assert not f.complete


# --- x86-16 -----------------------------------------------------------------
#
# Every test above uses the 32-bit image, and that gap is the reason this
# check reported "no incoming arguments" for *every* 16-bit function that has
# them — including four in sr2pc's own config with declared, working `args`.
# A check that cannot fail passes silently, which is the worst shape a check
# can take.
#
# The *far* frame (return address of two words, arguments two bytes further
# up) is asserted in tests/test_golden_sr2pc.py against real far routines
# with known argument counts, because the synthetic 16-bit image has no far
# function that takes any — and re-declaring a near one as far does not
# produce a far frame, it produces a fault.

def test_16bit_stack_arguments_are_found(synthetic_project):
    """`argsum` is `push bp; mov bp,sp; ax=[bp+4]+[bp+6]` — two arguments.

    Both halves of the old failure are exercised here: the prologue is
    recognised from operands rather than the text `"ebp,esp"` (which x86-16
    never renders), and the frame is measured from this target's word size
    rather than the 32-bit `[ebp+8]`.
    """
    finding = abicheck.determine(config.load(synthetic_project), "argsum")
    assert finding.stack_args == [0x2, 0x4]
    assert finding.reg_args == [], "x86-16 has no register convention here"
    assert finding.verdict == "stack16"
    assert finding.agrees, "near-cdecl is a stack convention"


def test_16bit_globals_only_function_takes_nothing(synthetic_project):
    """`add` reads two globals and no arguments — the answer must stay no."""
    finding = abicheck.determine(config.load(synthetic_project), "add")
    assert finding.stack_args == []
    assert finding.verdict == "no-arguments"


def test_a_callees_frame_is_not_the_callers(synthetic32_project):
    """The trace records everything that ran. `[ebp+8]` in a subroutine is
    *its* first argument, not ours — 48% of the instructions traced for
    SR2's `build_powertrain` belonged to callees, and three unrelated
    routines reported identical arguments because they share helpers."""
    # callee: push ebp; mov ebp,esp; mov eax,[ebp+8]; pop ebp; ret
    callee = _write(synthetic32_project, "callee",
                    "55" "89E5" "8B4508" "5D" "C3", "cdecl32")
    # caller: call callee; ret   (e8 rel32, relative to the next instruction)
    here = None
    img = (synthetic32_project.parent / "adder32.bin").read_bytes()
    caller_off = len(img)
    rel = callee - (caller_off + 5)
    _write(synthetic32_project, "caller_only",
           "E8" + rel.to_bytes(4, "little", signed=True).hex() + "C3", "cdecl32")

    assert abicheck.determine(config.load(synthetic32_project), "callee") \
        .stack_args == [4], "the callee really does take one argument"
    assert abicheck.determine(config.load(synthetic32_project), "caller_only") \
        .stack_args == [], "and the caller must not inherit it"
