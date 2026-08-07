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
"""

import shutil
import sys
from pathlib import Path

import pytest

def _image() -> bytes:
    add = bytes.fromhex("A11000" "03061200" "A31400" "C3")
    div = bytes.fromhex("A11000" "31D2" "F7361200" "A31400" "C3")
    img = bytearray(0x40)
    img[0x10:0x10 + len(add)] = add
    img[0x30:0x30 + len(div)] = div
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
"""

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
