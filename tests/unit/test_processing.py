import email
import os
import shutil
from datetime import datetime, timedelta

import pytest
import testdata as td
from unit.helpers import LOG, FakeIPP, make_cfg, sent_mails

from app import printer
from app.db import DB
from app.processor import ACCEPTED, DUPLICATE, REJECTED, JobTracker, Processor

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ALICE = "alice@example.test"


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = make_cfg(tmp_path, OFFICE_CONVERT="off", CONFIRM_TEMPLATE="default_de.j2")
    shutil.copytree(os.path.join(ROOT, "templates"), cfg.templates_dir)
    db = DB(cfg.db_path)
    submitted = []

    def fake_submit(path, prn, title, server, logger):
        submitted.append(title)
        return printer.SubmitResult(True, cups_job_id=len(submitted))
    monkeypatch.setattr(printer, "submit", fake_submit)
    box = sent_mails(monkeypatch)
    return cfg, db, submitted, box


def handle(proc, msg):
    raw = msg.as_bytes()
    return proc.handle(email.message_from_bytes(raw), raw)


def test_four_pdfs_one_summary_after_all_completed(env):
    cfg, db, submitted, box = env
    proc = Processor(cfg, db, LOG)
    assert handle(proc, td.mail_pdfs(ALICE, "t", 4)) == ACCEPTED
    assert len(submitted) == 4
    ipp = FakeIPP({1: 9, 2: 9, 3: 5, 4: 9})  # job 3 still processing
    tracker = JobTracker(cfg, db, LOG, client=ipp)
    tracker.tick()
    assert box == []  # not all jobs final yet -> no confirmation
    ipp.states[3] = 9
    tracker.tick()
    assert len(box) == 1
    mail = box[0]
    assert mail.to == ALICE
    assert mail.subject.startswith("Gedruckt: ")
    assert mail.headers["X-Mail2Print-Status"] == "printed=4; failed=0; skipped=0; unknown=0"
    for i in range(1, 5):
        assert f"t_doc{i}.pdf" in mail.body
    tracker.tick()
    assert len(box) == 1  # never twice


def test_aborted_and_canceled_are_failures(env):
    cfg, db, _, box = env
    handle(Processor(cfg, db, LOG), td.mail_pdfs(ALICE, "t", 2))
    JobTracker(cfg, db, LOG, client=FakeIPP({1: 8, 2: 7})).tick()
    assert box[0].headers["X-Mail2Print-Status"] == "printed=0; failed=2; skipped=0; unknown=0"
    assert "Druck abgebrochen" in box[0].body and "Druck storniert" in box[0].body
    assert box[0].subject.startswith("Druck fehlgeschlagen")


def test_timeout_reports_unknown_not_success(env):
    cfg, db, _, box = env
    handle(Processor(cfg, db, LOG), td.mail_pdfs(ALICE, "t", 1))
    ipp = FakeIPP({1: 3}, printer_state=5, printer_message="switched off for maintenance")
    ipp.reasons = ["paused"]
    tracker = JobTracker(cfg, db, LOG, client=ipp)
    tracker.tick()
    assert box == []
    tracker.tick(now=datetime.now() + timedelta(seconds=cfg.print_timeout + 1))
    assert box[0].headers["X-Mail2Print-Status"] == "printed=0; failed=0; skipped=0; unknown=1"
    assert "printer stopped (paused): switched off for maintenance" in box[0].body
    assert box[0].subject.startswith("Druckstatus unklar")


def test_cups_unreachable_keeps_waiting_until_timeout(env):
    cfg, db, _, box = env
    handle(Processor(cfg, db, LOG), td.mail_pdfs(ALICE, "t", 1))
    tracker = JobTracker(cfg, db, LOG, client=FakeIPP({1: "error"}))
    tracker.tick()
    assert box == []


def test_mixed_mail_lists_skipped_files(env):
    cfg, db, submitted, box = env
    handle(Processor(cfg, db, LOG), td.mail_mixed(ALICE, "t"))
    # docx cannot be converted (OFFICE_CONVERT=off) -> failed without submitting
    assert submitted == ["t_dokument.pdf", "t_foto.jpg"]
    JobTracker(cfg, db, LOG, client=FakeIPP({1: 9, 2: 9})).tick()
    body = box[0].body
    assert box[0].headers["X-Mail2Print-Status"] == "printed=2; failed=1; skipped=2; unknown=0"
    assert "Dateityp nicht erlaubt" in body and "t_setup.exe" in body and "t_archiv.zip" in body
    assert box[0].subject.startswith("Teilweise gedruckt")


def test_no_attachment_notice(env):
    cfg, db, _, box = env
    handle(Processor(cfg, db, LOG), td.mail_no_attachment(ALICE, "t"))
    JobTracker(cfg, db, LOG, client=FakeIPP()).tick()
    assert box[0].subject.startswith("Nichts gedruckt")


