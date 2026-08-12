"""Interrupt services — the machine's side of a call, declared.

A swept function runs alone. It has no DOS, no BIOS and no interrupt vector
table, so a routine that asks the machine for something dies at the `INT`
instruction with a fault whose address says nothing (`docs/gaps.md` G6). This
module is the answer to those questions, and only to the ones a config
explicitly declares.

**It is not one interrupt, and "int 0x21 stub" is the wrong name for it.**
Measured on SR2 (`sr2pc/docs/tier-d-scope.md`, 2026-08-10): the trampoline
every C-level DOS call goes through — Borland's `int86`/`intr` — takes the
interrupt number as a *runtime parameter* and assembles the instruction on
its own stack frame:

    mov byte ptr [bp - 0xa], 0xcd    ; opcode INT
    mov ax, word ptr [bp + 6]        ; <- the interrupt number, an ARGUMENT
    mov byte ptr [bp - 9], al
    mov byte ptr [bp - 8], 0xcb      ; RETF, so the built stub returns
    lea ax, [bp - 0xa]
    lcall [bp - 0xe]                 ; far-call into the stack

So the capability is really two: *trap an `INT n` for arbitrary n, wherever
the instruction physically lives*, and *answer the specific `(interrupt, AH)`
pairs the target issues*. A stub with only the second leaves every routine
that reaches DOS through the trampoline exactly where it was — which on SR2
is all of them, video included, since the same trampoline carries `int 0x10`.

The first capability costs nothing here: Unicorn's `UC_HOOK_INTR` traps on
the executed instruction, not on an address, so the stack-built stub is
trapped the same way an `INT` in the image is (verified in
`tests/test_interrupts.py::test_stack_built_int`, which assembles the
trampoline above). The second is this module's tables, and they stop where
measurement stopped: constants, vectors and a memory arena are implemented;
DOS file I/O is not, and asks rather than guessing.

Three rules the implementation is built around:

* **Nothing is serviced unless it is declared.** An undeclared interrupt
  raises `Unserviced` naming the interrupt, `AH`, the site and the family it
  belongs to. It never returns a plausible zero — that is B6's silent-garbage
  trap wearing a different hat.
* **Every answer is a constant from the config, never the host.** `AH=0x2c`
  reads the declared clock, not `time.time()`. A fixture whose rows depend on
  when the sweep ran is not reproducible, and B2 makes reproducibility ABI.
* **Everything serviced is counted and printed.** `run` and `emit` report the
  histogram; `[interrupts] ignore` entries are counted separately, because
  "answered by declaration" and "deliberately did nothing" are different
  claims about a fixture (B8).
"""

from __future__ import annotations

import datetime
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Protocol


class Unserviced(RuntimeError):
    """An interrupt reached the machine and nothing declared answers it."""


class Terminated(RuntimeError):
    """The function asked DOS to end the program (int 0x21 AH=0x00/0x4c).

    Its own type rather than a fault: a routine that terminates the process
    mid-sweep did not run away and was not mis-addressed. It did exactly what
    it was written to do, and the sweep is asking it the wrong question.
    """


# ---------------------------------------------------------------------------
# Configuration


#: Interrupts whose real handler returns with the flags still on the caller's
#: stack (`retf 2`-style, not `iret`). Borland's trampoline knows it and emits
#: `inc sp; inc sp` after the built `INT` for exactly these two — so a stub
#: that pushes nothing leaves SP two bytes high, the `retf` pops the wrong
#: word, and the call dies somewhere unrelated to the cause. Measured on SR2
#: at `44b0:17d0`, which writes `0x44 0x44 0xcb`.
LEAVES_FLAGS_PUSHED = frozenset({0x25, 0x26})


