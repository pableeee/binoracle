"""LE loader, against a hand-built Linear Executable.

Synthetic rather than a real DOS/4GW binary, because B3 forbids committing
target binaries and this has to run for a contributor with no game data. It
is built to trip each of the three things that make LE parsers subtly wrong:

* a **big-endian 24-bit page number** in a little-endian file,
* an object whose **vsize exceeds its stored pages** (a BSS tail),
* fixups whose source offset is **negative or runs past the page end**,
  because a relocation may straddle a page boundary.

Each is checked by a value that comes out wrong — not by an exception — if
the loader gets it wrong. That is the failure mode worth testing: a
misparsed LE loads, disassembles, and produces nonsense much later.
"""
from __future__ import annotations

import struct

import pytest

from binoracle.loaders import load, le

PAGE = 0x1000
LE_BASE = 0x40

OBJ1_BASE, OBJ2_BASE = 0x10000, 0x20000
OBJ2_VSIZE = 0x3000          # 0x1000 stored + 0x2000 of BSS


def _page_map_entry(page_no: int) -> bytes:
    """24-bit page number, big-endian, then a flags byte. Reading these four
    bytes as a little-endian u32 is the classic LE bug."""
    return bytes([(page_no >> 16) & 0xFF, (page_no >> 8) & 0xFF,
                  page_no & 0xFF, 0x00])


def _fixup(src_type: int, srcoff: int, objnum: int, tgtoff: int) -> bytes:
    """One record: internal target, 8-bit object number, 16-bit offset."""
    return bytes([src_type, 0x00]) + struct.pack("<h", srcoff) + \
        bytes([objnum]) + struct.pack("<H", tgtoff)


def build_le() -> bytes:
    objtab_off, pagemap_off = 0xC4, 0xF4
    fixup_pt_off, fixup_rt_off = 0x100, 0x110

    # page 1,2 -> obj1 (code); page 3 -> obj2 (data)
    records = (
        # page 1: a plain 32-bit fixup, and one that straddles into page 2
        _fixup(le.SRC_OFF32, 0x10, 2, 0x40) +
        _fixup(le.SRC_OFF32, 0xFFE, 2, 0x80) +
        # page 2: a negative source offset — the fixup begins on page 1
        _fixup(le.SRC_OFF32, -8, 1, 0x30) +
        # page 3: a 16:16 far pointer, which needs a selector no flat model
        # has. Must be counted, not applied and not dropped.
        _fixup(le.SRC_PTR1616, 0x20, 1, 0x00)
    )
    # (npages + 1) bounds into the record table: page N owns [b[N-1], b[N]).
    bounds = [0, 14, 21, 28]

    header = bytearray(0xC4)
    header[0:2] = b"LE"
    def put(off, val): struct.pack_into("<I", header, off, val)
    put(0x14, 3)                    # page count
    put(0x18, 1)                    # entry object
    put(0x1C, 0x100)                # entry offset
    put(0x28, PAGE)                 # page size
    put(0x2C, PAGE)                 # last page size (full)
    put(0x40, objtab_off)
    put(0x44, 2)                    # object count
    put(0x48, pagemap_off)
    put(0x68, fixup_pt_off)
    put(0x6C, fixup_rt_off)

    objtab = (
        struct.pack("<6I", 0x2000, OBJ1_BASE, 0x2005, 1, 2, 0) +
        struct.pack("<6I", OBJ2_VSIZE, OBJ2_BASE, 0x2003, 3, 1, 0)
    )
    pagemap = b"".join(_page_map_entry(i) for i in (1, 2, 3))
    fixup_pt = b"".join(struct.pack("<I", b) for b in bounds)

    body = bytearray(fixup_rt_off - objtab_off)
    for at, blob in ((0, objtab),
                     (pagemap_off - objtab_off, pagemap),
                     (fixup_pt_off - objtab_off, fixup_pt)):
        body[at:at + len(blob)] = blob
    assert len(body) == fixup_rt_off - objtab_off, "builder overflowed a table"

    le_section = bytes(header) + bytes(body) + records
    stub = bytearray(LE_BASE)
    stub[0:2] = b"MZ"
    struct.pack_into("<I", stub, 0x3C, LE_BASE)

    prefix = bytes(stub) + le_section
    data_pages_at = (len(prefix) + 0xF) & ~0xF
    prefix += b"\x00" * (data_pages_at - len(prefix))
    pages = bytes([0xAA]) * PAGE + bytes([0xBB]) * PAGE + bytes([0xCC]) * PAGE

    raw = bytearray(prefix + pages)
    struct.pack_into("<I", raw, LE_BASE + 0x80, data_pages_at)  # absolute
    return bytes(raw)


@pytest.fixture(scope="module")
def image():
    return le.load_image(build_le())


def test_objects_land_at_their_declared_bases(image):
    assert [(s.base, s.perms) for s in image.segments] == [
        (OBJ1_BASE, "rx"), (OBJ2_BASE, "rw")]


def test_bss_tail_is_reserved_not_truncated(image):
    """vsize > stored pages. Sizing the object by its page count loses the
    uninitialized globals, and the first write to one lands outside the
    image — much later, and looking like something else entirely."""
    data_obj = image.segments[1]
    assert len(data_obj.data) == PAGE
    assert data_obj.vsize == OBJ2_VSIZE
    assert image.end == OBJ2_BASE + OBJ2_VSIZE
    assert len(image.flatten()) == OBJ2_BASE + OBJ2_VSIZE


