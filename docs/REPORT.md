# mail2print rework – test and change report

Branch `fix/sammelbestaetigung-und-haertung`, based on `c851c0d`.
All results below were produced with the local test environment (`docker-compose.test.yml`):
GreenMail as mail server, a STARTTLS submission relay, CUPS (same `drpsychick/airprint-bridge` image as
production) with a virtual PDF printer (`cups-pdf`) and a simulated faulty backend (`simfail`).
No real mail server, printer or credentials were used.

## 1. Baseline: what was broken at `c851c0d`

Measured with `tests/e2e/run_e2e.py --label baseline` against the unmodified code
(full table: [e2e-baseline.md](e2e-baseline.md)). **2 of 15 scenarios behaved correctly.**

| Problem | Evidence |
|---|---|
| Container does not start on a Windows checkout | `exec /entrypoint.sh: no such file or directory` – CRLF line endings (git `core.autocrlf`) |
| One confirmation per attachment | 4 PDFs → 4 mails "Your Print Job Confirmation: s02_docN.pdf" |
| Success reported without knowing the outcome | printer offline, job aborted, job canceled, job hanging, queue disabled → all confirmed as success |
| Mails lost | one mail with an unknown charset (`=?x-unknown-charset?…`) raised in `decode_mime_words`; the loop aborted after `RFC822` fetch had already set `\Seen` on all mails of that poll – the two other mails of the batch were never printed and never confirmed |
| Double printing | the same mail (same `Message-ID`) delivered again was printed again |
| Signature logo printed | `image001.png` (inline, `Content-ID`, referenced in the HTML) was sent to the printer as its own page |
| **Word does not work** | `lp: Unsupported document-format "application/vnd.openxmlformats-officedocument.wordprocessingml.document"` – CUPS has no filter for docx (only a braille one) |
| Skipped files invisible | `.exe` / `.zip` were silently dropped, the sender was not told |
| Mail without attachment | no reply at all |
| Fixed English error mail | `Print Job Failed` / English body although the German template was active |
| SMTP without certificate check | `smtplib.starttls()` was called without an SSL context, i.e. the server certificate was **not verified** (found when the new code, which verifies, failed against the test relay) |
| `WEBUI_ENABLED` | documented, but not used anywhere |
| Template path check | `str(path).startswith(str(PRINT_TPLS_DIR))` also accepts `/app/templates_default/...`; the content endpoint had no check; templates rendered with a non-sandboxed Jinja2 environment (template editor = code execution in the worker) |
| `default.html` default | `main.py` defaulted to `default.html`, which the entrypoint never installs |

Correct already: foreign sender ignored (`ALLOWED_RECIPIENTS`), queue rejecting jobs (`lp` fails → error mail).

## 2. Result after the rework

`tests/e2e/run_e2e.py --label final` – **15 of 15 scenarios pass** (full table: [e2e-final.md](e2e-final.md)).

| # | Case | Before | After |
|---|---|---|---|
| s01 | 1 PDF | lost (same poll as broken mail) | 1 confirmation "printed", 1 page |
| s02 | 4 PDFs | 4 confirmations | **1** summary confirmation, 4 prints |
| s03 | PDF + DOCX + JPG + .exe + .zip | 3 mails, docx failed, exe/zip not mentioned | 1 mail: 3 printed, exe/zip "skipped – file type not allowed"; docx printed correctly (checked visually: heading, umlauts, €, table) |
| s04 | inline signature logo + PDF | logo printed as extra page | only the PDF printed, logo listed as "embedded image (signature/logo)" |
| s05 | no attachment | nothing | notice "nothing to print" |
| s06 | ISO-8859-1 subject, UTF-8 RFC 2231 file name | lost | printed, umlauts correct in mail and job title |
| s07 | unknown charsets | crashed the poll | printed, unknown bytes shown as `�` |
| s08 | foreign sender | ignored | ignored, mail moved to `Failed`, no reply (no backscatter) |
| s09 | same Message-ID again | printed twice | not printed again |
| s10 | printer offline (backend stops queue) | "success" | after `PRINT_TIMEOUT`: "status unknown – CUPS: pending; printer stopped (paused)" + admin mail |
| s11 | job aborted | "success" | "failed – printing aborted" |
| s12 | job canceled | "success" | "failed – printing canceled" |
| s13 | job hangs in processing | "success" | "status unknown – CUPS: processing" |
| s14 | queue rejects jobs | English error mail | "failed – printer rejected the job: Destination … is not accepting jobs" (in the template language) |
| s15 | queue disabled | "success" | "status unknown … paused: simulated: printer switched off" |

