"""Coverage: static CFG discovery and what the sweep actually reached.

Uses the synthetic `branchy` function from conftest, whose block structure is
known exactly, so the assertions are about real numbers rather than "it ran".
No game data needed.

    0x50  mov ax,[0x10]; cmp ax,100; jl 0x5f
    0x58  mov [0x14],1; ret            (a >= 100)
    0x5f  cmp ax,50; jl 0x6b
    0x64  mov [0x14],2; ret            (50 <= a < 100)
    0x6b  mov [0x14],3; ret            (a < 50 — the generator never gets here)
"""

import pytest

pytest.importorskip("unicorn")
pytest.importorskip("capstone")

from binoracle import config, cov
from binoracle.cli import main

ENTRY, BIG, MID_TEST, MID, TINY = 0x50, 0x58, 0x5F, 0x64, 0x6B


@pytest.fixture
def cfg(synthetic_project):
    return config.load(synthetic_project)


# --- static CFG -------------------------------------------------------------

def test_discovers_every_block(cfg):
    target = cfg.load_target()
    blocks, unresolved, disasm = cov.discover(target, cfg.fn("branchy"))

    assert sorted(blocks) == [ENTRY, BIG, MID_TEST, MID, TINY]
    assert not unresolved
    assert disasm[ENTRY].startswith("mov ax")
    assert blocks[BIG].terminator == "ret"


def test_block_extents_and_predecessors(cfg):
    target = cfg.load_target()
    blocks, _, _ = cov.discover(target, cfg.fn("branchy"))

    # entry = mov(3) + cmp(3) + jl(2)
    assert blocks[ENTRY].insns == [0x50, 0x53, 0x56]
    assert blocks[ENTRY].end == BIG
    # mov(6) + ret(1)
    assert blocks[BIG].insns == [0x58, 0x5E]

    assert [p for p, _ in blocks[BIG].preds] == [ENTRY]      # jl not taken
    assert [p for p, _ in blocks[MID_TEST].preds] == [ENTRY]  # jl taken
    assert [p for p, _ in blocks[TINY].preds] == [MID_TEST]
    assert "jl" in blocks[TINY].preds[0][1]
    assert not blocks[ENTRY].preds                            # nothing jumps to entry


def test_calls_are_not_followed(cfg):
    """`add`'s block ends at its own ret, not somewhere inside a callee."""
    target = cfg.load_target()
    blocks, unresolved, _ = cov.discover(target, cfg.fn("add"))
    assert sorted(blocks) == [0x10]
    assert blocks[0x10].terminator == "ret"
    assert not unresolved


# --- dynamic measurement ----------------------------------------------------

def test_unreached_arm_is_reported(cfg):
    result = cov.measure(cfg, "branchy", n=200, seed=1)

    assert len(result.blocks) == 5
    assert result.hit == {ENTRY, BIG, MID_TEST, MID}
    assert [b.off for b in result.missed] == [TINY]
    assert result.cases == 200


def test_report_names_the_block_and_its_guard(cfg):
    text = cov.measure(cfg, "branchy", n=200, seed=1).report()

    assert "1 block(s) never reached:" in text
    assert "1000:006b" in text                 # the unreached block…
    assert "<- 1000:005f" in text              # …and what guards it
    assert "blocks:       4/5 (80%)" in text


def test_full_coverage_says_so(cfg):
    """A generator covering both arms leaves nothing unreached."""
    gen = cfg.root / "gen_branchy.py"
    gen.write_text("def cases(rng, n):\n"
                   "    for i in range(n):\n"
                   "        yield {'a': [10, 60, 150][i % 3]}\n")
    result = cov.measure(config.load(cfg.root / "oracle.toml"), "branchy",
                         n=30, seed=1)
    assert not result.missed
    assert "Every discovered block was reached." in result.report()


def test_instruction_counts_are_consistent(cfg):
    result = cov.measure(cfg, "branchy", n=100, seed=1)
    assert result.hit_insns < result.total_insns
    # The unreached block's two instructions are exactly what is missing.
    assert result.total_insns - result.hit_insns == len(result.blocks[TINY].insns)


# --- CLI --------------------------------------------------------------------

def test_cli_cov(synthetic_project, capsys):
    assert main(["cov", "branchy", "-c", str(synthetic_project),
                 "-n", "200", "--seed", "1"]) == 0
    out = capsys.readouterr().out
    assert "branchy (FUN_1000_0050)" in out
    assert "never reached" in out


# --- jump tables (G10) ------------------------------------------------------
#
# Hand-assembled, no game data: a `cmp`/`jbe` guard, the `jmp word ptr
# cs:[bx + disp]`, and a table of word offsets, laid out in one buffer.

