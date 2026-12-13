# Mail2Print

Mail2Print watches an email inbox, prints the attachments through CUPS and sends the sender **one summary
confirmation per email** listing every file and what happened to it (printed / failed with reason /
skipped with reason / status unknown).

It ships with a ready-to-run Docker Compose stack that includes CUPS, Avahi for AirPrint service publishing,
and the Mail2Print app with a web interface.

## Features

- Monitor an IMAP inbox (SSL, STARTTLS or plain) for new emails.
- Print PDF, images and – converted with LibreOffice – Word/Excel/PowerPoint/OpenDocument files.
- Real print status: the CUPS job is followed via IPP until it is *completed*, *aborted* or *canceled*
  (or `PRINT_TIMEOUT` passes) before the confirmation is sent.
- One summary confirmation per email in German, English or Spanish (editable Jinja2 templates).
- Signature logos embedded in the HTML body are not printed.
- No lost mails: every mail is processed on its own, a broken one is moved aside instead of stopping the loop;
  duplicates (same `Message-ID`) are not printed twice.
- Sender allowlist, optional DKIM/SPF/DMARC check, size/count/rate limits.
- Optional admin email and webhook (Home Assistant, ntfy, …) on problems.
- Web UI: dashboard, job history, live log, template editor with preview, printer status via IPP.
- Job history in SQLite, rotating logs, Docker `HEALTHCHECK`, runs as non-root user.

## What "printed" means

The confirmation says **printed** when CUPS reports the job as `completed`. That means CUPS has passed the
complete job to the printer:

- with `ipp://` / `ipps://` / driverless queues CUPS by default also waits until the *printer* reports the
  job as finished, which is as close as it gets to "paper is out";
- with `socket://` (JetDirect/port 9100), `usb://`, `lpd://` or SMB queues it only means the data was
  delivered. A paper jam or empty toner afterwards is not visible to CUPS.

If the printer does not reach a final state within `PRINT_TIMEOUT` seconds (switched off, offline, queue
paused, job stuck) the confirmation says **status unknown** and explains that the job is still queued and may
print later. It never claims success in that case. `aborted` and `canceled` jobs are reported as failed.

## Included services

The included `docker-compose.yml` starts these services (Linux host, `network_mode: host`):

- `cups-init`: Creates the initial CUPS configuration in `./cups` on first start.
- `cups`: Runs the CUPS print server with the web interface enabled.
- `avahi`: Publishes printer services on the local network for discovery.
- `mail2print`: Connects to your mailbox, processes attachments, and starts the web UI.

## Requirements

