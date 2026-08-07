"""Is the emulator's x87 arithmetic ground truth? (gaps.md U1)

binoracle's whole premise is that the emulator executing the original machine
code *is* the specification. For integers that is close to unfalsifiable.
Floating point is a large specification implemented to varying fidelity, and
until this file existed no function binoracle had ever swept contained a
single float instruction — so the premise had never been tested where it can
actually fail.

The reference is the **host FPU**, not Python floats: x87 keeps 80-bit
intermediates, so disagreeing with double arithmetic is x87 being x87. A
small C program (`x87/reference.c`) executes the same instruction sequences
natively and stores every result with `FSTP m80`, so nothing is hidden by a
rounding step on the way out.

Measured result (Unicorn 2.1.4, x86-64 host), and what the tests below pin:

* **Basic arithmetic is bit-exact.** fadd, fsub, fmul, fdiv, fsqrt, frndint,
  and an 80-bit accumulation chain (`a*b+c` kept in ST) agree with silicon on
  every one of 4088 operand triples, including denormals, infinities and
  NaNs. `fscale` is exact for every finite operand but does not reproduce
  silicon's NaN payload.
* **Condition codes are exact.** C0/C2/C3 and TOP after fcom / fucompp /
  fcompp / ftst / fxam agree everywhere. Control flow driven by
  `fnstsw ax` + `test ah` is therefore faithful — the most important single
  result here, because a wrong condition code is a different code path, not
  a rounding difference.
* **Transcendentals are not trustworthy.** Unicorn evaluates them at roughly
  double precision and widens, so ~12 mantissa bits are zero. fpatan and
  fyl2x land within 1-2 ULP of silicon at f64 for ordinary values but get
  their special cases (0, inf) wrong; fsin, fcos, f2xm1 and fprem diverge
  *even after rounding to f32*, and fprem is functionally broken.
* **Exception flags are unreliable.** PE, C1, IE, DE and ZE in the status
  word disagree routinely, on operations whose *values* are exact. Condition
  codes are unaffected.

The design consequence, and the reason this file is a test rather than a
one-off spike: a function whose swept path executes a denylisted instruction
cannot be oracled, and must be **refused rather than silently recorded**.
`cov` already disassembles a function statically and `probe` already traces
what executed, so both the static and dynamic halves of that check have a
home. B8 — where an instrument cannot see something, the shortfall is
reported, never dropped.

`test_denylisted_ops_still_diverge` exists so the denylist stays justified by
a live measurement. If a future Unicorn fixes these, that test fails, and
somebody revisits the list instead of inheriting folklore. U2 records that
the read-hook finding was *not* pinned this way; this one is.
"""
from __future__ import annotations

import math
import random
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("unicorn")

HERE = Path(__file__).parent
REF_SRC = HERE / "x87" / "reference.c"

CODE, DATA = 0x10000, 0x20000
A, B, C, OUT, SW = DATA, DATA + 8, DATA + 0x10, DATA + 0x20, DATA + 0x30

needs_gcc = pytest.mark.skipif(
    shutil.which("gcc") is None,
    reason="needs gcc to build the native x87 reference",
)


# ---- instruction encodings (x86-32, absolute disp32: mod=00 rm=101) --------

def _m(op: bytes, addr: int) -> bytes:
    return op + struct.pack("<I", addr)


FNINIT = b"\xdb\xe3"
FLD_A, FLD_B, FLD_C = (_m(b"\xdd\x05", x) for x in (A, B, C))
STORE = _m(b"\xdd\x3d", SW) + _m(b"\xdb\x3d", OUT)   # fnstsw m16 ; fstp m80
STATUS = _m(b"\xdd\x3d", SW)                          # fnstsw m16

VALUE_OPS = [
    ("fadd", FLD_A + _m(b"\xdc\x05", B)),
    ("fsub", FLD_A + _m(b"\xdc\x25", B)),
    ("fmul", FLD_A + _m(b"\xdc\x0d", B)),
    ("fdiv", FLD_A + _m(b"\xdc\x35", B)),
    ("fsqrt", FLD_A + b"\xd9\xfa"),
    ("fsin", FLD_A + b"\xd9\xfe"),
    ("fcos", FLD_A + b"\xd9\xff"),
    ("fpatan", FLD_B + FLD_A + b"\xd9\xf3"),
    ("fyl2x", FLD_B + FLD_A + b"\xd9\xf1"),
    ("f2xm1", FLD_A + b"\xd9\xf0"),
    ("chain", FLD_A + _m(b"\xdc\x0d", B) + _m(b"\xdc\x05", C)),
    ("fprem", FLD_B + FLD_A + b"\xd9\xf8"),
    ("fscale", FLD_A + FLD_B + b"\xd9\xfd"),
    ("frndint", FLD_A + b"\xd9\xfc"),
]

