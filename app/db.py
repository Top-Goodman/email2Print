"""SQLite job history shared by the mail worker and the web UI.

Replaces the old data/jobs.json (no locking, rewritten on every job, unbounded
growth). WAL mode lets the web UI read while the worker writes. An existing
jobs.json is imported once and renamed to jobs.json.migrated.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS mails (
    id               TEXT PRIMARY KEY,
    dedup_key        TEXT UNIQUE,
    message_id       TEXT,
    sender           TEXT,
    subject          TEXT,
    received_at      TEXT,
    status           TEXT,      -- waiting | confirmed | rejected | error
    reason           TEXT DEFAULT '',
    template         TEXT DEFAULT '',
    confirmed_at     TEXT,
    send_attempts    INTEGER DEFAULT 0,
    next_attempt_at  TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id             TEXT PRIMARY KEY,
    mail_id        TEXT,
    timestamp      TEXT,
    sender         TEXT,
    filename       TEXT,
    printer        TEXT,
    status         TEXT,       -- pending | success | failed | skipped | unknown
    reason         TEXT DEFAULT '',
    error          TEXT DEFAULT '',
    cups_job_id    INTEGER,
    cups_state     TEXT DEFAULT '',
    template_used  TEXT DEFAULT '',
    finished_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_mail ON jobs(mail_id);
CREATE INDEX IF NOT EXISTS idx_jobs_ts ON jobs(timestamp);
CREATE INDEX IF NOT EXISTS idx_mails_status ON mails(status);
"""


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            cols = {r[1] for r in c.execute("PRAGMA table_info(mails)")}
            for col, typ in (("send_attempts", "INTEGER DEFAULT 0"), ("next_attempt_at", "TEXT")):
                if col not in cols:  # databases created by earlier builds
                    c.execute(f"ALTER TABLE mails ADD COLUMN {col} {typ}")

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=10000")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # ── migration ────────────────────────────────────────────────────────────
    def migrate_json(self, json_path: str, logger=None) -> int:
        if not os.path.exists(json_path):
            return 0
        try:
            with open(json_path, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError) as exc:
            if logger:
                logger.warning("Could not read %s for migration: %s", json_path, exc)
            old = []
        n = 0
        with self.conn() as c:
            for j in old if isinstance(old, list) else []:
                if not isinstance(j, dict):
                    continue
                c.execute(
                    "INSERT OR IGNORE INTO jobs (id, mail_id, timestamp, sender, filename, printer, status, "
                    "error, template_used, finished_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("legacy-" + str(j.get("id") or new_id()), None, j.get("timestamp", ""), j.get("sender", ""),
                     j.get("filename", ""), j.get("printer", ""),
                     "success" if j.get("status") == "success" else "failed",
                     j.get("error", ""), j.get("template_used", ""), j.get("timestamp", "")))
                n += 1
        os.replace(json_path, json_path + ".migrated")
        if logger:
            logger.info("Migrated %d job(s) from %s to SQLite", n, json_path)
        return n

    # ── mails ────────────────────────────────────────────────────────────────
    def mail_known(self, dedup_key: str) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM mails WHERE dedup_key=?", (dedup_key,)).fetchone() is not None

    def add_mail(self, dedup_key, message_id, sender, subject, status, template="", reason="") -> str:
        mid = new_id()
        with self.conn() as c:
            c.execute("INSERT INTO mails (id, dedup_key, message_id, sender, subject, received_at, status, "
                      "reason, template) VALUES (?,?,?,?,?,?,?,?,?)",
                      (mid, dedup_key, message_id, sender, subject, now(), status, reason, template))
        return mid

    def set_mail_status(self, mail_id: str, status: str, confirmed: bool = False):
        with self.conn() as c:
            c.execute("UPDATE mails SET status=?, confirmed_at=COALESCE(?, confirmed_at) WHERE id=?",
                      (status, now() if confirmed else None, mail_id))

    def defer_mail(self, mail_id: str, attempts: int, next_attempt_at: str):
        with self.conn() as c:
            c.execute("UPDATE mails SET send_attempts=?, next_attempt_at=? WHERE id=?",
                      (attempts, next_attempt_at, mail_id))

    def get_mail(self, mail_id: str) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM mails WHERE id=?", (mail_id,)).fetchone()
            return dict(r) if r else None

    def waiting_mails(self) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM mails WHERE status='waiting' ORDER BY received_at")]

    # ── jobs ─────────────────────────────────────────────────────────────────
    def add_job(self, mail_id, sender, filename, printer, status, reason="", error="", cups_job_id=None,
                template="") -> str:
        jid = new_id()
        finished = now() if status not in ("pending",) else None
        with self.conn() as c:
            c.execute("INSERT INTO jobs (id, mail_id, timestamp, sender, filename, printer, status, reason, error, "
                      "cups_job_id, template_used, finished_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (jid, mail_id, now(), sender, filename, printer, status, reason, error, cups_job_id,
                       template, finished))
        return jid

    def update_job(self, job_id, **fields):
        if "status" in fields and fields["status"] != "pending":
            fields.setdefault("finished_at", now())
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))  # noqa: S608

    def jobs_for_mail(self, mail_id: str) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM jobs WHERE mail_id=? ORDER BY rowid", (mail_id,))]

    def sender_jobs_since(self, sender: str, since: datetime) -> int:
        with self.conn() as c:
            return c.execute("SELECT COUNT(*) FROM jobs WHERE sender=? AND timestamp>=? AND status!='skipped'",
                             (sender, since.isoformat(timespec="seconds"))).fetchone()[0]

    def prune(self, days: int) -> int:
        if days <= 0:
            return 0
        cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        with self.conn() as c:
            n = c.execute("DELETE FROM jobs WHERE timestamp < ?", (cutoff,)).rowcount
            c.execute("DELETE FROM mails WHERE received_at < ? AND status!='waiting'", (cutoff,))
        return n

    # ── web UI queries ───────────────────────────────────────────────────────
    def stats(self) -> dict:
        with self.conn() as c:
            rows = dict(c.execute("SELECT status, COUNT(*) FROM jobs WHERE status!='skipped' GROUP BY status")
                        .fetchall())
            last = c.execute("SELECT MAX(timestamp) FROM jobs").fetchone()[0]
        total = sum(rows.values())
        success = rows.get("success", 0)
        return {"total": total, "success": success, "failed": rows.get("failed", 0),
                "unknown": rows.get("unknown", 0), "pending": rows.get("pending", 0),
                "rate": round(success / total * 100) if total else 0,
                "last_print": (last or "—")[:19].replace("T", " ")}

    def list_jobs(self, status: str = "", sender: str = "", limit: int = 20, offset: int = 0) -> tuple[list, int]:
        where, args = [], []
        if status:
            where.append("status=?")
            args.append(status)
        if sender:
            where.append("LOWER(sender) LIKE ?")
            args.append(f"%{sender.lower()}%")
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with self.conn() as c:
            total = c.execute(f"SELECT COUNT(*) FROM jobs {clause}", args).fetchone()[0]  # noqa: S608
            rows = c.execute(f"SELECT * FROM jobs {clause} ORDER BY timestamp DESC, rowid DESC "  # noqa: S608
                             "LIMIT ? OFFSET ?", (*args, limit, offset)).fetchall()
        return [dict(r) for r in rows], total
