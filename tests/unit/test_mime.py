import email

import testdata as td
from unit.helpers import make_cfg

from app.mime_parse import (
    SKIP_INLINE,
    SKIP_TOO_LARGE,
    SKIP_TOO_MANY,
    SKIP_TYPE,
    decode_mime_words,
    parse_mail,
    safe_suffix,
)

ALICE = "alice@example.test"


def parse(msg, cfg):
    raw = msg.as_bytes()
    return parse_mail(email.message_from_bytes(raw), raw, cfg)


def test_decode_unknown_charset_does_not_raise():
    assert "kaputt" in decode_mime_words("=?x-unknown-charset?Q?kaputt_=E4?=")
    assert decode_mime_words("=?x-mac-klingon?B?////?=") != ""


def test_decode_latin1_and_utf8():
    assert decode_mime_words("=?iso-8859-1?Q?Pr=FCfung?=") == "Prüfung"
    assert decode_mime_words("=?utf-8?B?w6TDtsO8?=") == "äöü"
    assert decode_mime_words(None) == ""


def test_decode_strips_surrogates_and_control_chars():
    assert decode_mime_words("a\udce4b\x00c") == "a�bc"


def test_safe_suffix():
    assert safe_suffix("Rechnung.PDF") == "pdf"
    assert safe_suffix("evil.p/df") == ""
    assert safe_suffix("noext") == ""


def test_four_pdfs_all_printable(tmp_path):
    m = parse(td.mail_pdfs(ALICE, "t", 4), make_cfg(tmp_path))
    assert [a.filename for a in m.printable] == [f"t_doc{i}.pdf" for i in range(1, 5)]
    assert m.sender == ALICE and m.message_id


def test_mixed_skips_disallowed_types(tmp_path):
    m = parse(td.mail_mixed(ALICE, "t"), make_cfg(tmp_path))
    by_name = {a.filename: a for a in m.attachments}
    assert by_name["t_setup.exe"].skip_reason == SKIP_TYPE
    assert by_name["t_archiv.zip"].skip_reason == SKIP_TYPE
    assert by_name["t_setup.exe"].payload == b""  # not kept in memory
    assert {a.filename for a in m.printable} == {"t_dokument.pdf", "t_brief.docx", "t_foto.jpg"}


def test_signature_image_skipped_but_pdf_printed(tmp_path):
    m = parse(td.mail_signature(ALICE, "t"), make_cfg(tmp_path))
    assert [a.filename for a in m.printable] == ["t_rechnung.pdf"]
    logo = next(a for a in m.attachments if a.filename == "image001.png")
    assert logo.skip_reason == SKIP_INLINE


def test_large_inline_image_is_printed(tmp_path):
    """iPhone mails embed real photos inline with a cid reference."""
    m = parse(td.mail_signature(ALICE, "t"), make_cfg(tmp_path, INLINE_IMAGE_MAX_KB=0))
    assert "image001.png" in [a.filename for a in m.printable]


def test_umlaut_filename_and_subject(tmp_path):
    m = parse(td.mail_umlaut(ALICE, "t"), make_cfg(tmp_path))
    assert m.subject == "[t] Prüfung über Größe"
    assert m.printable[0].filename == "t_Prüfungsübersicht äöü ß €.pdf"


def test_bad_charset_mail_still_printable(tmp_path):
    m = parse(td.mail_bad_charset(ALICE, "t"), make_cfg(tmp_path))
    assert len(m.printable) == 1
    assert m.printable[0].suffix == "pdf"
    assert "kaputter Zeichensatz" in m.subject


def test_no_attachment(tmp_path):
    assert parse(td.mail_no_attachment(ALICE, "t"), make_cfg(tmp_path)).attachments == []


def test_size_and_count_limits(tmp_path):
    cfg = make_cfg(tmp_path, MAX_ATTACHMENTS_PER_MAIL=2)
    m = parse(td.mail_pdfs(ALICE, "t", 4), cfg)
    assert [a.skip_reason for a in m.attachments] == ["", "", SKIP_TOO_MANY, SKIP_TOO_MANY]
    cfg = make_cfg(tmp_path, MAX_ATTACHMENT_MB=0)
    assert len(parse(td.mail_pdfs(ALICE, "t", 1), cfg).printable) == 1  # 0 = unlimited
    cfg.max_attachment_mb = 1
    msg = td.mail_pdfs(ALICE, "t", 0)
    td._attach(msg, b"%PDF" + b"0" * (2 * 1024 * 1024), "big.pdf", subtype="pdf")
    assert parse(msg, cfg).attachments[0].skip_reason == SKIP_TOO_LARGE


def test_path_in_filename_is_stripped(tmp_path):
    msg = td.mail_pdfs(ALICE, "t", 0)
    td._attach(msg, b"%PDF-1.4", "../../etc/passwd.pdf", subtype="pdf")
    assert parse(msg, make_cfg(tmp_path)).attachments[0].filename == "passwd.pdf"


def test_dedup_key_without_message_id(tmp_path):
    msg = td.mail_pdfs(ALICE, "t", 1)
    del msg["Message-ID"]
    assert parse(msg, make_cfg(tmp_path)).dedup_key.startswith("sha256:")
