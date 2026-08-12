"""oracle.toml -> typed configuration.

The config declares *facts* about the target — binary, memory layout, ABI,
function addresses, named state. Case generation (the domain knowledge) lives
in per-function Python generator modules; see docs/generators.md.

Full schema reference: docs/config-reference.md.
"""

from __future__ import annotations

import datetime
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib  # 3.11+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

from .target import Layout, Target
from .state import StateMap
from .intr import IntrCfg
from . import intr as intr_mod
from . import loaders


class UnknownFunction(KeyError):
    """`[fn.<name>]` is not declared and the name is not an address.

    Its own type, not a bare KeyError: the CLI turns this one into an error
    message, and catching KeyError broadly would dress up every internal
    dictionary miss as a config problem — a generator's missing case key
    printed as `binoracle: power` is worse than the traceback it replaced.
    """


@dataclass(frozen=True)
class TargetCfg:
    image: Path      # env vars expanded; relative paths resolve against the toml
    loader: str      # "mz" | "flat"
    arch: str        # "x86-16" (v1)
    layout: Layout


@dataclass(frozen=True)
class Poke:
    """Write `value` into declared variable `var` after `after` instructions.

    The DOS machine had a timer interrupt; a sweep does not, so a routine that
    spins on a counter something else advances never returns (gaps.md G12).
    This is that interrupt, declared — one scheduled write, timed in *executed
    instructions* rather than wall time, so it lands in the same place on
    every run and B2 still holds.
    """
    after: int
    var: str
    value: int


def _parse_pokes(fn_name: str, raw) -> list[Poke]:
    """`poke = [{after = 5000, var = "tick_lo", value = 1}, ...]`."""
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"[fn.{fn_name}] poke[{i}] must be a table with "
                             f"`after`, `var` and `value`")
        missing = [k for k in ("after", "var", "value") if k not in item]
        if missing:
            raise ValueError(f"[fn.{fn_name}] poke[{i}] is missing "
                             f"{', '.join(missing)}")
        extra = set(item) - {"after", "var", "value"}
        if extra:
            # Same reason an unknown bucket raises: a typo that is silently
            # ignored produces a sweep that looks armed and is not.
            raise ValueError(f"[fn.{fn_name}] poke[{i}] has unknown key(s) "
                             f"{', '.join(sorted(extra))}")
        if int(item["after"]) < 1:
            raise ValueError(f"[fn.{fn_name}] poke[{i}] `after` must be >= 1; "
                             f"a poke before the first instruction is just an "
                             f"input, so declare it in `in` instead")
        out.append(Poke(int(item["after"]), str(item["var"]),
                        int(item["value"])))
    return out


def _parse_intr_ref(text: str) -> tuple[int, int | None]:
    """`"0x10"` -> whole interrupt, `"0x21/0x3d"` -> that one AH."""
    head, sep, ah = str(text).partition("/")
    try:
        return int(head, 16 if "x" in head.lower() else 10), (
            int(ah, 16 if "x" in ah.lower() else 10) if sep else None)
    except ValueError:
        raise ValueError(
            f"[interrupts] ignore = {text!r}: want an interrupt number "
            f"(\"0x10\") or an interrupt/AH pair (\"0x21/0x3d\")") from None