@dataclass(frozen=True)
class IntrCfg:
    """`[interrupts]` — see docs/config-reference.md.

    Every field that an answer is built from is here, and every default is a
    constant: a service that consulted the host clock, the host filesystem or
    the host's free memory would make two runs of the same seed disagree.
    """
    services: tuple[str, ...] = ()
    #: `(interrupt, ah)` pairs performing no action; `ah is None` means the
    #: whole interrupt.
    ignore: tuple[tuple[int, int | None], ...] = ()
    version: tuple[int, int] = (6, 22)             # AH=0x30
    date: tuple[int, int, int] = (1994, 1, 1)      # AH=0x2a
    time: tuple[int, int, int, int] = (12, 0, 0, 0)  # AH=0x2c
    drive: int = 2                                 # AH=0x19, 0 = A:
    heap_seg: int | None = None                    # AH=0x48/0x49/0x4a arena
    heap_paras: int = 0

    # A bare `[interrupts]` with no services at all is legitimate and does
    # something: the hook is installed, so an interrupt raises `Unserviced` —
    # which names the site and the DOS call — instead of faulting at whatever
    # address the CPU wandered to. `Config.interrupts` is None when the
    # section is absent, and nothing is installed then.


# ---------------------------------------------------------------------------
# What a handler is allowed to touch


class Cpu(Protocol):
    """The register/memory window a handler gets. Deliberately narrow: a
    handler may read and write registers, read and write memory, set the two
    flags DOS answers in, and push a word. It cannot start emulation, install
    hooks or move the instruction pointer — servicing an interrupt is not a
    place to redirect control flow."""

    def get(self, reg: str) -> int: ...
    def set(self, reg: str, value: int) -> None: ...
    def mem_read(self, lin: int, n: int) -> bytes: ...
    def mem_write(self, lin: int, data: bytes) -> None: ...
    def set_cf(self, value: bool) -> None: ...
    def set_zf(self, value: bool) -> None: ...
    def push(self, word: int) -> None: ...
    #: Human-readable site of the trapped instruction, including whether it
    #: was in the image or built at runtime.
    def where(self) -> str: ...


Handler = Callable[["Machine", Cpu], None]


# ---------------------------------------------------------------------------
# int 0x21 — DOS


def _terminate(m: "Machine", cpu: Cpu) -> None:
    code = cpu.get("al") if cpu.get("ah") == 0x4C else 0
    raise Terminated(
        f"the function called DOS terminate (int 0x21 AH={cpu.get('ah'):#04x}, "
        f"exit code {code}) at {cpu.where()}. A routine that ends the process "
        f"cannot return to the sentinel, so there is nothing to record — this "
        f"is an error path of the routine, or the sweep is calling an entry "
        f"point rather than a function.")


def _console_io(m: "Machine", cpu: Cpu) -> None:
    """AH=0x06, direct console I/O. DL=0xFF reads, anything else writes."""
    dl = cpu.get("dl")
    if dl == 0xFF:
        # No key is ever ready: a sweep has no keyboard, and inventing input
        # would be inventing the case. ZF=1, AL=0 is what DOS reports.
        cpu.set("al", 0)
        cpu.set_zf(True)
        return
    m.console.append(dl)
    cpu.set("al", dl)
    cpu.set_zf(False)


def _display_string(m: "Machine", cpu: Cpu) -> None:
    """AH=0x09 — write the `$`-terminated string at DS:DX to stdout.

    Serviced rather than ignored, and the difference is the point. `ignore`
    would make the call vanish; this records what was printed in the same
    console buffer AH=0x06 writes to, so a fixture that prints an error
    message says so instead of looking like a routine that took a different
    branch. It is also the honest reading of the call: it has no result the
    caller reads back beyond AL, which real DOS sets to `$`.

    Bounded at 1 KB. A missing terminator in a routine called with cold
    arguments would otherwise walk the whole segment and return a megabyte of
    whatever the image holds — the string is diagnostic, not data, so a
    truncation marker is worth more here than either a fault or the walk.
    """
    lin = (cpu.get("ds") << 4) + cpu.get("dx")
    blob = cpu.mem_read(lin, 1024)
    end = blob.find(b"$")
    m.console.extend(blob[:end] if end >= 0 else blob + b"<unterminated>")
    cpu.set("al", ord("$"))