class _FakeTarget:
    """The three things `jump_table_targets` asks a target for."""

    class _Layout:
        flat = False           # 16-bit, so `cs_mode` picks CS_MODE_16

    def __init__(self, image, ghidra_base=0x1000):
        self.lm = image
        self.layout = self._Layout()
        self._base = ghidra_base

    def real_seg(self, gseg):
        return gseg - self._base


def _switch_image(disp: int, arms: list[int], table_at: int) -> bytes:
    """`cmp ax, n ; jbe +0 ; shl ax, 1 ; jmp word ptr cs:[bx + disp]`, table.

    The `shl` is not decoration. It is what makes `cmp ax, n` a bound on the
    *case* rather than on a byte offset into the table, and a switch that
    reaches the jump with an already-doubled index and no scaling means
    something else by the same bound — see
    `test_an_unscaled_index_halves_the_entry_count`.
    """
    buf = bytearray(0x10000)
    buf[0x00:0x07] = bytes([0x3D, len(arms) - 1, 0x00,   # cmp ax, imm16
                            0x76, 0x00,                 # jbe +0
                            0xD1, 0xE0])                # shl ax, 1
    # ff a7 <disp16>  =  jmp word ptr [bx + disp16], with a 2e (cs:) override
    buf[0x07:0x0C] = bytes([0x2E, 0xFF, 0xA7,
                            disp & 0xFF, (disp >> 8) & 0xFF])
    for i, a in enumerate(arms):
        buf[table_at + i * 2: table_at + i * 2 + 2] = a.to_bytes(2, "little")
    for a in set(arms):                       # make every arm decodable
        buf[a] = 0x90                         # nop
    return bytes(buf)


def _resolve(image, disp):
    from capstone import Cs, CS_ARCH_X86, CS_MODE_16
    md = Cs(CS_ARCH_X86, CS_MODE_16)
    md.detail = True
    target = _FakeTarget(image)
    guard = list(md.disasm(image[0:7], 0))
    jmp = list(md.disasm(image[7:0x0C], 7))[0]
    return cov.jump_table_targets(target, 0x1000, jmp, guard)


def test_negative_displacement_is_a_spelling_not_a_sign():
    """`[bx - 0x77e4]` is the table at 0x881c: 16-bit EAs wrap (G10).

    SR2 has five of these and every one was declined as "non-positive
    displacement", which cost the arms of `init_drive_bounds` among others.
    """
    arms = [0x8830, 0x8840, 0x8850]
    image = _switch_image(-0x77E4 & 0xFFFF, arms, 0x881C)
    # Capstone renders the displacement signed; the operand is the same bits.
    got, why = _resolve(image, -0x77E4)
    assert got == arms, why
    assert "3 entries at the displacement 0x881c" in why


def test_arms_far_from_the_table_are_refused():
    """Code bytes read as offsets scatter across the segment; arms do not.

    Without this the resolver accepted `1001:51dc`, whose "entries" include
    0x8b55 — the bytes `55 8b`, a `push bp ; mov bp, sp` prologue — and
    credited `commit_video_mode` with 2,227 instructions it does not have.
    """
    image = _switch_image(0x0100, [0x0120, 0x0130, 0xE58B], 0x0100)
    got, why = _resolve(image, 0x0100)
    assert got == []
    # The message names where the plausible run stops, because that number is
    # what tells a k-entry table read with too large a count apart from bytes
    # that were never a table.
    assert "entries 0..1 land near the table and 2..2 do not" in why
    assert "0xe58b" in why


def test_a_whole_table_is_refused_rather_than_the_good_part():
    """Partial trust is the failure this resolver is built to avoid."""
    image = _switch_image(0x0100, [0x0120, 0x0130, 0x0140, 0xE58B], 0x0100)
    got, _ = _resolve(image, 0x0100)
    assert got == [], "three good arms do not license a fourth"


def test_the_decode_gate_says_how_many_entries_failed_not_just_the_first():
    """One bad arm in nine and nine bad in nine are different diagnoses.

    `1001:51dc` reported only "entry 0x517a does not decode", which reads as
    "this was never a table" — and it is not: eight of its nine entries decode
    and its placement is provably right (the table runs from the jump to the
    epilogue at `0x51f4`, exactly nine words). Finding that out meant dumping
    bytes by hand. The count is the line that would have said it.
    """
    arms = [0x0120, 0x0130, 0x0140]
    image = bytearray(_switch_image(0x0100, arms, 0x0100))
    # `fe /2` is not an encoding: FE only defines /0 (inc) and /1 (dec).
    image[0x0130:0x0132] = bytes([0xFE, 0x90])
    got, why = _resolve(bytes(image), 0x0100)
    assert got == []
    assert "2 of 3 entries decode" in why
    assert "0x0130 does not" in why, "singular, and it names which one"

    image[0x0140:0x0142] = bytes([0xFE, 0x90])
    got, why = _resolve(bytes(image), 0x0100)
    assert "1 of 3 entries decode" in why
    assert "0x0130, 0x0140 do not" in why


