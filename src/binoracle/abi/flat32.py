"""32-bit flat calling conventions: cdecl and Watcom register-calling.

Both share everything except where arguments go, so they share a base class
and differ in one method. The sentinel-return trick is simpler than in 16-bit
land: there is one address space, so we push a return address into a mapped
page nothing ever executes and stop there.

Watcom's register convention (`__watcall`, the default for `wcc386` without
`-3s`) passes the first four integer arguments in EAX, EDX, EBX, ECX and the
rest on the stack. Which one a given binary uses is a *fact about the binary*
and must be determined, not declared — see gaps.md U3: putting arguments
where the callee does not look produces a clean run and a plausible wrong
number, and every B6 check passes. `probe --abi` is the intended way to
settle it.

Registers are zeroed before every call. Not tidiness: with a register
convention, any register the ABI does not write is *live input*, so leaving
the previous case's values there makes results depend on case ordering —
which breaks B2 (same seed and n must give the same bytes). Same reasoning
zeroes the FPU. See gaps.md U5.
"""

from __future__ import annotations

import struct
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import FnCfg
    from ..backends.unicorn32 import Unicorn32Backend

FNINIT = b"\xdb\xe3"


class Flat32Abi:
    """Shared machinery; subclasses only place arguments."""

    name = "flat32"

    def place_args(self, uc, args: tuple[int, ...], push) -> None:
        raise NotImplementedError

    def call(self, backend: "Unicorn32Backend", fn: "FnCfg",
             args: tuple[int, ...] = ()) -> int:
        from unicorn import UcError
        from unicorn.x86_const import (
            UC_X86_REG_EAX, UC_X86_REG_EBP, UC_X86_REG_EBX, UC_X86_REG_ECX,
            UC_X86_REG_EDI, UC_X86_REG_EDX, UC_X86_REG_EIP, UC_X86_REG_ESI,
            UC_X86_REG_ESP, UC_X86_REG_EFLAGS,
        )

        target = backend.target
        uc = backend.uc
        func_lin = target.lin(fn.gseg, fn.off)
        sentinel = target.sentinel_lin

        # U5: every register the convention does not define is zeroed, so a
        # case cannot inherit its predecessor's state.
        for reg in (UC_X86_REG_EAX, UC_X86_REG_EBX, UC_X86_REG_ECX,
                    UC_X86_REG_EDX, UC_X86_REG_ESI, UC_X86_REG_EDI,
                    UC_X86_REG_EBP):
            uc.reg_write(reg, 0)
        uc.reg_write(UC_X86_REG_EFLAGS, 0x202)

        sp = target.stack_top - 0x40

        def push(value: int) -> None:
            nonlocal sp
            sp -= 4
            uc.mem_write(sp, struct.pack("<I", value & 0xFFFFFFFF))

        self.place_args(uc, args, push)
        push(sentinel)
        uc.reg_write(UC_X86_REG_ESP, sp)
        uc.reg_write(UC_X86_REG_EIP, func_lin)

        # FNINIT in the target's own address space, so the x87 stack depth
        # cannot carry over between cases (U5). Executed, not faked, because
        # Unicorn exposes no way to reset FPU state directly.
        scratch = sentinel + 0x100
        uc.mem_write(scratch, FNINIT)
        uc.emu_start(scratch, scratch + len(FNINIT))
        uc.reg_write(UC_X86_REG_ESP, sp)
        uc.reg_write(UC_X86_REG_EIP, func_lin)

        try:
            uc.emu_start(func_lin, sentinel, count=fn.max_insns)
        except UcError as e:
            eip = uc.reg_read(UC_X86_REG_EIP)
            raise RuntimeError(
                f"{fn.name}: emulation fault at {eip:#010x}: {e}") from e

        # G8 before B6: an instruction we cannot compute faithfully stops
        # emulation short, which would otherwise be reported as a runaway.
        backend.check_denylist(fn.name)

        eip = uc.reg_read(UC_X86_REG_EIP)
        if eip != sentinel:
            raise RuntimeError(
                f"{fn.name}: never reached the sentinel return (stopped at "
                f"{eip:#010x} after <= {fn.max_insns} instructions — runaway "
                f"loop, or wrong addr/convention?)")
        return uc.reg_read(UC_X86_REG_EAX)


class Cdecl32(Flat32Abi):
    """All arguments on the stack, right to left; caller cleans up."""

    name = "cdecl32"

    def place_args(self, uc, args, push) -> None:
        for a in reversed(args):
            push(a)


class Watcall32(Flat32Abi):
    """Watcom register calling: EAX, EDX, EBX, ECX, then the stack."""

    name = "watcall32"
    REGS = ("eax", "edx", "ebx", "ecx")

    def place_args(self, uc, args, push) -> None:
        from unicorn.x86_const import (
            UC_X86_REG_EAX, UC_X86_REG_EBX, UC_X86_REG_ECX, UC_X86_REG_EDX,
        )
        order = (UC_X86_REG_EAX, UC_X86_REG_EDX, UC_X86_REG_EBX,
                 UC_X86_REG_ECX)
        for a in reversed(args[len(order):]):
            push(a)
        for reg, a in zip(order, args):
            uc.reg_write(reg, a & 0xFFFFFFFF)
