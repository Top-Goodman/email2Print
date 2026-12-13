"""mail2print worker: polls the IMAP inbox and hands every new mail to the
Processor. Mails are fetched with BODY.PEEK[] (no implicit \\Seen) and only
marked/moved after they were handled, one at a time, so a single broken mail
can neither stop the loop nor make other mails disappear unprinted.
"""
from __future__ import annotations

import email
import os
import ssl
import sys
import time
from datetime import datetime

import imapclient

from app.config import ConfigError, load_config
from app.db import DB
from app.logging_setup import setup_logging
from app.processor import ACCEPTED, DUPLICATE, REJECTED, JobTracker, Processor


def connect_imap(cfg) -> imapclient.IMAPClient:
    ctx = ssl.create_default_context()
    if cfg.imap_security == "ssl":
        client = imapclient.IMAPClient(cfg.imap_server, port=cfg.imap_port, ssl=True, ssl_context=ctx, timeout=60)
    else:
        client = imapclient.IMAPClient(cfg.imap_server, port=cfg.imap_port, ssl=False, timeout=60)
        if cfg.imap_security == "starttls":
            client.starttls(ctx)
    client.login(cfg.email_account, cfg.email_password)
    return client


def ensure_folder(client, name: str) -> None:
    if name and not client.folder_exists(name):
        client.create_folder(name)


def file_message(client, uid: int, folder: str, flags: list[bytes]) -> None:
    """Mark a handled message and optionally move it to `folder`."""
    client.add_flags(uid, flags)
    if not folder:
        return
    if client.has_capability("MOVE"):
        client.move(uid, folder)
    else:
        client.copy(uid, folder)
        client.delete_messages(uid)
        client.expunge(uid) if client.has_capability("UIDPLUS") else client.expunge()


def poll_once(cfg, processor: Processor, log) -> int:
    handled = 0
    with connect_imap(cfg) as client:
        ensure_folder(client, cfg.imap_printed_folder)
        ensure_folder(client, cfg.imap_failed_folder)
        client.select_folder(cfg.imap_folder)
        uids = client.search(["UNSEEN"])
        log.info("Found %d unseen message(s)", len(uids))
        for uid in uids:
            try:
                data = client.fetch([uid], ["BODY.PEEK[]"]).get(uid, {})
                raw = data.get(b"BODY[]")
                if raw is None:
                    log.warning("Message %s vanished before it could be fetched", uid)
                    continue
                msg = email.message_from_bytes(raw)
                outcome = processor.handle(msg, raw)
            except Exception:  # noqa: BLE001 - isolate every mail
                log.exception("Could not process message uid=%s — moving it aside", uid)
                try:
                    file_message(client, uid, cfg.imap_failed_folder, [imapclient.SEEN, imapclient.FLAGGED])
                except Exception:  # noqa: BLE001
                    log.exception("Could not flag message uid=%s", uid)
                continue
            if outcome in (ACCEPTED, DUPLICATE):
                file_message(client, uid, cfg.imap_printed_folder, [imapclient.SEEN])
            elif outcome == REJECTED:
                file_message(client, uid, cfg.imap_failed_folder, [imapclient.SEEN])
            handled += 1
    return handled


def write_heartbeat(cfg) -> None:
    tmp = cfg.heartbeat_file + ".tmp"
    with open(tmp, "w") as f:
        f.write(datetime.now().isoformat(timespec="seconds"))
    os.replace(tmp, cfg.heartbeat_file)


def main() -> None:
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"[mail2print] configuration error: {exc}", file=sys.stderr)
        time.sleep(30)  # avoid a hot restart loop under supervisord
        sys.exit(2)

    os.makedirs(cfg.data_dir, exist_ok=True)
    log = setup_logging(cfg.log_file)
    for w in cfg.warnings:
        log.warning(w)

    db = DB(cfg.db_path)
    db.migrate_json(os.path.join(cfg.data_dir, "jobs.json"), log)
    with db.conn() as c:  # mails interrupted mid-processing by a restart
        c.execute("UPDATE mails SET status='waiting' WHERE status='processing'")

    if not cfg.allowed_senders and not cfg.allow_all_senders:
        log.error("Refusing to process mail: ALLOW_ALL_SENDERS=false but ALLOWED_SENDERS is empty. "
                  "Mails stay unread in the inbox until then.")
        while True:
            time.sleep(3600)

    processor = Processor(cfg, db, log)
    tracker = JobTracker(cfg, db, log)
    tracker.start()

    last_prune = 0.0
    while True:
        log.info("Checking inbox ...")
        try:
            poll_once(cfg, processor, log)
            write_heartbeat(cfg)
        except Exception as exc:  # noqa: BLE001
            log.error("IMAP error: %s", exc)
        if time.time() - last_prune > 86400:
            removed = db.prune(cfg.job_history_days)
            if removed:
                log.info("Pruned %d job(s) older than %d days", removed, cfg.job_history_days)
            last_prune = time.time()
        time.sleep(cfg.sleep_time)


if __name__ == "__main__":
    main()