FLAG_OPS = [
    ("fcom", FLD_A + _m(b"\xdc\x15", B)),
    ("fucompp", FLD_B + FLD_A + b"\xda\xe9"),
    ("ftst", FLD_A + b"\xd9\xe4"),
    ("fxam", FLD_A + b"\xd9\xe5"),
    ("fcompp", FLD_B + FLD_A + b"\xde\xd9"),
]

#: Operations whose values agree with silicon. The oracle premise holds here.
#: Bit-exact over 4088 operand triples including denormals, infinities and
#: NaNs — no near-misses, no tolerance.
TRUSTED = {"fadd", "fsub", "fmul", "fdiv", "fsqrt", "chain", "frndint"}

#: Exact for every finite operand, but does not reproduce silicon's NaN
#: *payload* (1 case in 4088: silicon 7fffde1b…, Unicorn 7fff9e1b…, differing
#: in the quiet bit). Harmless for arithmetic, and not harmless if a fixture
#: ever records a raw NaN bit pattern as an output value.
TRUSTED_EXCEPT_NAN_PAYLOAD = {"fscale"}

#: Operations that do NOT. A swept function reaching one of these is not
#: oracle-able on this backend and must be refused, not recorded.
DENYLIST = {"fsin", "fcos", "fpatan", "fyl2x", "f2xm1", "fprem"}

#: Status-word bits that decide control flow. These must be exact.
CC_MASK = (1 << 8) | (1 << 10) | (1 << 14) | 0b0011100000000000  # C0 C2 C3 TOP


def operands(n_random: int = 250) -> list[tuple[float, float, float]]:
    """Deterministic, and deliberately nasty (B2: seeded, never `random()`)."""
    hard = [
        0.0, -0.0, 1.0, -1.0, 2.0, 0.5, 0.1, 3.0, math.pi, math.e, 1 / 3,
        5e-324, 1e-308, 2.2250738585072014e-308,          # denormal, min normal
        1e308, 1.7976931348623157e308,
        float("inf"), float("-inf"), float("nan"),
        1 + 2 ** -52, 2 ** 63, 4503599627370497.0,        # rounding boundaries
    ]
    cases = [(a, b, 1.0) for a in hard for b in (1.0, 2.0, 0.1, -3.0)]
    rng = random.Random(20260807)
    for _ in range(n_random):
        def anybits() -> float:
            return struct.unpack("<d", struct.pack("<Q", rng.getrandbits(64)))[0]

        def tame() -> float:
            return rng.uniform(-1e6, 1e6) * (10 ** rng.randint(-8, 8))

        cases.append((anybits(),) * 3 if rng.random() < 0.2 else
                     (anybits(), anybits(), anybits()) if rng.random() < 0.4 else
                     (tame(), tame(), tame()))
    return cases


def native(cases, tmp_path: Path):
    exe = tmp_path / "x87ref"
    subprocess.run(["gcc", "-O0", "-o", str(exe), str(REF_SRC)], check=True)
    buf = struct.pack("<I", len(cases)) + b"".join(
        struct.pack("<ddd", *abc) for abc in cases)
    raw = subprocess.run([str(exe)], input=buf, stdout=subprocess.PIPE,
                         check=True).stdout
    nv, ns = len(VALUE_OPS), len(VALUE_OPS) + len(FLAG_OPS)
    stride = nv * 10 + ns * 2
    assert len(raw) == len(cases) * stride
    out = []
    for k in range(len(cases)):
        blk = raw[k * stride:(k + 1) * stride]
        out.append(([blk[i * 10:(i + 1) * 10] for i in range(nv)],
                    list(struct.unpack_from(f"<{ns}H", blk, nv * 10))))
    return out


def emulated(cases):
    from unicorn import Uc, UC_ARCH_X86, UC_MODE_32, UcError

    uc = Uc(UC_ARCH_X86, UC_MODE_32)
    uc.mem_map(CODE, 0x1000)
    uc.mem_map(DATA, 0x1000)

    progs, addr = [], CODE
    for _name, body in VALUE_OPS:
        code = FNINIT + body + STORE
        uc.mem_write(addr, code)
        progs.append((addr, addr + len(code), True))
        addr += len(code) + 16
    for _name, body in FLAG_OPS:
        code = FNINIT + body + STATUS
        uc.mem_write(addr, code)
        progs.append((addr, addr + len(code), False))
        addr += len(code) + 16

    out = []
    for abc in cases:
        uc.mem_write(A, struct.pack("<ddd", *abc))
        vals, sws = [], []
        for start, end, has_value in progs:
            uc.mem_write(OUT, b"\xcc" * 10)
            uc.mem_write(SW, b"\xcc\xcc")
            try:
                uc.emu_start(start, end)
                if has_value:
                    vals.append(bytes(uc.mem_read(OUT, 10)))
                sws.append(struct.unpack("<H", bytes(uc.mem_read(SW, 2)))[0])
            except UcError as e:  # pragma: no cover - a fault is a hard failure
                pytest.fail(f"emulation fault at {start:#x}: {e}")
        out.append((vals, sws))
    return out


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    cases = operands()
    tmp = tmp_path_factory.mktemp("x87")
    return cases, native(cases, tmp), emulated(cases)


