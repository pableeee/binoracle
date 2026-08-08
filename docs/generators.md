# Writing generators

A generator is a small Python module, owned by *your project* (not by
binoracle), that encodes the one thing no tool can know: **what a plausible
input state for this function looks like.** Everything mechanical — loading,
calling, reading back, fixtures, emission — is the tool's job.

The worked example throughout:
[`golden/sr2pc/generators/powertrain_step.py`](../golden/sr2pc/generators/powertrain_step.py),
the SR2 other-car powertrain controller — one of the seven functions kept in
binoracle's own frozen regression fixture (2026-08-08). The other 33
generators sr2pc's port actually uses day to day live in that project's own
repo, at `sr2pc/oracle/generators/`, not here.

## The contract

```python
def cases(rng, n):                 # REQUIRED
    """Yield n logical cases (dicts). rng is random.Random(seed)."""

def setup(mem):                    # optional
    """Write per-run constants; return data to embed in the fixture."""

def apply(mem, case):              # optional
    """Map one logical case onto declared state. Default: 1:1 pokes."""

def normalize(case):               # optional, used by shrink
    """Re-derive dependent fields after a mutation."""
```

### `cases(rng, n)` — the domain knowledge

Yields dicts of **logical** case values. Keys are fixture column labels; if
you don't write an `apply`, they must be declared state names (then each key
is poked 1:1).

Real cases are rarely uniform random. The powertrain generator derives
invariants the way the game would have:

```python
speed = rng.randint(0, 0x82)
ratio = t["ratios"][gear]
rpm   = ratio * speed                       # invariant: rpm follows gearing
band  = 2 if row[5] <= rpm else (0 if row[4] > rpm else 1)
```

Sweeping *impossible* states wastes attention on divergences that can't
occur; encode the invariants.

### `setup(mem)` — per-run constants

Runs once, before the memory snapshot, so everything it writes is part of
the pristine baseline every case is reset to. Course arrays, level data,
anything constant across the sweep:

```python
def setup(mem):
    course = gen_course()
    mem.region("course").write_words(0x372E, course["road_x"])
    return {"tables": TABLES, "course": course}
```

**Return your synthetic data.** It lands in the fixture header
(`meta.setup`), which is the cure for a real disease: the SR2 tables used to
exist as the same LCG recurrence maintained in Python *and* Rust, with a
comment begging both to stay in step. A port should read the fixture, not
re-derive.

### `apply(mem, case)` — when cases aren't 1:1 pokes

Skip it if your case keys are exactly declared state names. Write it when
the mapping has any structure, as the powertrain does:

* `"table"` is a passthrough column — it *selects* which synthetic
  powertrain gets installed, it isn't poked anywhere,
* `"band"` lands in two places (the struct field and the mirrored word
  `9704`),
* `"ticks"` becomes a tick *delta* (`a1be = ticks`, `523c = 0`).

```python
def apply(mem, case):
    t = TABLES[case["table"]]
    mem.set("powertrain.ratios", t["ratios"])       # arrays: nested or flat
    mem.set("9704", case["band"])
    mem.set("a1be", case["ticks"]); mem.set("523c", 0)
    ...
```

`apply` is the old hand-written harness's poke block, minus the call and the
read-back — those belong to the runner.

### What `mem` offers

| Call | Meaning |
|---|---|
| `mem.set(name, value)` | Typed write to a declared variable. Arrays take nested or flat lists (row-major). Values are masked to the element width. |
| `mem.set("arr[i][j]", value)` | Write one element, leaving its neighbours alone. |
| `mem.get(name)` | Typed read (sign-extended if declared `i…`). |
| `mem.region(name)` | Raw access to a `[region.*]` segment: `.write_u16(off, v)`, `.write_words(off, values)`. |

Prefer element writes when a case seeds only part of a struct. The traffic
mover installs a cut-down gearbox in four words:

```python
mem.set("powertrain.gear_count", 1)
mem.set("powertrain.ratios[1]", 1)          # DS:0xa21a
mem.set("powertrain.bands[1][5]", 30000)    # unreachable shift point
```

Writing `powertrain.bands` wholesale would replace 60 words with values the
generator invented, instead of leaving the binary's own image data in place —
a difference the function under test can absolutely notice.

No addresses. If you find yourself wanting one, declare the variable in
oracle.toml first — that's the point.

## RNG discipline (this is ABI)

Reproducibility is the product. The rules:

* The runner gives `cases()` a `random.Random(seed)` and touches it nowhere
  else.