- Docker with the Compose plugin (`docker compose`)
- A Linux host that can use `network_mode: host` (for Docker Desktop on Windows/macOS see
  [Test environment](#test-environment))
- A printer that can be added to CUPS
- A dedicated email inbox for Mail2Print

## Quick start

```bash
git clone https://github.com/TillitschScHocK/mail2print.git
cd mail2print
cp .env.example .env
```

Edit `.env`. At minimum set:

- `CUPS_ADMIN_PASSWORD` (required, there is no default password any more)
- `PRINTER_NAME`
- `IMAP_SERVER`, `EMAIL_ACCOUNT`, `EMAIL_PASSWORD`
- `SMTP_SERVER`, `SMTP_USERNAME`, `SMTP_PASSWORD`
- `ALLOWED_SENDERS` – who may print (without it nothing is printed)

```bash
docker compose up -d --build
```

Open CUPS at `http://<your-server-ip>:631`, log in with `CUPS_ADMIN_USER` / `CUPS_ADMIN_PASSWORD`, add your
printer, and put the exact queue name into `PRINTER_NAME`. Then `docker compose up -d` again.

The Mail2Print web UI is at `http://<your-server-ip>:635`.

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `CUPS_ADMIN_USER` | `admin` | CUPS administrator username |
| `CUPS_ADMIN_PASSWORD` | **required** | CUPS administrator password. Compose refuses to start without it. |
| `CUPS_REMOTE_ADMIN` | `yes` | Allow CUPS administration from the network |
| `PRINTER_NAME` | **required** | Exact CUPS queue name |
| `CUPS_SERVER` | `localhost` | CUPS host (`host`, `host:port` or socket path) |
| `PRINT_TIMEOUT` | `300` | Seconds to wait for a final job state before reporting "status unknown" |
| `IMAP_SERVER` | **required** | IMAP server hostname |
| `IMAP_PORT` | `993` | IMAP port |
| `IMAP_SECURITY` | `ssl` | `ssl`, `starttls` or `none` |
| `EMAIL_ACCOUNT` / `EMAIL_PASSWORD` | **required** | Mailbox to monitor |
| `IMAP_FOLDER` | `INBOX` | Folder to watch |
| `IMAP_PRINTED_FOLDER` | empty | Move handled mails here (e.g. `Printed`). Empty: mark as read and keep. |
| `IMAP_FAILED_FOLDER` | empty | Move rejected/unparseable mails here (e.g. `Failed`). Empty: mark read (+ flagged if broken). |
| `SLEEP_TIME` | `60` | Poll interval in seconds |
| `SMTP_SERVER` | empty | SMTP server; empty disables all outgoing mail |
| `SMTP_PORT` | `587` | SMTP port |
| `SMTP_SECURITY` | from port | `starttls` (587), `ssl` (465) or `none` |
| `SMTP_TLS_VERIFY` | `true` | Verify the SMTP server certificate. `false` only for self-signed certificates (older versions never verified) |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | IMAP credentials | SMTP login |
| `FROM_ADDRESS` | `EMAIL_ACCOUNT` | Sender address of confirmations |
| `CONFIRM_TEMPLATE` | `default_en.j2` | Template (`default_de.j2`, `default_en.j2`, `default_es.j2`, `fancy.j2`, own) |
| `CONFIRM_SUBJECT` | empty | Fixed subject prefix. Empty: localized subject from the template. |
| `SEND_NO_ATTACHMENT_NOTICE` | `true` | Tell the sender when a mail contained nothing printable |
| `ALLOWED_SENDERS` | empty | Comma separated addresses or domains (`@example.com`). Old name `ALLOWED_RECIPIENTS` still works. |
| `ALLOW_ALL_SENDERS` | unset | `false`: with an empty `ALLOWED_SENDERS` nothing is printed (shipped in `.env.example`). Unset: an empty list prints for everyone like older versions, with a security warning in the log |
| `REQUIRE_SENDER_AUTH` | `false` | Only accept mails with DMARC pass or aligned DKIM/SPF pass |
| `TRUSTED_AUTHSERV_ID` | empty | authserv-id of your provider's `Authentication-Results` header (recommended with the option above) |
| `ALLOWED_ATTACHMENT_TYPES` | `pdf,png,jpg,jpeg,docx` | Allowed file extensions |
| `OFFICE_CONVERT` | `auto` | `auto`/`on`/`off`: convert office files to PDF with LibreOffice |
| `MAX_ATTACHMENT_MB` | `25` | Larger files are skipped (0 = no limit) |
| `MAX_ATTACHMENTS_PER_MAIL` | `20` | Further files are skipped (0 = no limit) |
| `MAX_JOBS_PER_SENDER_PER_HOUR` | `0` | Rate limit per sender (0 = off) |
| `INLINE_IMAGE_MAX_KB` | `200` | Images embedded in the HTML body (`cid:`) smaller than this are treated as signature and skipped. Larger ones (photos from phones) are printed. |
| `MIN_IMAGE_KB` | `0` | Skip any image attachment smaller than this (0 = off) |
| `ADMIN_EMAIL` | empty | Receives a technical report for every failed/unknown job |
| `NOTIFY_WEBHOOK_URL` | empty | JSON `POST` on failed/unknown jobs (Home Assistant webhook, ntfy, …) |
| `JOB_HISTORY_DAYS` | `365` | Job history retention |
| `WEBUI_ENABLED` | `true` | Start the web UI |
| `WEBUI_PORT` | `635` | Web UI port |
| `WEBUI_PASSWORD` | empty | Protect the web UI with HTTP Basic auth (user `WEBUI_USERNAME`, default `admin`) |
| `PUID` / `PGID` | `1000` | User the app runs as (`0` = root, old behaviour). If the volumes cannot be made writable for it, the app falls back to root with a warning |
| `LOG_MAX_MB` / `LOG_BACKUPS` | `5` / `5` | Log rotation of `logs/email2print.log` |

## Security notes

- **Set `ALLOWED_SENDERS` and `ALLOW_ALL_SENDERS=false`.** Without a list anyone who knows the address can
  print (kept for existing installations, logged as a security warning). Mails from other senders get no
  reply (no backscatter).
- For stronger protection set `REQUIRE_SENDER_AUTH=true` and `TRUSTED_AUTHSERV_ID` to the host name your mail
  provider writes into `Authentication-Results` (look at the headers of a received mail). Without the id only
  the topmost header is trusted.
- CUPS runs in the host network with remote administration. There is no default password any more; choose a
  strong `CUPS_ADMIN_PASSWORD`, or set `CUPS_REMOTE_ADMIN=no`.
- The web UI has no login by default. Set `WEBUI_PASSWORD` or keep port 635 inside a trusted network.
  Templates are rendered in a Jinja2 sandbox, so the template editor cannot be used to run code.
- The container runs as an unprivileged user (`PUID`/`PGID`). It keeps only `CAP_NET_BIND_SERVICE` to bind
  port 635; use `WEBUI_PORT` ≥ 1024 if you drop all capabilities.

## Templates

Confirmation templates live in `./mail2print/templates` (`*.j2`, Jinja2). They receive:

| Variable | Content |
|---|---|
| `jobs` | list of `{filename, status, reason, detail}`; `status` is `success`, `failed`, `skipped` or `unknown` |
| `counts` | `{success, failed, skipped, unknown}` |
| `overall` | `success`, `partial`, `failed`, `unknown` or `nothing` |
| `subject`, `sender`, `printer`, `timestamp`, `mail_id` | details of the incoming mail |
| `filename`, `status`, `job_id` | legacy variables, so old single-file templates keep working |

A template sets the mail subject with `{% set subject = "..." %}` and the language with `{% set lang = "de" %}`.
Reason codes (`type_not_allowed`, `inline_image`, `aborted`, `timeout`, …) are translated in the shipped
templates. On start, missing templates are installed; shipped templates you never edited are upgraded,
edited ones are left alone. The confirmation also carries an `X-Mail2Print-Status` header
(`printed=…; failed=…; skipped=…; unknown=…`) for mail filters.

## Office documents

CUPS cannot print `.docx` and other office formats itself (tested: `lp` rejects them with
*Unsupported document-format*). The image therefore contains LibreOffice (headless, writer/calc/impress
without GUI) and converts these files to PDF first. This makes the image about 960 MB instead of 320 MB. For a slim image
without office support set `INSTALL_LIBREOFFICE=false` in `.env` (build arg) and rebuild; office attachments are then
reported to the sender as "file format cannot be converted".

## Test environment

`docker-compose.test.yml` runs everything locally with simulated services and works on Docker Desktop
(bridge network instead of host network):

- **GreenMail** – IMAP/IMAPS/SMTP test server (accounts `print@`, `alice@`, `bob@`, `admin@example.test`,
  `mallory@evil.test`), plus a small STARTTLS submission relay in front of it,
- **CUPS** with a virtual PDF printer (`cups-pdf`; output in `./test-output/printed`) and a simulated faulty
  backend,
- **mail2print** built from the working copy (web UI on <http://localhost:6350>).

```bash
docker compose -f docker-compose.test.yml up -d --build
pip install -r tests/requirements-dev.txt
python tests/e2e/run_e2e.py --label mytest     # report in test-output/e2e-mytest.md
pytest                                          # unit tests, no Docker needed
```

Simulate printer problems by hand:

```bash
python tests/e2e/printer_mode.py offline    # also: disabled, rejecting, abort, cancel, hang, pdf, status
```

Nothing in the test environment talks to real mail servers or printers; all credentials in it are dummies.

## Troubleshooting

### The printer does not print

Check whether the printer exists in CUPS and whether `PRINTER_NAME` matches the queue name exactly:

```bash
docker exec cups lpstat -p
```

The web UI's *Settings* page shows the queue state, reasons and marker levels reported by CUPS.

### mail2print runs on another host than CUPS

CUPS only answers requests whose `Host:` header matches its `ServerName`/`ServerAlias`
(`Request from ... using invalid Host: field` in the CUPS log, `lp: The printer or class does not exist` on
the client). Use the CUPS host's name in `CUPS_SERVER`, set it as `CUPS_HOSTNAME` for the CUPS container, or
add `ServerAlias *` to `cupsd.conf`. The queue must also be shared.

### Confirmations say "status unknown"

The job did not finish within `PRINT_TIMEOUT`. Check whether the printer is on and the queue is enabled
(`lpstat -l -p <queue>`). Raise `PRINT_TIMEOUT` if large jobs take longer.

### Nothing is printed and the log says "Refusing to process mail"

`ALLOW_ALL_SENDERS=false` is set but `ALLOWED_SENDERS` is empty. Fill in `ALLOWED_SENDERS`. Mails stay unread
until then.

### Confirmations are not sent: "SMTP server certificate not trusted"

The SMTP certificate is now verified. Use the host name from the certificate in `SMTP_SERVER`, or set
`SMTP_TLS_VERIFY=false` for a self-signed certificate. Failed confirmations are retried for about 4 hours.

### The web UI does not open

Make sure port `635` (or `WEBUI_PORT`) is reachable and the container is healthy: `docker compose ps`.

### Upgrading an existing installation

An existing `.env` keeps working; `git pull && docker compose up -d --build` is enough. Tested by running the
old version (`c851c0d`) with a config made from the old `.env.example`, then switching only the image:

- job history: `data/jobs.json` is imported into SQLite (`data/mail2print.db`) and kept as `jobs.json.migrated`;
- templates: your edited templates are not touched and keep working (`filename`, `status`, `job_id` still exist;
  `filename` now lists all files of the mail). Shipped templates you never edited (including `default.j2`) are
  upgraded to the summary version. An active template that no longer exists is set aside as
  `active_template.txt.bak`;
- `ALLOWED_RECIPIENTS` keeps working (rename it to `ALLOWED_SENDERS` when convenient); an empty list keeps
  printing for everyone as before, with a warning;
- `CONFIRM_SUBJECT` from your `.env` is still used (now followed by the mail subject instead of the file name);
- volumes are chowned to `PUID:PGID` (1000); if that is not possible the app runs as root as before;
- mails stay in the inbox (marked read) unless you set `IMAP_PRINTED_FOLDER` / `IMAP_FAILED_FOLDER`.

What can need action:
- `CUPS_ADMIN_PASSWORD` must be set in `.env` (the old `.env.example` already contained it; only setups that
  relied on the built-in `changeme` default have to add it);
- SMTP servers with a self-signed certificate: set `SMTP_TLS_VERIFY=false`;
- new default limits: files over 25 MB and more than 20 attachments per mail are skipped and reported
  (`MAX_ATTACHMENT_MB=0`, `MAX_ATTACHMENTS_PER_MAIL=0` restore "unlimited");
- small images embedded in the HTML body (signature logos) are no longer printed.
