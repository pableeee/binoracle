"""The run loop: cases -> rows.

For one function:

    load target, build backend + state map
    import the generator module
    setup(mem)            # optional: per-run constants (tables, course, …)
    backend.snapshot()    # pristine baseline INCLUDING setup's writes
    for each case from cases(rng, n):
        backend.reset()
        apply(mem, case)  # or auto-poke every case key
        backend.call(fn)
        read cfg.out      -> out row

Ordering note for reproducibility: `cases()` is consumed lazily, one case
fully executed before the next is drawn — the same interleaving as the sr2pc
scripts it replaces, so a shared `random.Random(seed)` produces the same
sequence either way (the run itself never touches the RNG).
"""

from __future__ import annotations

import importlib.util
import random
from pathlib import Path
from typing import Any

from . import backends
from .config import Config, FnCfg
from .fixture import FORMAT_VERSION, Fixture, image_sha256
from .state import StateMap, parse_type


class RegionView:
    """Raw write access to a named segment region ([region.*] in oracle.toml)."""

    def __init__(self, backend, seg: int) -> None:
        self._backend = backend
        self._base = seg * 16

    def write_u16(self, off: int, value: int) -> None:
        self._backend.mem_write(self._base + off,
                                (value & 0xFFFF).to_bytes(2, "little"))

    def write_words(self, off: int, values) -> None:
        """Contiguous little-endian u16s starting at `off`."""
        raw = b"".join((v & 0xFFFF).to_bytes(2, "little") for v in values)
        self._backend.mem_write(self._base + off, raw)


class MemView:
    """What a generator sees: named state plus named regions. No addresses."""

    def __init__(self, backend, state: StateMap, regions: dict[str, int]) -> None:
        self._backend = backend
        self._state = state
        self._regions = regions
        # When a set, every `set()` name is recorded — `probe` uses this to
        # say which state the cases install but the function never looks at.
        self.written: set[str] | None = None

    def set(self, name: str, value) -> None:
        if self.written is not None:
            self.written.add(name)
        self._state.write(self._backend, name, value)

    def get(self, name: str):
        return self._state.read(self._backend, name)

    def region(self, name: str) -> RegionView:
        try:
            return RegionView(self._backend, self._regions[name])
        except KeyError:
            raise KeyError(f"undeclared region {name!r} "
                           f"(declare it in oracle.toml [region.{name}])") from None