def _mismatches(measured, name):
    cases, ref, emu = measured
    i = [n for n, _ in VALUE_OPS].index(name)
    return [(c, r[0][i], e[0][i]) for c, r, e in zip(cases, ref, emu)
            if r[0][i] != e[0][i]]


@needs_gcc
@pytest.mark.parametrize("name", sorted(TRUSTED))
def test_trusted_ops_are_bit_exact_against_silicon(measured, name):
    """The oracle premise, where it has to hold.

    These are the operations 3D and physics code is built from. If any of
    them drifts, every float fixture binoracle has ever emitted is suspect.
    """
    bad = _mismatches(measured, name)
    assert not bad, (
        f"{name}: {len(bad)}/{len(measured[0])} disagree with the host FPU; "
        f"first: a={bad[0][0][0]!r} b={bad[0][0][1]!r} "
        f"silicon={bad[0][1][::-1].hex()} unicorn={bad[0][2][::-1].hex()}"
    )


@needs_gcc
@pytest.mark.parametrize("name", sorted(TRUSTED_EXCEPT_NAN_PAYLOAD))
def test_nan_payload_is_the_only_divergence(measured, name):
    """Pins *why* these are not in TRUSTED, so the reason can't drift.

    A divergence on a finite operand would mean the arithmetic itself is
    wrong and the op belongs on the denylist. A divergence only when an
    operand is NaN means payload propagation differs — which matters just
    once: if a fixture ever records a raw NaN bit pattern as an output.
    """
    finite = [(c, r, e) for c, r, e in _mismatches(measured, name)
              if not any(v != v for v in c)]
    assert not finite, (
        f"{name} disagrees on a finite operand — this is not a NaN-payload "
        f"issue; move it to DENYLIST. First: a={finite[0][0][0]!r} "
        f"b={finite[0][0][1]!r} silicon={finite[0][1][::-1].hex()} "
        f"unicorn={finite[0][2][::-1].hex()}"
    )


@needs_gcc
def test_condition_codes_and_stack_top_are_exact(measured):
    """Comparisons decide control flow; a wrong C0/C2/C3 is a wrong branch.

    Checks only the branch-deciding bits. The exception flags in the same
    register (PE, C1, IE, DE, ZE) are known to disagree and are asserted
    separately below, so this cannot silently start passing for the wrong
    reason.
    """
    cases, ref, emu = measured
    base = len(VALUE_OPS)
    bad = []
    for k, (r, e) in enumerate(zip(ref, emu)):
        for i, (name, _) in enumerate(FLAG_OPS):
            rs, es = r[1][base + i], e[1][base + i]
            if (rs ^ es) & CC_MASK:
                bad.append((name, cases[k], rs, es))
    assert not bad, (
        f"{len(bad)} condition-code disagreement(s); first: {bad[0][0]} "
        f"a={bad[0][1][0]!r} b={bad[0][1][1]!r} "
        f"silicon={bad[0][2]:#06x} unicorn={bad[0][3]:#06x}"
    )


@needs_gcc
@pytest.mark.parametrize("name", sorted(DENYLIST))
def test_denylisted_ops_still_diverge(measured, name):
    """The denylist must stay justified by measurement, not folklore.

    If a future Unicorn computes one of these correctly, this fails — which
    is the point. Someone then re-runs the numbers and shortens the list,
    rather than the tool refusing functions forever for a reason nobody
    checked. (gaps.md U2 is the counter-example: a finding recorded once and
    never re-measured.)
    """
    bad = _mismatches(measured, name)
    assert bad, (
        f"{name} now agrees with silicon on every operand tried. If that "
        f"holds at f64/f32 store width too, remove it from DENYLIST and "
        f"update gaps.md U1."
    )


@needs_gcc
def test_exception_flags_are_known_unreliable(measured):
    """Documents the second-order finding, so it cannot regress unnoticed.

    Values are exact for `fadd`; the status word still disagrees, because
    Unicorn does not track the precision/inexact flags the way silicon does.
    Anything binoracle builds on the status word must read condition codes
    only.
    """
    cases, ref, emu = measured
    i = [n for n, _ in VALUE_OPS].index("fadd")
    differ = sum(1 for r, e in zip(ref, emu) if r[1][i] != e[1][i])
    assert not _mismatches(measured, "fadd"), "precondition: fadd values exact"
    assert differ, (
        "fadd status words now match everywhere — exception flags may have "
        "become reliable; re-measure and update gaps.md U1."
    )
