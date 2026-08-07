"""Shared fixtures.

`synthetic_project` materializes a complete, self-contained binoracle project
in a tmp dir: a hand-assembled 16-bit "binary", an oracle.toml describing it,
and a generator. It lets diff/shrink be tested end-to-end — real emulation,
real subprocess shim — with no game data and nothing to skip.

The binary holds two functions, both reading and writing DGROUP:

    0x10  add:  mov ax, [0x0010]     ; a          A1 10 00
                add ax, [0x0012]     ; + b        03 06 12 00
                mov [0x0014], ax     ; -> sum     A3 14 00
                ret                              C3

    0x30  div:  mov ax, [0x0010]     ; a          A1 10 00
                xor dx, dx                        31 D2
                div word [0x0012]    ; / b        F7 36 12 00
                mov [0x0014], ax     ; -> sum     A3 14 00
                ret                              C3

`div` exists so tests can reach a state the *oracle itself* refuses: shrinking
b to zero faults the emulated CPU, exactly as SR2's powertrain does when its
gear ratio is shrunk away.

    0x50  branchy:  mov ax, [0x0010]        ; a           A1 10 00
                    cmp ax, 100                           3D 64 00
                    jl  .small                            7C 06
                    mov word [0x0014], 1    ; big         C7 06 14 00 01 00
                    ret                                   C3
          .small:   cmp ax, 50                            3D 32 00
                    jl  .tiny                             7C 06
                    mov word [0x0014], 2    ; medium      C7 06 14 00 02 00
                    ret                                   C3
          .tiny:    mov word [0x0014], 3    ; unreachable if a >= 50
                                                          C7 06 14 00 03 00
                    ret                                   C3

`orphan` at 0x40 opens with the standard function prologue and is called
by nothing, so it is invisible to call-graph discovery and findable only by
mining unclaimed regions.

`farcaller` at 0x90 far-calls `farcallee` at linear 0xa0, spelled
`0x000a:0x0000` — the same bytes are also reachable as segment 0 offset
0xa0, which is what makes address canonicalisation testable.
`argsum` at 0x74 takes two call arguments; `branchy` has four blocks with a known shape, so coverage can be asserted
exactly: a generator that only produces `a >= 50` must leave the `.tiny`
block unreached, and `cov` must name it and its guarding branch.
"""

import shutil
import sys
from pathlib import Path

import pytest

def _image() -> bytes:
    add = bytes.fromhex("A11000" "03061200" "A31400" "C3")
    div = bytes.fromhex("A11000" "31D2" "F7361200" "A31400" "C3")
    branchy = bytes.fromhex(
        "A11000"            # 0x50  mov ax, [0x10]
        "3D6400"            # 0x53  cmp ax, 100
        "7C07"              # 0x56  jl 0x5f          (0x58 + 7)
        "C70614000100"      # 0x58  mov word [0x14], 1
        "C3"                # 0x5e  ret
        "3D3200"            # 0x5f  cmp ax, 50
        "7C07"              # 0x62  jl 0x6b          (0x64 + 7)
        "C70614000200"      # 0x64  mov word [0x14], 2
        "C3"                # 0x6a  ret
        "C70614000300"      # 0x6b  mov word [0x14], 3
        "C3"                # 0x71  ret
    )
    # 0x20  caller: call add (relative: 0x23 + 0xffed == 0x10); ret
    # Exists so the atlas's call-graph walk has an edge to follow.
    caller = bytes.fromhex("E8EDFF" "C3")
    # 0x40  orphan: push bp; mov bp,sp; pop bp; ret — a textbook prologue,
    # called by nothing. Only gap mining can find it.
    orphan = bytes.fromhex("558BEC" "5D" "C3")
    # 0x74  argsum: push bp; mov bp,sp; ax=[bp+4]+[bp+6]; [0x14]=ax; pop bp; ret
    # Takes its inputs as call arguments rather than from globals — the shape
    # most real routines have.
    argsum = bytes.fromhex("55" "8BEC" "8B4604" "034606" "A31400" "5D" "C3")
    # 0x90  farcaller: lcall 0x000a:0x0000 (linear 0xa0); ret
    # 0xa0  farcallee: push bp; mov bp,sp; pop bp; retf
    # A *far* call — the shape every inter-segment call takes in a
    # large-model DOS program, and the one the atlas once could not follow.
    farcaller = bytes.fromhex("9A" "0000" "0A00" "C3")
    farcallee = bytes.fromhex("55" "8BEC" "5D" "CB")
    img = bytearray(0xB0)
    img[0x90:0x90 + len(farcaller)] = farcaller
    img[0xa0:0xa0 + len(farcallee)] = farcallee
    img[0x74:0x74 + len(argsum)] = argsum
    img[0x40:0x40 + len(orphan)] = orphan
    img[0x10:0x10 + len(add)] = add
    img[0x20:0x20 + len(caller)] = caller
    img[0x30:0x30 + len(div)] = div
    img[0x50:0x50 + len(branchy)] = branchy
    return bytes(img)


