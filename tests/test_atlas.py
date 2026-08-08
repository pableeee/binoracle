"""The atlas: discovery, accounting, classification and naming.

Runs against the synthetic project from conftest, whose call graph and global
usage are known exactly. No game data.

    0x10  add:    reads ds:0x10 and ds:0x12, writes ds:0x14
    0x20  caller: calls add, then returns
    0x30  div:    reads ds:0x10 and ds:0x12, writes ds:0x14
    0x50  branchy: reads ds:0x10, writes ds:0x14
"""

import pytest

pytest.importorskip("unicorn")
pytest.importorskip("capstone")

from binoracle import atlas, config
from binoracle.cli import main
from binoracle.emit import datamap

ADD, CALLER = (0, 0x10), (0, 0x20)


@pytest.fixture
def seeds_file(synthetic_project):
    """A seed document, in the format any project's notes already use."""
    p = synthetic_project.parent / "symbols.md"
    p.write_text("| `FUN_1000_0020` | `caller` | the entry we start from |\n")
    return p


@pytest.fixture
def built(synthetic_project, seeds_file):
    return atlas.build(config.load(synthetic_project), seeds_file)


# --- discovery --------------------------------------------------------------

def test_follows_calls_from_the_seed(built):
    """One seed, and the function it calls is discovered."""
    assert set(built.functions) == {CALLER, ADD}
    assert built.seeds == 1
    assert built.discovered == 1


def test_names_come_from_the_seed_document(built):
    assert built.functions[CALLER].name == "caller"
    assert built.functions[CALLER].label == "caller"
    # `add` was discovered, not seeded, so it has no curated name yet.
    assert built.functions[ADD].name == ""
    assert built.functions[ADD].label == "FUN_1000_0010"


def test_records_what_each_function_touches(built):
    add = built.functions[ADD]
    assert add.reads == {0x10, 0x12}
    assert add.writes == {0x14}
    assert built.functions[CALLER].reads == set()      # the call itself reads nothing


# --- accounting -------------------------------------------------------------

def test_claimed_bytes_and_gaps(built):
    """Byte accounting is the honest denominator: the file size is a fact."""
    assert built.image_size == 0xB0
    assert built.claimed_bytes > 0
    # `add` ends at 0x1b and `caller` starts at 0x20, so there is a gap.
    assert any(lo <= 0x1b and hi >= 0x20 for lo, hi in built.gaps)
    # Nothing seeded reaches div/branchy, so the tail is unclaimed — exactly
    # the "undiscovered code" signal the gap list exists to surface.
    assert built.claimed_bytes < built.image_size


# --- classification ---------------------------------------------------------

def test_bucket_comes_from_the_configured_segment(synthetic_project, seeds_file):
    toml = synthetic_project
    toml.write_text(toml.read_text() + '\n[map.segment.1000]\n'
                    'label = "test chunk"\nbucket = "simulation"\n')
    built = atlas.build(config.load(toml), seeds_file)
    assert {f.bucket for f in built.functions.values()} == {"simulation"}
    assert built.segment_labels[0] == "test chunk"


def test_unconfigured_segments_are_flagged_not_hidden(built):
    """A function with no recorded policy must say so, not vanish."""
    assert {f.bucket for f in built.functions.values()} == {"unclassified"}


def test_interrupts_win_over_location():
    """Behaviour beats the chunk map: a routine that calls DOS is platform
    glue wherever it lives."""
    fn = atlas.Function(seg=0, off=0, interrupts=1)
    assert atlas.classify(fn, {0: "simulation"}) == "platform"
    assert atlas.classify(atlas.Function(seg=0, off=0), {0: "simulation"}) == "simulation"


# --- variables and naming ---------------------------------------------------

def test_adjacent_slots_used_alike_become_one_run(built):
    """ds:0x10 and ds:0x12 are read by the same function and adjacent, so they
    are one two-slot array — not two unrelated variables."""
    runs = {r.start: r for r in built.runs}
    assert runs[0x10].slots == 2
    assert runs[0x10].kind == "r-"
    assert 0x12 not in runs                    # fused into the run above
    assert runs[0x14].slots == 1 and runs[0x14].kind == "-w"


