"""Driving a port shim: the live-comparison side of `diff` and `shrink`.

The shim is a process the *port* provides. It reads JSONL cases on stdin and
answers with JSONL outputs on stdout, mapping variable names onto the
reimplementation. One long-lived process per run, so startup is paid once.

The normative description of the wire format is docs/shim-protocol.md; this
module implements it. Protocol changes edit that doc first (B7).
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from typing import Any

from .fixture import FORMAT_VERSION


class ShimError(RuntimeError):
    """The shim violated the protocol, died, or refused the header."""


@dataclass
class ShimResult:
    """One answer. Exactly one of `out` / `skip` is meaningful."""
    out: dict[str, Any] | None = None
    skip: bool = False
    error: str | None = None


class Shim:
    """A running port shim. Use as a context manager.

    >>> with Shim("./oracle-shim") as s:            # doctest: +SKIP
    ...     s.open("powertrain_step", in_cols, out_cols, setup)
    ...     s.eval({"speed": 42})
    """

    def __init__(self, cmd: str) -> None:
        self.cmd = cmd
        self.proc = subprocess.Popen(
            cmd, shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, bufsize=1,      # line buffered; stderr passes through
        )
        self._opened = False

    # ---- protocol ---------------------------------------------------------

    def open(self, fn: str, in_cols: list[str], out_cols: list[str],
             setup: dict[str, Any]) -> None:
        """Send the header and wait for the shim's acknowledgement."""
        self._send({"binoracle": FORMAT_VERSION, "fn": fn,
                    "in": in_cols, "out": out_cols, "setup": setup})
        reply = self._recv("header acknowledgement")
        if not reply.get("ok"):
            raise ShimError(f"shim refused the header: "
                            f"{reply.get('error', reply)}")
        self._opened = True

    def eval(self, case: dict[str, Any]) -> ShimResult:
        """Send one case; return the shim's answer."""
        if not self._opened:
            raise ShimError("eval() before open()")
        self._send({"in": case})
        reply = self._recv("case answer")
        if reply.get("skip"):
            return ShimResult(skip=True, error=reply.get("error"))
        if "out" not in reply:
            raise ShimError(f"answer has neither 'out' nor 'skip': {reply}")
        return ShimResult(out=reply["out"])

    def close(self) -> int:
        """Close stdin (EOF ends the run) and reap the process."""
        if self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                return self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                return self.proc.wait()
        return self.proc.returncode

    # ---- plumbing ---------------------------------------------------------

    def _send(self, msg: dict) -> None:
        try:
            self.proc.stdin.write(json.dumps(msg, separators=(",", ":")) + "\n")
            self.proc.stdin.flush()
        except BrokenPipeError:
            raise ShimError(f"shim exited before reading input "
                            f"(status {self.proc.wait()}); command: {self.cmd}") from None

    def _recv(self, what: str) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            raise ShimError(f"shim closed stdout while awaiting {what} "
                            f"(status {self.proc.wait()}); command: {self.cmd}")
        try:
            reply = json.loads(line)
        except json.JSONDecodeError as e:
            raise ShimError(f"shim wrote non-JSON while awaiting {what}: "
                            f"{line.strip()!r}") from e
        if not isinstance(reply, dict):
            raise ShimError(f"shim answer is not an object: {line.strip()!r}")
        return reply

    def __enter__(self) -> "Shim":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
