"""Process launcher (replaces supervisord): starts the mail worker and the web
UI, restarts them when they exit and forwards SIGTERM/SIGINT.

Children inherit stdout/stderr, so their output ends up in `docker logs`
even when running as an unprivileged user (supervisord had to reopen
/dev/stdout, which fails with EACCES after dropping root).
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time


def commands() -> dict[str, list[str]]:
    cmds = {"worker": [sys.executable, "-m", "app.main"]}
    if os.getenv("WEBUI_ENABLED", "true").strip().lower() not in ("false", "0", "no", "off"):
        cmds["webui"] = [sys.executable, "-m", "uvicorn", "app.webui.server:app", "--host",
                         os.getenv("WEBUI_HOST", "0.0.0.0"), "--port", os.getenv("WEBUI_PORT", "635"),
                         "--no-server-header", "--log-level", "warning"]
    return cmds


def main() -> int:
    cmds = commands()
    procs: dict[str, subprocess.Popen] = {}
    backoff = {name: 1.0 for name in cmds}
    started = {name: 0.0 for name in cmds}
    stopping = False

    def stop(signum, frame):  # noqa: ARG001
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    while not stopping:
        for name, cmd in cmds.items():
            p = procs.get(name)
            if p is not None and p.poll() is None:
                continue
            if p is not None:
                # quick crash -> back off, long run -> reset
                backoff[name] = 1.0 if time.time() - started[name] > 60 else min(backoff[name] * 2, 60)
                print(f"[run] {name} exited with {p.returncode}, restarting in {backoff[name]:.0f}s", flush=True)
                procs.pop(name)
                started[name] = time.time() + backoff[name]
                continue
            if time.time() >= started[name]:
                procs[name] = subprocess.Popen(cmd)
                started[name] = time.time()
                print(f"[run] started {name} (pid {procs[name].pid})", flush=True)
        time.sleep(0.5)

    for p in procs.values():
        p.terminate()
    deadline = time.time() + 10
    for p in procs.values():
        try:
            p.wait(timeout=max(0.1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())
