"""Case generator for `approach_camera_reset` (`FUN_1dcb_0736`).

The camera reset that runs at the top of a drive leg. It has two arms, and
which one runs is decided by the cold-start gate `DS:0xb7ae`:

* **cold** (`DS:0xb7ae` set) — the path `FUN_1001_be82` takes, and the only
  way into a mode-8 destination approach. It seeds the whole camera block
  from constants and takes the live camera segment `DS:0xa55e` from the route
  start `DS:0x9ae2` that `route_pair` (`FUN_1001_bc88`) just wrote. That one
  copy is the join between the two functions and the reason both are swept
  here: an approach starts at segment 8 because `bc88` said 8 and `0736`
  copied it.
* **warm** (`DS:0xb7ae` clear) — `FUN_1001_8c68`'s restart, which switches on
  the destination `DS:0x1bc8` and either parks the camera at that
  destination's own segment or falls through leaving `DS:0xa55e` untouched.

**Why `DS:0xa55e` is seeded to 0x7fff.** It is both an input and an output.
The warm arm's fall-through writes nothing, so a sweep that started it at 0
could not tell "wrote 0" from "left alone". 0x7fff is a value no arm
produces, so a row reading back 0x7fff is a row that took the fall-through —
exactly the distinction the legacy script's `assert warm[0] == 0x7fff` was
making, now recorded in the fixture instead of asserted in a script.

**The case set is the whole domain.** Two gate states crossed with the seven
destinations the game has (`DS:0x1bc8` is 0..6 — county line, the four
destinations off it, and the two race venues), so fourteen cases is the
complete function. `n` and the seed are ignored; the grid is a fact about the
routine, not a draw.

**`DS:0x9ae2` is pinned at 8, not swept.** It is `route_pair`'s output, and
the only value it can hold on the path that reaches a mode-8 cold start is 8
(see `approach_route`). Sweeping it would be sweeping a state the caller
cannot produce, and it is covered on the other side by `route_pair`'s own
fixture.

**Deliberately not declared.** The routine also touches the road-edge pair
`DS:0x985c` / `DS:0xa7da` and `DS:0xa558` / `DS:0xb8d2`, but only as
*writes* — it stores 0x5dc and 0xce4 into them from immediates, so they are
outputs and not inputs. `DS:0xa33e` is likewise write-only, and mirrors
`DS:0xa564`; both are recorded so the fixture shows the mirroring rather than
a later reader having to assume it.
"""

# `DS:0x9ae2` on the only path into a mode-8 approach: `route_pair`'s mode-8
# arm writes 8 (and 342 into `DS:0xa2aa`).
ROUTE_START = 8

# A value no arm of the routine writes, so "unchanged" is visible in the
# fixture rather than inferred.
SENTINEL = 0x7FFF

# `DS:0x1bc8` — the seven destinations the game can be sent to.
DESTS = range(7)


def cases(rng, n):
    for cold in (1, 0):
        for dest in DESTS:
            yield {"b7ae": cold, "1bc8": dest,
                   "9ae2": ROUTE_START, "a55e": SENTINEL}
