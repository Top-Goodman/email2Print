"""Rendering of confirmation mail templates (Jinja2, *.j2).

Templates can be edited in the web UI, which has no strong trust boundary, so
they are rendered in Jinja2's SandboxedEnvironment: no access to Python
internals (no `{{ cycler.__init__.__globals__.os.popen(...) }}`).

A template may define, at top level:
    {% set subject = "..." %}   localized mail subject
    {% set lang = "de" %}       Content-Language of the mail
"""
from __future__ import annotations

import html
import os
import re

from jinja2 import FileSystemLoader, TemplateError, TemplateNotFound
from jinja2.sandbox import SandboxedEnvironment

from app.config import DEFAULT_TEMPLATE

TEMPLATE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}\.(j2|txt)$")


def make_env(templates_dir: str) -> SandboxedEnvironment:
    return SandboxedEnvironment(loader=FileSystemLoader(templates_dir), autoescape=True)


def _fallback_text(ctx: dict) -> str:
    lines = [f"Print job summary for: {ctx.get('subject', '')}", ""]
    for j in ctx.get("jobs", []):
        extra = f" ({j.get('reason')}{': ' + j['detail'] if j.get('detail') else ''})" if j.get("reason") else ""
        lines.append(f"- {j.get('filename')}: {j.get('status')}{extra}")
    if not ctx.get("jobs"):
        lines.append("No printable attachment found.")
    lines += ["", f"Printer: {ctx.get('printer')}", f"Reference: {ctx.get('job_id')}"]
    return "\n".join(lines)


def render_confirmation(templates_dir: str, name: str, ctx: dict, logger=None) -> tuple[str, str, str]:
    """Returns (subject, body, lang). Falls back to the default template and
    finally to plain text, so a broken template never blocks a confirmation."""
    env = make_env(templates_dir)
    for candidate in dict.fromkeys([name, DEFAULT_TEMPLATE]):
        if not candidate or not TEMPLATE_NAME_RE.match(candidate):
            continue
        try:
            tpl = env.get_template(candidate)
            body = tpl.render(**ctx)
            module = tpl.make_module(ctx)
            return (str(getattr(module, "subject", "") or ""), body, str(getattr(module, "lang", "") or ""))
        except TemplateNotFound:
            if logger:
                logger.warning("Template %s not found, falling back", candidate)
        except TemplateError as exc:
            if logger:
                logger.error("Template %s failed to render: %s", candidate, exc)
    return "", _fallback_text(ctx), ""


def render_string(source: str, ctx: dict) -> str:
    """Sandboxed rendering of an unsaved template (web UI preview)."""
    env = SandboxedEnvironment(autoescape=True)
    return env.from_string(source).render(**ctx)


def html_to_text(body: str) -> str:
    """Crude plain-text alternative for HTML mails."""
    body = re.sub(r"(?is)<(style|script|head)[^>]*>.*?</\1>", "", body)
    body = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|h[1-6]|li)>", "\n", body)
    body = re.sub(r"(?i)</t[dh]>", "  ", body)
    body = re.sub(r"<[^>]+>", "", body)
    body = html.unescape(body)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in body.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


def sample_context() -> dict:
    """Example data for previews in the web UI."""
    jobs = [
        {"filename": "Rechnung_2026.pdf", "status": "success", "reason": "", "detail": ""},
        {"filename": "Brief.docx", "status": "failed", "reason": "aborted", "detail": "paper jam"},
        {"filename": "setup.exe", "status": "skipped", "reason": "type_not_allowed", "detail": ".exe"},
        {"filename": "Foto.jpg", "status": "unknown", "reason": "timeout", "detail": "printer stopped"},
    ]
    return build_context(sender="user@example.com", subject="Bitte drucken", printer="Office-Printer",
                         mail_id="a1b2c3d4e5f6", timestamp="2026-01-01T12:00:00", jobs=jobs)


def build_context(*, sender: str, subject: str, printer: str, mail_id: str, timestamp: str,
                  jobs: list[dict], print_timeout: int = 300) -> dict:
    counts = {s: sum(1 for j in jobs if j["status"] == s) for s in ("success", "failed", "skipped", "unknown")}
    if counts["failed"]:
        overall = "partial" if counts["success"] else "failed"
    elif counts["unknown"]:
        overall = "unknown"
    elif counts["success"]:
        overall = "success"
    else:
        overall = "nothing"
    printed = [j["filename"] for j in jobs if j["status"] == "success"]
    return {
        "sender": sender, "subject": subject, "printer": printer, "timestamp": timestamp,
        "job_id": mail_id, "mail_id": mail_id, "jobs": jobs, "counts": counts, "overall": overall,
        "print_timeout": print_timeout,
        # legacy variables for old single-file templates
        "filename": ", ".join(printed or [j["filename"] for j in jobs]) or "-",
        "status": "success" if overall == "success" else ("unknown" if overall == "unknown" else "failed"),
    }


def safe_template_path(templates_dir: str, name: str) -> str | None:
    """Absolute path of a template file, or None if the name is not allowed."""
    if not TEMPLATE_NAME_RE.match(name or ""):
        return None
    base = os.path.realpath(templates_dir)
    path = os.path.realpath(os.path.join(base, name))
    if os.path.dirname(path) != base:
        return None
    return path
