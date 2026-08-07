"""Instructions the emulator does not compute like real hardware.

This list is not a guess and not folklore: every entry was measured against
the host FPU by `tests/test_x87_fidelity.py`, which fails if any of them
starts agreeing — so the list shrinks when the emulator improves, instead of
outliving its reason (gaps.md U1, and U2 for the counter-example).

The rule this exists to enforce (gaps.md G8): binoracle's entire value is
that a recorded run *is* a specification. A run that executed an instruction
the emulator gets wrong is not evidence about the original program, and
recording one is worse than refusing it — a wrong fixture is committed,
guarded by a golden test, and trusted for years. Same failure as B6's silent
garbage AX, one layer up.
"""

from __future__ import annotations


class DenylistedInstruction(RuntimeError):
    """A run reached an instruction the backend cannot execute faithfully."""


#: Measured divergent from silicon (Unicorn 2.1.4). `fsin`/`fcos`/`f2xm1`
#: differ even after rounding to f32; `fprem` is functionally broken;
#: `fpatan`/`fyl2x` land within 1-2 ULP on ordinary values but get their
#: special cases wrong (`fyl2x(0)` returns 0 where silicon gives -inf), which
#: is exactly the boundary a sweep is most likely to probe.
UNTRUSTED_X86_MNEMONICS = frozenset({
    "fsin", "fcos", "fsincos", "fptan", "fpatan", "fyl2x", "fyl2xp1",
    "f2xm1", "fprem", "fprem1",
})

#: Measured bit-exact, for the avoidance of doubt about what is *not* on the
#: list: fadd, fsub, fmul, fdiv, fsqrt, frndint, fscale (finite operands),
#: 80-bit accumulation chains, and every x87 condition code.
