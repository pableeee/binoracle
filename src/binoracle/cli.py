"""binoracle CLI.

    binoracle run    <fn> [-n N] [--seed S]                 sweep + summary
    binoracle emit   <fn> [--format rust|jsonl] [-o FILE]   sweep + render fixture
    binoracle diff   <fn> --shim CMD                        (M3) live port comparison
    binoracle shrink <fn> --case JSON --shim CMD            (M3) minimize divergence
    binoracle cov    <fn>                                   (M4) block coverage

All commands take `-c/--config` (default: ./oracle.toml).
"""

from __future__ import annotations

import argparse
import sys

from . import __version__, config, emit, runner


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

    for name, milestone in (("diff", "M3"), ("shrink", "M3"), ("cov", "M4")):
        p = sub.add_parser(name, help=f"({milestone}, not yet implemented)")
        _add_common(p)
        p.add_argument("--shim", help="port shim command (docs/shim-protocol.md)")
        p.add_argument("--case", help="failing case as JSON (shrink)")

    args = ap.parse_args(argv)

    if args.cmd in ("diff", "shrink", "cov"):
        milestone = "M4" if args.cmd == "cov" else "M3"
        print(f"binoracle {args.cmd}: not implemented yet ({milestone} — "
              f"see docs/roadmap.md)", file=sys.stderr)
        return 2

    cfg = config.load(args.config)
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