Mail box after the run: INBOX empty, 14 mails in `Printed`, 1 in `Failed`.

Also checked in the running container:
- runs as uid 1000, only ambient capability `CAP_NET_BIND_SERVICE` (to bind port 635 in host network mode);
- `HEALTHCHECK` reports healthy (web UI reachable + last IMAP poll recent);
- the old `jobs.json` (32 jobs from the baseline run) was migrated to SQLite and renamed `jobs.json.migrated`;
- the old, unmodified default templates in the volume were upgraded, `default.j2` (duplicate of `default_en.j2`)
  removed; edited templates are left alone (unit test);
- web UI: dashboard, job history (with reason, CUPS job id, filter by unknown/pending/skipped), live log,
  settings with printer state via IPP, template editor: edit, save (invalid Jinja is refused), server-side
  preview with sample data incl. all four states.

`pytest`: 59 tests, no Docker needed (MIME parsing, IPP decoding, job tracking, summary/timeout/retry,
duplicates, sender auth, sandbox and path checks, migration, template upgrade, web UI endpoints).

## 3. What "printed" (CUPS `completed`) really means

CUPS sets a job to `completed` (9) when the backend exits successfully:

- `ipp://`, `ipps://`, driverless/IPP Everywhere queues: the IPP backend by default waits until the
  *printer* reports the job as completed – that is as close to "paper is out" as it gets, but a printer may
  still report completion before the last sheet has left the tray.
- `socket://` (port 9100), `usb://`, `lpd://`, `smb://`: `completed` only means "all data was delivered to
  the device". Paper jam, empty toner or a printer that drops the job afterwards are invisible to CUPS.

The confirmation states this in plain words. `aborted` (8) and `canceled` (7) are reported as failed; anything
that is not final after `PRINT_TIMEOUT` (default 300 s) is reported as "status unknown, may still print later"
and never as success. Jobs are not cancelled at the timeout, so a printer that comes back online still prints.

## 4. Design decisions

- **Waiting without blocking:** the IMAP loop only submits jobs and records them in SQLite. One background
  thread (`JobTracker`) polls IPP every few seconds for all open mails and sends the confirmation when a mail is
  complete. No queue system, survives restarts (state is in SQLite).
- **IPP client:** ~150 lines of standard library (`app/ipp.py`) instead of `pycups` (needs libcups headers and
  a compiler in the image). `lp` is still used for submitting.
- **LibreOffice in the image** (`INSTALL_LIBREOFFICE=true` build arg): image 958 MB instead of 316 MB.
  A separate converter container (e.g. Gotenberg) would be ~1.5 GB and one more service; in-container
  conversion keeps the stack unchanged. Set the build arg to `false` for a slim image; office files are then
  reported as "file format cannot be converted".
- **supervisord removed:** after dropping root it cannot reopen `/dev/stdout` (EACCES). A 70-line launcher
  (`app/run.py`) starts/restarts worker and web UI with inherited stdout.
- **Inline images:** images referenced via `cid:` in the HTML body and smaller than `INLINE_IMAGE_MAX_KB`
  (200 KB) are skipped. Larger ones are printed, because iPhone/Apple Mail embeds attached photos the same way.
- **Sender check:** `ALLOWED_SENDERS` (old name still works, warning). With `ALLOW_ALL_SENDERS=false` and an
  empty list nothing is printed and the mails stay unread; see section 5 for the compatibility default.
  `REQUIRE_SENDER_AUTH` trusts only the `Authentication-Results` header of `TRUSTED_AUTHSERV_ID` (or the
  topmost one), because senders can add forged ones.
- **Confirmation retries:** if SMTP fails the confirmation is retried with backoff (1 min … 60 min,
  8 attempts); the admin mail/webhook are sent once.
- **IMAP folders:** `IMAP_PRINTED_FOLDER` / `IMAP_FAILED_FOLDER` default to empty (old behaviour: mark read)
  to avoid surprising existing users; the test environment uses `Printed` / `Failed`.

## 5. Upgrade of an existing installation

Tested by running the old image (`c851c0d`) with a configuration as created from the old `.env.example`
(empty `ALLOWED_RECIPIENTS`, `CONFIRM_TEMPLATE=default.j2`, `CONFIRM_SUBJECT` set, none of the new variables,
root-owned named volumes), creating history, editing `fancy.j2` in the old web UI and activating
`default.j2` – then switching only the image (`tests/e2e/upgrade/`):

