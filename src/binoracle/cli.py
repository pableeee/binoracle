"""binoracle CLI.

    binoracle run    <fn> [-n N] [--seed S]                 sweep + summary
    binoracle emit   <fn> [--format rust|jsonl] [-o FILE]   sweep + render fixture
    binoracle diff   <fn> --shim CMD [--shrink]             live port comparison
    binoracle shrink <fn> --case JSON --shim CMD            minimize a divergence
    binoracle cov    <fn> [-n N] [--seed S]                 sweep block coverage
    binoracle disas  <fn> [--depth N]                       disassemble it, and its callees
    binoracle probe  <fn> [-n N] [--seed S]                 state read/written
    binoracle abi    <fn> [-n N] [--seed S]                 determine the convention
    binoracle verified [-n N] [--baseline FILE] [--shim CMD]  verified-byte share
    binoracle map    [-o FILE]                              whole-binary atlas

`diff` exits 1 when the port disagrees with the binary, so it drops into CI.
`abi` exits 1 when the binary contradicts the declared calling convention.
`verified` exits 1 when a baseline is given and the numbers went backwards.

All commands take `-c/--config` (default: ./oracle.toml).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, config, emit, intr, runner
from . import probe as probe_defaults


def _diff(cfg, args) -> int:
    """Exit 0 when the port matches, 1 when it doesn't — CI-usable."""
    from . import diff as diff_mod
    from .shim import Shim, ShimError

    run = runner.Runner(cfg, args.fn, trace_calls=getattr(args, "trace_calls", None))
    try:
        with Shim(args.shim) as shim:
            report = diff_mod.run(run, shim, n=args.n, seed=args.seed,
                                  stop_after=args.stop_after)
            for d in report.divergences[:args.max_report]:
                print(d.describe())
            hidden = len(report.divergences) - args.max_report
            if hidden > 0:
                print(f"... and {hidden} more (raise --max-report to see them)")
            print(report.summary())
            # Unconditional when anything diverged, not a flag: three agents
            # hand-rolled this histogram from the per-case output in one run,
            # and a flag only helps the reader who already knows it exists.
            if report.divergences:
                print(report.by_column_report())

            if args.shrink and report.divergences:
                from . import shrink as shrink_mod
                print("\nshrinking the first divergence...")
                result = shrink_mod.shrink(run, shim, report.divergences[0].case,
                                           opened=True)
                print(result.describe())
    except ShimError as e:
        print(f"shim error: {e}", file=sys.stderr)
        return 2
    return 0 if report.ok else 1


