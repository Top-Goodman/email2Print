"""Submitting files to CUPS and reading back the real job state.

`lp` exiting with 0 only means CUPS *accepted* the job. The actual outcome is
read via IPP (Get-Job-Attributes) using the job id from lp's output.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass

from app import ipp

_REQUEST_ID_RE = re.compile(r"request id is (?P<queue>\S+)-(?P<id>\d+)")


def cups_server_arg(server: str) -> str:
    """lp/lpstat -h value. Newer CUPS servers ask old clients to append
    '/version=1.1', so we always do (unless a socket path is used)."""
    server = (server or "").strip().rstrip("/")
    if not server or server.startswith("/") or "/version=" in server:
        return server
    return f"{server}/version=1.1"


def parse_request_id(output: str) -> int | None:
    m = _REQUEST_ID_RE.search(output or "")
    return int(m.group("id")) if m else None


@dataclass
class SubmitResult:
    ok: bool
    cups_job_id: int | None = None
    error: str = ""


def build_lp_cmd(server: str, printer: str, path: str, title: str) -> list[str]:
    cmd = ["lp"]
    host = cups_server_arg(server)
    if host:
        cmd += ["-h", host]
    cmd += ["-d", printer, "-t", title[:200], path]
    return cmd


def submit(path: str, printer: str, title: str, server: str, logger) -> SubmitResult:
    cmd = build_lp_cmd(server, printer, path, title)
    logger.info("Print command: %s", " ".join(cmd))
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return SubmitResult(False, error=f"lp could not be run: {exc}")
    output = (res.stdout or "") + (res.stderr or "")
    if res.returncode != 0:
        return SubmitResult(False, error=output.strip() or f"lp exit code {res.returncode}")
    job_id = parse_request_id(output)
    if job_id is None:
        # accepted, but we cannot follow it; state will be reported as unknown
        logger.warning("Could not parse job id from lp output: %r", output)
    return SubmitResult(True, cups_job_id=job_id)


# ── Office conversion ────────────────────────────────────────────────────────
def soffice_path() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def office_conversion_enabled(cfg) -> bool:
    if cfg.office_convert == "off":
        return False
    return soffice_path() is not None or cfg.office_convert == "on"


def convert_to_pdf(src: str, timeout: int, logger) -> tuple[str | None, str]:
    """Convert an office document with LibreOffice headless. Returns (pdf_path, error)."""
    exe = soffice_path()
    if not exe:
        return None, "LibreOffice (soffice) is not installed"
    outdir = tempfile.mkdtemp(prefix="m2p-conv-")
    # Separate profile dir: avoids lock conflicts and works for non-root users
    profile = tempfile.mkdtemp(prefix="m2p-lo-profile-")
    cmd = [exe, f"-env:UserInstallation=file://{profile}", "--headless", "--norestore",
           "--convert-to", "pdf", "--outdir", outdir, src]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f"conversion timed out after {timeout}s"
    except OSError as exc:
        return None, str(exc)
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    pdf = os.path.join(outdir, os.path.splitext(os.path.basename(src))[0] + ".pdf")
    if res.returncode != 0 or not os.path.exists(pdf):
        logger.error("soffice failed: %s %s", res.stdout, res.stderr)
        return None, (res.stderr or res.stdout or "conversion failed").strip()[:300]
    return pdf, ""


# ── Job state ────────────────────────────────────────────────────────────────
@dataclass
class JobState:
    state: int | None          # IPP job-state, None = could not be determined
    name: str
    reasons: str = ""
    message: str = ""
    error: str = ""

    @property
    def final(self) -> bool:
        return self.state in ipp.FINAL_JOB_STATES


def get_job_state(client: ipp.IPPClient, printer: str, job_id: int) -> JobState:
    try:
        resp = client.get_job(printer, job_id)
    except ipp.IPPError as exc:
        return JobState(None, "unreachable", error=str(exc))
    if not resp.ok:
        if resp.status == 0x0406:  # client-error-not-found: job already purged from history
            return JobState(None, "not-found", error="job no longer known to CUPS")
        return JobState(None, "error", error=f"IPP status 0x{resp.status:04x}")
    a = resp.attributes
    state = a.get("job-state")
    reasons = a.get("job-state-reasons", "")
    reasons = ", ".join(reasons) if isinstance(reasons, list) else str(reasons or "")
    msg = a.get("job-printer-state-message") or a.get("job-state-message") or ""
    return JobState(state if isinstance(state, int) else None,
                    ipp.JOB_STATE_NAMES.get(state, str(state)), reasons, str(msg))


def get_printer_state(client: ipp.IPPClient, printer: str) -> dict:
    try:
        resp = client.get_printer(printer)
    except ipp.IPPError as exc:
        return {"reachable": False, "error": str(exc)}
    if not resp.ok:
        return {"reachable": True, "error": f"IPP status 0x{resp.status:04x} (queue '{printer}' missing?)"}
    a = resp.attributes
    reasons = a.get("printer-state-reasons", "")
    reasons = reasons if isinstance(reasons, list) else [reasons] if reasons else []
    markers = []
    names, levels = a.get("marker-names"), a.get("marker-levels")
    if names is not None and levels is not None:
        names = names if isinstance(names, list) else [names]
        levels = levels if isinstance(levels, list) else [levels]
        markers = [{"name": n, "level": lv} for n, lv in zip(names, levels, strict=False)]
    return {
        "reachable": True,
        "state": ipp.PRINTER_STATE_NAMES.get(a.get("printer-state"), str(a.get("printer-state"))),
        "reasons": [r for r in reasons if r and r != "none"],
        "message": a.get("printer-state-message", ""),
        "accepting": a.get("printer-is-accepting-jobs", None),
        "model": a.get("printer-make-and-model", ""),
        "markers": markers,
    }