def test_a_frame_slot_jump_is_named_as_one_not_as_a_missing_table():
    """`jmp word ptr [bp - 8]` is not a table anyone could follow.

    SR2 has three, all in `draw_line`, and they were reported as "no cs
    override — the table is not in code", which reads as a resolver gap. It
    is a category error instead: the target is whatever the caller left in a
    frame slot. G10 is about tables; this is not one, and saying so is what
    lets the gap close.
    """
    from capstone import Cs, CS_ARCH_X86, CS_MODE_16
    md = Cs(CS_ARCH_X86, CS_MODE_16)
    md.detail = True
    # ff 66 f8  =  jmp word ptr [bp - 8]
    ins = list(md.disasm(bytes([0xFF, 0x66, 0xF8]), 0))[0]
    got, why = cov.jump_table_targets(_FakeTarget(bytes(0x100)), 0x1000, ins, [])
    assert got == []
    assert "frame slot [bp-0x8]" in why
    assert "not a table" in why


def test_a_biased_table_is_placed_from_the_default_target():
    """The displacement is not always the table's base (G10).

    When a switch's lowest case is not zero the compiler folds the bias into
    the displacement, so reading `count` entries from it walks off the end of
    a table that started earlier. SR2 has two, both biased by 8: read from
    the displacement they give 9 arms then 8 words of code, and 15 then 8 —
    which is exactly the near/far split the refusals reported for months.

    The second fact needed to place them is in the guard: Borland puts the
    default arm after the table, so the `ja` target is where the table ends.
    """
    from capstone import Cs, CS_ARCH_X86, CS_MODE_16
    md = Cs(CS_ARCH_X86, CS_MODE_16)
    md.detail = True

    arms = [0x0200, 0x0210, 0x0220, 0x0230]
    table = 0x0040                      # where the table really starts
    disp = table + 2 * 2                # biased by two entries
    default = table + 2 * len(arms)     # ...so the `ja` lands here

    buf = bytearray(0x10000)
    buf[0x00:0x07] = bytes([0x3D, len(arms) - 1, 0x00,          # cmp ax, 3
                            0x77, 0x00,                         # ja +0 (patched)
                            0xD1, 0xE0])                        # shl ax, 1
    # capstone reads the branch target from the encoded rel8; place the `ja`
    # so its target is `default`.
    rel = default - 0x05
    assert 0 <= rel < 0x80
    buf[0x03:0x05] = bytes([0x77, rel])
    buf[0x07:0x0C] = bytes([0x2E, 0xFF, 0xA7, disp & 0xFF, disp >> 8])
    for i, a in enumerate(arms):
        buf[table + i * 2: table + i * 2 + 2] = a.to_bytes(2, "little")
    for a in arms:
        buf[a] = 0x90
    # Past the table is code, which is what makes reading from `disp` wrong.
    buf[default:default + 8] = bytes([0x8B, 0x1E, 0x02, 0xAA] * 2)

    image = bytes(buf)
    guard = list(md.disasm(image[0:7], 0))
    jmp = list(md.disasm(image[7:0x0C], 7))[0]
    got, why = cov.jump_table_targets(_FakeTarget(image), 0x1000, jmp, guard)

    assert got == arms, why
    assert "biased" in why and f"{default:#06x}" in why


