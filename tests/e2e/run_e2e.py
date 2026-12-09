"""End-to-end test of mail2print against the simulated environment
(docker-compose.test.yml): sends test mails to GreenMail, switches the
simulated printer into fault modes, then checks which confirmations arrived
and what came out of the virtual PDF printer.

    pip install -r tests/requirements-dev.txt
    docker compose -f docker-compose.test.yml up -d --build
    python tests/e2e/run_e2e.py --label after

Results: test-output/e2e-<label>.md / .json, confirmation mails as HTML in
test-output/confirmations/<label>/.
"""
from __future__ import annotations

import argparse
import email
import imaplib
import json
import os
import re
import smtplib
import subprocess
import sys
import time
import urllib.request
from email.header import decode_header
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import printer_mode  # noqa: E402
import testdata as td  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "test-output"
PRINTED = OUT / "printed"
HOST = os.getenv("E2E_HOST", "localhost")
SMTP_PORT, IMAP_PORT, API_PORT = 3025, 3143, 8080
PASSWORDS = {
    "print@example.test": "print-secret", "alice@example.test": "alice-secret",
    "bob@example.test": "bob-secret", "mallory@evil.test": "mallory-secret",
    "admin@example.test": "admin-secret",
}
ALICE, BOB, MALLORY = "alice@example.test", "bob@example.test", "mallory@evil.test"
PRINT_TIMEOUT = int(os.getenv("E2E_PRINT_TIMEOUT", "40"))  # must match tests/e2e/mail2print.test.env


# ── Mail helpers ─────────────────────────────────────────────────────────────
def dec(value) -> str:
    if value is None:
        return ""
    out = []
    for part, enc in decode_header(str(value)):
        if isinstance(part, bytes):
            try:
                out.append(part.decode(enc or "utf-8", errors="replace"))
            except LookupError:
                out.append(part.decode("utf-8", errors="replace"))
        else:
            out.append(part)
    return "".join(out)


def send(msg) -> None:
    with smtplib.SMTP(HOST, SMTP_PORT, timeout=20) as s:
        s.sendmail(msg["From"], [td.PRINT_ADDR], msg.as_bytes())


def imap(user: str) -> imaplib.IMAP4:
    c = imaplib.IMAP4(HOST, IMAP_PORT)
    c.login(user, PASSWORDS[user])
    return c


def fetch_all(user: str) -> list[dict]:
    c = imap(user)
    c.select("INBOX", readonly=True)
    _, data = c.uid("search", None, "ALL")
    mails = []
    for uid in data[0].split():
        _, msgdata = c.uid("fetch", uid, "(BODY.PEEK[])")
        msg = email.message_from_bytes(msgdata[0][1])
        html, text = "", ""
        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            payload = part.get_payload(decode=True) or b""
            body = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            if part.get_content_type() == "text/html":
                html += body
            elif part.get_content_type() == "text/plain":
                text += body
        mails.append({
            "uid": uid.decode(), "subject": dec(msg["Subject"]), "html": html, "text": text,
            "status": msg.get("X-Mail2Print-Status", ""), "in_reply_to": msg.get("In-Reply-To", ""),
            "lang": msg.get("Content-Language", ""),
        })
    c.logout()
    return mails


def print_inbox_state() -> dict:
    c = imap("print@example.test")
    c.select("INBOX", readonly=True)
    _, unseen = c.search(None, "UNSEEN")
    _, alls = c.search(None, "ALL")
    folders = [f.decode().split(' "/" ')[-1].split(' "." ')[-1].strip('"') for f in c.list()[1]]
    counts = {}
    for f in folders:
        if f.upper() == "INBOX":
            continue
        typ, d = c.select(f'"{f}"', readonly=True)
        counts[f] = int(d[0]) if typ == "OK" else None
    c.logout()
    return {"unseen": len(unseen[0].split()), "inbox": len(alls[0].split()), "folders": counts}