def _stdin_status(m: "Machine", cpu: Cpu) -> None:
    """AH=0x0b — AL=0xFF if a character is waiting, 0x00 if not. Always 0x00,
    for the same reason AH=0x06's read half returns nothing."""
    cpu.set("al", 0x00)


def _select_disk(m: "Machine", cpu: Cpu) -> None:
    """AH=0x0e — set the default drive to DL, and answer with how many
    logical drives exist.

    The set half is a no-op: nothing in this machine reads a default drive,
    because the filesystem calls that would are deliberately unimplemented.
    The answer half is why this cannot be `ignore`d — DOS returns the drive
    count in AL, and Borland's `_dos_setdrive` hands it straight back to its
    caller. An ignored call would return whatever AL happened to hold and the
    sweep would record it as fact.

    The count is `drive + 1`, so the configured drive is always a drive that
    exists. Declaring a separate count would be a second number to keep
    consistent with the first, and nothing has been observed reading it for
    anything but a bounds check.
    """
    cpu.set("al", m.cfg.drive + 1)


def _current_drive(m: "Machine", cpu: Cpu) -> None:
    cpu.set("al", m.cfg.drive)


def _get_date(m: "Machine", cpu: Cpu) -> None:
    y, mo, d = m.cfg.date
    # DOS numbers the week from Sunday; datetime numbers it from Monday.
    dow = (datetime.date(y, mo, d).weekday() + 1) % 7
    cpu.set("cx", y)
    cpu.set("dh", mo)
    cpu.set("dl", d)
    cpu.set("al", dow)


def _get_time(m: "Machine", cpu: Cpu) -> None:
    h, mi, s, cs = m.cfg.time
    cpu.set("ch", h)
    cpu.set("cl", mi)
    cpu.set("dh", s)
    cpu.set("dl", cs)


def _get_version(m: "Machine", cpu: Cpu) -> None:
    major, minor = m.cfg.version
    cpu.set("al", major)
    cpu.set("ah", minor)
    cpu.set("bx", 0xFF00)   # BH = OEM (0xFF, generic), BL:CX = serial number
    cpu.set("cx", 0)


def _set_vector(m: "Machine", cpu: Cpu) -> None:
    """AH=0x25 — DS:DX becomes the handler for interrupt AL.

    The table is a Python dict, not memory at linear 0: binoracle maps the
    load module *at* linear 0 (architecture.md), so the real IVT's address
    range holds the target's own bytes and writing vectors there would
    corrupt the image. Nothing fires out of this table — a sweep has no
    asynchronous anything — so set/get is the whole contract, which is
    precisely what an installer routine needs.
    """
    m.vectors[cpu.get("al")] = (cpu.get("ds"), cpu.get("dx"))


def _get_vector(m: "Machine", cpu: Cpu) -> None:
    """AH=0x35 — ES:BX = the handler for interrupt AL.

    Unset vectors read back as 0000:0000, which is what the save/restore pair
    every installer writes needs: the value it stores is the value it will
    put back, whatever it is.
    """
    seg, off = m.vectors.get(cpu.get("al"), (0, 0))
    cpu.set("es", seg)
    cpu.set("bx", off)


def _alloc(m: "Machine", cpu: Cpu) -> None:
    """AH=0x48 — allocate BX paragraphs, AX = segment."""
    want = cpu.get("bx")
    seg, avail = m.arena_alloc(want)
    if seg is None:
        cpu.set_cf(True)
        cpu.set("ax", 0x08)     # insufficient memory
        cpu.set("bx", avail)    # largest block available, as DOS reports it
        return
    cpu.set("ax", seg)


def _free(m: "Machine", cpu: Cpu) -> None:
    """AH=0x49 — free the block at ES.

    A bump arena does not reuse the space; a program that frees at exit is
    unaffected, and one that allocates in a loop will hit the arena's end and
    be told so rather than silently succeeding forever.
    """
    if not m.arena_free(cpu.get("es")):
        cpu.set_cf(True)
        cpu.set("ax", 0x09)     # invalid memory block address


