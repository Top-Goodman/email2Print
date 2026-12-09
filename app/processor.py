"""Processing of one incoming mail and tracking of its print jobs.

Flow per mail
  1. parse, de-duplicate (Message-ID), check sender
  2. submit every printable attachment to CUPS (office files converted first)
  3. the JobTracker thread polls the CUPS job states via IPP and, once every
     job of the mail is final (completed/aborted/canceled) or PRINT_TIMEOUT
     has passed, sends exactly one summary confirmation for the mail.

Waiting for the printer therefore never blocks fetching the next mails.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
from datetime import datetime, timedelta

from app import ipp, mailer, printer
from app.mime_parse import ParsedMail, parse_mail
from app.sender_auth import check_sender_auth
from app.templates_engine import build_context, render_confirmation

# Mail outcome codes for the IMAP layer
ACCEPTED, DUPLICATE, REJECTED = "accepted", "duplicate", "rejected"
MAX_SEND_ATTEMPTS = 8  # retries with 1, 2, 4, ... 60 min backoff (~4 h in total)


def active_template(cfg) -> str:
    try:
        with open(cfg.active_template_file, encoding="utf-8") as f:
            name = f.read().strip()
            if name:
                return name
    except OSError:
        pass
    return cfg.confirm_template


class Processor:
    def __init__(self, cfg, db, logger):
        self.cfg, self.db, self.log = cfg, db, logger

    # ── step 1+2 ─────────────────────────────────────────────────────────────
    def handle(self, msg, raw: bytes) -> str:
        cfg, log = self.cfg, self.log
        mail: ParsedMail = parse_mail(msg, raw, cfg)
        log.info("Processing mail | from=%s | subject=%s | %d file(s)", mail.sender, mail.subject,
                 len(mail.attachments))

        if self.db.mail_known(mail.dedup_key):
            log.info("Mail %s was already processed — not printing again.", mail.dedup_key)
            return DUPLICATE

        reason = ""
        if not cfg.sender_allowed(mail.sender):
            reason = "sender not in ALLOWED_SENDERS"
        elif cfg.require_sender_auth:
            ok, why = check_sender_auth(msg, mail.sender, cfg.trusted_authserv_id)
            if not ok:
                reason = f"sender authentication failed: {why}"
        if reason:
            log.warning("Rejected mail from %s: %s", mail.sender, reason)
            self.db.add_mail(mail.dedup_key, mail.message_id, mail.sender, mail.subject, "rejected", reason=reason)
            return REJECTED

        template = active_template(cfg)
        mail_id = self.db.add_mail(mail.dedup_key, mail.message_id, mail.sender, mail.subject, "processing",
                                   template=template)

        printable = mail.printable
        if cfg.max_jobs_per_sender_per_hour > 0 and printable:
            used = self.db.sender_jobs_since(mail.sender, datetime.now() - timedelta(hours=1))
            budget = max(0, cfg.max_jobs_per_sender_per_hour - used)
            for att in printable[budget:]:
                att.skip_reason, att.skip_detail = "rate_limited", str(cfg.max_jobs_per_sender_per_hour)
                att.payload = b""

        for att in mail.attachments:
            if not att.printable:
                self.db.add_job(mail_id, mail.sender, att.filename, cfg.printer_name, "skipped",
                                reason=att.skip_reason, error=att.skip_detail, template=template)
                log.info("Skipped %s: %s %s", att.filename, att.skip_reason, att.skip_detail)
                continue
            self._print_one(mail_id, mail.sender, att, template)

        # Only now the tracker may look at it (all jobs are recorded).
        self.db.set_mail_status(mail_id, "waiting")
        return ACCEPTED

    def _print_one(self, mail_id, sender, att, template) -> None:
        cfg, log = self.cfg, self.log
        workdir = tempfile.mkdtemp(prefix="m2p-")
        try:
            path = os.path.join(workdir, f"attachment.{att.suffix or 'bin'}")
            with open(path, "wb") as f:
                f.write(att.payload)

            if att.suffix in cfg.office_types:
                if not printer.office_conversion_enabled(cfg):
                    self.db.add_job(mail_id, sender, att.filename, cfg.printer_name, "failed",
                                    reason="conversion_unavailable", template=template)
                    log.error("Cannot print %s: office conversion not available", att.filename)
                    return
                pdf, err = printer.convert_to_pdf(path, cfg.convert_timeout, log)
                if not pdf:
                    self.db.add_job(mail_id, sender, att.filename, cfg.printer_name, "failed",
                                    reason="conversion_failed", error=err, template=template)
                    log.error("Conversion of %s failed: %s", att.filename, err)
                    return
                shutil.move(pdf, path + ".pdf")
                shutil.rmtree(os.path.dirname(pdf), ignore_errors=True)
                path += ".pdf"

            res = printer.submit(path, cfg.printer_name, att.filename, cfg.cups_server, log)
            if not res.ok:
                self.db.add_job(mail_id, sender, att.filename, cfg.printer_name, "failed",
                                reason="submit_failed", error=res.error, template=template)
                log.error("Printing %s failed: %s", att.filename, res.error)
                return
            self.db.add_job(mail_id, sender, att.filename, cfg.printer_name, "pending",
                            cups_job_id=res.cups_job_id, template=template)
            log.info("Submitted %s as CUPS job %s", att.filename, res.cups_job_id)
        except Exception as exc:  # noqa: BLE001 - one broken file must not stop the others
            log.exception("Unexpected error printing %s", att.filename)
            self.db.add_job(mail_id, sender, att.filename, cfg.printer_name, "failed",
                            reason="internal_error", error=str(exc), template=template)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


# ── step 3 ───────────────────────────────────────────────────────────────────
def printer_detail(st, pstate: dict) -> str:
    """Short, sender-friendly explanation why a job did not finish."""
    detail = f"CUPS: {st.name}" + (f" ({st.error})" if st.error else "")
    if pstate.get("state"):
        detail += f"; printer {pstate['state']}"
        reasons = pstate.get("reasons") or []
        if reasons:
            detail += f" ({', '.join(reasons)})"
        # printer-state-message is usually the last filter log line (noise);
        # it is meaningful when an admin paused the queue with a reason.
        msg = pstate.get("message") or ""
        if "paused" in reasons and msg and not re.search(r"PID|filter", msg, re.IGNORECASE):
            detail += f": {msg}"
    elif pstate.get("error"):
        detail += f"; printer: {pstate['error']}"
    return detail


def _job_view(j: dict) -> dict:
    return {"filename": j["filename"], "status": j["status"], "reason": j.get("reason") or "",
            "detail": j.get("error") or "", "cups_job_id": j.get("cups_job_id")}


class JobTracker(threading.Thread):
    def __init__(self, cfg, db, logger, client: ipp.IPPClient | None = None):
        super().__init__(name="job-tracker", daemon=True)
        self.cfg, self.db, self.log = cfg, db, logger
        self.client = client or ipp.IPPClient(cfg.cups_server)
        self.stop_event = threading.Event()

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                self.log.exception("Job tracker error")
            self.stop_event.wait(self.cfg.status_poll_interval)

    def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        for mail in self.db.waiting_mails():
            self._check_mail(mail, now)

    def _check_mail(self, mail: dict, now: datetime) -> None:
        cfg = self.cfg
        if mail.get("next_attempt_at") and datetime.fromisoformat(mail["next_attempt_at"]) > now:
            return  # confirmation could not be sent, waiting for the next retry
        jobs = self.db.jobs_for_mail(mail["id"])
        timed_out = now - datetime.fromisoformat(mail["received_at"]) >= timedelta(seconds=cfg.print_timeout)
        open_jobs = 0
        for j in jobs:
            if j["status"] != "pending":
                continue
            if j["cups_job_id"] is None:
                self.db.update_job(j["id"], status="unknown", reason="state_unknown",
                                   error="CUPS job id not reported by lp")
                continue
            st = printer.get_job_state(self.client, cfg.printer_name, j["cups_job_id"])
            if st.state == ipp.JOB_COMPLETED:
                self.db.update_job(j["id"], status="success", cups_state=st.name)
            elif st.state in (ipp.JOB_ABORTED, ipp.JOB_CANCELED):
                self.db.update_job(j["id"], status="failed", reason=st.name, cups_state=st.name,
                                   error=st.message or st.reasons)
            elif st.name == "not-found":
                self.db.update_job(j["id"], status="unknown", reason="state_unknown", error=st.error)
            elif timed_out:
                pstate = printer.get_printer_state(self.client, cfg.printer_name)
                detail = printer_detail(st, pstate)
                self.db.update_job(j["id"], status="unknown", reason="timeout", cups_state=st.name, error=detail)
                self.log.warning("Job %s (%s) not finished after %ss: %s", j["cups_job_id"], j["filename"],
                                 cfg.print_timeout, detail)
            else:
                if st.name != j.get("cups_state"):
                    self.db.update_job(j["id"], cups_state=st.name)
                open_jobs += 1
        if open_jobs == 0:
            self.finalize(mail, now)

    def finalize(self, mail: dict, now: datetime | None = None) -> None:
        cfg, log = self.cfg, self.log
        now = now or datetime.now()
        attempts = mail.get("send_attempts") or 0
        jobs = [_job_view(j) for j in self.db.jobs_for_mail(mail["id"])]
        ctx = build_context(sender=mail["sender"], subject=mail["subject"], printer=cfg.printer_name,
                            mail_id=mail["id"], timestamp=mail["received_at"], jobs=jobs,
                            print_timeout=cfg.print_timeout)
        log.info("Mail %s finished: %s", mail["id"], ctx["counts"])

        if jobs or cfg.send_no_attachment_notice:
            subject, body, lang = render_confirmation(cfg.templates_dir, mail["template"] or cfg.confirm_template,
                                                      ctx, log)
            if cfg.confirm_subject:
                subject = f"{cfg.confirm_subject}: {mail['subject']}"
            subject = subject or f"Print job: {mail['subject']}"
            c = ctx["counts"]
            sent = mailer.send_mail(cfg, mail["sender"], subject, body, log, in_reply_to=mail.get("message_id") or "",
                             lang=lang, headers={"X-Mail2Print-Status":
                                                 f"printed={c['success']}; failed={c['failed']}; "
                                                 f"skipped={c['skipped']}; unknown={c['unknown']}"})
        else:
            sent = True
        problems = [j for j in jobs if j["status"] in ("failed", "unknown")]
        if problems and attempts == 0:  # only once, not on every retry
            mailer.send_admin_alert(cfg, mail, problems, log)
            mailer.notify_webhook(cfg, {
                "title": "mail2print: print problem", "sender": mail["sender"], "subject": mail["subject"],
                "printer": cfg.printer_name, "overall": ctx["overall"],
                "message": "; ".join(f"{p['filename']}: {p['status']} ({p['reason']})" for p in problems),
                "jobs": problems,
            }, log)
        if not sent and attempts + 1 < MAX_SEND_ATTEMPTS:
            delay = min(60 * 2 ** attempts, 3600)
            self.db.defer_mail(mail["id"], attempts + 1, (now + timedelta(seconds=delay)).isoformat(timespec="seconds"))
            log.warning("Confirmation for mail %s not sent, retry %d in %ds", mail["id"], attempts + 1, delay)
            return
        if not sent:
            log.error("Giving up sending the confirmation for mail %s", mail["id"])
        self.db.set_mail_status(mail["id"], "confirmed" if sent else "send_failed", confirmed=sent)
