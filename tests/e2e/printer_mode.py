"""Switch the simulated printer "testprinter" in the test CUPS container.

    python tests/e2e/printer_mode.py <mode>

Modes
  pdf        normal: virtual PDF printer (cups-pdf), output in test-output/printed
  offline    backend reports "printer offline" -> queue stops, job stays pending
  disabled   queue stopped by cupsdisable        -> job stays pending ("hängt")
  rejecting  queue rejects new jobs (cupsreject) -> lp fails immediately
  abort      backend fails, error policy abort   -> job state "aborted"
  cancel     backend cancels the job             -> job state "canceled"
  hang       backend never finishes              -> job stuck "processing"
  status     show queue and job status
"""
from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
COMPOSE = ["docker", "compose", "-f", os.path.join(ROOT, "docker-compose.test.yml")]
QUEUE = "testprinter"


def cups(*args: str, check: bool = True) -> str:
    res = subprocess.run(COMPOSE + ["exec", "-T", "cups", *args], capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} failed: {res.stderr.strip()}")
    return res.stdout


def reset() -> None:
    """Back to a clean, working PDF queue; drops any queued/stuck job first."""
    cups("cancel", "-a", QUEUE, check=False)
    cups("lpadmin", "-p", QUEUE, "-v", "cups-pdf:/")
    cups("cupsenable", QUEUE)
    cups("cupsaccept", QUEUE)


def set_mode(mode: str) -> None:
    reset()
    if mode == "pdf":
        return
    if mode == "disabled":
        cups("cupsdisable", "-r", "simulated: printer switched off", QUEUE)
    elif mode == "rejecting":
        cups("cupsreject", "-r", "simulated: queue rejects jobs", QUEUE)
    elif mode in ("offline", "abort", "cancel", "hang"):
        cups("lpadmin", "-p", QUEUE, "-v", f"simfail:/{mode}")
    else:
        raise SystemExit(f"unknown mode {mode!r}")


def status() -> str:
    return cups("lpstat", "-l", "-p", QUEUE, check=False) + cups("lpstat", "-W", "all", "-o", QUEUE, check=False)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    if sys.argv[1] == "status":
        print(status())
    else:
        set_mode(sys.argv[1])
        print(f"{QUEUE}: mode {sys.argv[1]}")