def _shrink(cfg, args) -> int:
    import json

    from . import shrink as shrink_mod
    from .shim import Shim, ShimError

    run = runner.Runner(cfg, args.fn)
    case = json.loads(args.case)
    try:
        with Shim(args.shim) as shim:
            result = shrink_mod.shrink(run, shim, case, max_rounds=args.max_rounds)
    except ShimError as e:
        print(f"shim error: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"{e}", file=sys.stderr)
        return 2
    print(result.describe())
    print("\nminimal case:")
    print(json.dumps(result.case, separators=(",", ": "), sort_keys=True))
    return 0


def _map(cfg, args) -> int:
    """Build the atlas and write the document a project commits."""
    from pathlib import Path

    from . import atlas as atlas_mod
    from .emit import datamap

    seeds = Path(args.seeds) if args.seeds else cfg.map_seeds
    if seeds is None:
        print("no seed source: set [map].seeds in oracle.toml (any file that "
              "mentions FUN_<seg>_<off>) or pass --seeds", file=sys.stderr)
        return 2
    if not seeds.exists():
        print(f"seed file not found: {seeds}", file=sys.stderr)
        return 2

    curated = _curated_names(cfg.map_names)
    result = atlas_mod.build(cfg, seeds, curated=curated)
    text = datamap.render(result, title=args.title)

    out = Path(args.out) if args.out else cfg.map_out
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
        named = sum(1 for r in result.runs if r.is_named)
        print(f"{out}: {len(result.functions)} functions "
              f"(+{result.discovered} newly discovered), "
              f"{result.globals_count} globals in {len(result.runs)} runs "
              f"({named} named, {len(result.runs) - named} provisional), "
              f"{100 * result.claimed_bytes / result.image_size:.0f}% of the "
              f"image claimed")
    else:
        sys.stdout.write(text)
    return 0


def _curated_names(path) -> dict[int, str]:
    """Read `ds:0x871a = "course_ptr_table"` style names a human has settled.

    Kept in the project that owns the knowledge, not in the tool — the tool
    regenerates everything else, and would overwrite them.
    """
    if path is None or not path.exists():
        return {}
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        import tomli as tomllib
    with open(path, "rb") as f:
        doc = tomllib.load(f)
    names: dict[int, str] = {}
    for key, value in doc.get("names", {}).items():
        text = key.split(":", 1)[-1]
        names[int(text, 16)] = value
    return names


def _add_abi_check(p: argparse.ArgumentParser) -> None:
    """Opt-in, because determining the convention costs a traced re-run.

    Not on by default: the check needs its own short sweep with an
    instruction hook, and making every `run` pay for it would be a tax on the
    common case where the convention is already settled. Cheap insurance the
    first time a function is swept, and the first thing to try when a fixture
    looks wrong for no reason.
    """
    p.add_argument("--check-abi", action="store_true",
                   help="verify the declared calling convention against the "
                        "binary before sweeping, and refuse on a contradiction")


def _add_trace_calls(p: argparse.ArgumentParser) -> None:
    """Opt-in, like `--check-abi`: every hook installed costs a Python call
    per executed instruction, and most sweeps never fault. Requested twice
    independently (sr2pc needs-you.md, 2026-08-08) after a fault or a
    runaway-loop timeout reported only the CS:IP it stopped at — never which
    call got it there. Pass `-n 1` alongside this; a trace is for isolating
    ONE fault, not for reading alongside 240 passing cases."""
    p.add_argument("--trace-calls", type=int, nargs="?", const=24,
                   metavar="DEPTH", default=None,
                   help="on a fault, report the last DEPTH call/return "
                        "sites executed (default 24 if given with no value)")


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("fn", help="function name ([fn.<name>] in oracle.toml)")
    p.add_argument("-c", "--config", default="oracle.toml")
    p.add_argument("-n", type=int, default=240, help="number of cases (default 240)")
    p.add_argument("--seed", type=int, default=0, help="RNG seed (default 0)")


def main(argv: list[str] | None = None) -> int:
    """Entry point. Wraps `_main` so an undeclared function name reports
    itself as an error rather than as a Python traceback: `[fn.*]` lookup
    happens deep inside each command, and a stack trace is a bug report about
    binoracle for what is a typo in an argument."""
    try:
        return _main(argv)
    except config.UnknownFunction as e:
        print(f"binoracle: {e.args[0]}", file=sys.stderr)
        return 2
    except (intr.Unserviced, intr.Terminated) as e:
        # These already carry the function, the service, the site and the
        # remedy (intr.Machine._explain). A traceback on top of that is
        # decoration in front of the one paragraph worth reading.
        print(f"binoracle: {e}", file=sys.stderr)
        return 2


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="binoracle", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"binoracle {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="sweep the oracle, print a summary")
    _add_common(p_run)
    _add_abi_check(p_run)
    _add_trace_calls(p_run)

    p_emit = sub.add_parser("emit", help="sweep the oracle, render the fixture")
    _add_common(p_emit)
    p_emit.add_argument("--format", choices=["rust", "jsonl"], default="rust")
    p_emit.add_argument("-o", "--out", help="output file (default stdout)")
    p_emit.add_argument("--indent", type=int, default=4,
                        help="leading spaces per level in the rendered fixture "
                             "(0 for a module-level const; default 4)")
    _add_abi_check(p_emit)
    _add_trace_calls(p_emit)

    p_diff = sub.add_parser("diff", help="compare the oracle against a live port")
    _add_common(p_diff)
    p_diff.add_argument("--shim", required=True,
                        help="port shim command (docs/shim-protocol.md)")
    p_diff.add_argument("--max-report", type=int, default=10,
                        help="divergences to print in full (default 10)")
    p_diff.add_argument("--stop-after", type=int,
                        help="end the sweep after this many divergences")
    _add_trace_calls(p_diff)
    p_diff.add_argument("--shrink", action="store_true",
                        help="also minimize the first divergence")

    p_shrink = sub.add_parser("shrink", help="minimize a divergent case")
    _add_common(p_shrink)
    p_shrink.add_argument("--shim", required=True, help="port shim command")
    p_shrink.add_argument("--case", required=True,
                          help="the divergent case, as a JSON object")
    p_shrink.add_argument("--max-rounds", type=int, default=8)

    p_cov = sub.add_parser("cov", help="which blocks the sweep actually reached")
    _add_common(p_cov)

    p_dis = sub.add_parser("disas", help="disassemble a function, and what it calls")
    p_dis.add_argument("fn", help="[fn.<name>] in oracle.toml, or <gseg>:<off>")
    p_dis.add_argument("-c", "--config", default="oracle.toml")
    p_dis.add_argument("--depth", type=int, default=0,
                       help="also disassemble callees, this many hops out "
                            "(default 0). A short wrapper's substance is in "
                            "its callees, so 1 is often the useful setting.")

    p_map = sub.add_parser("map", help="whole-binary atlas: functions, "
                                       "globals, dispositions, blind spots")
    p_map.add_argument("-c", "--config", default="oracle.toml")
    p_map.add_argument("-o", "--out", help="output file (default: [map].out, "
                                           "else stdout)")
    p_map.add_argument("--seeds", help="override [map].seeds")
    p_map.add_argument("--title", default="Data map")

    p_ver = sub.add_parser("verified", help="what share of the binary is "
                                           "actually verified, by bytes")
    p_ver.add_argument("-c", "--config", default="oracle.toml")
    p_ver.add_argument("-n", type=int, default=64,
                       help="cases per function (default 64)")
    p_ver.add_argument("--seed", type=int, default=0)
    p_ver.add_argument("--shim", help="port shim command; upgrades functions "
                                      "the port matches to the `diffed` tier")
    p_ver.add_argument("--baseline", help="JSON baseline: compared against and "
                                          "written if absent")

    p_abi = sub.add_parser("abi", help="determine the calling convention from "
                                       "the binary, and check the declaration")
    _add_common(p_abi)
    p_abi.set_defaults(n=8)

    p_probe = sub.add_parser("probe", help="which state the function reads/writes")
    _add_common(p_probe)
    p_probe.add_argument("--stack-window", type=lambda s: int(s, 0),
                         default=probe_defaults.DEFAULT_STACK_WINDOW,
                         help="bytes below the initial SP treated as stack "
                              "(default 0x1000)")
    p_probe.add_argument("--sites", action="store_true",
                         help="append every touching instruction per address "
                              "(the table truncates each site list at 3 "
                              "with a +N)")

    args = ap.parse_args(argv)

    cfg = config.load(args.config)

    if args.cmd == "map":
        return _map(cfg, args)

    if args.cmd == "verified":
        from . import verified as verified_mod
        report = verified_mod.measure(cfg, n=args.n, seed=args.seed,
                                      shim_cmd=args.shim)
        print(report.render())
        if not args.baseline:
            return 0
        path = Path(args.baseline)
        if not path.exists():
            verified_mod.save_baseline(report, path)
            print(f"\nwrote baseline {path}")
            return 0
        bad = report.regressions(verified_mod.load_baseline(path))
        if bad:
            print("\nverification regressed:", file=sys.stderr)
            for line in bad:
                print(f"  - {line}", file=sys.stderr)
            return 1
        print(f"\nno regression against {path}")
        return 0

    if args.cmd == "abi":
        from . import abicheck
        try:
            finding = abicheck.determine(cfg, args.fn, n=args.n, seed=args.seed)
        except RuntimeError as e:
            print(f"{e}", file=sys.stderr)
            return 2
        print(finding.report())
        return 0 if finding.agrees else 1

    if args.cmd == "probe":
        from . import probe as probe_mod
        try:
            report = probe_mod.measure(cfg, args.fn, n=args.n, seed=args.seed,
                                       stack_window=args.stack_window)
        except RuntimeError as e:
            print(f"{e}", file=sys.stderr)
            return 2
        print(report.report(sites=args.sites))
        return 0

    if args.cmd == "disas":
        from . import disas as disas_mod
        # The project's own symbol registry, if it has one, so callees are
        # named rather than left as bare addresses — the whole reason `--depth`
        # is readable at all.
        names = {}
        if getattr(cfg, "map_seeds", None):
            from . import atlas
            try:
                _keys, seeded = atlas._load_seeds(cfg.map_seeds)
                base = cfg.target.layout.ghidra_base
                names = {(seg + base, off): n for (seg, off), n in seeded.items()}
            except Exception:
                names = {}
        print(disas_mod.render(
            disas_mod.walk(cfg, args.fn, depth=args.depth), names), end="")
        return 0

    if args.cmd == "cov":
        from . import cov as cov_mod
        try:
            result = cov_mod.measure(cfg, args.fn, n=args.n, seed=args.seed)
        except RuntimeError as e:
            print(f"{e}", file=sys.stderr)
            return 2
        print(result.report())
        return 0

    if args.cmd == "diff":
        return _diff(cfg, args)
    if args.cmd == "shrink":
        return _shrink(cfg, args)

    if getattr(args, "check_abi", False):
        from . import abicheck
        try:
            finding = abicheck.check(cfg, args.fn, n=8, seed=args.seed)
        except abicheck.AbiMismatch as e:
            print(f"{e}", file=sys.stderr)
            return 2
        except RuntimeError as e:
            print(f"cannot check the calling convention: {e}", file=sys.stderr)
            return 2
        if not finding.complete:
            print(f"note: the convention check saw "
                  f"{finding.blocks_reached}/{finding.blocks_total} blocks; "
                  f"an argument read only on an unreached path is invisible "
                  f"to it", file=sys.stderr)

    fx = runner.run(cfg, args.fn, n=args.n, seed=args.seed,
                    trace_calls=getattr(args, "trace_calls", None))

    # Printed for both `run` and `emit`, and on stderr, so that `emit -o -`
    # still writes nothing but the fixture to stdout. A sweep in which the
    # machine answered on the routine's behalf has to say so somewhere a
    # reader will see it (B8) — a count buried in the fixture header is not
    # that place.
    services = runner.interrupt_report(fx)
    if services:
        print("machine services used by this sweep:", file=sys.stderr)
        print(services, file=sys.stderr)

    if args.cmd == "run":
        print(runner.summarize(fx))
        return 0

    # emit
    if args.format == "jsonl":
        if args.out:
            fx.save(args.out)
        else:
            fx.save("/dev/stdout")
    else:
        text = emit.emit(fx, cfg.fn(args.fn), args.format,
                         indent=" " * args.indent)
        if args.out:
            with open(args.out, "w") as f:
                f.write(text)
        else:
            sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