def test_pages_are_assembled_in_order(image):
    flat = image.flatten()
    assert flat[OBJ1_BASE + 0x800] == 0xAA          # page 1
    assert flat[OBJ1_BASE + 0x1800] == 0xBB         # page 2
    assert flat[OBJ2_BASE + 0x800] == 0xCC          # page 3


def test_internal_fixups_are_applied(image):
    flat = image.flatten()
    assert struct.unpack_from("<I", flat, OBJ1_BASE + 0x10)[0] == OBJ2_BASE + 0x40


def test_fixup_straddling_a_page_boundary(image):
    """Source offset 0xffe on a 0x1000 page: the last two bytes belong to the
    next page. Resolving against absolute addresses handles it; resolving
    per-page writes two bytes and corrupts two more."""
    flat = image.flatten()
    assert struct.unpack_from("<I", flat, OBJ1_BASE + 0xFFE)[0] == OBJ2_BASE + 0x80


def test_negative_fixup_source_offset(image):
    """A page's fixup list may describe a relocation that *starts* before it."""
    flat = image.flatten()
    assert struct.unpack_from("<I", flat, OBJ1_BASE + 0xFF8)[0] == OBJ1_BASE + 0x30


def test_unapplicable_fixups_are_counted_not_dropped(image):
    """B8: the shortfall is reported. A silently unrelocated far pointer
    surfaces as a fault at a nonsense address, with nothing to connect it to
    the loader."""
    assert image.applied == 3
    assert image.unapplied is not None
    assert sum(image.unapplied.values()) == 1
    assert "16:16" in " ".join(image.unapplied)


def test_entry_point_is_object_relative(image):
    assert image.entry == OBJ1_BASE + 0x100


def test_rejects_a_non_le_container():
    with pytest.raises(le.LEError, match="not an MZ container"):
        le.load_image(b"\x7fELF" + b"\x00" * 64)


def test_reports_lx_as_a_different_format():
    raw = bytearray(build_le())
    raw[LE_BASE:LE_BASE + 2] = b"LX"
    with pytest.raises(le.LEError, match="LX is a different format"):
        le.load_image(bytes(raw))


def test_loader_registry_dispatches_le(tmp_path):
    p = tmp_path / "prog.exe"
    p.write_bytes(build_le())
    assert load("le", p).entry == OBJ1_BASE + 0x100


# ---------------------------------------------------------------------------
# Against a real DOS/4GW binary, when one is present. Gated exactly like the
# sr2pc goldens (B3): the path comes from the environment, no game data is
# committed, and the test skips cleanly without it. A synthetic container
# proves the parser handles the format; only a real one proves it handles a
# real linker's output.

CARMA_ENV = "CARMA_ROOT"


@pytest.fixture(scope="module")
def carma():
    import os
    from pathlib import Path

    root = os.environ.get(CARMA_ENV)
    if not root:
        pytest.skip(f"set ${CARMA_ENV} to a Carmageddon CARMA/ directory")
    exe = Path(root) / "CARMA.EXE"
    if not exe.exists():
        pytest.skip(f"{exe} not found")
    return le.load_image(exe.read_bytes())


def test_real_dos4gw_binary_loads(carma):
    """Three objects, the middle one small, the last with a large BSS tail."""
    bases = [s.base for s in carma.segments]
    assert bases == [0x010000, 0x0F0000, 0x100000]
    code, data = carma.segments[0], carma.segments[2]
    assert "x" in code.perms and "w" in data.perms
    assert data.vsize > len(data.data), "BSS tail not reserved"
    assert carma.entry == 0x0BC1C0


def test_real_binary_fixups_all_applied(carma):
    """27717 applied, none unapplied, on the build measured 2026-08-07.

    The exact count is build-specific, so the assertion is the invariant:
    a statically linked DOS/4GW image has thousands of internal relocations
    and nothing this loader must refuse. A regression that silently stopped
    applying them would leave `applied` near zero.
    """
    assert carma.applied > 20_000
    assert not carma.unapplied


def test_real_binary_entry_is_the_watcom_runtime(carma):
    """The end-to-end proof that placement *and* fixups are right.

    The entry jumps over an embedded copyright banner into the C runtime
    startup, which immediately stores through absolute addresses. Those
    addresses exist only because the fixups were applied; if they were not,
    they would be small object-relative offsets pointing at nothing.
    """
    from capstone import Cs, CS_ARCH_X86, CS_MODE_32
    from capstone.x86 import X86_OP_MEM

    flat = carma.flatten()
    assert b"WATCOM C/C++32 Run-Time system" in bytes(flat[carma.entry:
                                                          carma.entry + 0x80])

    md = Cs(CS_ARCH_X86, CS_MODE_32)
    md.detail = True
    start = carma.entry + 0x78                     # past the banner
    data_seg = carma.segments[2]
    lo, hi = data_seg.base, data_seg.base + data_seg.vsize

    absolute_into_data = 0
    for insn in md.disasm(bytes(flat[start:start + 0x80]), start):
        for op in insn.operands:
            if op.type == X86_OP_MEM and op.mem.base == 0 and op.mem.index == 0:
                if lo <= op.mem.disp < hi:
                    absolute_into_data += 1
    assert absolute_into_data >= 2, (
        "no relocated absolute addresses into the data object — fixups "
        "probably were not applied")