def _resize(m: "Machine", cpu: Cpu) -> None:
    """AH=0x4a — resize the block at ES to BX paragraphs.

    The startup "shrink my own image and release the rest" call is this one,
    and it is the reason the family is here at all: it happens before
    anything interesting and fails the whole run if it is not answered.
    """
    seg, want = cpu.get("es"), cpu.get("bx")
    ok, avail = m.arena_resize(seg, want)
    if not ok:
        cpu.set_cf(True)
        cpu.set("ax", 0x08)
        cpu.set("bx", avail)


# int 0x33 — mouse driver
#
# Only AH=0x00, and only the honest answer: **no driver installed**. A DOS box
# with no mouse driver loaded is a real machine, and reporting one is not a
# fiction the way inventing a cursor position would be. AX=0 is the documented
# "not installed" reply and BX is left alone, because a driver that is not
# there reports no button count either.
#
# Why not `ignore = [0x33]`: measured on sr2pc's `garage_screen_entry`, 2026-08-12.
# Ignoring the call clears the Unserviced error and then hangs the routine in a
# runaway loop, because the caller reads AX for a presence flag and gets
# whatever happened to be in the register. Ignoring makes the machine
# incoherent; answering "no mouse" makes it a machine that existed.
def _mouse_reset(m: "Machine", cpu: Cpu) -> None:
    cpu.set("ax", 0)


#: `AH -> (family, handler, name)` for int 0x21. The families are the ones
#: `[interrupts] services` names; an AH in no family is unimplemented and says
#: so by name when it is reached.
DOS: dict[int, tuple[str, Handler, str]] = {
    0x00: ("constants", _terminate, "terminate"),
    0x06: ("constants", _console_io, "direct console I/O"),
    0x09: ("constants", _display_string, "display string"),
    0x0B: ("constants", _stdin_status, "check stdin status"),
    0x0E: ("constants", _select_disk, "select disk"),
    0x19: ("constants", _current_drive, "current drive"),
    0x2A: ("constants", _get_date, "get date"),
    0x2C: ("constants", _get_time, "get time"),
    0x30: ("constants", _get_version, "get DOS version"),
    0x4C: ("constants", _terminate, "terminate with exit code"),
    0x25: ("vectors", _set_vector, "set interrupt vector"),
    0x35: ("vectors", _get_vector, "get interrupt vector"),
    0x48: ("memory", _alloc, "allocate memory"),
    0x49: ("memory", _free, "free memory"),
    0x4A: ("memory", _resize, "resize memory block"),
}

#: The family names `[interrupts] services` accepts, derived from the table
#: above rather than repeated: a hand-maintained second list is a list that
#: eventually disagrees, and the config validates against this one.
#: `(int, AH) -> (family, handler, name)` for everything that is not int 0x21.
#: Kept separate because `DOS` is indexed by AH alone and widening it would make
#: every lookup carry an interrupt number it does not need.
OTHER: dict[tuple[int, int], tuple[str, Handler, str]] = {
    (0x33, 0x00): ("mouse", _mouse_reset, "mouse reset (reports not installed)"),
}

SERVICES = tuple(dict.fromkeys(
    [family for family, _fn, _name in DOS.values()]
    + [family for family, _fn, _name in OTHER.values()]))

#: Named only so an unserviced call can say what it *is* before saying it is
#: not implemented. Nothing dispatches on this table — knowing that `AH=0x3d`
#: opens a file is not the same as being able to open one, and pretending
#: otherwise is how a fixture ends up describing a machine that never existed.
DOS_UNIMPLEMENTED = {
    0x3C: "create file", 0x3D: "open file", 0x3E: "close file",
    0x3F: "read from handle", 0x40: "write to handle", 0x41: "unlink",
    0x42: "lseek", 0x43: "file attributes", 0x44: "ioctl",
    0x47: "get current directory", 0x4B: "exec", 0x4E: "find first",
    0x4F: "find next", 0x56: "rename", 0x5B: "create new file",
}