def _parse_interrupts(doc: dict, arch: str) -> IntrCfg | None:
    """`[interrupts]` -> IntrCfg. Absent section -> None (nothing installed).

    Every value an answer is built from is validated here rather than at the
    first `INT`: a sweep that runs for a minute and then dies on a malformed
    date has told the user nothing they could not have known at load time.
    """
    if "interrupts" not in doc:
        return None
    sec = doc["interrupts"]
    if arch != "x86-16":
        raise ValueError(
            f"[interrupts] is x86-16 only; arch = {arch!r} has no backend that "
            f"can service one. Declaring services that silently never run "
            f"would be worse than the fault they were meant to replace.")
    unknown = set(sec) - {"services", "ignore", "version", "date", "time",
                          "drive", "heap"}
    if unknown:
        raise ValueError(f"[interrupts] unknown key(s) "
                         f"{', '.join(sorted(unknown))}")

    services = tuple(sec.get("services", []))
    for s in services:
        if s not in intr_mod.SERVICES:
            raise ValueError(
                f"[interrupts] services = {s!r}: unknown family (have: "
                f"{', '.join(intr_mod.SERVICES)}). A misspelling here would "
                f"leave the family unserviced and look enabled.")

    ignore = tuple(_parse_intr_ref(t) for t in sec.get("ignore", []))

    version = str(sec.get("version", "6.22"))
    try:
        major, minor = (int(p) for p in version.split(".", 1))
    except ValueError:
        raise ValueError(f"[interrupts] version = {version!r}: want "
                         f"\"<major>.<minor>\", e.g. \"6.22\"") from None

    date_text = str(sec.get("date", "1994-01-01"))
    try:
        y, mo, d = (int(p) for p in date_text.split("-"))
        datetime.date(y, mo, d)
    except ValueError:
        raise ValueError(f"[interrupts] date = {date_text!r}: want "
                         f"\"YYYY-MM-DD\"") from None

    time_text = str(sec.get("time", "12:00:00.00"))
    try:
        hms, _, hundredths = time_text.partition(".")
        h, mi, s = (int(p) for p in hms.split(":"))
        cs = int(hundredths) if hundredths else 0
        if not (0 <= h < 24 and 0 <= mi < 60 and 0 <= s < 60 and 0 <= cs < 100):
            raise ValueError
    except ValueError:
        raise ValueError(f"[interrupts] time = {time_text!r}: want "
                         f"\"HH:MM:SS\" or \"HH:MM:SS.hh\"") from None

    drive = sec.get("drive", "C")
    if isinstance(drive, str):
        letter = drive.rstrip(":").upper()
        if len(letter) != 1 or not letter.isalpha():
            raise ValueError(f"[interrupts] drive = {drive!r}: want a drive "
                             f"letter (\"C\") or a 0-based number")
        drive = ord(letter) - ord("A")

    heap = sec.get("heap", {})
    extra = set(heap) - {"seg", "paras"}
    if extra:
        raise ValueError(f"[interrupts.heap] unknown key(s) "
                         f"{', '.join(sorted(extra))}")
    if heap and not {"seg", "paras"} <= set(heap):
        raise ValueError("[interrupts.heap] needs both `seg` and `paras`: an "
                         "arena with no size hands out memory it does not have")

    return IntrCfg(
        services=services, ignore=ignore,
        version=(major, minor), date=(y, mo, d), time=(h, mi, s, cs),
        drive=int(drive),
        heap_seg=int(heap["seg"]) if heap else None,
        heap_paras=int(heap.get("paras", 0)),
    )