def test_provisional_names_are_marked_and_describe_who_touches_it(built):
    runs = {r.start: r for r in built.runs}
    name = runs[0x10].display
    assert name.startswith("p_"), "provisional names must be recognisable"
    assert "fn1000_0010" in name or "add" in name
    assert not runs[0x10].is_named


def test_curated_names_override_provisional_ones(synthetic_project, seeds_file):
    built = atlas.build(config.load(synthetic_project), seeds_file,
                        curated={0x14: "the_answer"})
    runs = {r.start: r for r in built.runs}
    assert runs[0x14].display == "the_answer"
    assert runs[0x14].is_named


def test_a_curated_slot_is_never_fused_away(synthetic_project, seeds_file):
    """Naming ds:0x12 must split the run, or the name would address nothing."""
    built = atlas.build(config.load(synthetic_project), seeds_file,
                        curated={0x12: "second_input"})
    runs = {r.start: r for r in built.runs}
    assert runs[0x10].slots == 1
    assert runs[0x12].display == "second_input"


# --- rendering and CLI ------------------------------------------------------

def test_document_leads_with_names_and_keeps_addresses(built):
    text = datamap.render(built)
    assert "# Data map" in text
    assert "do not hand-edit" in text
    assert "| `caller` | `FUN_1000_0020` |" in text     # name first, address after
    assert "Unclaimed regions" in text
    assert "**Needs a disposition**" in text            # unclassified is visible


def test_cli_writes_the_file(synthetic_project, seeds_file, tmp_path, capsys):
    out = tmp_path / "sub" / "map.md"
    code = main(["map", "-c", str(synthetic_project),
                 "--seeds", str(seeds_file), "-o", str(out)])
    assert code == 0
    assert out.exists() and "# Data map" in out.read_text()
    assert "2 functions" in capsys.readouterr().out


def test_cli_without_seeds_explains_itself(synthetic_project, capsys):
    assert main(["map", "-c", str(synthetic_project)]) == 2
    assert "no seed source" in capsys.readouterr().err


# --- gap mining -------------------------------------------------------------

ORPHAN = (0, 0x40)


@pytest.fixture
def mining_seeds(synthetic_project):
    """Two seeds that straddle the orphan, so it falls in a gap *between*
    claimed regions rather than off the end."""
    p = synthetic_project.parent / "symbols_wide.md"
    p.write_text("`FUN_1000_0020` | `caller`\n`FUN_1000_0050` | `branchy`\n")
    return p


def test_mining_finds_a_function_nothing_calls(synthetic_project, mining_seeds):
    """The orphan is reachable by no call instruction anywhere. Following the
    call graph cannot find it; scanning unclaimed bytes for a prologue can."""
    cfg = config.load(synthetic_project)

    walked = atlas.build(cfg, mining_seeds, mine=False)
    assert ORPHAN not in walked.functions

    mined = atlas.build(cfg, mining_seeds, mine=True)
    assert ORPHAN in mined.functions
    assert mined.mined >= 1
    assert mined.claimed_bytes > walked.claimed_bytes


def test_mining_is_reported_not_silent(synthetic_project, mining_seeds):
    cfg = config.load(synthetic_project)
    built = atlas.build(cfg, mining_seeds, mine=True)
    assert "found by mining unclaimed regions" in datamap.render(built)


def test_mined_candidates_are_validated(synthetic_project, mining_seeds):
    """Every prologue-looking byte pair is a candidate, but only ones that
    decode as real code may count — inventing a function is worse than
    missing one."""
    cfg = config.load(synthetic_project)
    target = cfg.load_target()
    # A lone prologue at the very end of the image has nothing after it to
    # decode, so it must be rejected.
    assert not atlas.plausible_code(target, 0, len(target.lm) - 2, {0})
    assert atlas.plausible_code(target, 0, 0x40, {0})