#: What an interrupt number is, for error messages only.
INTERRUPTS = {
    0x10: "BIOS video", 0x11: "BIOS equipment list", 0x12: "BIOS memory size",
    0x13: "BIOS disk", 0x14: "BIOS serial", 0x16: "BIOS keyboard",
    0x17: "BIOS printer", 0x1A: "BIOS clock", 0x20: "DOS terminate",
    0x21: "DOS", 0x25: "DOS absolute disk read",
    0x26: "DOS absolute disk write", 0x27: "DOS terminate and stay resident",
    0x31: "DPMI", 0x33: "mouse", 0x67: "EMS",
}


# ---------------------------------------------------------------------------


class Machine:
    """The declared services, their state, and the histogram of what was used.

    One per backend. Its state is snapshot/restored alongside emulator memory
    so a vector installed by one case is not visible to the next — the same
    per-case isolation `Backend.reset()` gives DGROUP, for the same reason
    (B2: rows of a sweep have to be comparable).
    """

    def __init__(self, cfg: IntrCfg) -> None:
        self.cfg = cfg
        self.handlers: dict[tuple[int, int], tuple[Handler, str]] = {}
        for ah, (family, fn, name) in DOS.items():
            if family in cfg.services:
                self.handlers[(0x21, ah)] = (fn, name)
        for key, (family, fn, name) in OTHER.items():
            if family in cfg.services:
                self.handlers[key] = (fn, name)
        self.ignore = set(cfg.ignore)
        self.serviced: Counter[str] = Counter()
        self.ignored: Counter[str] = Counter()
        self.vectors: dict[int, tuple[int, int]] = {}
        self.console = bytearray()
        self.arena_next = cfg.heap_seg or 0
        self.blocks: dict[int, int] = {}
        self._saved: tuple | None = None

    # ---- per-case state ----------------------------------------------------

    def snapshot(self) -> None:
        self._saved = (dict(self.vectors), bytes(self.console),
                       self.arena_next, dict(self.blocks))

    def reset(self) -> None:
        if self._saved is None:
            self.snapshot()
            return
        vectors, console, arena_next, blocks = self._saved
        self.vectors = dict(vectors)
        self.console = bytearray(console)
        self.arena_next = arena_next
        self.blocks = dict(blocks)

    # ---- the memory arena --------------------------------------------------

    @property
    def _arena_end(self) -> int:
        return (self.cfg.heap_seg or 0) + self.cfg.heap_paras

    def arena_alloc(self, paras: int) -> tuple[int | None, int]:
        """`(segment, largest_available)`; segment is None when it does not
        fit. Paragraph-granular bump allocation — the behaviour `WALLS.md` #1
        already hand-seeds per fixture, moved into the backend where every
        function gets it."""
        if self.cfg.heap_seg is None:
            raise Unserviced(
                "int 0x21 AH=0x48 (allocate memory) is serviced, but "
                "[interrupts.heap] declares no arena for it to allocate from. "
                "Add `seg` and `paras` — the answer has to be a region of "
                "emulated memory nothing else uses, and only the config knows "
                "where that is.")
        free = self._arena_end - self.arena_next
        if paras > free:
            return None, max(free, 0)
        seg = self.arena_next
        self.arena_next += paras
        self.blocks[seg] = paras
        return seg, free - paras

    def arena_free(self, seg: int) -> bool:
        return self.blocks.pop(seg, None) is not None

    def arena_resize(self, seg: int, paras: int) -> tuple[bool, int]:
        """`(ok, largest_available_for_this_block)`.

        A block may grow into whatever follows it and is still free — for the
        last block that is the rest of the arena, for any other it is the
        start of the next one. Shrinking always succeeds and, for the last
        block, gives the space back.
        """
        if seg not in self.blocks:
            # A block this arena never handed out — in practice the program's
            # own PSP, resized at startup to release the memory above the
            # image. There is nothing here to move or to reserve, so it
            # succeeds and records nothing; refusing it would abort a program
            # for being tidy.
            return True, paras
        later = [s for s in self.blocks if s > seg]
        limit = min(later) if later else self._arena_end
        avail = max(limit - seg, 0)
        if paras > avail:
            return False, avail
        self.blocks[seg] = paras
        if not later:
            self.arena_next = seg + paras
        return True, avail

    # ---- dispatch ----------------------------------------------------------

    def dispatch(self, intno: int, cpu: Cpu) -> None:
        """Service one trapped `INT n`, or raise.

        Called from the backend's interrupt hook with the instruction already
        retired: the handler's job is to leave registers, flags and memory as
        the real service would have, and execution resumes at the next
        instruction.
        """
        ah = cpu.get("ah")
        entry = self.handlers.get((intno, ah))
        if entry is not None:
            fn, name = entry
            cpu.set_cf(False)       # DOS reports success by clearing carry
            fn(self, cpu)
            self.serviced[self._label(intno, ah, name)] += 1
        elif (intno, ah) in self.ignore or (intno, None) in self.ignore:
            cpu.set_cf(False)
            self.ignored[self._label(intno, ah, "ignored by declaration")] += 1
        else:
            raise Unserviced(self._explain(intno, ah, cpu))
        if intno in LEAVES_FLAGS_PUSHED:
            cpu.push(cpu.get("flags"))

    @staticmethod
    def _label(intno: int, ah: int, name: str) -> str:
        return f"int {intno:#04x} AH={ah:#04x} ({name})"

    def _explain(self, intno: int, ah: int, cpu: Cpu) -> str:
        """Why nothing answered, and what would.

        The predecessor's failure here was a fault at a constant address that
        said nothing at all (`docs/gaps.md` G6, architecture.md's fault
        section). Every fact needed to decide what to do next goes in the
        message: which service, where it was issued, and whether the gap is a
        missing declaration or a missing implementation.
        """
        entry = DOS.get(ah) if intno == 0x21 else None
        what = (f"DOS {entry[2]}" if entry is not None else
                f"DOS {DOS_UNIMPLEMENTED[ah]}"
                if intno == 0x21 and ah in DOS_UNIMPLEMENTED
                else INTERRUPTS.get(intno, "unknown interrupt"))
        head = f"unserviced int {intno:#04x} AH={ah:#04x} ({what}) at {cpu.where()}"
        if intno != 0x21:
            return (f"{head}\n"
                    f"  binoracle services int 0x21 only. Declare "
                    f"`ignore = [\"{intno:#04x}\"]` in [interrupts] if this "
                    f"call has no result the routine reads — and read the "
                    f"warning about `ignore` in docs/config-reference.md "
                    f"before you do.")
        if entry is not None:
            family = entry[0]
            return (f"{head}\n"
                    f"  it is in the {family!r} family, which this config does "
                    f"not enable. Add it: [interrupts] services = "
                    f"[{', '.join(repr(s) for s in (*self.cfg.services, family))}]")
        if ah in DOS_UNIMPLEMENTED:
            return (f"{head}\n"
                    f"  binoracle has no implementation of it. The DOS "
                    f"filesystem calls are deliberately absent — see "
                    f"docs/interrupts.md for what would be involved and why "
                    f"the decision is a measurement, not a preference.")
        return (f"{head}\n"
                f"  this DOS function is neither implemented nor recognised. "
                f"If the routine needs it, it belongs in binoracle/intr.py; "
                f"if AH is simply not what the call site set, the call may be "
                f"reaching this interrupt through a path the sweep did not "
                f"intend (try --trace-calls).")

    # ---- reporting ---------------------------------------------------------

    def summary(self) -> dict:
        """What the fixture header records. Empty when nothing was trapped, so
        a config that declares `[interrupts]` and never reaches one produces
        the same bytes it always did (B1)."""
        out: dict = {}
        if self.serviced:
            out["serviced"] = dict(sorted(self.serviced.items()))
        if self.ignored:
            out["ignored"] = dict(sorted(self.ignored.items()))
        if self.console:
            # The one service whose effect no `out` column can name: bytes the
            # routine printed. Recorded as a count rather than dropped, so a
            # fixture cannot quietly omit that the function talked.
            out["console_bytes"] = len(self.console)
        return out
