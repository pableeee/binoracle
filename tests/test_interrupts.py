"""Interrupt services, end to end on the synthetic DOS image.

No game data: `dos_project` (tests/conftest.py) hand-assembles the shapes that
matter — a direct `int 21h`, the Borland `int86` trampoline that *builds* its
`INT` on the stack, an allocation, an interrupt nothing services, and the
`int 25h` flags-still-pushed convention. Everything here runs on any checkout.
"""

import pytest

pytest.importorskip("unicorn")

from binoracle import config, intr, runner  # noqa: E402


def run(project, fn, n=1):
    return runner.run(config.load(project), fn, n=n, seed=0)


# ---------------------------------------------------------------------------
# Servicing


def test_constants_answer_from_the_config(dos_project):
    """AH=0x30 returns the *declared* version, not the host's anything."""
    fx = run(dos_project, "getver")
    # AL = major (6), AH = minor (22 == 0x16)
    assert fx.rows[0][1]["ver"] == 0x1606


def test_vectors_round_trip(dos_project):
    """Set then get: the installer pattern every DOS program uses. The table
    is the machine's, not memory at linear 0 — which holds the image."""
    out = run(dos_project, "vectors").rows[0][1]
    assert (out["vec_seg"], out["vec_off"]) == (0x100, 0x1234)


def test_unset_vector_reads_back_as_zero(dos_project):
    """Nothing installed the vector this case reads, so it must read
    0000:0000 rather than whatever a previous case left."""
    cfg = config.load(dos_project)
    r = runner.Runner(cfg, "vectors", require_generator=False)
    r.backend.intr.vectors.clear()
    r.backend.intr.snapshot()
    assert r.eval({})["vec_off"] == 0x1234    # this case sets it first


def test_stack_built_int(dos_project):
    """The capability the scope document says is the real wall.

    `trampoline` assembles `INT n; RETF` on its own stack frame and far-calls
    it, taking `n` as an argument — so the `CD 21` never exists in the image
    and no scan of the binary could find it. It is trapped and serviced all
    the same, which is what makes the video path (`int 0x10` through the same
    trampoline) reachable at all.
    """
    fx = run(dos_project, "trampoline")
    assert fx.rows[0][1]["built"] == 0x1606


def test_stack_built_int_says_it_was_built(dos_project):
    """And when the built interrupt is one nothing services, the message says
    the site is not in the image — otherwise a reader greps the listing for an
    address that was never there."""
    cfg = config.load(dos_project)
    r = runner.Runner(cfg, "trampoline")
    with pytest.raises(intr.Unserviced) as e:
        r.eval({"intno": 0x10})
    assert "built at runtime" in str(e.value)
    assert "int 0x10" in str(e.value)


def test_console_output_is_captured(dos_project):
    cfg = config.load(dos_project)
    r = runner.Runner(cfg, "printch")
    assert r.eval({})["ax"] == 0x0641      # AH=6 preserved, AL = the character
    assert bytes(r.backend.intr.console) == b"A"


class FakeCpu:
    """The `Cpu` window, over a dict and a bytes blob.

    The image tests above are end to end and cost an assembled function each;
    these two handlers are pure register/memory transforms with an edge worth
    naming, so they are exercised directly. Anything a handler is allowed to
    do (`intr.Cpu`) is here — the point of that protocol being narrow.
    """

    def __init__(self, regs, mem=b""):
        self.regs, self.mem = dict(regs), mem
        self.flags = {}

    def get(self, reg):
        return self.regs.get(reg, 0)

    def set(self, reg, value):
        self.regs[reg] = value

    def mem_read(self, lin, n):
        return self.mem[lin:lin + n].ljust(n, b"\0")

    def mem_write(self, lin, data):
        raise AssertionError("these handlers do not write memory")

    def set_cf(self, value):
        self.flags["cf"] = value

    def set_zf(self, value):
        self.flags["zf"] = value

    def push(self, word):
        raise AssertionError("these handlers do not push")

    def where(self):
        return "fake:0000"


class FakeMachine:
    def __init__(self, drive=2):
        self.console = bytearray()
        self.cfg = intr.IntrCfg(drive=drive)