def purge_mail() -> None:
    req = urllib.request.Request(f"http://{HOST}:{API_PORT}/api/mail/purge", method="POST")
    urllib.request.urlopen(req, timeout=10).read()


# ── Printed output ───────────────────────────────────────────────────────────
_text_cache: dict[str, str] = {}


def pdf_text(path: Path) -> str:
    if path.name not in _text_cache:
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            pages = [p.extract_text() or "" for p in reader.pages]
            _text_cache[path.name] = f"[{len(pages)} page(s)] " + " | ".join(pages)
        except Exception as exc:  # noqa: BLE001
            _text_cache[path.name] = f"[unreadable: {exc}]"
    return _text_cache[path.name]


def outputs() -> set[str]:
    PRINTED.mkdir(parents=True, exist_ok=True)
    return {p.name for p in PRINTED.glob("*.pdf")}


# ── Scenarios ────────────────────────────────────────────────────────────────
def parse_status(header: str) -> dict:
    return {k.strip(): int(v) for k, v in re.findall(r"(\w+)=(\d+)", header or "")}


def visible_text(html: str) -> str:
    html = re.sub(r"(?is)<(style|head|script)[^>]*>.*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def classify(tag: str, files: list[str], results: dict) -> tuple[list[str], list[str]]:
    """Map printed files to a scenario: marker text in the PDF, or the job
    title (cups-pdf names the file after it; the new code passes the
    original file name as title, the old one a random temp name)."""
    texts = results.get("printed_text", {})
    tagged = [f for f in files if f"M2P-{tag}" in texts.get(f, "") or f.startswith(f"{tag}_")]
    return sorted(tagged), sorted(f for f in files if f not in tagged)


def claims_success(conf: dict) -> bool:
    """Does a confirmation tell the user everything was printed?"""
    if conf["status"]:
        st = parse_status(conf["status"])
        return st.get("printed", 0) > 0 and not (st.get("failed") or st.get("unknown"))
    # legacy confirmation without status header
    return "failed" not in conf["subject"].lower()


SCENARIOS = [
    dict(id="s01", title="Mail mit 1 PDF", sender=ALICE, build=lambda t: td.mail_pdfs(ALICE, t, 1),
         expect="1 Bestätigung (gedruckt), 1 Ausdruck", conf=1, printed_tags=1),
    dict(id="s02", title="Mail mit 4 PDFs", sender=ALICE, build=lambda t: td.mail_pdfs(ALICE, t, 4),
         expect="genau 1 Sammelbestätigung, 4 Ausdrucke", conf=1, printed_tags=4),
    dict(id="s03", title="PDF + DOCX + JPG + .exe + .zip", sender=ALICE, build=lambda t: td.mail_mixed(ALICE, t),
         expect="1 Bestätigung; PDF, DOCX (lesbar), JPG gedruckt; exe/zip übersprungen mit Grund",
         conf=1, printed_total=3, docx=True, skipped=2),
    dict(id="s04", title="Signaturbild inline (Content-ID) + PDF", sender=ALICE,
         build=lambda t: td.mail_signature(ALICE, t),
         expect="1 Bestätigung, nur das PDF gedruckt (Logo nicht)", conf=1, printed_tags=1, printed_untagged=0),
    dict(id="s05", title="Mail ohne Anhang", sender=ALICE, build=lambda t: td.mail_no_attachment(ALICE, t),
         expect="Hinweis-Mail 'kein druckbarer Anhang', nichts gedruckt", conf=1, printed_tags=0, printed_untagged=0),
    dict(id="s06", title="Umlaute in Betreff (ISO-8859-1) und Dateiname (RFC 2231)", sender=ALICE,
         build=lambda t: td.mail_umlaut(ALICE, t),
         expect="1 Bestätigung mit korrekt dargestellten Umlauten, 1 Ausdruck", conf=1, printed_tags=1,
         umlaut="Prüfungsübersicht"),
    dict(id="s07", title="Unbekannter Charset in Betreff und Dateiname", sender=ALICE,
         build=lambda t: td.mail_bad_charset(ALICE, t),
         expect="kein Absturz, 1 Bestätigung, 1 Ausdruck", conf=1, printed_tags=1),
    dict(id="s08", title="Nicht erlaubter Absender", sender=MALLORY, build=lambda t: td.mail_pdfs(MALLORY, t, 1),
         expect="nichts gedruckt, keine Mail an den Absender", conf=0, printed_tags=0, printed_untagged=0),
    dict(id="s09", title="Doppelte Zustellung (gleiche Message-ID)", sender=ALICE, duplicate_of="s01",
         expect="kein zweiter Ausdruck", conf=None, printed_tags=0, printed_untagged=0),
    dict(id="s10", title="Drucker offline (Backend meldet offline, Queue stoppt)", sender=ALICE, mode="offline",
         build=lambda t: td.mail_pdfs(ALICE, t, 1),
         expect="keine Erfolgsmeldung; Status unbekannt/hängt nach Timeout", conf=1, no_success=True,
         printed_tags=0, slow=True),
    dict(id="s11", title="Druckauftrag abgebrochen (aborted)", sender=ALICE, mode="abort",
         build=lambda t: td.mail_pdfs(ALICE, t, 1),
         expect="Bestätigung meldet Fehler", conf=1, no_success=True, printed_tags=0),
    dict(id="s12", title="Druckauftrag storniert (canceled)", sender=ALICE, mode="cancel",
         build=lambda t: td.mail_pdfs(ALICE, t, 1),
         expect="Bestätigung meldet Fehler", conf=1, no_success=True, printed_tags=0),
    dict(id="s13", title="Druckauftrag hängt (processing ohne Ende)", sender=ALICE, mode="hang",
         build=lambda t: td.mail_pdfs(ALICE, t, 1),
         expect="nach PRINT_TIMEOUT: Status unbekannt, keine Erfolgsmeldung", conf=1, no_success=True,
         printed_tags=0, slow=True),
    dict(id="s14", title="Queue nimmt keine Aufträge an (cupsreject)", sender=ALICE, mode="rejecting",
         build=lambda t: td.mail_pdfs(ALICE, t, 1),
         expect="Bestätigung meldet Fehler", conf=1, no_success=True, printed_tags=0),
    dict(id="s15", title="Queue deaktiviert (cupsdisable)", sender=ALICE, mode="disabled",
         build=lambda t: td.mail_pdfs(ALICE, t, 1),
         expect="nach PRINT_TIMEOUT: Status unbekannt, keine Erfolgsmeldung", conf=1, no_success=True,
         printed_tags=0, slow=True),
]
# Sent together while mail2print is paused, so they arrive in the same poll:
# shows whether one broken mail takes the others down with it.
BATCH = ["s07", "s06", "s01"]


def run(label: str, only: list[str] | None) -> dict:
    conf_dir = OUT / "confirmations" / label
    conf_dir.mkdir(parents=True, exist_ok=True)
    purge_mail()
    printer_mode.set_mode("pdf")
    seen_outputs = outputs()
    results: dict[str, dict] = {}
    built: dict[str, object] = {}
    selected = [s for s in SCENARIOS if not only or s["id"] in only]

    def collect(ids: list[str], new_outputs: set[str], untagged_owner: str | None):
        confs = {u: fetch_all(u) for u in (ALICE, BOB, MALLORY, "admin@example.test")}
        for sid in ids:
            sc = next(s for s in SCENARIOS if s["id"] == sid)
            tag = sid
            msgid = built[sid]["Message-ID"] if sid in built else ""
            mine = [m for m in confs[sc["sender"]]
                    if f"[{tag}]" in m["subject"] or f"{tag}_" in m["subject"] + m["html"] + m["text"]
                    or (msgid and m["in_reply_to"] == msgid) or f"[{tag}]" in m["html"] + m["text"]]
            admin = [m for m in confs["admin@example.test"] if tag in m["subject"] + m["text"] + m["html"]]
            tagged = sorted(f for f in new_outputs if f"M2P-{tag}" in pdf_text(PRINTED / f))
            untagged = sorted(f for f in new_outputs if "M2P-" not in pdf_text(PRINTED / f)) \
                if untagged_owner == sid else []
            for i, m in enumerate(mine, 1):
                (conf_dir / f"{sid}_{i}.html").write_text(m["html"] or f"<pre>{m['text']}</pre>", encoding="utf-8")
            results[sid] = {
                "confirmations": [{k: m[k] for k in ("subject", "status", "lang")} | {
                    "claims_success": claims_success(m),
                    "body_excerpt": re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m["html"] or m["text"]))[:400]}
                    for m in mine],
                "admin_alerts": len(admin),
                "printed_tagged": tagged,
                "printed_untagged": untagged,
                "printed_text": {f: pdf_text(PRINTED / f)[:200] for f in tagged + untagged},
            }

    def wait(min_wait: float, max_wait: float):
        start, last, stable_since = time.time(), None, time.time()
        while time.time() - start < max_wait:
            state = (print_inbox_state()["unseen"], len(outputs()),
                     sum(len(fetch_all(u)) for u in (ALICE, MALLORY, "admin@example.test")))
            if state != last:
                last, stable_since = state, time.time()
            if state[0] == 0 and time.time() - start >= min_wait and time.time() - stable_since >= 8:
                return
            time.sleep(2)

    # ---- batch phase
    batch = [s for s in BATCH if any(x["id"] == s for x in selected)]
    if batch:
        print(f"batch {batch}: pausing mail2print and delivering together")
        subprocess.run(printer_mode.COMPOSE + ["pause", "mail2print"], capture_output=True)
        for sid in batch:
            sc = next(s for s in SCENARIOS if s["id"] == sid)
            built[sid] = sc["build"](sid)
            send(built[sid])
        time.sleep(2)
        subprocess.run(printer_mode.COMPOSE + ["unpause", "mail2print"], capture_output=True)
        wait(15, 120)
        new = outputs() - seen_outputs
        seen_outputs |= new
        collect(batch, new, None)

    # ---- sequential phase
    for sc in selected:
        sid = sc["id"]
        if sid in batch:
            continue
        print(f"{sid}: {sc['title']}")
        printer_mode.set_mode(sc.get("mode", "pdf"))
        if "duplicate_of" in sc:
            orig = built.get(sc["duplicate_of"])
            if orig is None:
                results[sid] = {"skipped": "original not sent"}
                continue
            built[sid] = orig
            send(orig)
        else:
            built[sid] = sc["build"](sid)
            send(built[sid])
        slow = sc.get("slow") or sc.get("mode") in ("hang", "offline", "disabled")
        wait(PRINT_TIMEOUT + 12 if slow else 10, PRINT_TIMEOUT + 90)
        if sc.get("mode"):
            results.setdefault("_printer", {})[sid] = printer_mode.status()
            printer_mode.set_mode("pdf")
            time.sleep(3)
        new = outputs() - seen_outputs
        seen_outputs |= new
        collect([sid], new, sid)
        if "duplicate_of" in sc:
            results[sid]["printed_tagged"] = sorted(
                f for f in new if f"M2P-{sc['duplicate_of']}" in pdf_text(PRINTED / f))

    results["_inbox"] = print_inbox_state()
    return results


