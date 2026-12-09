"""Docker HEALTHCHECK: web UI answers and the last successful IMAP poll is recent."""
import os
import sys
import urllib.request
from datetime import datetime

from app.config import load_config


def main() -> int:
    cfg = load_config(require_mail=False)
    if os.getenv("WEBUI_ENABLED", "true").lower() not in ("false", "0", "no", "off"):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{cfg.webui_port}/healthz", timeout=5).read()
        except Exception as exc:  # noqa: BLE001
            print(f"web UI not reachable: {exc}")
            return 1
    max_age = max(3 * cfg.sleep_time, 300)
    try:
        with open(cfg.heartbeat_file) as f:
            age = (datetime.now() - datetime.fromisoformat(f.read().strip())).total_seconds()
    except (OSError, ValueError):
        print("no successful IMAP poll yet")
        return 1
    if age > max_age:
        print(f"last successful IMAP poll {age:.0f}s ago (> {max_age}s)")
        return 1
    print(f"ok, last IMAP poll {age:.0f}s ago")
    return 0


if __name__ == "__main__":
    sys.exit(main())