ADDER = _image()

ORACLE_TOML = """
[target]
image = "adder.bin"
loader = "flat"
arch = "x86-16"

[target.layout]
ghidra_base = 0x1000
dgroup = 0x100

[words]
a = "ds:0x10:u16"
b = "ds:0x12:u16"
sum = "ds:0x14:i16"
spare = "ds:0x16:u16"      # declared but touched by nothing — for probe tests

# Same address as [fn.add], but with no generator: probe must still run it.
[fn.add_nogen]
addr = "1000:0010"
call = "near-cdecl"
out = ["sum"]

[fn.add]
addr = "1000:0010"
call = "near-cdecl"
generator = "gen_add.py"
in = ["a", "b"]
out = ["sum"]

[fn.add.emit]
rust_const = "ADD_VECTORS"
rust_elem = "i16"

[fn.div]
addr = "1000:0030"
call = "near-cdecl"
generator = "gen_div.py"
in = ["a", "b"]
out = ["sum"]

[fn.argsum]
addr = "1000:0074"
call = "near-cdecl"
generator = "gen_argsum.py"
args = ["x", "y"]
in = ["x", "y"]
out = ["sum", "ax"]

[fn.branchy]
addr = "1000:0050"
call = "near-cdecl"
generator = "gen_branchy.py"
in = ["a"]
out = ["sum"]
"""

GEN_ARGSUM = '''
"""Generator whose inputs are call arguments, not globals."""

def cases(rng, n):
    for _ in range(n):
        yield {"x": rng.randint(0, 100), "y": rng.randint(0, 100)}
'''

GEN_BRANCHY = '''
"""Generator that never produces `a < 50`, so the third arm of `branchy` is
unreachable by construction — which is what `cov` has to notice."""

def cases(rng, n):
    for _ in range(n):
        yield {"a": rng.randint(50, 200)}
'''

GEN_DIV = '''
"""Generator for the synthetic divider. `b` is never 0 — the oracle would
fault, which is the point: shrink must not be able to reach that state and
call it a finding."""

def cases(rng, n):
    for _ in range(n):
        yield {"a": rng.randint(0, 200), "b": rng.randint(1, 5)}
'''

GEN_ADD = '''
"""Generator for the synthetic adder."""

def cases(rng, n):
    for _ in range(n):
        yield {"a": rng.randint(0, 200), "b": rng.randint(0, 50)}
'''

# Same generator, plus an invariant shrink must respect: b tracks a.
GEN_ADD_NORMALIZED = '''
"""Adder generator with a domain invariant: b is always a // 4."""

def cases(rng, n):
    for _ in range(n):
        a = rng.randint(0, 200)
        yield {"a": a, "b": a // 4}

def normalize(case):
    case["b"] = case["a"] // 4
    return case
'''


