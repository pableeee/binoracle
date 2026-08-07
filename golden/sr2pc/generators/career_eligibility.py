"""Case generator for `career_eligibility` (`FUN_1001_975e`).

The career gate. Four callers ask it whether the player may take a race, and
it answers with a reason code 0..6 that the caller maps to a dialog message
(`DS:0x5054`): 0 proceed, 1 abort silently, 2..6 a specific complaint.

It reads five things, and `binoracle probe 1001:975e` finds only two of them
on the image's own state — the rest sit behind branches one call cannot
reach. The full list, from the disassembly:

* the **opponent slot table**, `DS:0xab89` to `DS:0xad03` in strides of
  0x12 — 21 slots, each live unless its first byte is 0xff. If none is live
  the routine returns 0 before looking at anything else, which is the path
  the cold probe took and why it saw so little.
* `DS:0x47a0` and `DS:0x47a2` — wins in the two classes (A and B). Their
  *sum* drives the decision, and both are compared against 6 individually.
* `DS:0x47a4` — the gate flag.
* `DS:0x479c` — races entered; only ever read as `>> 1` (an *arithmetic*
  shift, so it is signed) and compared against the sum.

`DS:0x479e` (division-1 wins) and `DS:0x47a6` (career tier) are **not** read,
despite living in the same six-word block and being written by the same
book-keeping. Declaring them as inputs would be inventing a dependency.

The sweep is a grid rather than a draw. The whole decision is comparisons
against the constants 3, 6 and 7, so the interesting inputs are the integers
around them and there is no reason to sample: every combination of the two
class counts from -2 to 8 crossed with both gate states, five `races_total`
values chosen to straddle the `>> 1` comparison, and both answers to "is any
opponent live". `n` and the seed are ignored — the case list is a fact about
the function, not a draw.

Negative counts are in range on purpose: losing a scheduled race subtracts
3 and 2 from the two classes (`Ladder::apply_result`), so a player can be
put below zero, and every comparison here is signed.
"""

SLOT_BASE = 0xAB89
SLOT_STRIDE = 0x12
SLOT_END = 0xAD03
SLOTS = (SLOT_END - SLOT_BASE) // SLOT_STRIDE      # 21
BLOCK = SLOT_END - SLOT_BASE                       # bytes declared as `slots`

WINS = (-2, -1, 0, 1, 2, 3, 4, 5, 6, 7, 8)
# 0 and 7 sit either side of the `>> 1` test at the smallest live sum;
# 14/15 straddle it at the top of the ladder; 30 is past anything reachable.
RACES = (0, 7, 14, 15, 30)


def cases(rng, n):
    for live in (0, 1):
        for a in WINS:
            for b in WINS:
                for gate in (0, 1):
                    for races in RACES:
                        yield {"live": live, "a": a, "b": b,
                               "gate": gate, "races": races}


def apply(mem, case):
    # Every slot dead is 0xff in its first byte; one live slot is enough, and
    # which one cannot matter — the loop only ever sets a flag.
    block = [0xFF] * BLOCK
    if case["live"]:
        block[0] = 0x00
    mem.set("slots", block)
    mem.set("a", case["a"])
    mem.set("b", case["b"])
    mem.set("gate", case["gate"])
    mem.set("races", case["races"])
