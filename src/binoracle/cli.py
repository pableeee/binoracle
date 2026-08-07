"""binoracle CLI.

    binoracle run    <fn> [-n N] [--seed S]                 sweep + summary
    binoracle emit   <fn> [--format rust|jsonl] [-o FILE]   sweep + render fixture
    binoracle diff   <fn> --shim CMD [--shrink]             live port comparison
    binoracle shrink <fn> --case JSON --shim CMD            minimize a divergence
    binoracle cov    <fn> [-n N] [--seed S]                 sweep block coverage
    binoracle probe  <fn> [-n N] [--seed S]                 state read/written

`diff` exits 1 when the port disagrees with the binary, so it drops into CI.

All commands take `-c/--config` (default: ./oracle.toml).
"""

from __future__ import annotations

import argparse
import sys

from . import __version__, config, emit, runner
from . import probe as probe_defaults


def _diff(cfg, args) -> int:
    """Exit 0 when the port matches, 1 when it doesn't — CI-usable."""
    from . import diff as diff_mod
    from .shim import Shim, ShimError

    run = runner.Runner(cfg, args.fn)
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


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("fn", help="function name ([fn.<name>] in oracle.toml)")
    p.add_argument("-c", "--config", default="oracle.toml")
    p.add_argument("-n", type=int, default=240, help="number of cases (default 240)")
    p.add_argument("--seed", type=int, default=0, help="RNG seed (default 0)")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="binoracle", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"binoracle {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="sweep the oracle, print a summary")
    _add_common(p_run)

    p_emit = sub.add_parser("emit", help="sweep the oracle, render the fixture")
    _add_common(p_emit)
    p_emit.add_argument("--format", choices=["rust", "jsonl"], default="rust")
    p_emit.add_argument("-o", "--out", help="output file (default stdout)")

    p_diff = sub.add_parser("diff", help="compare the oracle against a live port")
    _add_common(p_diff)
    p_diff.add_argument("--shim", required=True,
                        help="port shim command (docs/shim-protocol.md)")
    p_diff.add_argument("--max-report", type=int, default=10,
                        help="divergences to print in full (default 10)")
    p_diff.add_argument("--stop-after", type=int,
                        help="end the sweep after this many divergences")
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

    p_probe = sub.add_parser("probe", help="which state the function reads/writes")
    _add_common(p_probe)
    p_probe.add_argument("--stack-window", type=lambda s: int(s, 0),
                         default=probe_defaults.DEFAULT_STACK_WINDOW,
                         help="bytes below the initial SP treated as stack "
                              "(default 0x1000)")

    args = ap.parse_args(argv)

    cfg = config.load(args.config)

    if args.cmd == "probe":
        from . import probe as probe_mod
        try:
            report = probe_mod.measure(cfg, args.fn, n=args.n, seed=args.seed,
                                       stack_window=args.stack_window)
        except RuntimeError as e:
            print(f"{e}", file=sys.stderr)
            return 2
        print(report.report())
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

    fx = runner.run(cfg, args.fn, n=args.n, seed=args.seed)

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
        text = emit.emit(fx, cfg.fn(args.fn), args.format)
        if args.out:
            with open(args.out, "w") as f:
                f.write(text)
        else:
            sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