@dataclass(frozen=True)
class FnCfg:
    name: str
    gseg: int                    # Ghidra segment (FUN_<gseg>_<off>)
    off: int
    call: str                    # "near-cdecl" | "far-cdecl"
    generator: Path | None       # generator module, resolved against the toml
    in_cols: list[str]           # fixture input-column order (generator labels)
    out: list[str]               # state names read back after the call
    # Case keys handed to the call as arguments rather than written to
    # memory: many routines take their input on the stack, not in a global.
    arg_names: tuple[str, ...] = ()
    # How to decode the return value. Integer returns come back in the
    # accumulator; `f32`/`f64` come back on the x87 stack and are stored out
    # by the ABI. `void` means the reserved `ax` output column is meaningless
    # and asking for it is a config error rather than a zero.
    ret: str = "int"
    #: Scheduled writes performed mid-call — see `Poke`. Empty for almost
    #: every function; a routine that waits on a tick cannot be swept without
    #: one.
    pokes: tuple["Poke", ...] = ()
    #: Parallel to `arg_names`. "int" (default) means a register or stack
    #: slot; "f32"/"f64" means the x87 stack, which is where Watcom passes
    #: floats and where a float-taking routine looks for them. Declared, not
    #: inferred from the value: a generator yielding `1` for a float argument
    #: would otherwise silently switch conventions mid-sweep.
    arg_types: tuple[str, ...] = ()
    #: How to read the accumulator for the reserved `ax` output column,
    #: declared as `out = ["ax:i16"]`. The register is raw bits; whether they
    #: mean -1 or 65535 is a fact about the routine that only its author
    #: knows. Defaults to the unsigned register read, so an undeclared `ax`
    #: behaves exactly as it always did.
    ax_type: str = "u16"
    max_insns: int = 2_000_000
    rust_const: str = "VECTORS"  # emitted const name for --format rust
    #: Whether `rust_const` was actually written in the config, as opposed to
    #: taking the default. Naming a const is a *promise* that the fixture is
    #: committed in the consumer, and `verified` checks promises — so it has
    #: to tell "I named this" apart from "I never said".
    rust_const_explicit: bool = False
    rust_elem: str = "i32"       # element type of the emitted arrays
    #: Visibility prefix on the emitted `const` ("pub(super)", "pub(crate)").
    #: Fixtures usually land in a module of their own, and a hand-added
    #: keyword would be a hand-edit to a file whose banner says not to.
    rust_vis: str = ""
    #: Render a lone output column bare — `i16` — instead of as the degenerate
    #: one-element array `[i16; 1]`. Opt-in, and it has to be: `rpm_to_speed`
    #: and the four projectors all declare a single `out` and were emitted into
    #: consumers written to the array shape, so flipping the default would move
    #: committed fixtures and break B1. Set it where the consumer wants a
    #: scalar, which is what a hand-written harness naturally produces.
    rust_scalar_out: bool = False
    banner: str | None = None    # emitted "Ground truth:" line override
    #: Output columns the port has no state behind, so `diff` neither asks the
    #: shim for them nor compares them. **`emit` is untouched** — the fixture
    #: still records everything the routine did, because that is a claim about
    #: the binary and stays true whatever the port looks like.
    #:
    #: This exists because `diff` is otherwise all-or-nothing: a routine whose
    #: fourteen columns include three the port structurally cannot hold could
    #: not be compared at all, and the eleven real ones went unchecked. The
    #: alternative on offer was a shim that answers the three from its own
    #: inputs, which is strictly worse — it buries the non-comparison inside a
    #: handler where nothing can audit it, and a handler that invents a column
    #: is testing itself.
    #:
    #: The name is deliberately not `ignore`. A column belongs here when the
    #: port *has no state for it* — a DOS far pointer against a port that
    #: passes its target as a parameter, a heap node address against Rust
    #: ownership. It does not belong here because a column is inconvenient or
    #: noisy: that is a divergence, and divergences are findings.
    no_port_state: tuple[str, ...] = ()

    @property
    def ghidra_name(self) -> str:
        return f"FUN_{self.gseg:04x}_{self.off:04x}"

    @property
    def compared_out(self) -> list[str]:
        """`out` minus the columns the port has no state for — what `diff`
        asks the shim for and compares. Identical to `out` unless the function
        declares `no_port_state`."""
        blind = set(self.no_port_state)
        return [c for c in self.out if c not in blind]


@dataclass
class Config:
    root: Path                              # directory of the toml
    target: TargetCfg
    regions: dict[str, int]                 # name -> real segment
    structs: dict[str, tuple[str, dict[str, str]]]  # name -> (base, fields)
    words: dict[str, str]                   # name -> "ds:0x…:i16"
    #: `[tolerance]` — per-variable ULP slack for `diff` only. Never consulted
    #: when emitting a fixture: a fixture records what the original did,
    #: exactly (docs/gaps.md U4).
    tolerance: dict[str, int] = field(default_factory=dict)
    #: `[interrupts]` — the machine services a swept function may ask for.
    #: `None` when the section is absent, which is the overwhelming majority
    #: of configs: nothing is installed and an `INT` faults exactly as before.
    interrupts: IntrCfg | None = None
    fns: dict[str, FnCfg] = field(default_factory=dict)
    # `[map]` — the whole-binary atlas (see atlas.py). Optional; only `map`
    # reads these.
    map_seeds: Path | None = None
    map_names: Path | None = None
    map_out: Path | None = None
    map_init: list[str] = field(default_factory=list)
    map_ported: Path | None = None
    map_labels: dict[int, str] = field(default_factory=dict)
    map_buckets: dict[int, str] = field(default_factory=dict)
    #: Per-function bucket overrides, {(seg, off): bucket}. A segment's
    #: bucket is only a default; mixed segments need this.
    map_fn_buckets: dict[tuple[int, int], str] = field(default_factory=dict)

    # ---- factories ---------------------------------------------------------

    def load_target(self) -> Target:
        image = loaders.load(self.target.loader, self.target.image)
        return Target(image, self.target.layout)

    def state_map(self, target: Target) -> StateMap:
        sm = StateMap()
        flat = self.target.layout.flat
        for name, spec in self.words.items():
            sm.add_word(name, spec, target.dgroup_lin, flat=flat,
                        regions=self.regions)
        for sname, (base, fields) in self.structs.items():
            sm.add_struct(sname, base, fields, target.dgroup_lin, flat=flat,
                          regions=self.regions)
        return sm

    def abi(self, fn: FnCfg | None = None):
        """The calling convention for one function.

        Resolved per function rather than per config (gaps.md G3). With no
        function given — probe on a bare address, tooling that only needs a
        backend — the target's default for its architecture is used.
        """
        from . import abi
        if fn is not None:
            return abi.make(fn.call)
        return abi.make("cdecl32" if self.target.layout.flat else "near-cdecl")

    def fn(self, name: str) -> FnCfg:
        try:
            return self.fns[name]
        except KeyError:
            pass
        bare = self._fn_from_addr(name)
        if bare is not None:
            return bare
        raise UnknownFunction(f"no [fn.{name}] in oracle.toml "
                              f"(have: {', '.join(self.fns) or 'none'})")

    def _fn_from_addr(self, name: str) -> FnCfg | None:
        """An undeclared address, as a minimal function.

        `probe 1001:c6f6` is the first question asked about a routine nobody
        has identified yet — before there is anything to declare, which is
        exactly when requiring a declaration is most in the way. So an address
        that parses is a function: the target's default calling convention, no
        generator, `ax` as its one output.

        This is deliberately not a *generator*-less shortcut for `run` or
        `emit`. Those still fail, because a sweep without cases is not a
        sweep; the Runner says so by name.
        """
        try:
            gseg, off = _parse_addr(name, flat=self.target.layout.flat)
        except ValueError:
            return None
        return FnCfg(
            name=f"FUN_{gseg:04x}_{off:04x}",
            gseg=gseg, off=off,
            call="cdecl32" if self.target.layout.flat else "near-cdecl",
            generator=None, in_cols=[], out=["ax"],
        )