| Item | Result |
|---|---|
| Start | healthy, runs as uid 1000, volumes chowned |
| `jobs.json` (5 jobs) | migrated to SQLite, kept as `jobs.json.migrated` |
| edited `fancy.j2` | untouched; when activated it renders with the legacy variables (all 4 file names in one mail) |
| unmodified `default*.j2` | upgraded; `default.j2` kept (it is the configured template) |
| active template `default.j2` | still active |
| empty `ALLOWED_RECIPIENTS` | prints for everyone as before + security warning in the log |
| `CONFIRM_SUBJECT` | still used: "Your print job was processed: <mail subject>" |
| Mail handling | 4 PDFs → 1 confirmation; docx printed; mails stay in INBOX (no folders configured) |
| volumes not chown-able (`--cap-drop CHOWN`) | falls back to running as root with a warning |

Compatibility decisions made for this (deviating from the first version of this branch):
- an empty sender list only blocks printing when `ALLOW_ALL_SENDERS=false` is set explicitly (shipped in
  `.env.example`, so new installations are closed by default);
- `SMTP_TLS_VERIFY=false` exists for self-signed SMTP servers (the old code did not verify at all);
- `default.j2` is upgraded instead of removed; a stale `active_template.txt` is renamed, not deleted.

Remaining required action: `CUPS_ADMIN_PASSWORD` must be present in `.env` (only missing if the old
`changeme` default was relied on). Behaviour changes users may notice: 25 MB / 20 attachments default limits,
signature logos not printed, SMTP certificate verification.

## 6. Phase 3 ideas – evaluation

| Idea | Decision |
|---|---|
| Webhook on errors (Home Assistant, ntfy) | **Done** (`NOTIFY_WEBHOOK_URL`, JSON POST) – small, useful |
| Limits: file size, files per mail, rate limit per sender | **Done** (`MAX_ATTACHMENT_MB`, `MAX_ATTACHMENTS_PER_MAIL`, `MAX_JOBS_PER_SENDER_PER_HOUR`). Page limit not done: needs PDF parsing of every format |
| Printer queue status (state, reasons, toner) via IPP in the web UI | **Done** on the settings page (`/api/printer`); marker levels appear if the driver reports them |
| GitHub Actions: lint, tests, Docker build | **Done** (`.github/workflows/ci.yml`) |
| Web UI login | **Done** (optional `WEBUI_PASSWORD`, HTTP Basic) – the UI could edit templates without any auth |
| IMAP IDLE instead of polling | Proposal. Medium effort (IDLE loop with reconnect + 29 min refresh, fallback to polling); gain is seconds instead of `SLEEP_TIME`. Lowering `SLEEP_TIME` to 15–30 s gets most of it |
| Print options from the subject (`duplex`, `2x`, `sw`, `A5`) | Proposal. Easy to map to `lp -o sides=…/-n/-o ColorModel/-o media`, but option names depend on the PPD; should be a whitelist per keyword |
| Print the mail body | Proposal. Render text/HTML part to PDF (LibreOffice is now in the image); needs an opt-in (`PRINT_BODY=true` or subject keyword) |
| Reprint / test page button | Proposal. Test page is easy (`lp` of a generated PDF); reprint needs keeping the files (disk space, privacy) |
| Page counting | Proposal, see limits |

Further findings while testing:
- CUPS rejects requests whose `Host:` header does not match `ServerName`/`ServerAlias`
  (`lp: The printer or class does not exist`). Not an issue with the shipped host-network setup (localhost),
  but anyone running mail2print on another host hits it; documented in the README.
- `fancy.j2` loaded Google Fonts – removed (tracking pixel-like external request in every mail).
- The web UI still loads Tailwind/CodeMirror from CDNs; works offline only partially. Proposal: vendor them.

## 7. Open points / not verified

- Real hardware was not used; behaviour of a specific printer (what it reports via IPP) may differ.
- Very large or complex office documents: conversion time limit is `CONVERT_TIMEOUT` (120 s); not load-tested.
- `REQUIRE_SENDER_AUTH` is unit-tested with handcrafted headers only (GreenMail adds no Authentication-Results).
- The non-root mode needs writable volumes; the entrypoint chowns them to `PUID:PGID`. On filesystems where
  chown is not possible (some NAS/SMB mounts) set `PUID=0`.