# ---------------------------------------------------------------------------
# 32-bit flat sibling. Same discipline as the 16-bit image above: hand
# assembled, no game data, every offset commented, so a contributor with no
# DOS checkout can still run the whole x86-32 path.
#
#   0x010 add32   (cdecl32)   mov eax,[esp+4]; add eax,[esp+8]; [0x208]=eax
#   0x030 watsum  (watcall32) add eax,edx; [0x208]=eax
#         -- the same computation under a different convention, so a config
#            mixing families is exercised rather than merely allowed (G3).
#   0x050 fmath   (cdecl32)   [0x208] = (int)(fa * fb)      -- trusted x87
#   0x070 ftrans  (cdecl32)   [0x208] = (int)sin(fa)        -- DENYLISTED
#   0x090 regleak (cdecl32)   [0x208]=esi; esi=0xDEADBEEF
#         -- sum must read 0 on every case; a nonzero one means the previous
#            case's registers survived into this one (U5), which under a
#            register-passing convention is live input, not untidiness.
#   0x0b0 fpu8    (cdecl32)   fld1 x8; [0x208]=(int)st0
#         -- exactly fills the 8-deep x87 stack. Fine forever if the FPU is
#            reset per call; from the second case on, the stack is already
#            occupied, the 8th push overflows and the store yields the integer
#            indefinite. The B2 violation U5 describes, made observable.

def _image32() -> bytes:
    add32 = bytes.fromhex("8B442404" "03442408" "A308020000" "C3")
    watsum = bytes.fromhex("01D0" "A308020000" "C3")
    fmath = bytes.fromhex("DD0510020000" "DC0D18020000" "DB1D08020000" "C3")
    ftrans = bytes.fromhex("DD0510020000" "D9FE" "DB1D08020000" "C3")
    regleak = bytes.fromhex("893508020000" "BEEFBEADDE" "C3")
    fpu8 = bytes.fromhex("D9E8" * 8) + bytes.fromhex("DB1D08020000" "C3")
    # fmul64 (cdecl32, ret = f64): fld qword[0x210]; fmul qword[0x218];
    #                              fstp qword[0x230]; fld qword[0x230]; ret
    # Leaves the product in ST0 *and* in memory, so the same call exercises
    # both float paths: a declared f64 return value, and f64 named state.
    fmul64 = bytes.fromhex("DD0510020000" "DC0D18020000"
                           "DD1D30020000" "DD0530020000" "C3")
    img = bytearray(0x300)
    for off, code in ((0x10, add32), (0x30, watsum), (0x50, fmath),
                      (0x70, ftrans), (0x90, regleak), (0xB0, fpu8),
                      (0xE0, fmul64)):
        img[off:off + len(code)] = code
    return bytes(img)


ADDER32 = _image32()

ORACLE32_TOML = """
[target]
image = "adder32.bin"
loader = "flat"
arch = "x86-32"

[words]
a   = "lin:0x200:u32"
b   = "lin:0x204:u32"
sum = "lin:0x208:i32"
fa  = "lin:0x210:u32"          # halves, so the pre-G4 integer path stays tested
fa_hi = "lin:0x214:u32"
fb  = "lin:0x218:u32"
fb_hi = "lin:0x21c:u32"
x   = "lin:0x210:f64"          # the same eight bytes, declared as a float
y   = "lin:0x218:f64"
prod = "lin:0x230:f64"
xs  = "lin:0x240:f32[3]"

[fn.add32]
addr = "0x10"
call = "cdecl32"
generator = "gen32_add.py"
args = ["x", "y"]
in = ["x", "y"]
out = ["sum", "ax"]

[fn.watsum]
addr = "0x30"
call = "watcall32"
generator = "gen32_add.py"
args = ["x", "y"]
in = ["x", "y"]
out = ["sum", "ax"]

[fn.fmath]
addr = "0x50"
call = "cdecl32"
generator = "gen32_float.py"
in = ["fa", "fa_hi", "fb", "fb_hi"]
out = ["sum"]

[fn.ftrans]
addr = "0x70"
call = "cdecl32"
generator = "gen32_float.py"
in = ["fa", "fa_hi", "fb", "fb_hi"]
out = ["sum"]

[fn.regleak]
addr = "0x90"
call = "cdecl32"
generator = "gen32_empty.py"
out = ["sum"]

[fn.fmul64]
addr = "0xe0"
call = "cdecl32"
ret = "f64"
generator = "gen32_f64.py"
in = ["x", "y"]
out = ["prod", "ax"]

[fn.fpu8]
addr = "0xb0"
call = "cdecl32"
generator = "gen32_empty.py"
out = ["sum"]
"""

