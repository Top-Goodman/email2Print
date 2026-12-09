"""Generators for the test attachments and test mails used by the E2E run.

Everything is created on the fly: tiny but valid PDFs, a DOCX, JPEG/PNG images
and MIME messages covering the edge cases mail2print has to handle.
Each document carries a marker text "M2P-<tag>" so printed output (cups-pdf)
can be mapped back to the scenario that produced it.
"""
from __future__ import annotations

import io
import zipfile
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid

PRINT_ADDR = "print@example.test"


# ── Documents ────────────────────────────────────────────────────────────────
def make_pdf(text: str, pages: int = 1) -> bytes:
    """Minimal valid PDF with one line of Helvetica text per page."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    objs: list[bytes] = []
    kids = " ".join(f"{3 + i * 2} 0 R" for i in range(pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode())
    font_id = 3 + pages * 2
    for i in range(pages):
        stream = f"BT /F1 24 Tf 72 720 Td ({safe} p{i + 1}) Tj ET".encode("latin-1", "replace")
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {4 + i * 2} 0 R >>".encode()
        )
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_docx(text: str) -> bytes:
    """Minimal Word document (Office Open XML) with a heading and a table."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )

    def para(t, bold=False):
        rpr = "<w:rPr><w:b/><w:sz w:val=\"36\"/></w:rPr>" if bold else ""
        return f"<w:p><w:r>{rpr}<w:t xml:space=\"preserve\">{t}</w:t></w:r></w:p>"

    def cell(t):
        return f"<w:tc><w:tcPr><w:tcW w:w=\"3000\" w:type=\"dxa\"/></w:tcPr>{para(t)}</w:tc>"

    table = (
        "<w:tbl><w:tblPr><w:tblBorders>"
        + "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="000000"/>'
                  for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
        + "</w:tblBorders></w:tblPr>"
        + "<w:tr>" + cell("Spalte A") + cell("Spalte B") + "</w:tr>"
        + "<w:tr>" + cell("Größe") + cell("Übermaß ß €") + "</w:tr>"
        + "</w:tbl>"
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        + para(text, bold=True)
        + para("Umlaute: äöü ÄÖÜ ß – Sonderzeichen € „Zitat“")
        + table
        + "</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
    return buf.getvalue()


def _pil_image(size, color, fmt, text=None):
    from PIL import Image, ImageDraw  # dev dependency (tests/requirements-dev.txt)

    img = Image.new("RGB", size, color)
    if text:
        ImageDraw.Draw(img).text((10, 10), text, fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def make_jpg(text: str) -> bytes:
    return _pil_image((800, 600), (200, 230, 255), "JPEG", text)


def make_logo_png() -> bytes:
    """Small signature logo like the ones Outlook/phones embed."""
    return _pil_image((120, 40), (79, 70, 229), "PNG", "LOGO")


# ── Mails ────────────────────────────────────────────────────────────────────
def _base(sender: str, subject: str, msgid: str | None = None, multipart: str = "mixed"):
    msg = MIMEMultipart(multipart)
    msg["From"] = sender
    msg["To"] = PRINT_ADDR
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = msgid or make_msgid(domain="example.test")
    msg["Subject"] = subject
    return msg


def _attach(msg, data: bytes, filename: str, maintype="application", subtype="octet-stream"):
    part = MIMEApplication(data, _subtype=subtype) if maintype == "application" else MIMEImage(data, _subtype=subtype)
    part.add_header("Content-Disposition", "attachment", filename=filename)
    msg.attach(part)
    return part


def mail_pdfs(sender: str, tag: str, count: int, msgid: str | None = None) -> MIMEMultipart:
    msg = _base(sender, f"[{tag}] {count} PDF(s)", msgid)
    msg.attach(MIMEText(f"Bitte drucken ({tag}).", "plain", "utf-8"))
    for i in range(1, count + 1):
        _attach(msg, make_pdf(f"M2P-{tag}-doc{i}"), f"{tag}_doc{i}.pdf", subtype="pdf")
    return msg


def mail_mixed(sender: str, tag: str) -> MIMEMultipart:
    msg = _base(sender, f"[{tag}] PDF + DOCX + JPG + verbotene Dateien")
    msg.attach(MIMEText("Gemischte Anhänge.", "plain", "utf-8"))
    _attach(msg, make_pdf(f"M2P-{tag}-pdf"), f"{tag}_dokument.pdf", subtype="pdf")
    _attach(msg, make_docx(f"M2P-{tag}-docx Wordtest"), f"{tag}_brief.docx",
            subtype="vnd.openxmlformats-officedocument.wordprocessingml.document")
    _attach(msg, make_jpg(f"M2P-{tag}-jpg"), f"{tag}_foto.jpg", maintype="image", subtype="jpeg")
    _attach(msg, b"MZ\x90\x00" + b"\x00" * 200, f"{tag}_setup.exe", subtype="x-msdownload")
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as z:
        z.writestr("inner.pdf", make_pdf("inner"))
    _attach(msg, zbuf.getvalue(), f"{tag}_archiv.zip", subtype="zip")
    return msg


def mail_signature(sender: str, tag: str) -> MIMEMultipart:
    """Outlook-style: multipart/mixed[ multipart/related[ alternative, logo ], pdf ]."""
    msg = _base(sender, f"[{tag}] Rechnung mit Signatur")
    related = MIMEMultipart("related")
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText("Anbei die Rechnung.\n--\nFirma GmbH", "plain", "utf-8"))
    alt.attach(MIMEText(
        '<html><body><p>Anbei die Rechnung.</p><p>--<br>Firma GmbH<br>'
        '<img src="cid:image001.png@01DA0000.12345670" alt="Logo"></p></body></html>', "html", "utf-8"))
    related.attach(alt)
    logo = MIMEImage(make_logo_png(), _subtype="png")
    logo.add_header("Content-ID", "<image001.png@01DA0000.12345670>")
    logo.add_header("Content-Disposition", "inline", filename="image001.png")
    related.attach(logo)
    msg.attach(related)
    _attach(msg, make_pdf(f"M2P-{tag}-rechnung"), f"{tag}_rechnung.pdf", subtype="pdf")
    return msg


def mail_no_attachment(sender: str, tag: str) -> MIMEMultipart:
    msg = _base(sender, f"[{tag}] Ohne Anhang")
    msg.attach(MIMEText("Hier ist leider nichts angehängt.", "plain", "utf-8"))
    return msg


def mail_umlaut(sender: str, tag: str) -> MIMEMultipart:
    """Valid but non-ASCII: ISO-8859-1 subject, UTF-8 RFC 2231 filename."""
    msg = _base(sender, f"=?iso-8859-1?Q?[{tag}]_Pr=FCfung_=FCber_Gr=F6=DFe?=")
    msg.attach(MIMEText("Umlaut-Test äöüß", "plain", "utf-8"))
    part = MIMEApplication(make_pdf(f"M2P-{tag}-umlaut"), _subtype="pdf")
    part.add_header("Content-Disposition", "attachment",
                    filename=("utf-8", "", f"{tag}_Prüfungsübersicht äöü ß €.pdf"))
    msg.attach(part)
    return msg


def mail_bad_charset(sender: str, tag: str) -> MIMEMultipart:
    """Unknown charsets in subject and filename (crashes naive decode_header users)."""
    msg = _base(sender, f"=?x-unknown-charset?Q?[{tag}]_kaputter_Zeichensatz_=E4?=")
    msg.attach(MIMEText("Kaputter Zeichensatz.", "plain", "utf-8"))
    part = MIMEApplication(make_pdf(f"M2P-{tag}-charset"), _subtype="pdf")
    part.add_header("Content-Disposition", "attachment",
                    filename=f"=?x-mac-klingon?Q?{tag}_datei_=E4.pdf?=")
    msg.attach(part)
    return msg