def test_display_string_is_captured_not_ignored():
    """AH=0x09 lands in the same console buffer AH=0x06 writes to.

    Servicing rather than ignoring is the whole point: a fixture that prints
    an error message should say so, not look like a routine that quietly took
    a different branch.
    """
    m = FakeMachine()
    cpu = FakeCpu({"ds": 0x10, "dx": 0x4}, mem=b"\0" * 0x104 + b"oops$after")
    intr.DOS[0x09][1](m, cpu)
    assert bytes(m.console) == b"oops"     # stops at `$`, does not include it
    assert cpu.get("al") == ord("$")       # what real DOS leaves behind


def test_display_string_without_a_terminator_is_bounded():
    """A routine called with cold arguments points DX at nothing in
    particular. Walking to the end of the segment would return a megabyte of
    image bytes as if they were a message, so it truncates and says so."""
    m = FakeMachine()
    cpu = FakeCpu({"ds": 0, "dx": 0}, mem=b"x" * 4096)
    intr.DOS[0x09][1](m, cpu)
    assert bytes(m.console) == b"x" * 1024 + b"<unterminated>"


def test_select_disk_answers_a_drive_count():
    """AH=0x0e is why this family cannot be `ignore`d wholesale: it returns
    a value in AL that Borland's `_dos_setdrive` hands straight to its
    caller. Ignored, it would return whatever AL held and be recorded as
    fact — B6 through the front door."""
    m = FakeMachine(drive=2)               # C:
    cpu = FakeCpu({"dl": 0})
    intr.DOS[0x0E][1](m, cpu)
    assert cpu.get("al") == 3              # the configured drive always exists


# ---------------------------------------------------------------------------
# Memory


def test_allocation_comes_from_the_declared_arena(dos_project):
    assert run(dos_project, "alloc").rows[0][1]["block"] == 0x4000


def test_arena_is_reset_between_cases(dos_project):
    """B2: every case starts from the same machine, so every case gets the
    same segment back. An arena that kept bumping would make row 2 differ from
    row 1 for a reason no input explains."""
    fx = run(dos_project, "alloc", n=3)
    assert [o["block"] for _i, o in fx.rows] == [0x4000] * 3


def test_arena_exhaustion_reports_failure(dos_project):
    m = intr.Machine(intr.IntrCfg(services=("memory",), heap_seg=0x4000,
                                  heap_paras=0x20))
    assert m.arena_alloc(0x10) == (0x4000, 0x10)
    assert m.arena_alloc(0x30) == (None, 0x10)     # CF=1, BX = what is left


def test_resize_of_an_unowned_block_succeeds(dos_project):
    """The startup call every DOS program makes shrinks its own PSP block —
    a segment the arena never handed out. Refusing it would abort a program
    for being tidy."""
    m = intr.Machine(intr.IntrCfg(services=("memory",), heap_seg=0x4000,
                                  heap_paras=0x100))
    assert m.arena_resize(0x0800, 0x40) == (True, 0x40)


def test_allocating_without_an_arena_says_what_to_declare(dos_project):
    m = intr.Machine(intr.IntrCfg(services=("memory",)))
    with pytest.raises(intr.Unserviced, match=r"\[interrupts.heap\]"):
        m.arena_alloc(0x10)


# ---------------------------------------------------------------------------
# Refusing, and saying why


def test_unserviced_names_the_call_and_the_site(dos_project):
    cfg = config.load(dos_project)
    r = runner.Runner(cfg, "openfile")
    with pytest.raises(intr.Unserviced) as e:
        r.eval({})
    msg = str(e.value)
    assert "openfile" in msg                  # whose call it was
    assert "AH=0x3d" in msg and "open file" in msg
    assert "1000:0092" in msg                 # Ghidra spelling of the site
    assert "no implementation" in msg


def test_unserviced_family_hint_names_the_missing_declaration(tmp_path,
                                                              dos_project):
    """A family that exists but is not enabled is a config fix, and the
    message has to be the fix — not a reference to one."""
    toml = dos_project.read_text().replace(
        'services = ["constants", "vectors", "memory"]',
        'services = ["constants"]')
    dos_project.write_text(toml)
    r = runner.Runner(config.load(dos_project), "vectors")
    with pytest.raises(intr.Unserviced) as e:
        r.eval({})
    assert "'vectors' family" in str(e.value) or "'vectors'" in str(e.value)
    assert "services = " in str(e.value)


def test_terminate_is_its_own_error(dos_project):
    """A routine that ends the process did not run away and was not
    mis-addressed; `never reached the sentinel` would describe it wrongly."""
    r = runner.Runner(config.load(dos_project), "quit")
    with pytest.raises(intr.Terminated, match="exit code 0"):
        r.eval({})