GEN32_ADD = '''
def cases(rng, n):
    for _ in range(n):
        yield {"x": rng.randint(0, 10000), "y": rng.randint(0, 10000)}
'''

GEN32_FLOAT = '''
"""Feeds f64 operands as their two halves — state.py has no float type yet
(gaps.md G4), and inventing one here would hide that."""
import struct

def cases(rng, n):
    for _ in range(n):
        a = float(rng.randint(1, 20))
        b = float(rng.randint(1, 20))
        alo, ahi = struct.unpack("<II", struct.pack("<d", a))
        blo, bhi = struct.unpack("<II", struct.pack("<d", b))
        yield {"fa": alo, "fa_hi": ahi, "fb": blo, "fb_hi": bhi}
'''

GEN32_F64 = '''
"""Float cases, including the values that decimal round-trips lose."""
import math

HARD = [0.0, -0.0, 1.0, -1.0, 0.1, 5e-324, 1e308, math.pi, float("inf")]

def cases(rng, n):
    for i in range(n):
        if i < len(HARD):
            yield {"x": HARD[i], "y": 2.0}
        else:
            yield {"x": rng.uniform(-1e6, 1e6), "y": rng.uniform(-1e3, 1e3)}
'''

GEN32_EMPTY = '''
def cases(rng, n):
    for _ in range(n):
        yield {}
'''


@pytest.fixture
def synthetic32_project(tmp_path: Path) -> Path:
    """A ready-to-run x86-32 flat project; returns the path to oracle.toml."""
    (tmp_path / "adder32.bin").write_bytes(ADDER32)
    (tmp_path / "oracle.toml").write_text(ORACLE32_TOML)
    (tmp_path / "gen32_add.py").write_text(GEN32_ADD)
    (tmp_path / "gen32_float.py").write_text(GEN32_FLOAT)
    (tmp_path / "gen32_f64.py").write_text(GEN32_F64)
    (tmp_path / "gen32_empty.py").write_text(GEN32_EMPTY)
    return tmp_path / "oracle.toml"


@pytest.fixture
def synthetic_project(tmp_path: Path) -> Path:
    """A ready-to-run project directory; returns the path to oracle.toml."""
    (tmp_path / "adder.bin").write_bytes(ADDER)
    (tmp_path / "oracle.toml").write_text(ORACLE_TOML)
    (tmp_path / "gen_add.py").write_text(GEN_ADD)
    (tmp_path / "gen_div.py").write_text(GEN_DIV)
    (tmp_path / "gen_branchy.py").write_text(GEN_BRANCHY)
    (tmp_path / "gen_argsum.py").write_text(GEN_ARGSUM)
    return tmp_path / "oracle.toml"


@pytest.fixture
def normalized_project(synthetic_project: Path) -> Path:
    """The same project, but its generator declares `normalize`."""
    (synthetic_project.parent / "gen_add.py").write_text(GEN_ADD_NORMALIZED)
    return synthetic_project


@pytest.fixture
def shim_cmd() -> str:
    """Command prefix that runs the mock adder shim under this interpreter."""
    path = Path(__file__).resolve().parent / "shims" / "adder_shim.py"
    return f"{shutil.which(sys.executable) or sys.executable} {path}"