def evaluate(results: dict, label: str) -> list[dict]:
    rows = []
    conf_dir = OUT / "confirmations" / label
    for sc in SCENARIOS:
        r = results.get(sc["id"])
        if r is None or "skipped" in r:
            continue
        if "duplicate_of" not in sc:
            r["printed_tagged"], r["printed_untagged"] = classify(
                sc["id"], r["printed_tagged"] + r["printed_untagged"], r)
        bodies = " ".join(visible_text(f.read_text(encoding="utf-8"))
                          for f in sorted(conf_dir.glob(f"{sc['id']}_*.html")))
        problems = []
        n = len(r["confirmations"])
        if sc.get("conf") is not None and n != sc["conf"]:
            problems.append(f"{n} Bestätigung(en) statt {sc['conf']}")
        if sc.get("no_success") and any(c["claims_success"] for c in r["confirmations"]):
            problems.append("meldet Erfolg, obwohl nicht gedruckt")
        if "printed_tags" in sc and len(r["printed_tagged"]) != sc["printed_tags"]:
            problems.append(f"{len(r['printed_tagged'])} Ausdruck(e) statt {sc['printed_tags']}")
        if "printed_total" in sc and len(r["printed_tagged"]) + len(r["printed_untagged"]) != sc["printed_total"]:
            problems.append(f"{len(r['printed_tagged']) + len(r['printed_untagged'])} Ausdrucke statt "
                            f"{sc['printed_total']}")
        if "printed_untagged" in sc and len(r["printed_untagged"]) != sc["printed_untagged"]:
            problems.append(f"{len(r['printed_untagged'])} Bild-/sonstige Ausdrucke statt {sc['printed_untagged']}")
        if sc.get("docx"):
            # LibreOffice fonts lose their ToUnicode map in cups-pdf output, so the
            # text is not extractable; accept the job title and check visually.
            docx_ok = any("docx Wordtest" in r["printed_text"].get(f, "") or "brief.docx" in f
                          for f in r["printed_tagged"])
            if not docx_ok:
                problems.append("DOCX nicht lesbar gedruckt")
        if sc.get("skipped"):
            body = bodies
            if not ("setup.exe" in body and "archiv.zip" in body):
                problems.append("übersprungene Dateien nicht in der Bestätigung")
        if sc.get("umlaut"):
            body = bodies + " ".join(c["subject"] for c in r["confirmations"])
            if sc["umlaut"] not in body:
                problems.append("Umlaute in Bestätigung falsch/fehlend")
        actual = (f"{n} Bestätigung(en)"
                  + (f" [{'; '.join(c['status'] or c['subject'] for c in r['confirmations'])}]" if n else "")
                  + f", {len(r['printed_tagged'])} Ausdruck(e)"
                  + (f" + {len(r['printed_untagged'])} ohne Markierung" if r["printed_untagged"] else "")
                  + (f", {r['admin_alerts']} Admin-Mail(s)" if r["admin_alerts"] else ""))
        rows.append({"id": sc["id"], "title": sc["title"], "expected": sc["expect"], "actual": actual,
                     "ok": not problems, "problems": problems})
    return rows


