"""How much of this binary is actually verified?

`map` answers the discovery question — what fraction of the image sits inside
a function anyone knows about. This answers the verification one, on the same
argument: you never know the true function count, so **bytes are the only
honest denominator** (gaps.md G7).

What "verified" means here, stated rather than implied, because the whole
value of the number depends on it:

* **exercised** — a sweep of this function actually executed these bytes.
  Evidence that the oracle covers them, and nothing more. It says the
  original binary's behaviour on those instructions has been observed; it
  says nothing about any port.
* **fixture** — additionally, a committed fixture records that observation at
  a named seed and case count, so a port's test suite can be pinned to it.
* **diffed** — additionally, a port answered identically on every case. The
  only tier that is evidence about the reimplementation.

The trap this had to avoid: **a function with a fixture is not thereby
verified.** If its sweep reached 60% of its basic blocks, 40% of it has never
executed under any test, and counting the whole function would reproduce
exactly the dishonest denominator B8 exists to prevent — the same failure
`cov` was built to expose, one level up. So bytes are counted per *reached
block*, never per function.

Two denominators are reported, because either alone misleads. Against the
whole image the number is brutal and mostly measures how much of a binary is
data; against oracled functions only, it flatters by ignoring everything
nobody has looked at yet.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import Config

#: Ordered weakest to strongest; a function's tier is the best it earned.
TIERS = ("none", "exercised", "fixture", "diffed")


@dataclass
class FnVerification:
    name: str
    tier: str
    total_bytes: int = 0
    verified_bytes: int = 0
    blocks_total: int = 0
    blocks_reached: int = 0
    unresolved: int = 0
    note: str = ""

    @property
    def fraction(self) -> float:
        return self.verified_bytes / self.total_bytes if self.total_bytes else 0.0


@dataclass
class Report:
    image_bytes: int
    fns: list[FnVerification] = field(default_factory=list)
    verified_bytes: int = 0          # deduplicated across functions
    oracled_bytes: int = 0           # deduplicated across functions
    cases: int = 0
    seed: int = 0

    @property
    def image_fraction(self) -> float:
        return self.verified_bytes / self.image_bytes if self.image_bytes else 0.0

    @property
    def oracled_fraction(self) -> float:
        return self.verified_bytes / self.oracled_bytes if self.oracled_bytes else 0.0

    # ---- baseline ---------------------------------------------------------

    def to_baseline(self) -> dict:
        return {
            "image_bytes": self.image_bytes,
            "verified_bytes": self.verified_bytes,
            "oracled_bytes": self.oracled_bytes,
            "fns": {f.name: {"verified_bytes": f.verified_bytes,
                             "total_bytes": f.total_bytes,
                             "tier": f.tier} for f in self.fns},
        }

    def regressions(self, baseline: dict) -> list[str]:
        """What got worse. Empty means this run is at least as verified.

        Per function as well as in total, because a total can hold steady
        while one function's coverage collapses and another's grows — and the
        collapse is the thing worth failing a build over.
        """
        out = []
        if self.verified_bytes < baseline.get("verified_bytes", 0):
            out.append(f"total verified bytes fell "
                       f"{baseline['verified_bytes']} -> {self.verified_bytes}")
        now = {f.name: f for f in self.fns}
        for name, was in baseline.get("fns", {}).items():
            if name not in now:
                out.append(f"{name}: no longer verified at all (removed?)")
                continue
            f = now[name]
            if f.verified_bytes < was.get("verified_bytes", 0):
                out.append(f"{name}: verified bytes fell "
                           f"{was['verified_bytes']} -> {f.verified_bytes}")
            if TIERS.index(f.tier) < TIERS.index(was.get("tier", "none")):
                out.append(f"{name}: tier weakened "
                           f"{was['tier']} -> {f.tier}")
        return out

    # ---- rendering --------------------------------------------------------

    def render(self) -> str:
        pct = lambda a, b: f"{100 * a / b:.1f}%" if b else "n/a"
        lines = [
            f"verified bytes, {self.cases} case(s) per function, seed {self.seed}",
            f"  {self.verified_bytes} / {self.image_bytes} image bytes "
            f"({pct(self.verified_bytes, self.image_bytes)})",
            f"  {self.verified_bytes} / {self.oracled_bytes} bytes in oracled "
            f"functions ({pct(self.verified_bytes, self.oracled_bytes)})",
            "",
            f"  {'fn':22} {'bytes':>7} {'reached':>8} {'blocks':>9}  tier",
        ]
        for f in sorted(self.fns, key=lambda x: -x.verified_bytes):
            blocks = (f"{f.blocks_reached}/{f.blocks_total}"
                      if f.blocks_total else "-")
            lines.append(
                f"  {f.name:22} {f.total_bytes:>7} "
                f"{pct(f.verified_bytes, f.total_bytes):>8} {blocks:>9}  "
                f"{f.tier}" + (f"  — {f.note}" if f.note else ""))

        leads = [f for f in self.fns if f.verified_bytes < f.total_bytes]
        if leads:
            lines.append(f"\n{len(leads)} function(s) with unexercised bytes — "
                         f"the actionable list, in the shape `map` uses for "
                         f"unclaimed regions:")
            for f in sorted(leads, key=lambda x: x.verified_bytes - x.total_bytes):
                lines.append(f"  {f.name}: {f.total_bytes - f.verified_bytes} "
                             f"byte(s) never executed "
                             f"({f.blocks_total - f.blocks_reached} block(s))")

        caveats = ["the image denominator includes data, which cannot be "
                   "verified — it is a floor, not a target"]
        unres = sum(f.unresolved for f in self.fns)
        if unres:
            caveats.append(
                f"{unres} indirect branch(es) were not followed statically; "
                f"bytes reachable only through them are missing from the "
                f"per-function totals entirely")
        weak = [f.name for f in self.fns if f.tier == "exercised"]
        if weak:
            caveats.append(
                f"{len(weak)} function(s) are only `exercised` — the oracle "
                f"ran those bytes, but nothing has compared a port against "
                f"them (no fixture committed, no shim diffed)")
        lines.append("\ncaveats:")
        lines.extend(f"  - {c}" for c in caveats)
        return "\n".join(lines)


def measure(cfg: Config, n: int = 64, seed: int = 0,
            shim_cmd: str | None = None) -> Report:
    from . import cov
    from .denylist import DenylistedInstruction
    from .runner import Runner

    target = cfg.load_target()
    report = Report(image_bytes=len(target.lm), cases=n, seed=seed)

    verified_lin: set[int] = set()
    oracled_lin: set[int] = set()

    for name, fn in cfg.fns.items():
        if fn.generator is None:
            # Not a gap in the target — a function nobody has written cases
            # for yet. It contributes to neither numerator nor denominator,
            # and `map` is where "nobody has looked at this" belongs.
            continue

        try:
            blocks, unresolved, _dis = cov.discover(target, fn)
        except Exception as e:                      # undisassemblable entry
            report.fns.append(FnVerification(name=name, tier="none",
                                             note=f"discovery failed: {e}"))
            continue

        base = target.lin(fn.gseg, 0)
        all_bytes = {base + off for b in blocks.values()
                     for off in range(b.off, b.end)}
        oracled_lin |= all_bytes

        entry = FnVerification(
            name=name, tier="none", total_bytes=len(all_bytes),
            blocks_total=len(blocks), unresolved=len(unresolved),
        )

        try:
            result = cov.measure(cfg, name, n=n, seed=seed)
        except DenylistedInstruction as e:
            # G8: this function cannot be oracled on this backend at all.
            # Zero verified bytes is the correct contribution, and saying why
            # is the difference between a gap and a mystery.
            entry.note = f"UNVERIFIABLE — {str(e).split(',')[0].split(':')[-1].strip()}"
            report.fns.append(entry)
            continue
        except Exception as e:
            entry.note = f"sweep failed: {type(e).__name__}: {e}"
            report.fns.append(entry)
            continue

        reached = {base + off for b_off, b in result.blocks.items()
                   if b_off in result.hit for off in range(b.off, b.end)}
        entry.verified_bytes = len(reached)
        entry.blocks_reached = len(result.hit)
        entry.tier = "exercised" if reached else "none"
        verified_lin |= reached

        if entry.tier != "none" and _has_fixture(cfg, name):
            entry.tier = "fixture"
        if entry.tier in ("exercised", "fixture") and shim_cmd:
            ok, note = _diff_clean(cfg, name, n, seed, shim_cmd)
            if ok:
                entry.tier = "diffed"
            elif note:
                entry.note = note

        report.fns.append(entry)

    report.verified_bytes = len(verified_lin)
    report.oracled_bytes = len(oracled_lin)
    return report


def _has_fixture(cfg: Config, name: str) -> bool:
    """A committed fixture pins the observation at a recorded seed and n.

    Convention over configuration: `fixtures/<fn>.jsonl` beside the toml. A
    file that is merely present is weak evidence, so the tier it earns is
    weak too — it says a record exists, not that anything agrees with it.
    """
    return (cfg.root / "fixtures" / f"{name}.jsonl").exists()


def _diff_clean(cfg: Config, name: str, n: int, seed: int,
                shim_cmd: str) -> tuple[bool, str]:
    from . import diff as diff_mod
    from .runner import Runner
    from .shim import Shim, ShimError

    try:
        run = Runner(cfg, name)
        with Shim(shim_cmd) as shim:
            rep = diff_mod.run(run, shim, n=n, seed=seed, stop_after=1)
    except ShimError as e:
        return False, f"shim declined: {e}"
    except Exception as e:
        return False, f"diff failed: {type(e).__name__}: {e}"
    if rep.ok:
        return True, ""
    return False, f"{len(rep.divergences)} divergence(s) — NOT verified"


def load_baseline(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())


def save_baseline(report: Report, path: str | Path) -> None:
    Path(path).write_text(json.dumps(report.to_baseline(), indent=2) + "\n")
