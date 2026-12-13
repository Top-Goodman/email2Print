"""Outgoing mail (confirmations, admin alerts) and optional webhook."""
from __future__ import annotations

import json
import smtplib
import ssl
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from app.templates_engine import html_to_text


def send_mail(cfg, to_email: str, subject: str, body: str, logger, *, in_reply_to: str = "",
              headers: dict | None = None, lang: str = "") -> bool:
    if not cfg.smtp_server:
        logger.warning("SMTP_SERVER not set — not sending mail to %s", to_email)
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.from_address
    msg["To"] = to_email
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=(cfg.from_address.rsplit("@", 1)[-1] or None))
    # Avoid mail loops with other auto-responders (RFC 3834)
    msg["Auto-Submitted"] = "auto-replied" if in_reply_to else "auto-generated"
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    if lang:
        msg["Content-Language"] = lang
    for k, v in (headers or {}).items():
        msg[k] = v

    if body.lstrip().startswith("<"):
        msg.set_content(html_to_text(body))
        msg.add_alternative(body, subtype="html")
    else:
        msg.set_content(body)

    try:
        ctx = ssl.create_default_context()
        if not cfg.smtp_tls_verify:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        if cfg.smtp_security == "ssl":
            server = smtplib.SMTP_SSL(cfg.smtp_server, cfg.smtp_port, timeout=30, context=ctx)
        else:
            server = smtplib.SMTP(cfg.smtp_server, cfg.smtp_port, timeout=30)
        with server:
            if cfg.smtp_security == "starttls":
                server.starttls(context=ctx)
            if cfg.smtp_username and cfg.smtp_password:
                server.login(cfg.smtp_username, cfg.smtp_password)
            server.send_message(msg)
        logger.info("Mail sent to %s | subject: %s", to_email, subject)
        return True
    except ssl.SSLCertVerificationError as exc:
        logger.error("Failed to send mail to %s: SMTP server certificate not trusted (%s). Use the server's "
                     "host name from its certificate, or set SMTP_TLS_VERIFY=false for a self-signed "
                     "certificate (the version before this one did not verify at all).", to_email, exc)
        return False
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to send mail to %s: %s", to_email, exc)
        return False


def send_admin_alert(cfg, mail: dict, problems: list[dict], logger) -> None:
    if not cfg.admin_email or not problems:
        return
    lines = ["mail2print — print problem report", "=" * 44,
             f"Mail ID  : {mail['id']}", f"Sender   : {mail['sender']}",
             f"Subject  : {mail['subject']}", f"Printer  : {cfg.printer_name}", ""]
    for p in problems:
        lines.append(f"- {p['filename']}: {p['status']} / {p['reason']}"
                     f"{' / CUPS job ' + str(p['cups_job_id']) if p.get('cups_job_id') else ''}")
        if p.get("detail"):
            lines.append(f"    {p['detail']}")
    lines += ["", "Hint: check the queue with 'lpstat -l -p <queue>' and the CUPS error log."]
    send_mail(cfg, cfg.admin_email, f"[mail2print] Print problem — {mail['subject'][:60]}",
              "\n".join(lines), logger)


def notify_webhook(cfg, event: dict, logger) -> None:
    """POST a small JSON document (works with Home Assistant webhooks, ntfy, Gotify, ...)."""
    if not cfg.webhook_url:
        return
    data = json.dumps(event, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(cfg.webhook_url, data=data, method="POST", headers={
        "Content-Type": "application/json", "Title": event.get("title", "mail2print"),
    })
    try:
        urllib.request.urlopen(req, timeout=10).read()  # noqa: S310 - URL is admin configured
    except Exception as exc:  # noqa: BLE001
        logger.warning("Webhook failed: %s", exc)