def test_duplicate_message_id_not_printed_twice(env):
    cfg, db, submitted, _ = env
    proc = Processor(cfg, db, LOG)
    msg = td.mail_pdfs(ALICE, "t", 1)
    assert handle(proc, msg) == ACCEPTED
    assert handle(proc, msg) == DUPLICATE
    assert len(submitted) == 1


def test_unknown_sender_rejected_silently(env):
    cfg, db, submitted, box = env
    proc = Processor(cfg, db, LOG)
    assert handle(proc, td.mail_pdfs("mallory@evil.test", "t", 1)) == REJECTED
    JobTracker(cfg, db, LOG, client=FakeIPP()).tick()
    assert submitted == [] and box == []


def test_require_sender_auth(env):
    cfg, db, submitted, _ = env
    cfg.require_sender_auth = True
    proc = Processor(cfg, db, LOG)
    msg = td.mail_pdfs(ALICE, "t", 1)
    assert handle(proc, msg) == REJECTED  # no Authentication-Results at all
    msg = td.mail_pdfs(ALICE, "t2", 1)
    msg["Authentication-Results"] = "mx.example.test; dmarc=pass header.from=example.test"
    assert handle(proc, msg) == ACCEPTED


def test_rate_limit(env):
    cfg, db, submitted, _ = env
    cfg.max_jobs_per_sender_per_hour = 3
    proc = Processor(cfg, db, LOG)
    handle(proc, td.mail_pdfs(ALICE, "a", 2))
    handle(proc, td.mail_pdfs(ALICE, "b", 2))
    assert len(submitted) == 3
    jobs = db.list_jobs(status="skipped")[0]
    assert jobs[0]["reason"] == "rate_limited"


def test_submit_failure_reported(env, monkeypatch):
    cfg, db, _, box = env
    monkeypatch.setattr(printer, "submit", lambda *a, **k: printer.SubmitResult(False, error="queue rejects jobs"))
    handle(Processor(cfg, db, LOG), td.mail_pdfs(ALICE, "t", 1))
    JobTracker(cfg, db, LOG, client=FakeIPP()).tick()
    assert "queue rejects jobs" in box[0].body
    assert box[0].headers["X-Mail2Print-Status"].startswith("printed=0; failed=1")


def test_admin_alert_and_webhook_on_failure(env, monkeypatch):
    cfg, db, _, box = env
    cfg.admin_email = "admin@example.test"
    cfg.webhook_url = "http://hook.test/x"
    hooks = []
    monkeypatch.setattr("app.mailer.notify_webhook", lambda c, ev, log: hooks.append(ev))
    handle(Processor(cfg, db, LOG), td.mail_pdfs(ALICE, "t", 1))
    JobTracker(cfg, db, LOG, client=FakeIPP({1: 8})).tick()
    assert [m.to for m in box] == [ALICE, "admin@example.test"]
    assert hooks and hooks[0]["overall"] == "failed"


def test_english_and_spanish_templates(env):
    cfg, db, _, box = env
    for tpl in ("default_en.j2", "default_es.j2", "fancy.j2"):
        cfg.confirm_template = tpl
        handle(Processor(cfg, db, LOG), td.mail_pdfs(ALICE, tpl, 1))
    JobTracker(cfg, db, LOG, client=FakeIPP({1: 9, 2: 9, 3: 9})).tick()
    assert [m.subject.split(":")[0] for m in box] == ["Printed", "Impreso", "Printed"]
    assert [m.lang for m in box] == ["en", "es", "en"]


def test_confirmation_retried_when_smtp_fails(env, monkeypatch):
    cfg, db, _, _ = env
    cfg.admin_email = "admin@example.test"
    calls = []
    monkeypatch.setattr("app.mailer.send_mail", lambda c, to, *a, **k: calls.append(to) or False)
    handle(Processor(cfg, db, LOG), td.mail_pdfs(ALICE, "t", 1))
    tracker = JobTracker(cfg, db, LOG, client=FakeIPP({1: 8}))
    t0 = datetime.now()
    tracker.tick(now=t0)
    assert calls == [ALICE, "admin@example.test"]
    tracker.tick(now=t0 + timedelta(seconds=10))
    assert len(calls) == 2  # backoff: no retry yet
    monkeypatch.setattr("app.mailer.send_mail", lambda c, to, *a, **k: calls.append(to) or True)
    tracker.tick(now=t0 + timedelta(seconds=61))
    assert calls[2:] == [ALICE]  # retried, admin alert not repeated
    assert db.waiting_mails() == []


def test_printer_detail_hides_filter_noise():
    from app.printer import JobState
    from app.processor import printer_detail
    st = JobState(3, "pending")
    noisy = {"state": "stopped", "reasons": ["paused"], "message": "ppdFilterEmitJCL: Filter function (PID 1) started."}
    assert printer_detail(st, noisy) == "CUPS: pending; printer stopped (paused)"
    admin = {"state": "stopped", "reasons": ["paused"], "message": "Toner wird getauscht"}
    assert printer_detail(st, admin).endswith(": Toner wird getauscht")
