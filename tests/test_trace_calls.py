"""`--trace-calls` / `Unicorn16Backend.trace_calls`.

Same synthetic-binary shape as `test_backend_synthetic.py`: no copyrighted
game data needed. The scenario is deliberately the one this feature exists
for — a routine makes a far call through an indirect vector, and the callee
faults — because that is exactly the shape `travel_to_destination` and
`load_drive_assets` (sr2pc, 2026-08-08) each spent real budget on: the raw
fault message names only the CS:IP it stopped at, never which call got there.
"""

import pytest

unicorn = pytest.importorskip("unicorn")

from binoracle import abi
from binoracle.backends.unicorn16 import Unicorn16Backend
from binoracle.config import FnCfg
from binoracle.target import Layout, Target

LAYOUT = Layout(ghidra_base=0x1000, dgroup=0x100)

# CALLER, at 1000:0010 (physical 0x10):
#   push bp; mov bp,sp
#   lcall far ptr [0x0020]      -- an indirect far call through a vector word
#   pop bp; retf
CALLER = bytes.fromhex("55 89 E5 FF 1E 20 00 5D CB".replace(" ", ""))

# The far vector at physical 0x20/0x22 (off/seg) points at 0x0030:0x0000 —
# real segment 0x30, where nothing is mapped as code. Two bytes of "vector".
VECTOR_TARGET_OFF = 0x0000
VECTOR_TARGET_SEG = 0x0030

CALLER_FN = FnCfg(name="caller", gseg=0x1000, off=0x10, call="near-cdecl",
                  generator=None, in_cols=[], out=[])


@pytest.fixture
def image():
    lm = bytearray(0x40)
    lm[0x10:0x10 + len(CALLER)] = CALLER
    lm[0x20:0x22] = VECTOR_TARGET_OFF.to_bytes(2, "little")
    lm[0x22:0x24] = VECTOR_TARGET_SEG.to_bytes(2, "little")
    return bytes(lm)


def test_no_trace_by_default(image):
    """The armed-vs-not distinction: with nothing armed, a fault's message
    is exactly what it always was — no trace section, no behaviour change
    for the hundreds of existing sweeps that never ask for one."""
    backend = Unicorn16Backend(Target(image, LAYOUT), abi.make("near-cdecl"))
    with pytest.raises(RuntimeError) as exc:
        backend.call(CALLER_FN)
    assert "last" not in str(exc.value)
    assert "call/ret site" not in str(exc.value)


def test_trace_calls_captures_the_indirect_far_call_site(image):
    """Armed, the fault message names the call site — CALLER's own lcall at
    Ghidra 1000:0013 (0x10 + 3 bytes of prologue) — not just where execution
    ultimately stopped, which is the whole point. Depth=8 requested but only
    ONE entry survives: Unicorn re-fires the code hook several times for the
    single instruction that faults, and the backend dedups consecutive
    identical entries rather than let retries flood the buffer."""
    backend = Unicorn16Backend(Target(image, LAYOUT), abi.make("near-cdecl"))
    backend.trace_calls(depth=8)
    with pytest.raises(RuntimeError) as exc:
        backend.call(CALLER_FN)
    msg = str(exc.value)
    assert "1000:0013" in msg          # the lcall's own site, Ghidra spelling
    assert "call-far-ind" in msg       # classified correctly: FF /3
    assert "last 1 call/ret site" in msg
    assert backend.call_trace == [(0x0000, 0x0013, "call-far-ind")]


def test_render_call_trace_is_ghidra_spelled_and_ordered(image):
    """The backend's own accessor, independent of the exception path — an
    agent may want to inspect `backend.call_trace` directly rather than
    parse an error string."""
    backend = Unicorn16Backend(Target(image, LAYOUT), abi.make("near-cdecl"))
    backend.trace_calls(depth=8)
    with pytest.raises(RuntimeError):
        backend.call(CALLER_FN)
    assert backend.call_trace == [(0x0000, 0x0013, "call-far-ind")]
    assert backend.render_call_trace() == "    1000:0013  call-far-ind"


def test_ring_buffer_caps_at_depth():
    """A routine with more call/ret events than the requested depth keeps
    only the most recent ones — the point of a ring buffer, not a full log."""
    lm = bytearray(0x100)
    # A chain of five near calls, each returning immediately, so the ring
    # buffer sees 10 events (5 calls + 5 rets) before the final `retf` at the
    # very end sends the caller to the sentinel and the call succeeds — no
    # fault needed here, this test reads the buffer directly after a clean
    # return.
    off = 0x10
    callees = []
    for i in range(5):
        callee_off = 0x40 + i * 4
        callees.append(callee_off)
        lm[callee_off:callee_off + 1] = b"\xC3"          # ret (near)
    code = bytearray()
    code += b"\x55\x89\xE5"                               # push bp; mov bp,sp
    for callee_off in callees:
        code += b"\xE8" + (callee_off - (off + len(code) + 3)).to_bytes(
            2, "little", signed=True)                     # call rel16
    code += b"\x5D\xCB"                                    # pop bp; retf
    lm[off:off + len(code)] = bytes(code)

    fn = FnCfg(name="chain", gseg=0x1000, off=off, call="far-cdecl",
              generator=None, in_cols=[], out=[])
    backend = Unicorn16Backend(Target(bytes(lm), LAYOUT), abi.make("far-cdecl"))
    backend.trace_calls(depth=3)
    backend.call(fn)
    # 10 real events (5 calls + 5 rets), then the trailing `retf` — 11 total,
    # no duplicates in a clean run (checked separately) — depth=3 keeps only
    # the final three: the last call, its ret, and the caller's own retf.
    assert backend.call_trace == [
        (0x0000, 0x001F, "call-near-imm"),
        (0x0000, 0x0050, "ret"),
        (0x0000, 0x0023, "retf"),
    ]
