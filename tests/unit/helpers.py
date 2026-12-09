import logging
from types import SimpleNamespace

from app.config import load_config

LOG = logging.getLogger("test")

BASE_ENV = {
    "IMAP_SERVER": "imap.test", "EMAIL_ACCOUNT": "print@example.test", "EMAIL_PASSWORD": "x",
    "PRINTER_NAME": "testprinter", "ALLOWED_SENDERS": "alice@example.test", "SMTP_SERVER": "smtp.test",
}


def make_cfg(tmp_path, **env):
    e = dict(BASE_ENV, DATA_DIR=str(tmp_path / "data"), LOG_DIR=str(tmp_path / "logs"),
             TEMPLATES_DIR=str(tmp_path / "templates"))
    e.update({k: str(v) for k, v in env.items()})
    return load_config(e)


class FakeIPP:
    """Stands in for ipp.IPPClient: job states keyed by CUPS job id."""

    def __init__(self, states=None, printer_state=3, printer_message=""):
        self.states = states or {}
        self.printer_state, self.printer_message = printer_state, printer_message

    def get_job(self, printer, job_id):
        from app.ipp import IPPError, IPPResponse
        st = self.states.get(job_id)
        if st == "error":
            raise IPPError("connection refused")
        if st is None:
            return IPPResponse(0x0406, {})
        return IPPResponse(0, {"job-state": st, "job-state-reasons": "none",
                               "job-printer-state-message": "simulated" if st in (7, 8) else ""})

    def get_printer(self, printer):
        from app.ipp import IPPResponse
        return IPPResponse(0, {"printer-state": self.printer_state,
                               "printer-state-reasons": getattr(self, "reasons", None) or "none",
                               "printer-state-message": self.printer_message, "printer-is-accepting-jobs": True})


def sent_mails(monkeypatch):
    """Capture mails instead of sending them."""
    box = []

    def fake_send(cfg, to, subject, body, logger, **kw):
        box.append(SimpleNamespace(to=to, subject=subject, body=body, **kw))
        return True
    monkeypatch.setattr("app.mailer.send_mail", fake_send)
    return box
