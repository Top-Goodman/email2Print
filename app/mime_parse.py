"""Parsing of incoming mails: robust header decoding and attachment selection.

Nothing in here may raise on malformed input. Every MIME part that looks like
a file ends up in the result, either as printable or with a skip reason, so
the confirmation can tell the sender what happened to each file.
"""
from __future__ import annotations

import email.utils
import hashlib
import os
import re
from dataclasses import dataclass, field
from email.header import decode_header
from email.message import Message

# Skip reason codes (translated in the confirmation templates)
SKIP_TYPE = "type_not_allowed"
SKIP_EMPTY = "empty"
SKIP_TOO_LARGE = "too_large"
SKIP_INLINE = "inline_image"
SKIP_SMALL_IMAGE = "small_image"
SKIP_TOO_MANY = "too_many_attachments"

IMAGE_TYPES = {"jpg", "jpeg", "png", "gif", "bmp", "tif", "tiff", "webp"}


def _clean(text: str) -> str:
    """Remove lone surrogates (from undecodable 8-bit headers) and control chars."""
    text = text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)


def decode_mime_words(value) -> str:
    """Decode RFC 2047 encoded words. Unknown or broken charsets never raise:
    they fall back to UTF-8 (and then Latin-1) with replacement characters."""
    if value is None:
        return ""
    value = str(value)
    try:
        parts = decode_header(value)
    except Exception:  # noqa: BLE001 - malformed header, use it as is
        return _clean(value)
    out = []
    for part, enc in parts:
        if isinstance(part, str):
            out.append(part)
            continue
        text = None
        for candidate in (enc, "utf-8"):
            if not candidate or candidate == "unknown-8bit":
                continue
            try:
                text = part.decode(candidate, errors="replace")
                break
            except (LookupError, UnicodeError):
                continue
        if text is None:
            text = part.decode("utf-8", errors="replace")
        out.append(text)
    return _clean("".join(out)).strip()


def safe_suffix(filename: str) -> str:
    suffix = os.path.splitext(filename)[1].lower().lstrip(".")
    return suffix if re.fullmatch(r"[a-z0-9]{1,10}", suffix) else ""


@dataclass
class Attachment:
    filename: str
    suffix: str
    content_type: str
    payload: bytes = b""
    skip_reason: str = ""          # code, empty = printable
    skip_detail: str = ""
    size: int = 0

    @property
    def printable(self) -> bool:
        return not self.skip_reason


@dataclass
class ParsedMail:
    sender: str
    sender_display: str
    subject: str
    message_id: str
    dedup_key: str
    attachments: list[Attachment] = field(default_factory=list)

    @property
    def printable(self) -> list[Attachment]:
        return [a for a in self.attachments if a.printable]


def _referenced_cids(msg: Message) -> set[str]:
    cids: set[str] = set()
    for part in msg.walk():
        if part.get_content_type() != "text/html":
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            html = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except (LookupError, UnicodeError):
            html = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
        for cid in re.findall(r"cid:([^\"'\s>)]+)", html, flags=re.IGNORECASE):
            cids.add(cid.strip().lower())
    return cids


def _filename(part: Message) -> str:
    try:
        raw = part.get_filename()
    except Exception:  # noqa: BLE001 - broken RFC 2231 parameters
        raw = None
    if raw is None:
        return ""
    # get_filename() handles RFC 2231 but leaves RFC 2047 encoded words alone
    name = decode_mime_words(raw)
    name = name.replace("\\", "/").split("/")[-1].strip()
    return name or "unnamed"


def parse_mail(msg: Message, raw: bytes, cfg) -> ParsedMail:
    sender_display = decode_mime_words(msg.get("From", ""))
    sender = email.utils.parseaddr(sender_display)[1].lower()
    subject = decode_mime_words(msg.get("Subject", "")) or "(no subject)"
    message_id = (msg.get("Message-ID") or "").strip()
    dedup_key = message_id or "sha256:" + hashlib.sha256(raw).hexdigest()

    result = ParsedMail(sender=sender, sender_display=sender_display, subject=subject,
                        message_id=message_id, dedup_key=dedup_key)
    cids = _referenced_cids(msg)
    max_bytes = cfg.max_attachment_mb * 1024 * 1024 if cfg.max_attachment_mb > 0 else 0

    for part in msg.walk():
        if part.is_multipart():
            continue
        filename = _filename(part)
        if not filename:
            continue  # body text etc.
        suffix = safe_suffix(filename)
        try:
            payload = part.get_payload(decode=True) or b""
        except Exception:  # noqa: BLE001
            payload = b""
        att = Attachment(filename=filename, suffix=suffix, content_type=part.get_content_type(),
                         payload=payload, size=len(payload))
        cid = (part.get("Content-ID") or "").strip().strip("<>").lower()
        is_image = suffix in IMAGE_TYPES or att.content_type.startswith("image/")

        if not payload:
            att.skip_reason = SKIP_EMPTY
        elif is_image and cid and cid in cids and att.size < cfg.inline_image_max_kb * 1024:
            # Logo/signature embedded in the HTML body (Outlook, phones).
            att.skip_reason = SKIP_INLINE
        elif cfg.allowed_types and suffix not in cfg.allowed_types:
            att.skip_reason = SKIP_TYPE
            att.skip_detail = f".{suffix}" if suffix else "?"
        elif max_bytes and att.size > max_bytes:
            att.skip_reason = SKIP_TOO_LARGE
            att.skip_detail = f"{att.size / 1024 / 1024:.1f} MB > {cfg.max_attachment_mb} MB"
        elif is_image and cfg.min_image_kb and att.size < cfg.min_image_kb * 1024:
            att.skip_reason = SKIP_SMALL_IMAGE
        if att.skip_reason:
            att.payload = b""  # do not keep what we will not print
        result.attachments.append(att)

    if cfg.max_attachments_per_mail > 0:
        printable = [a for a in result.attachments if a.printable]
        for extra in printable[cfg.max_attachments_per_mail:]:
            extra.skip_reason = SKIP_TOO_MANY
            extra.skip_detail = str(cfg.max_attachments_per_mail)
            extra.payload = b""
    return result