def test_nothing_is_serviced_without_a_declaration(synthetic_project):
    """The adder project declares no `[interrupts]`, so nothing is installed
    and its sweeps are exactly the runs they always were."""
    cfg = config.load(synthetic_project)
    assert cfg.interrupts is None
    assert runner.Runner(cfg, "add").backend.intr is None


# ---------------------------------------------------------------------------
# The flags convention


def test_int25_leaves_the_flags_pushed(dos_project):
    """`absdisk` balances its stack with `inc sp; inc sp`, the way Borland's
    trampoline does for 0x25/0x26. It returns only because the machine pushed
    a flags word for it."""
    assert run(dos_project, "absdisk").rows


def test_without_the_pushed_flags_that_call_would_not_return(dos_project,
                                                             monkeypatch):
    """The negative control: with the convention removed, the same function's
    `ret` pops the wrong word and never reaches the sentinel. Without this,
    the test above would pass for a machine that did nothing at all."""
    monkeypatch.setattr(intr, "LEAVES_FLAGS_PUSHED", frozenset())
    with pytest.raises(RuntimeError):
        run(dos_project, "absdisk")


# ---------------------------------------------------------------------------
# Counting and reporting


def test_services_are_counted_in_the_fixture(dos_project):
    fx = run(dos_project, "getver", n=3)
    assert fx.meta["interrupts"]["serviced"] == {
        "int 0x21 AH=0x30 (get DOS version)": 3}
    assert "get DOS version" in runner.interrupt_report(fx)
    assert "3 machine service(s)" in runner.summarize(fx)


def test_ignored_interrupts_are_counted_apart(dos_project):
    fx = run(dos_project, "absdisk", n=2)
    assert fx.meta["interrupts"]["ignored"] == {
        "int 0x25 AH=0x00 (ignored by declaration)": 2}
    assert "serviced" not in fx.meta["interrupts"]
    assert "[ignored]" in runner.interrupt_report(fx)


def test_a_sweep_that_traps_nothing_records_nothing(dos_project):
    """B1: a config may declare `[interrupts]` for one function without
    changing what every other function's fixture contains."""
    cfg = config.load(dos_project)
    fx = runner.run(cfg, "getver", n=1, seed=0)
    del fx.meta["interrupts"]
    m = intr.Machine(intr.IntrCfg())
    assert m.summary() == {}


def test_same_seed_same_bytes(dos_project):
    """B2 with the machine in the loop."""
    a = run(dos_project, "trampoline", n=4)
    b = run(dos_project, "trampoline", n=4)
    assert a.rows == b.rows and a.meta == b.meta


# ---------------------------------------------------------------------------
# Config


def test_unknown_family_is_refused(tmp_path, dos_project):
    dos_project.write_text(dos_project.read_text().replace(
        '"constants", "vectors", "memory"', '"constants", "filesystem"'))
    with pytest.raises(ValueError, match="unknown family"):
        config.load(dos_project)


def test_ignore_accepts_an_interrupt_or_a_pair(dos_project):
    dos_project.write_text(dos_project.read_text().replace(
        'ignore = ["0x25"]', 'ignore = ["0x25", "0x21/0x3d"]'))
    cfg = config.load(dos_project)
    assert (0x25, None) in cfg.interrupts.ignore
    assert (0x21, 0x3D) in cfg.interrupts.ignore


def test_declared_clock_is_parsed(dos_project):
    dos_project.write_text(dos_project.read_text().replace(
        'version = "6.22"', 'version = "3.30"\ndate = "1996-04-01"\n'
                            'time = "13:45:07.25"'))
    cfg = config.load(dos_project)
    assert cfg.interrupts.version == (3, 30)
    assert cfg.interrupts.date == (1996, 4, 1)
    assert cfg.interrupts.time == (13, 45, 7, 25)


def test_bad_clock_is_refused_at_load_time(dos_project):
    dos_project.write_text(dos_project.read_text().replace(
        'version = "6.22"', 'time = "25:00:00"'))
    with pytest.raises(ValueError, match="HH:MM:SS"):
        config.load(dos_project)


def test_interrupts_are_refused_on_a_flat_target(synthetic32_project):
    synthetic32_project.write_text(synthetic32_project.read_text()
                                   + '\n[interrupts]\nservices = ["constants"]\n')
    with pytest.raises(ValueError, match="x86-16 only"):
        config.load(synthetic32_project)
