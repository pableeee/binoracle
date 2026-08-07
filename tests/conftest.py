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
    img = bytearray(0x90)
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
