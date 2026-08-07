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
    assert built.image_size == 0x80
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