# --- far calls and address canonicalisation ---------------------------------

FARCALLER, FARCALLEE = (0, 0x90), (0x0A, 0x0000)


def test_direct_far_calls_are_followed(synthetic_project, tmp_path):
    """A far call crosses segments and is spelled `seg:off` in two immediates.

    Regression: the original code matched capstone's *rendered text* against a
    colon-separated pattern, but capstone writes `0x000a, 0x0000`. Nothing
    matched, so in a large-model program — where every inter-segment call is
    a direct far call — the call graph had no cross-segment edges at all.
    """
    seeds = tmp_path / "far_seeds.md"
    seeds.write_text("`FUN_1000_0090` | `farcaller`\n")
    built = atlas.build(config.load(synthetic_project), seeds, mine=False)

    assert FARCALLEE in built.functions, "the far callee must be discovered"
    assert built.functions[FARCALLEE].callers == {FARCALLER}
    # …and the edge crosses a segment boundary, which is the whole point.
    assert FARCALLEE[0] != FARCALLER[0]


def test_far_target_read_from_operands_not_text():
    """The parse must come from capstone's structured operands."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_16
    md = Cs(CS_ARCH_X86, CS_MODE_16)
    md.detail = True
    ins = next(iter(md.disasm(bytes.fromhex("9A00000A00"), 0)))
    assert ins.mnemonic == "lcall"
    assert "," in ins.op_str and ":" not in ins.op_str   # the text trap
    assert atlas.far_target(ins) == (0x0A, 0x0000)


def test_one_spelling_per_address(synthetic_project, tmp_path):
    """The callee is reachable as 0x000a:0x0000 and as segment 0 offset 0xa0.

    Both name the same bytes, so the atlas must record one function, not two
    — otherwise every total double-counts and the code appears in two chunks.
    """
    seeds = tmp_path / "both_seeds.md"
    seeds.write_text("`FUN_1000_0090` | `farcaller`\n"
                     "`FUN_1000_00a0` | `callee_as_segment_zero`\n")
    built = atlas.build(config.load(synthetic_project), seeds, mine=False)

    linear = [k[0] * 16 + k[1] for k in built.functions]
    assert len(linear) == len(set(linear)), "an address must have one spelling"
    # The seeded spelling wins, because a project's own notation is authority.
    assert (0, 0xA0) in built.functions
    assert FARCALLEE not in built.functions
    assert built.functions[(0, 0xA0)].callers == {FARCALLER}


def test_the_work_list_covers_every_sweepable_bucket(built):
    """A ladder that counts one bucket makes work in the others invisible,
    and a progress number that cannot show progress is worse than none."""
    fns = list(built.functions.values())
    assert len(fns) >= 2, "need two functions to put in two buckets"
    fns[0].bucket = "simulation"
    for f in fns[1:]:
        f.bucket = "renderer"

    text = datamap.render(built)
    assert "## The oracle work list" in text
    header = next(l for l in text.splitlines() if l.startswith("| Rung |"))
    assert "Simulation" in header and "Renderer" in header

    # Both buckets are counted, and every function lands in exactly one column.
    rows = [l for l in text.splitlines() if l.startswith("| 0 · discovered")
            or l.startswith("| 1 · named") or l.startswith("| 2 · ported")
            or l.startswith("| 3 · oracled")]
    total = sum(int(c) for r in rows for c in r.split("|")[3:5])
    assert total == len(fns)


def test_a_bucket_with_no_functions_gets_no_column(built):
    for f in built.functions.values():
        f.bucket = "simulation"
    header = next(l for l in datamap.render(built).splitlines()
                  if l.startswith("| Rung |"))
    assert "Simulation" in header and "Renderer" not in header


def test_renderer_policy_says_its_arithmetic_is_sweepable(built):
    """The old wording ('validated by pixel comparison, not by sweeping') was
    the reason renderer work could not appear on the ladder at all."""
    for f in built.functions.values():
        f.bucket = "renderer"
    assert "arithmetic must be oracled" in datamap.render(built)


def test_a_segment_override_is_not_a_dgroup_global(built):
    """`es:[0x4e6a]` is not DGROUP's `0x4e6a`. Naming it is worse than
    missing it: the address exists in DGROUP and means something else."""
    text = datamap.render(built)
    assert "Operands under a segment override" in text
    assert "blind spot, stated rather than hidden" in text


# --- where the walk stopped (G10 / B8) --------------------------------------

def test_a_clean_walk_says_nothing_about_stopping(built):
    """No section when there is nothing to report — the absence is the signal."""
    text = datamap.render(built)
    assert "Where the walk stopped" not in text
    assert "| Indirect jumps **not** followed | 0 in 0 functions |" in text


def test_the_map_names_every_jump_it_could_not_follow(built):
    """A declined jump is a hole in every number above it, so it is listed.

    Counting them is not enough: G10 was invisible for as long as it was
    because a caller list that is short and a caller list that is complete
    render identically. The address, the instruction and the reason are what
    let a reader tell "this resolver does not handle that shape" from "this
    resolver refused something that is not a table".
    """
    built.functions[CALLER].jump_declines.append(
        (0x2A, "jmp dx", "indirect through a register, not a table"))
    text = datamap.render(built)

    assert "## Where the walk stopped" in text
    assert "1 indirect jump(s) the resolver declined" in text
    assert "| Indirect jumps **not** followed | 1 in 1 functions |" in text
    row = "| `caller` | `1000:002a` | `jmp dx` | indirect through a register"
    assert row in text, text[text.index("## Where the walk stopped"):][:600]
    assert "no direct caller found" in text


def test_followed_tables_are_listed_too(built):
    """Additions to the graph are as checkable as the omissions."""
    built.functions[CALLER].jump_tables.append((0x2A, "9 entries at 0x2702"))
    text = datamap.render(built)
    assert "| Jump tables followed | 1 |" in text
    assert "| `caller` | `1000:002a` | 9 entries at 0x2702 |" in text


# --- one byte, many spellings -----------------------------------------------

def test_a_citation_counts_whichever_way_it_spells_the_address(
        synthetic_project, seeds_file, tmp_path):
    """Real mode writes each byte many ways, and a citation is a human's text.

    `discover` canonicalises every key it makes, so the atlas holds one
    spelling per byte. The ported set does not go through that — it is
    scraped out of a project's doc comments — so comparing pairs made a
    correct citation miss. In sr2pc that silently understated four functions
    and left them on the "not ported yet" work list.

    `caller` is at 1000:0020; 1001:0010 is the same byte.
    """
    port = tmp_path / "src.rs"
    port.write_text("/// Ported from `FUN_1001_0010`, the other spelling.\n")
    toml = synthetic_project
    toml.write_text(toml.read_text() + f'\n[map]\nported = "{port}"\n')

    built = atlas.build(config.load(toml), seeds_file)

    fn = built.functions[CALLER]
    assert fn.ghidra == "FUN_1000_0020", "the atlas spells it the canonical way"
    assert fn.ported, "a citation naming the right byte is a correct citation"
    assert fn.rung == 2
    assert built.citation_aliases == [((1, 0x10), CALLER)]
    assert ("| Port citations matched under another segment spelling | 1 |"
            in datamap.render(built))


def test_an_exact_citation_is_not_reported_as_an_alias(
        synthetic_project, seeds_file, tmp_path):
    """The alias row counts drift, so the ordinary case must not inflate it."""
    port = tmp_path / "src.rs"
    port.write_text("Ported from `FUN_1000_0020`.\n")
    toml = synthetic_project
    toml.write_text(toml.read_text() + f'\n[map]\nported = "{port}"\n')

    built = atlas.build(config.load(toml), seeds_file)
    assert built.functions[CALLER].ported
    assert built.citation_aliases == []