def _parse_addr(spec: str | int, flat: bool = False) -> tuple[int, int]:
    """Function address, in whichever model the target uses.

    Segmented: `"1001:cb98"` -> `(0x1001, 0xcb98)`, Ghidra convention, hex,
    no `0x`. Flat: `"0x100ac1c0"` (or a TOML integer) -> `(0, 0x100ac1c0)`,
    because a flat target declares `ghidra_base = 0`, which makes `Target.lin`
    the identity — one address path, not two.
    """
    if isinstance(spec, int):
        if not flat:
            raise ValueError(f"bad fn addr {spec!r} (want 'gseg:off', hex)")
        return 0, spec
    seg, sep, off = spec.partition(":")
    if not sep:
        if not flat:
            raise ValueError(f"bad fn addr {spec!r} (want 'gseg:off', hex)")
        return 0, int(seg, 16 if seg.lower().startswith("0x") else 16)
    if flat:
        raise ValueError(
            f"bad fn addr {spec!r}: arch = 'x86-32' is flat, so an address is "
            f"a single linear value ('0x100ac1c0'), not 'gseg:off'")
    return int(seg, 16), int(off, 16)


def _resolve(root: Path, p: str) -> Path:
    """Expand $VARs and resolve relative to the toml's directory."""
    expanded = Path(os.path.expandvars(p)).expanduser()
    return expanded if expanded.is_absolute() else root / expanded


#: The complete [fn.*] vocabulary. Anything else in a fn table is an error at
#: load time (see the check in `load` for why silence is the worse option).
_FN_KEYS = {"addr", "call", "generator", "in", "args", "ret", "argtypes",
            "out", "max_insns", "emit", "poke", "no_port_state"}
_EMIT_KEYS = {"rust_const", "rust_elem", "rust_vis", "rust_scalar_out",
              "banner"}


def _stray_fn_keys_msg(fn: str, strays: list[str], table: dict,
                       words: dict, path: Path) -> str:
    """One diagnosis per stray key, each with the line it sits on.

    tomllib reports no positions, and "somewhere under [fn.X]" once sent a
    reader to the wrong block entirely: the header can sit sixty lines above
    the stray, with another function's comment prose in between, so the named
    section reads as the culprit while the real author is below. Grepping the
    source for the key's line is not parsing TOML by regex (B10's trap) — the
    parse already happened; this only locates text the parse proved exists.

    A stray that byte-identically duplicates a live `[words]` declaration is
    inert, and the right fix is deletion, not a move that would collide.
    """
    try:
        text = path.read_text()
    except OSError:
        text = ""
    parts = []
    for key in strays:
        pat = re.compile(rf'^\s*"?{re.escape(key)}"?\s*=', re.M)
        lines = [text.count("\n", 0, m.start()) + 1
                 for m in pat.finditer(text)]
        at = f" (line {lines[-1]})" if lines else ""
        if key in words and words[key] == table[key]:
            twin = f" at line {lines[0]}" if len(lines) > 1 else ""
            fix = (f"an inert byte-identical duplicate of the [words] "
                   f"declaration{twin} — delete it")
        elif key in words:
            fix = (f"[words] already declares {key!r} with a DIFFERENT "
                   f"value ({words[key]!r} vs {table[key]!r}) — resolve "
                   f"which one is right, then delete the stray")
        else:
            fix = ("if this is a word declaration it landed here because "
                   f"it sits below the [fn.{fn}] header — move it under "
                   "[words]; if it is a misspelled fn key, fix the spelling")
        parts.append(f"  {key!r}{at}: {fix}")
    return (f"[fn.{fn}] unknown key(s):\n" + "\n".join(parts) +
            f"\n(the complete [fn.*] vocabulary: "
            f"{', '.join(sorted(_FN_KEYS))})")


