"""Central configuration, read once from environment variables.

Both processes (mail worker and web UI) use this module so that defaults and
validation live in one place.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping

DEFAULT_TEMPLATE = "default_en.j2"


class ConfigError(ValueError):
    pass


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _list(value: str | None) -> list[str]:
    return [x.strip().lower() for x in (value or "").split(",") if x.strip()]


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


@dataclass
class Config:
    # paths
    data_dir: str = "/app/data"
    log_dir: str = "/app/logs"
    templates_dir: str = "/app/templates"
    # IMAP
    imap_server: str = ""
    imap_port: int = 993
    imap_security: str = "ssl"            # ssl | starttls | none
    email_account: str = ""
    email_password: str = ""
    imap_folder: str = "INBOX"
    imap_printed_folder: str = ""         # move processed mails here (empty: keep, mark \Seen)
    imap_failed_folder: str = ""          # move rejected/broken mails here (empty: keep, mark \Seen + \Flagged)
    sleep_time: int = 60
    # SMTP
    smtp_server: str = ""
    smtp_port: int = 587
    smtp_security: str = "starttls"       # starttls | ssl | none
    smtp_tls_verify: bool = True
    smtp_username: str = ""
    smtp_password: str = ""
    from_address: str = ""
    confirm_subject: str = ""             # empty: subject comes from the template
    confirm_template: str = DEFAULT_TEMPLATE
    admin_email: str = ""
    send_no_attachment_notice: bool = True
    # printing
    printer_name: str = ""
    cups_server: str = ""
    print_timeout: int = 300
    status_poll_interval: float = 3.0
    allowed_types: list[str] = field(default_factory=lambda: ["pdf", "png", "jpg", "jpeg", "docx"])
    office_types: list[str] = field(default_factory=lambda: ["doc", "docx", "odt", "rtf", "xls", "xlsx", "ods",
                                                            "ppt", "pptx", "odp"])
    office_convert: str = "auto"          # auto | on | off
    convert_timeout: int = 120
    max_attachment_mb: int = 25
    max_attachments_per_mail: int = 20
    max_jobs_per_sender_per_hour: int = 0  # 0 = unlimited
    inline_image_max_kb: int = 200        # cid-referenced images smaller than this are treated as signature
    min_image_kb: int = 0                 # drop any image attachment smaller than this (0 = off)
    # security
    allowed_senders: list[str] = field(default_factory=list)
    allow_all_senders: bool = False
    require_sender_auth: bool = False
    trusted_authserv_id: str = ""
    # misc
    job_history_days: int = 365
    webhook_url: str = ""
    webui_port: int = 635
    webui_username: str = ""
    webui_password: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def db_path(self) -> str:
        return os.path.join(self.data_dir, "mail2print.db")

    @property
    def heartbeat_file(self) -> str:
        return os.path.join(self.data_dir, "heartbeat")

    @property
    def active_template_file(self) -> str:
        return os.path.join(self.data_dir, "active_template.txt")

    @property
    def log_file(self) -> str:
        return os.path.join(self.log_dir, "email2print.log")

    def sender_allowed(self, addr: str) -> bool:
        addr = (addr or "").lower()
        if not self.allowed_senders:
            return self.allow_all_senders
        domain = addr.rsplit("@", 1)[-1] if "@" in addr else ""
        for entry in self.allowed_senders:
            if entry == addr:
                return True
            # "@example.com" allows a whole domain
            if entry.startswith("@") and domain == entry[1:]:
                return True
        return False


def load_config(env: Mapping[str, str] | None = None, *, require_mail: bool = True) -> Config:
    env = os.environ if env is None else env
    g = lambda name, default="": (env.get(name) or default).strip()  # noqa: E731

    c = Config()
    c.data_dir = g("DATA_DIR", c.data_dir)
    c.log_dir = g("LOG_DIR", c.log_dir)
    c.templates_dir = g("TEMPLATES_DIR", c.templates_dir)

    c.imap_server = g("IMAP_SERVER")
    c.imap_port = _int(env, "IMAP_PORT", 993)
    c.imap_security = g("IMAP_SECURITY", "ssl").lower()
    c.email_account = g("EMAIL_ACCOUNT")
    c.email_password = env.get("EMAIL_PASSWORD") or ""
    c.imap_folder = g("IMAP_FOLDER", "INBOX")
    c.imap_printed_folder = g("IMAP_PRINTED_FOLDER")
    c.imap_failed_folder = g("IMAP_FAILED_FOLDER")
    c.sleep_time = max(5, _int(env, "SLEEP_TIME", 60))

    c.smtp_server = g("SMTP_SERVER")
    c.smtp_port = _int(env, "SMTP_PORT", 587)
    c.smtp_security = g("SMTP_SECURITY", "ssl" if c.smtp_port == 465 else "starttls").lower()
    c.smtp_tls_verify = _bool(env.get("SMTP_TLS_VERIFY"), default=True)
    c.smtp_username = g("SMTP_USERNAME") or c.email_account
    c.smtp_password = env.get("SMTP_PASSWORD") or c.email_password
    c.from_address = g("FROM_ADDRESS") or c.email_account
    c.confirm_subject = g("CONFIRM_SUBJECT")
    c.confirm_template = g("CONFIRM_TEMPLATE", DEFAULT_TEMPLATE)
    c.admin_email = g("ADMIN_EMAIL")
    c.send_no_attachment_notice = _bool(env.get("SEND_NO_ATTACHMENT_NOTICE"), True)

    c.printer_name = g("PRINTER_NAME")
    c.cups_server = g("CUPS_SERVER")
    c.print_timeout = max(5, _int(env, "PRINT_TIMEOUT", 300))
    if env.get("ALLOWED_ATTACHMENT_TYPES") is not None and env.get("ALLOWED_ATTACHMENT_TYPES").strip():
        c.allowed_types = [x.lstrip(".") for x in _list(env.get("ALLOWED_ATTACHMENT_TYPES"))]
    c.office_convert = g("OFFICE_CONVERT", "auto").lower()
    c.convert_timeout = _int(env, "CONVERT_TIMEOUT", 120)
    c.max_attachment_mb = _int(env, "MAX_ATTACHMENT_MB", 25)
    c.max_attachments_per_mail = _int(env, "MAX_ATTACHMENTS_PER_MAIL", 20)
    c.max_jobs_per_sender_per_hour = _int(env, "MAX_JOBS_PER_SENDER_PER_HOUR", 0)
    c.inline_image_max_kb = _int(env, "INLINE_IMAGE_MAX_KB", 200)
    c.min_image_kb = _int(env, "MIN_IMAGE_KB", 0)

    # ALLOWED_SENDERS is the new name; ALLOWED_RECIPIENTS stays as fallback.
    if (env.get("ALLOWED_SENDERS") or "").strip():
        c.allowed_senders = _list(env.get("ALLOWED_SENDERS"))
    elif (env.get("ALLOWED_RECIPIENTS") or "").strip():
        c.allowed_senders = _list(env.get("ALLOWED_RECIPIENTS"))
        c.warnings.append("ALLOWED_RECIPIENTS is deprecated, please rename it to ALLOWED_SENDERS.")
    # Unset = compatibility with installations from before ALLOWED_SENDERS was
    # enforced: an empty list keeps printing for everyone (with a warning).
    # New installations get ALLOW_ALL_SENDERS=false from .env.example.
    c.allow_all_senders = _bool(env.get("ALLOW_ALL_SENDERS"), default=True)
    c.require_sender_auth = _bool(env.get("REQUIRE_SENDER_AUTH"))
    c.trusted_authserv_id = g("TRUSTED_AUTHSERV_ID").lower()

    c.job_history_days = _int(env, "JOB_HISTORY_DAYS", 365)
    c.webhook_url = g("NOTIFY_WEBHOOK_URL")
    c.webui_port = _int(env, "WEBUI_PORT", 635)
    c.webui_username = g("WEBUI_USERNAME", "admin")
    c.webui_password = env.get("WEBUI_PASSWORD") or ""

    if c.imap_security not in ("ssl", "starttls", "none"):
        raise ConfigError("IMAP_SECURITY must be ssl, starttls or none")
    if c.smtp_security not in ("ssl", "starttls", "none"):
        raise ConfigError("SMTP_SECURITY must be ssl, starttls or none")
    if c.office_convert not in ("auto", "on", "off"):
        raise ConfigError("OFFICE_CONVERT must be auto, on or off")

    if require_mail:
        missing = [n for n, v in (("IMAP_SERVER", c.imap_server), ("EMAIL_ACCOUNT", c.email_account),
                                   ("EMAIL_PASSWORD", c.email_password), ("PRINTER_NAME", c.printer_name)) if not v]
        if missing:
            raise ConfigError(f"Missing required env var(s): {', '.join(missing)}")

    if not c.allowed_senders:
        if c.allow_all_senders:
            c.warnings.append("SECURITY: no ALLOWED_SENDERS configured — anyone who knows the address can print "
                              "and will receive confirmations. Set ALLOWED_SENDERS (and ALLOW_ALL_SENDERS=false).")
        else:
            c.warnings.append("No ALLOWED_SENDERS configured: nothing will be printed. Set ALLOWED_SENDERS "
                              "(or ALLOW_ALL_SENDERS=true if you really want an open printer).")
    if c.require_sender_auth and not c.trusted_authserv_id:
        c.warnings.append("REQUIRE_SENDER_AUTH without TRUSTED_AUTHSERV_ID: only the topmost "
                          "Authentication-Results header is trusted.")
    return c