def test_an_unscaled_index_halves_the_entry_count():
    """`cmp reg, n` bounds bytes, not cases, when nothing doubles the index.

    SR2's sound driver reaches `3c57:2bde` with an index that is already a
    multiple of two — `(byte - 0x80) >> 3` where the low nibble is known
    zero — so Borland emits no `shl` and `cmp ax, 0xc` bounds *twelve bytes*,
    seven entries. Read as thirteen the table overruns into the code at
    `0x2bf1`, which is exactly what that jump's refusal reported: "entries
    0..7 land near the table and 8..12 do not". The base was never wrong.

    Modelled here with the same layout, minus the `shl`.
    """
    from capstone import Cs, CS_ARCH_X86, CS_MODE_16
    md = Cs(CS_ARCH_X86, CS_MODE_16)
    md.detail = True

    arms = [0x0120, 0x0130, 0x0140]
    table = 0x0100
    buf = bytearray(0x10000)
    buf[0x00:0x05] = bytes([0x3D, 2 * (len(arms) - 1), 0x00,   # cmp ax, 4
                            0x76, 0x00])                        # jbe +0
    buf[0x05:0x0A] = bytes([0x2E, 0xFF, 0xA7, table & 0xFF, table >> 8])
    for i, a in enumerate(arms):
        buf[table + i * 2: table + i * 2 + 2] = a.to_bytes(2, "little")
    # Past the table is code, so a count of 5 would be refused rather than
    # silently accepted — the test would pass for the wrong reason.
    buf[table + 6: table + 14] = bytes([0x8B, 0x1E, 0x02, 0xAA] * 2)
    for a in arms:
        buf[a] = 0x90

    image = bytes(buf)
    guard = list(md.disasm(image[0:5], 0))
    jmp = list(md.disasm(image[5:0x0A], 5))[0]
    got, why = cov.jump_table_targets(_FakeTarget(image), 0x1000, jmp, guard)

    assert got == arms, why
    assert "3 entries" in why
    assert "bounds bytes, not cases" in why


def test_a_guardless_table_ends_at_the_functions_entry():
    """No `cmp` at all, and the prologue is what bounds the table.

    SR2's two `scanf`-family format parsers (`44b0:09ae`, `44b0:192c`) reach
    their dispatch through a nibble — `xlatb`, then `shr al, cl` with `cl`
    known only dynamically — so no bound is emitted. Both put their table in
    the sixteen bytes immediately *below* the entry point, and in both the
    ninth word reads `0x8b55`: the bytes of `push bp ; mov bp, sp`. The entry
    ends the table the way a `ja` default ends a biased one.

    Without this each was credited with 8 blocks and 44 instructions; the
    real figures are 141 and 410.
    """
    from capstone import Cs, CS_ARCH_X86, CS_MODE_16
    md = Cs(CS_ARCH_X86, CS_MODE_16)
    md.detail = True

    entry = 0x0110
    arms = [0x0140, 0x0150, 0x0160, 0x0170]
    table = entry - 2 * len(arms)
    buf = bytearray(0x10000)
    for i, a in enumerate(arms):
        buf[table + i * 2: table + i * 2 + 2] = a.to_bytes(2, "little")
    buf[entry:entry + 3] = bytes([0x55, 0x8B, 0xEC])          # push bp; mov bp,sp
    buf[entry + 3:entry + 8] = bytes([0x2E, 0xFF, 0xA7,
                                      table & 0xFF, table >> 8])
    for a in arms:
        buf[a] = 0x90

    image = bytes(buf)
    jmp = list(md.disasm(image[entry + 3:entry + 8], entry + 3))[0]
    target = _FakeTarget(image)

    # Without the entry there is nothing to bound it with, and the refusal
    # must stay a refusal rather than guessing a length.
    got, why = cov.jump_table_targets(target, 0x1000, jmp, [])
    assert got == [] and "no `cmp reg, imm`" in why

    got, why = cov.jump_table_targets(target, 0x1000, jmp, [], entry)
    assert got == arms, why
    assert "ends at the function's entry" in why


def test_a_guardless_table_above_the_entry_is_still_refused():
    """The rule is a layout fact, not a licence to invent a count.

    A displacement at or past the entry gives no gap to measure, so nothing
    changes for it — which is what keeps the four `jmp dx` dispatches and
    every genuine unknown reported rather than resolved.
    """
    from capstone import Cs, CS_ARCH_X86, CS_MODE_16
    md = Cs(CS_ARCH_X86, CS_MODE_16)
    md.detail = True
    buf = bytearray(0x10000)
    buf[0x00:0x05] = bytes([0x2E, 0xFF, 0xA7, 0x00, 0x02])   # table at 0x200
    for i in range(4):
        buf[0x200 + i * 2: 0x202 + i * 2] = (0x210 + i * 0x10).to_bytes(2, "little")
    jmp = list(md.disasm(bytes(buf[0:5]), 0))[0]
    got, why = cov.jump_table_targets(_FakeTarget(bytes(buf)), 0x1000, jmp, [], 0)
    assert got == []
    assert "no `cmp reg, imm`" in why


def test_an_unbiased_table_still_reads_from_the_displacement():
    """The four tables that already resolved must not move under this.

    A fix aimed at three functions that quietly re-placed the other four
    would change the call graph for reasons nothing recorded.
    """
    arms = [0x0120, 0x0130, 0x0140]
    image = _switch_image(0x0100, arms, 0x0100)
    got, why = _resolve(image, 0x0100)
    assert got == arms
    assert "at the displacement" in why