def load(path: str | Path) -> Config:
    path = Path(path)
    root = path.parent.resolve()
    with open(path, "rb") as f:
        doc = tomllib.load(f)

    t = doc["target"]
    arch = t.get("arch", "x86-16")
    flat = arch == "x86-32"
    lay = t.get("layout", {})
    if flat:
        for key in ("ghidra_base", "dgroup", "sentinel"):
            if key in lay:
                raise ValueError(
                    f"[target.layout] {key} is segmented-model only; "
                    f"arch = {arch!r} has no segments (see "
                    f"docs/config-reference.md)")
    elif "dgroup" not in lay:
        raise ValueError("[target.layout] dgroup is required for x86-16")
    layout = Layout(
        ghidra_base=lay.get("ghidra_base", 0),
        dgroup=lay.get("dgroup", 0),
        stack=str(lay.get("stack", "dgroup")),
        sentinel=lay.get("sentinel", 0x9000),
        # 0 means "size it from the image" — right for a flat target, whose
        # extent the loader knows and the config should not have to repeat.
        mem_size=lay.get("mem_size", 0 if flat else 0x100000),
        sp=lay.get("sp", 0xFF00),
        flat=flat,
        stack_size=lay.get("stack_size", 0x40000),
    )
    target = TargetCfg(
        image=_resolve(root, t["image"]),
        loader=t.get("loader", "le" if flat else "mz"),
        arch=arch,
        layout=layout,
    )

    tolerance = {k: int(v) for k, v in doc.get("tolerance", {}).items()}
    for name, ulps in tolerance.items():
        if ulps < 0:
            raise ValueError(f"[tolerance] {name} = {ulps}: must not be negative")

    regions = {name: r["seg"] for name, r in doc.get("region", {}).items()}
    structs = {name: (s["base"], dict(s["fields"]))
               for name, s in doc.get("struct", {}).items()}
    words = dict(doc.get("words", {}))

    fns: dict[str, FnCfg] = {}
    for name, f_ in doc.get("fn", {}).items():
        # Unrecognised keys are refused, not skipped. A skipped key has two
        # live failure modes, both silent: a typo (`no_port_stat`) that reads
        # as configured while configuring nothing, and a [words] declaration
        # placed below a [fn.*] header — TOML files it under that function,
        # where it resolves to nothing and surfaces one invocation later as
        # `undeclared variable`, three layers from the cause. Refused hard
        # even when the stray is provably inert: this error is read inside
        # hundred-line sweep logs, where a warning is the silent failure with
        # extra steps — it scrolls past exactly the way the KeyError's cause
        # did.
        unknown = sorted(set(f_) - _FN_KEYS)
        if unknown:
            raise ValueError(_stray_fn_keys_msg(name, unknown, f_, words,
                                                path))
        gseg, off = _parse_addr(f_["addr"], flat=flat)
        emit = f_.get("emit", {})
        bad_emit = set(emit) - _EMIT_KEYS
        if bad_emit:
            raise ValueError(
                f"[fn.{name}.emit] unknown key(s): "
                f"{', '.join(sorted(bad_emit))}; expected one of "
                f"{', '.join(sorted(_EMIT_KEYS))}. A misspelled `rust_const` "
                f"silently stops promising the fixture it names.")
        # `out = ["ax:i16"]` -> column "ax", read as i16. Only `ax` takes a
        # type here; every other output is a declared variable that carries
        # its own.
        out_cols, ax_type = [], "u16"
        for col in f_.get("out", []):
            head, sep, ty = col.partition(":")
            if head == "ax" and sep:
                ax_type = ty
                col = "ax"
            elif sep:
                raise ValueError(
                    f"[fn.{name}] out = {col!r}: only the reserved `ax` column "
                    f"takes a type here — {head!r} is a declared variable and "
                    f"carries its own (see docs/config-reference.md)")
            out_cols.append(col)
        # A misspelled entry here would silently compare everything, which is
        # the one failure this key must not have: it would read as "three
        # columns excused" while excusing none, or as a green run that never
        # ran. Named columns must exist, and the key is pointless without at
        # least one real column left to compare.
        blind = list(f_.get("no_port_state", []))
        for col in blind:
            if col not in out_cols:
                raise ValueError(
                    f"[fn.{name}] no_port_state = {col!r}: not one of this "
                    f"function's out columns ({', '.join(out_cols)})")
        if blind and len(blind) == len(out_cols):
            raise ValueError(
                f"[fn.{name}] no_port_state names every out column, so a diff "
                f"would compare nothing and pass. Leave the function unwired "
                f"instead — the fixture is the right instrument for it.")
        fns[name] = FnCfg(
            name=name,
            gseg=gseg,
            off=off,
            call=f_.get("call", "cdecl32" if flat else "near-cdecl"),
            generator=_resolve(root, f_["generator"]) if "generator" in f_ else None,
            in_cols=list(f_.get("in", [])),
            arg_names=tuple(f_.get("args", [])),
            ret=f_.get("ret", "int"),
            arg_types=tuple(f_.get("argtypes", [])),
            out=out_cols,
            ax_type=ax_type,
            max_insns=f_.get("max_insns", 2_000_000),
            rust_const=emit.get("rust_const", "VECTORS"),
            rust_const_explicit="rust_const" in emit,
            rust_elem=emit.get("rust_elem", "i32"),
            rust_vis=emit.get("rust_vis", ""),
            rust_scalar_out=bool(emit.get("rust_scalar_out", False)),
            banner=emit.get("banner"),
            pokes=tuple(_parse_pokes(name, f_.get("poke", []))),
            no_port_state=tuple(blind),
        )

    m = doc.get("map", {})
    # The atlas's whole vocabulary. An unrecognised bucket is not a new
    # category — it is a function that silently leaves every denominator,
    # because each consumer filters on the names it knows. One `"unclear"`
    # (a fair English answer, not a word here) removed a routine from the
    # port-surface count without anything saying so.
    known_buckets = {"simulation", "renderer", "platform", "runtime",
                     "unclassified"}

    def _check_bucket(bucket: str, where: str) -> str:
        if bucket not in known_buckets:
            raise ValueError(
                f"[map.{where}] unknown bucket {bucket!r}; expected one of "
                f"{', '.join(sorted(known_buckets))}. An unknown bucket drops "
                f"the function out of every denominator silently — say "
                f"`unclassified` if the disposition is genuinely undecided.")
        return bucket

    labels: dict[int, str] = {}
    buckets: dict[int, str] = {}
    for seg_text, spec in m.get("segment", {}).items():
        seg = int(seg_text, 16) - layout.ghidra_base
        labels[seg] = spec.get("label", "")
        buckets[seg] = _check_bucket(spec.get("bucket", "unclassified"),
                                     f"segment.{seg_text}")

    # Per-function bucket overrides, keyed "<gseg>:<off>" as the map prints
    # them. A segment's bucket is a default, and some segments are genuinely
    # mixed — SR2's 2a21 is labelled "library/runtime" and holds the sprite
    # decoder, the asset loaders and a 605-instruction scene controller.
    # Whole-segment classification cannot describe that; this can.
    fn_buckets: dict[tuple[int, int], str] = {}
    for key, bucket in m.get("function", {}).items():
        gseg_text, _, off_text = key.partition(":")
        fn_buckets[(int(gseg_text, 16) - layout.ghidra_base,
                    int(off_text, 16))] = _check_bucket(bucket,
                                                        f"function.{key}")

    return Config(root=root, target=target, regions=regions,
                  structs=structs, words=words, fns=fns, tolerance=tolerance,
                  interrupts=_parse_interrupts(doc, arch),
                  map_seeds=_resolve(root, m["seeds"]) if "seeds" in m else None,
                  map_names=_resolve(root, m["names"]) if "names" in m else None,
                  map_out=_resolve(root, m["out"]) if "out" in m else None,
                  map_init=list(m.get("init", [])),
                  map_ported=_resolve(root, m["ported"]) if "ported" in m else None,
                  map_labels=labels, map_buckets=buckets,
                  map_fn_buckets=fn_buckets)
