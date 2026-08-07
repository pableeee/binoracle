"""Case generator for `author_mode8_strip` (`FUN_1dcb_33ac`).

Mode 8 does not drive a generated course. It drives a **hand-authored
370-word flag strip** at course offset `0x4e62`, written from constants with
no RNG at all, plus its reversal at `0x628e` — the return leg is the same
strip walked backwards. `mode8_pass_setup` (`FUN_1dcb_11fc`) seeds the
cursor `DS:0x9a44` at `0x4e62 + seg*2` and `approach_painter`
(`FUN_1dcb_905c`) reads slice `k` at `cursor - 2k`, so every roadside object
mode 8 ever draws comes out of these 740 words.

The function takes no arguments and reads no state: its output is a
*constant*, and the sweep is one case. That is the whole point of oracling
it — the port re-derives those constants by hand in
`cruise/course/templates.rs::strip` and `cruise/aqueduct/paint.rs::strip_flags`,
two independent transcriptions of the same machine code, and nothing checked
either against the machine code until now.

Ported from sr2pc/tools/oracle/check_approach_strip.py. Two differences,
both simplifications:

* The old script pointed `DS:0x870e` / `0x8710` — the far course segment the
  routine loads into `ES` — at DGROUP so its `sr2emu` could read the writes
  back. That rewiring is unnecessary here: the image already holds the real
  segment `0x3726` in both words, which is exactly `[region.course]`, so the
  routine writes where it really writes and the strip is read from there.
* The reversal check is no longer an assert in a script. `strip` and
  `strip_rev` are both declared outputs, so the fixture carries both and the
  consuming test compares them.
"""

STRIP = 0x4E62
STRIP_REV = 0x628E
STRIP_LEN = 0x172


def setup(mem):
    """Zero the strip bank, as the real segment is before the course runs.

    `FUN_1dcb_33ac` builds the strip with `OR` as much as with `MOV`, so what
    it produces depends on what was there. In the game the bank is
    zero-initialised and `course_detail_pass` (`FUN_1dcb_24d8`) calls this
    first thing, before anything else has touched it.
    """
    course = mem.region("course")
    words = (STRIP_REV + STRIP_LEN * 2 - STRIP) // 2
    course.write_words(STRIP, [0] * words)
    return {"strip_len": STRIP_LEN}


def cases(rng, n):
    """One case. The routine has no inputs, so a sweep of it is a sweep of
    one point — `n` and the seed are ignored (B2 holds trivially)."""
    yield {}


def apply(mem, case):
    """Nothing to install: the baseline snapshot is the input."""