def write_report(label: str, results: dict, rows: list[dict]) -> Path:
    md = [f"# E2E-Ergebnis: {label}", "", f"Zeit: {time.strftime('%Y-%m-%d %H:%M:%S')}", "",
          "| # | Fall | Erwartet | Tatsächlich | OK | Abweichungen |", "|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['id']} | {r['title']} | {r['expected']} | {r['actual']} | "
                  f"{'✅' if r['ok'] else '❌'} | {'; '.join(r['problems'])} |")
    md += ["", f"Postfach print@: {results.get('_inbox')}", ""]
    path = OUT / f"e2e-{label}.md"
    path.write_text("\n".join(md), encoding="utf-8")
    (OUT / f"e2e-{label}.json").write_text(json.dumps({"rows": rows, "results": results}, indent=2,
                                                       ensure_ascii=False), encoding="utf-8")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="run")
    ap.add_argument("--only", nargs="*", help="scenario ids, e.g. s01 s02")
    ap.add_argument("--reevaluate", action="store_true", help="re-check a saved run without sending mails")
    args = ap.parse_args()
    if args.reevaluate:
        res = json.loads((OUT / f"e2e-{args.label}.json").read_text(encoding="utf-8"))["results"]
    else:
        res = run(args.label, args.only)
    rows = evaluate(res, args.label)
    report = write_report(args.label, res, rows)
    print(report.read_text(encoding="utf-8"))
    sys.exit(0 if all(r["ok"] for r in rows) else 1)
