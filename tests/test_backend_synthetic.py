"""End-to-end backend/ABI test against a hand-assembled synthetic binary.

No copyrighted game data needed: 0x40 bytes of x86-16 written by hand. Two
functions, each adding its two word arguments, storing the sum in DGROUP, and
returning it in AX — one near-cdecl, one far-cdecl, exercising both sentinel
paths of abi.cdecl16.

Layout: code at physical 0x10/0x30 (real segment 0, ghidra_base 0x1000 so the
Ghidra addresses are 1000:0010 / 1000:0030); DGROUP at real segment 0x100
(physical 0x1000), which also hosts the stack (SS == DS, sp descending from
0xff00 -> top of stack at physical 0x10f00).
"""

import pytest

unicorn = pytest.importorskip("unicorn")

from binoracle import abi
from binoracle.backends.unicorn16 import Unicorn16Backend
from binoracle.config import FnCfg
from binoracle.state import StateMap
from binoracle.target import Layout, Target

# push bp; mov bp,sp; mov ax,[bp+4]; add ax,[bp+6]; mov [0x0010],ax; pop bp; ret
NEAR_ADD = bytes.fromhex("55 89 E5 8B 46 04 03 46 06 A3 10 00 5D C3".replace(" ", ""))
# push bp; mov bp,sp; mov ax,[bp+6]; add ax,[bp+8]; mov [0x0012],ax; pop bp; retf
FAR_ADD = bytes.fromhex("55 89 E5 8B 46 06 03 46 08 A3 12 00 5D CB".replace(" ", ""))

LAYOUT = Layout(ghidra_base=0x1000, dgroup=0x100)

NEAR_FN = FnCfg(name="near_add", gseg=0x1000, off=0x10, call="near-cdecl",
                generator=None, in_cols=[], out=[])
FAR_FN = FnCfg(name="far_add", gseg=0x1000, off=0x30, call="far-cdecl",
               generator=None, in_cols=[], out=[])


@pytest.fixture
def backend():
    lm = bytearray(0x40)
    lm[0x10:0x10 + len(NEAR_ADD)] = NEAR_ADD
    lm[0x30:0x30 + len(FAR_ADD)] = FAR_ADD
    return Unicorn16Backend(Target(bytes(lm), LAYOUT), abi.make("near-cdecl"))


@pytest.fixture
def state():
    sm = StateMap()
    sm.add_word("near_sum", "ds:0x10:u16", dgroup_lin=LAYOUT.dgroup * 16)
    sm.add_word("far_sum", "ds:0x12:i16", dgroup_lin=LAYOUT.dgroup * 16)
    return sm


def test_near_call(backend, state):
    assert backend.call(NEAR_FN, (5, 7)) == 12          # AX
    assert state.read(backend, "near_sum") == 12        # DS:0x0010


def test_far_call_and_signed_view(backend, state):
    assert backend.call(FAR_FN, (0x8000, 1)) == 0x8001  # AX is raw/unsigned
    assert state.read(backend, "far_sum") == -32767     # i16 view sign-extends


def test_snapshot_reset_reverts_function_writes(backend, state):
    backend.snapshot()
    backend.call(NEAR_FN, (2, 3))
    assert state.read(backend, "near_sum") == 5
    backend.reset()
    assert state.read(backend, "near_sum") == 0


def test_call_stashes_last_regs(backend, state):
    """`call()`'s return type stays a single int (every other caller relies
    on that); DX is available afterwards as `backend.last_regs`, which a
    `call:seg=dx,off=ax` struct base (state.py) reads. Exercised on both
    conventions: DX capture is common code in Cdecl16.call, not far-only."""
    assert backend.call(NEAR_FN, (2, 3)) == 5
    assert backend.last_regs["ax"] == 5

    assert backend.call(FAR_FN, (0x8000, 1)) == 0x8001
    assert backend.last_regs["ax"] == 0x8001


def test_runaway_call_raises_instead_of_returning_garbage(backend):
    # 0x3E points at zeros — valid x86 (`add [bx+si],al`) that never returns.
    # The insn budget must surface as an error, not a silent garbage AX.
    bogus = FnCfg(name="bogus", gseg=0x1000, off=0x3E, call="near-cdecl",
                  generator=None, in_cols=[], out=[], max_insns=1000)
    with pytest.raises(RuntimeError, match="never reached the sentinel"):
        backend.call(bogus)