* Cases are consumed lazily, one fully executed before the next is drawn —
  the same interleaving as a hand-written loop, so seeds transfer between
  the old scripts and binoracle.
* **`cases()` must terminate. The runner does not truncate it.** `n` is a
  request handed to the generator, not a limit the runner enforces, so an
  unbounded `while True:` topping up with random draws never returns: it
  climbs to gigabytes of RSS with no output and looks exactly like a hung
  emulator. The reason `n` is advice rather than a cap is that some
  generators rightly ignore it — `career_eligibility` yields a fixed grid of
  2,420 because the case list is a fact about the function rather than a
  draw, and an `islice(…, n)` in the runner would silently mutilate it. If
  your case space is infinite, bound it yourself: `for _ in range(n)`.
* Need randomness in `setup()` or table synthesis? Use a *fixed-seed*
  `binoracle.gen.lcg16` (or your own), never the shared rng — per-run
  constants must not shift when `n` changes.
* `--seed X -n N` twice ⇒ byte-identical fixtures. If you break this
  property, you've broken the tool's reason to exist.

### `normalize(case)` — keeping shrunk cases legal

`shrink` mutates one field at a time, which breaks any invariant `cases()`
maintained. Export `normalize` and every candidate is repaired first:

```python
def normalize(case):
    t = TABLES[case["table"] % len(TABLES)]
    gear = max(0, min(case["gear"], t["gear_count"]))
    case["gear"] = gear
    case["ratio"] = t["ratios"][gear]
    case["rpm"] = case["ratio"] * case["speed"]
    ...
    return case
```

This matters more than it looks. Without it, shrink happily proposed
`ratio = 0` for SR2's powertrain — and the DOS code *divides* by the ratio,
so the emulated CPU faulted. Shrink tolerates a faulting candidate (it is a
property of the candidate, not a finding), but a minimal case that satisfies
your invariants is a far better answer than one that merely happens to
diverge.

Rule of thumb: if `cases()` computes a field from another field, `normalize`
should compute it the same way.

## Checklist for a new function

1. RE homework: function address, calling convention, every global it reads
   or writes (in SR2 terms: its DGROUP words). You need this anyway to port
   it — and `binoracle probe <fn>` will list them for you. It takes a bare
   address too (`binoracle probe 1001:c6f6`), so this step comes *before*
   there is anything to declare; the report *is* your `[words]` table. If
   every case faults, the routine takes arguments — settle the convention
   with `binoracle abi`, add the `[fn.…]` entry with `call` and `args`, and
   probe again. Re-probe once the generator exists: anything still listed
   as "touched but NOT declared" is state your cases are leaving to chance.
2. Declare the state in `oracle.toml` (struct + words + regions), add the
   `[fn.…]` entry with `in`/`out` columns.
3. Write `cases()` with the domain invariants; add `setup`/`apply` only if
   needed.
4. `binoracle run <fn> -n 50` — expect faults and nonsense first; a fault at
   a bogus CS:IP usually means a wrong address or convention, "never reached
   the sentinel" usually means a runaway loop from garbage state.
5. Sanity-check the summary (does anything *change*? do the changed counts
   smell right?), then widen the sweep and `emit` the fixture into your
   port's tests.
6. **Run `binoracle cov <fn>`.** It names the branches your cases never
   reach. Some will be deliberate (a mode you're not porting, a teardown path
   you keep shut) — write those down in the generator's docstring. The rest
   are gaps: branches of the real binary that nothing in your fixture
   exercises, so nothing proves the port implements them. Widening a case
   generator to reach one is usually a two-line change.


## Float cases

A generator may yield floats for any variable declared `f32`/`f64`, and for
any argument declared `f32`/`f64` in `argtypes`. Two things to know.

**The RNG discipline (B2) is unchanged and matters more.** Draw floats from
the seeded `rng` only — `rng.uniform`, `rng.random` — and never from
`random` module-level functions or anything clock-derived. A float sweep is
just as reproducible as an integer one, and just as silently broken if it is
not.

**Sweep the values that break things.** Ordinary floats survive almost any
implementation. What separates a real sweep from a decorative one is
`-0.0`, denormals (`5e-324`), the smallest normal, values either side of a
rounding boundary, infinities, and — where the function can face them —
NaNs. Those are also where a port is most likely to differ, and where the
emulator itself was measured least trustworthy (docs/gaps.md U1). A
generator that only draws `rng.uniform(-1e6, 1e6)` will not find any of it.

Writing an int into a float variable converts (`1` stores `1.0`), rather than
reinterpreting the bit pattern — so a generator mixing the two produces the
number it looks like it produces.
