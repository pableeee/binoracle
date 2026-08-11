"""16-bit cdecl, near and far. A direct port of sr2pc's sr2emu.py `_call`.

The sentinel-return trick
-------------------------
We cannot breakpoint "the function returned" in a segmented world without
knowing the return site, so we *choose* it:

* far call:  push a fake far return address (sentinel_seg:0000). `retf` pops
  IP then CS and lands at sentinel_seg*16, where emulation is told to stop.
  Nothing may be mapped/executed there — it is a trap, not code.
* near call: the return pops IP only, so the sentinel must be an offset inside
  the callee's own segment. We push 0xFFF0 and stop at CS:0xFFF0 — nothing
  real lives that close to the top of a code segment.

Arguments are 16-bit words pushed right-to-left (cdecl), so arg0 lands at the
lowest address ([bp+4] near, [bp+6] far, after the standard prologue).

DS = ES = DGROUP and SS comes from `Layout.stack_seg` (DGROUP by default: the
small-model near-pointer trap documented there). Globals persist between calls
within a case; the runner's snapshot/reset provides isolation *between* cases.
"""

from __future__ import annotations

import struct
from typing import TYPE_CHECKING

from ..intr import Terminated, Unserviced

if TYPE_CHECKING:
    from ..config import FnCfg
    from ..backends.unicorn16 import Unicorn16Backend


class Cdecl16:
    def call(self, backend: "Unicorn16Backend", fn: "FnCfg",
             args: tuple[int, ...] = ()) -> int:
        from unicorn import UcError
        from unicorn.x86_const import (
            UC_X86_REG_AX, UC_X86_REG_CS, UC_X86_REG_DS, UC_X86_REG_DX,
            UC_X86_REG_ES, UC_X86_REG_IP, UC_X86_REG_SP, UC_X86_REG_SS,
        )

        target = backend.target
        layout = target.layout
        uc = backend.uc

        far = fn.call == "far-cdecl"
        real_cs = target.real_seg(fn.gseg)
        func_lin = target.lin(fn.gseg, fn.off)
        sent_lin = layout.sentinel * 16 if far else real_cs * 16 + 0xFFF0
        ss = layout.stack_seg

        sp = layout.sp

        def push(word: int) -> None:
            nonlocal sp
            sp = (sp - 2) & 0xFFFF
            uc.mem_write(ss * 16 + sp, struct.pack("<H", word & 0xFFFF))

        for a in reversed(args):
            push(a)
        if far:
            push(layout.sentinel)  # retf pops IP then CS
            push(0x0000)
        else:
            push(0xFFF0)           # near return: sentinel IP in callee's CS

        uc.reg_write(UC_X86_REG_DS, layout.dgroup)
        uc.reg_write(UC_X86_REG_ES, layout.dgroup)
        uc.reg_write(UC_X86_REG_SS, ss)
        uc.reg_write(UC_X86_REG_SP, sp)
        uc.reg_write(UC_X86_REG_CS, real_cs)
        uc.reg_write(UC_X86_REG_IP, fn.off)
        try:
            uc.emu_start(func_lin, sent_lin, count=fn.max_insns)
        except (Unserviced, Terminated) as e:
            # Raised inside the interrupt hook and propagated out of
            # `emu_start`. It already says which service and where; all this
            # adds is whose call it was, and the call trace if one is armed —
            # the same treatment a fault gets, because "unserviced int 0x21
            # AH=0x3d" is only actionable once you know which of the four
            # nested calls asked for it.
            raise type(e)(f"{fn.name}: {e}{_trace_suffix(backend)}") from None
        except UcError as e:
            ip = uc.reg_read(UC_X86_REG_IP)
            cs = uc.reg_read(UC_X86_REG_CS)
            raise RuntimeError(
                f"{fn.name}: emulation fault at {cs:#06x}:{ip:#06x}: {e}"
                f"{_trace_suffix(backend)}") from e
        # emu_start also returns quietly when the instruction budget runs out.
        # A call that never came back must be an error, not garbage AX —
        # sr2emu.py silently returned AX here, a trap this port closes.
        cs = uc.reg_read(UC_X86_REG_CS)
        ip = uc.reg_read(UC_X86_REG_IP)
        if cs * 16 + ip != sent_lin:
            raise RuntimeError(
                f"{fn.name}: never reached the sentinel return "
                f"(stopped at {cs:#06x}:{ip:#06x} after <= {fn.max_insns} "
                f"instructions — runaway loop, or wrong addr/convention?)"
                f"{_trace_suffix(backend)}")
        # Stashed rather than returned: `call()`'s contract is a single int
        # (the accumulator) and every other caller relies on that. A routine
        # that hands back a far pointer in AX:DX (a `call:seg=dx,off=ax`
        # struct base — see state.py) needs DX too, but only that one path
        # does, so it reads it back off the backend rather than widening the
        # return type for everyone.
        backend.last_regs = {"ax": uc.reg_read(UC_X86_REG_AX),
                             "dx": uc.reg_read(UC_X86_REG_DX)}
        return backend.last_regs["ax"]


def _trace_suffix(backend: "Unicorn16Backend") -> str:
    """The armed `--trace-calls` ring buffer, appended to a fault message —
    empty string when nothing was armed, so a plain sweep's error looks
    exactly as it always has."""
    render = getattr(backend, "render_call_trace", None)
    if render is None:
        return ""
    trace = render()
    if not trace:
        return ""
    n = len(getattr(backend, "call_trace", ()))
    return (f"\n  last {n} call/ret site(s) before this "
           f"(oldest first, seg:off is Ghidra spelling):\n{trace}")
