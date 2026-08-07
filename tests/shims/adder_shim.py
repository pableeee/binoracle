#!/usr/bin/env python3
"""A mock port shim for the synthetic adder, per docs/shim-protocol.md.

Stands in for a real port's `oracle-shim` binary in tests. Its "port" is
`sum = a + b` (or `a // b` when the header names the `div` function), with
switchable defects so diff/shrink have something to find:

    --bug-above N     add 1 to the sum when a >= N   (a threshold bug)
    --skip-above N    refuse cases with a >= N
    --misbehave MODE  protocol violations: refuse-header, non-json,
                      empty-answer, die-early
"""

import argparse
import json
import sys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bug-above", type=int)
    ap.add_argument("--skip-above", type=int)
    ap.add_argument("--misbehave")
    args = ap.parse_args()

    def say(msg):
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()

    header = sys.stdin.readline()
    if not header:
        return 0
    fn = json.loads(header).get("fn", "add") if args.misbehave != "non-json" else "add"
    if args.misbehave == "refuse-header":
        say({"ok": False, "error": "unknown fn"})
        return 0
    if args.misbehave == "non-json":
        sys.stdout.write("this is not json\n")
        sys.stdout.flush()
        return 0
    if args.misbehave == "die-early":
        return 3
    say({"ok": True})

    for line in sys.stdin:
        if not line.strip():
            continue
        case = json.loads(line)["in"]
        a, b = case["a"], case["b"]

        if args.skip_above is not None and a >= args.skip_above:
            say({"error": "out of the port's supported range", "skip": True})
            continue
        if args.misbehave == "empty-answer":
            say({})
            continue

        if fn == "div":
            if b == 0:
                say({"error": "division by zero", "skip": True})
                continue
            total = a // b
        else:
            total = a + b
        if args.bug_above is not None and a >= args.bug_above:
            total += 1
        say({"out": {"sum": total}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