def load_generator(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import generator {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "cases"):
        raise AttributeError(f"generator {path} must define cases(rng, n)")
    return mod


class Runner:
    """A loaded target ready to evaluate cases one at a time.

    `run()` uses it for sweeps; `diff`/`shrink` need it to re-evaluate
    arbitrary (including mutated) cases against the oracle.
    """

    def __init__(self, cfg: Config, fn_name: str,
                 require_generator: bool = True,
                 trace_calls: int | None = None) -> None:
        self.cfg = cfg
        self.fn = cfg.fn(fn_name)
        if self.fn.generator is None and require_generator:
            raise ValueError(f"[fn.{fn_name}] has no generator declared")

        self.target = cfg.load_target()
        self.state = cfg.state_map(self.target)
        self.backend = backends.make(cfg, self.target, self.fn)
        # Armed here, before setup()/apply() run, or a fault inside a
        # generator's own setup would report a trace missing everything that
        # led up to it.
        if trace_calls is not None:
            arm = getattr(self.backend, "trace_calls", None)
            if arm is None:
                raise ValueError(
                    f"--trace-calls needs a backend that supports it "
                    f"({type(self.backend).__name__} does not)")
            arm(depth=trace_calls)
        self.mem = MemView(self.backend, self.state, cfg.regions)
        # `probe` runs before anyone knows a function's inputs, so a generator
        # is optional there; every other command requires one.
        self.gen = load_generator(self.fn.generator) if self.fn.generator else None
        self._apply = getattr(self.gen, "apply", None)

        # Scheduled mid-call writes (G12). Resolved to linear addresses here
        # rather than in the backend, because `poke.var` is a declared name
        # and B4 says nothing below `StateMap` does address arithmetic.
        if self.fn.pokes:
            arm = getattr(self.backend, "arm_pokes", None)
            if arm is None:
                raise ValueError(
                    f"[fn.{fn_name}] declares poke(s), which this backend "
                    f"({type(self.backend).__name__}) cannot serve. Declaring "
                    f"one and having it silently not happen would produce a "
                    f"sweep that looks armed and is not.")
            resolved = []
            for pk in self.fn.pokes:
                v = self.state.var(pk.var)      # raises if undeclared
                if v.ty.dims:
                    raise ValueError(
                        f"[fn.{fn_name}] poke targets {pk.var!r}, which is an "
                        f"array; poke a scalar, or declare the element.")
                # Wrap to the declared width the way `state` does when it
                # writes: a poke into an `i16` may legitimately be negative,
                # and passing it through raw dies with a bare
                # `OverflowError: can't convert negative int to unsigned`
                # from `int.to_bytes` — an error about Python, not about the
                # config. Found by the feature's first real user.
                width = v.ty.elem_size
                resolved.append((pk.after, v.lin, width,
                                 pk.value & ((1 << (8 * width)) - 1)))
            arm(resolved)

        self.setup_data: dict[str, Any] = {}
        if self.gen is not None and hasattr(self.gen, "setup"):
            self.setup_data = self.gen.setup(self.mem) or {}
        self.backend.snapshot()
        self.evaluations = 0

        # `call:seg=..,off=..` structs this function's own `out` reads —
        # their base only exists after this case's call returns, so they are
        # resolved here in eval(), never once at construction (B4's eager
        # model doesn't fit a base that doesn't exist yet).
        self._dynamic_out = sorted({
            name.split(".", 1)[0] for name in self.fn.out
            if "." in name and name.split(".", 1)[0] in self.state.dynamic_structs
        })

    @property
    def has_generator(self) -> bool:
        return self.gen is not None

    def normalize(self, case: dict) -> dict:
        """Re-derive a generator's dependent fields, if it declares how.

        Mutating one field of a case can violate invariants the generator
        maintains (rpm = ratio * speed, and so on); a case outside the domain
        can diverge for reasons that cannot occur in the real program. A
        generator that exports `normalize` gets shrunk cases put back inside
        its domain after every mutation.
        """
        fn = getattr(self.gen, "normalize", None)
        return dict(fn(dict(case))) if fn is not None else case

    def eval(self, case: dict) -> dict:
        """Run one case against the oracle; return its `out` variables.

        Case keys named in the function's `args` are passed as *call
        arguments* rather than written to memory — many routines take their
        input on the stack, not in a global.
        """
        arg_names = self.fn.arg_names or []
        missing = [name for name in arg_names if name not in case]
        if missing:
            # Reached most often with no generator at all — `abi` and `probe`
            # both run a single empty case, which cannot satisfy a declared
            # `args`. A raw KeyError here reads as a binoracle bug; it is a
            # config that promises arguments nothing supplies.
            raise ValueError(
                f"{self.fn.name}: case supplies no value for "
                f"{', '.join(repr(m) for m in missing)}, declared in "
                f"`args`. Every name in `args` must be a key of the case — "
                + ("declare a generator that yields them."
                   if self.gen is None else
                   "check the generator's `cases()` keys."))
        args = tuple(case[name] for name in arg_names)

        self.backend.reset()
        if self._apply is not None:
            self._apply(self.mem, case)
        else:
            for name, value in case.items():
                if name not in arg_names:
                    self.mem.set(name, value)
        result = self.backend.call(self.fn, args)
        self.evaluations += 1
        if self._dynamic_out:
            self._resolve_dynamic_out()
        return {name: (self._ax(result) if name == "ax"
                       else self.state.read(self.backend, name))
                for name in self.fn.out}

    def _resolve_dynamic_out(self) -> None:
        """Bind every `call:`-based struct this case's `out` reads, from the
        registers the call that just ran left behind — before any of
        `self.fn.out` is read back."""
        last = getattr(self.backend, "last_regs", None)
        if last is None:
            raise ValueError(
                f"{self.fn.name}: out reads a call:-based struct "
                f"({', '.join(self._dynamic_out)}), which needs the backend "
                f"to expose `last_regs` after `call()` "
                f"({type(self.backend).__name__} does not).")
        for sname in self._dynamic_out:
            segreg, offreg = self.state.dynamic_structs[sname]
            for reg in (segreg, offreg):
                if reg not in last:
                    raise ValueError(
                        f"{self.fn.name}: struct {sname!r} wants register "
                        f"{reg!r}, which {type(self.backend).__name__}'s "
                        f"last_regs does not report (has: "
                        f"{', '.join(sorted(last)) or 'none'})")
            lin = last[segreg] * 16 + last[offreg]
            self.state.resolve_dynamic(sname, lin)

    def _ax(self, raw: int) -> int:
        """The accumulator, under the view `[fn.*] out` declared for it.

        The backend hands back raw register bits. Whether they mean -1 or
        65535 is a property of the routine, and until it could be declared
        every consumer re-applied the conversion by hand — the trap declared
        signedness closed for state years earlier.

        A float return is already decoded by the ABI off the x87 stack and is
        not an accumulator at all, so `ret = "f32"/"f64"` passes straight
        through — masking a Python float would be nonsense, loudly.
        """
        if self.fn.ret != "int":
            return raw
        ty = parse_type(self.fn.ax_type)
        bits = ty.elem_size * 8
        raw &= (1 << bits) - 1
        if ty.signed and raw >= 1 << (bits - 1):
            raw -= 1 << bits
        return raw

    def cases(self, n: int, seed: int):
        """The generator's cases, drawn lazily (see RNG discipline, B2).

        With no generator (probe only), yields a single empty case: the
        function runs on whatever state the binary's own image supplies.
        """
        if self.gen is None:
            return iter([{}])
        return self.gen.cases(random.Random(seed), n)


def _check_in_cols(fn, in_cols: list[str], case: dict, i: int) -> None:
    """Every `in` column must be a key of the case that row recorded.

    `in` lists the *generator's case keys* (docs/config-reference.md,
    `[fn.*]`), so a name no case carries is one of two mistakes: a typo, or a
    value the generator's `setup()` pins once and the config then lists as if
    it were swept. Neither is a column — a setup-only value reaches the port
    through the fixture's own `setup` block, which exists so the consumer does
    not re-derive it.

    Unchecked, it survives the whole sweep and surfaces from the emitter as a
    bare `KeyError: 'ad_page.ids'`, one command and several layers from the
    config line that caused it — the failure mode config-reference.md's stray-
    key refusal describes, reached by a different road. A dotted name is
    perfectly legal here when the generator yields it (`relist_saved_car_ads`
    does); what is checked is membership, never spelling.
    """
    missing = [c for c in in_cols if c not in case]
    if not missing:
        return
    keys = ", ".join(sorted(case)) or "none"
    raise ValueError(
        f"[fn.{fn.name}] in = {', '.join(repr(m) for m in missing)}: "
        f"case {i} carries no such key, so the fixture would have a column "
        f"with no values in it. `in` names the generator's case keys; this "
        f"case has: {keys}. A value pinned by `setup()` is not a column — it "
        f"travels in the fixture's `setup` block.")


def run(cfg: Config, fn_name: str, n: int, seed: int,
       trace_calls: int | None = None) -> Fixture:
    """`trace_calls`, if given, is a ring-buffer depth: on a fault, the error
    carries the last N call/ret sites executed (see `Unicorn16Backend.
    trace_calls`'s docstring for why). Armed after the backend exists and
    before `setup()` runs, so it also covers anything a generator's own
    `setup` does — armed too late has produced a misleadingly short trace
    before."""
    runner = Runner(cfg, fn_name, trace_calls=trace_calls)
    fn, setup_data = runner.fn, runner.setup_data

    rows: list[tuple[dict, dict]] = []
    in_cols: list[str] = list(fn.in_cols)
    for case in runner.cases(n, seed):
        row = (case, runner.eval(case))
        # Row 0 defines the columns when `in` is undeclared, exactly as the
        # meta below resolves them; later rows are checked against it, because
        # a generator whose `cases()` yields a key only sometimes produces a
        # fixture the emitter cannot render and nothing else would catch.
        if not in_cols:
            in_cols = list(row[0])
        _check_in_cols(fn, in_cols, row[0], len(rows))
        rows.append(row)

    # What the machine answered on the function's behalf. Recorded in the
    # fixture, because a sweep in which DOS was asked 480 questions is a
    # different claim about the routine than one in which it was asked none,
    # and nothing else in the file says so (B8). Omitted entirely when nothing
    # was trapped, so every config that declares no `[interrupts]` — which is
    # all of them today — emits the bytes it always did (B1).
    machine = getattr(runner.backend, "intr", None)
    services = machine.summary() if machine is not None else {}

    meta = {
        "binoracle": FORMAT_VERSION,
        "fn": fn_name,
        "ghidra": fn.ghidra_name,
        "image": str(cfg.target.image),
        "image_sha256": image_sha256(cfg.target.image),
        "seed": seed,
        "n": len(rows),
        "in": in_cols,
        "out": fn.out,
        "setup": setup_data,
    }
    if services:
        meta["interrupts"] = services
    return Fixture(meta, rows)


def interrupt_report(fx: Fixture) -> str:
    """The machine-services histogram a sweep produced, one line per distinct
    `(interrupt, AH)`. Empty string when the function never asked the machine
    for anything, which is the normal case."""
    services = fx.meta.get("interrupts") or {}
    lines = []
    for kind, label in (("serviced", ""), ("ignored", " [ignored]")):
        for name, n in sorted(services.get(kind, {}).items(),
                              key=lambda kv: (-kv[1], kv[0])):
            lines.append(f"  {n:>6}  {name}{label}")
    printed = services.get("console_bytes")
    if printed:
        lines.append(f"  {printed:>6}  bytes written to the console")
    return "\n".join(lines)


def summarize(fx: Fixture) -> str:
    """Generic run summary: for every output that shares a label with an
    input, how many rows changed it. (The old scripts printed hand-picked
    versions of exactly this: '240 vectors; 87 changed speed, 12 shifted gear'.)"""
    label = lambda name: name.split(".")[-1]
    in_by_label = {label(c): c for c in fx.in_cols}
    parts = []
    for out_name in fx.out_cols:
        in_name = in_by_label.get(label(out_name))
        if in_name is None:
            continue
        changed = sum(1 for i, o in fx.rows if o[out_name] != i[in_name])
        if changed:
            parts.append(f"{changed} changed {label(out_name)}")
    services = fx.meta.get("interrupts") or {}
    serviced = sum(services.get("serviced", {}).values())
    ignored = sum(services.get("ignored", {}).values())
    if serviced:
        parts.append(f"{serviced} machine service(s)")
    if ignored:
        parts.append(f"{ignored} interrupt(s) ignored by declaration")
    return f"{len(fx.rows)} vectors" + ("; " + ", ".join(parts) if parts else "")
