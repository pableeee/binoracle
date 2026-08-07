"""Case generator for `fit_part` (`FUN_1001_715a`).

The garage's "pop the hood" fitter. Five callers. It takes two **near
pointers** on the stack — `fit_part(newPart, &slot)` — and does list surgery:

    if *slot != 0:                 # 1001:7161
        old = *slot
        old->next = spares_head    # 1001:716b, prepend to the spares list
        spares_head = old          # 1001:7170  (DS:0xaa0a)
        (*active_car) -= old->value    # 1001:717b  (DS:0xaa02 -> car, value at +0)
    *slot = newPart                # 1001:7180
    newPart->next = 0              # 1001:7184
    (*active_car) += newPart->value  # 1001:718f

A part node is `{ value: u16 @ +0, …, next: u16 @ +6 }` and a car's value is
the word at offset 0 of the car struct. The invariant the routine maintains
is that a car is worth exactly the sum of what is fitted to it.

**This is the G-struct case, and it turns out not to be blocked.** The gap
says binoracle cannot lay out a structure and pass its address. It does not
have to: in a small-model 16-bit program a near pointer *is* an integer
offset into DGROUP, so the generator lays the records out through ordinary
declared state and passes their offsets as ordinary integer arguments. What
G-struct actually blocks is the tool doing that layout *for* you — worth
having, but not a precondition for this function.

The scratch addresses are arbitrary, and that is the point: this routine
reads no fixed location except the two list heads, so it operates on
whatever it is handed. Real part nodes are heap-allocated
(`alloc_part_node`) and have no fixed address to model. The layout sits at
0xc000, above the highest global the atlas has ever observed (`ds:bc4c`) and
below the stack, so nothing it touches is aliased by anything else — and
nothing else runs during a call this short anyway.

Values run past 0x7fff on purpose. The binary's car value is a **word**, so
the arithmetic wraps at 16 bits; the port widened the field to `i32`. The
sweep covers both the realistic dollar range and the wrap, so the fixture
records what the binary does rather than what is comfortable.
"""

# Scratch layout — offsets into DGROUP, matching [struct.fit] in oracle.toml.
CAR = 0xC000        # car struct; value is the word at +0
SLOT = 0xC020       # the `&slot` argument points here
PART_OLD = 0xC030   # what is already fitted, when the slot is occupied
PART_NEW = 0xC040   # what is being fitted
PART_SPARE = 0xC050 # an existing spares-list node, when the list is non-empty

CAR_VALUES = (0, 1200, 30000, -5)
PART_VALUES = (0, 1, 250, 4000, 32000, -3)


def setup(mem):
    """Addresses the consuming test needs to read the pointer columns."""
    return {"car": CAR, "slot": SLOT, "part_old": PART_OLD,
            "part_new": PART_NEW, "part_spare": PART_SPARE}


def cases(rng, n):
    """A grid. The routine has one branch — is the slot occupied — and the
    rest is arithmetic, so the cases are that branch crossed with whether the
    spares list already has a node and with the three values involved. `n`
    and the seed are ignored."""
    for occupied in (0, 1):
        for has_spares in (0, 1):
            for car in CAR_VALUES:
                for old in PART_VALUES:
                    for new in PART_VALUES:
                        yield {"occupied": occupied, "has_spares": has_spares,
                               "car": car, "old": old, "new": new,
                               # The two call arguments. Constant, but named
                               # so the fixture says what was passed.
                               "new_part": PART_NEW, "slot_ptr": SLOT}


def apply(mem, case):
    mem.set("active_car", CAR)
    mem.set("fit.car_value", case["car"])

    mem.set("fit.slot", PART_OLD if case["occupied"] else 0)
    mem.set("fit.old_value", case["old"])
    mem.set("fit.old_next", 0)

    mem.set("fit.new_value", case["new"])
    # Deliberately non-zero: 1001:7184 must clear it, and a field that starts
    # at 0 cannot show that it did.
    mem.set("fit.new_next", 0xDEAD)

    mem.set("fit.spare_value", 77)
    mem.set("fit.spare_next", 0)
    mem.set("spares", PART_SPARE if case["has_spares"] else 0)
