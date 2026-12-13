import json
import os
from email.message import Message

import pytest
from unit.helpers import BASE_ENV, LOG

from app.config import ConfigError, load_config
from app.db import DB
from app.install_templates import install
from app.sender_auth import check_sender_auth
from app.templates_engine import build_context, render_confirmation, render_string, safe_template_path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JOBS = [{"filename": "a.pdf", "status": "success", "reason": "", "detail": ""}]


def test_sandbox_blocks_ssti():
    from jinja2.exceptions import SecurityError
    with pytest.raises(SecurityError):
        render_string("{{ cycler.__init__.__globals__.os.popen('id').read() }}", {})
    with pytest.raises(SecurityError):
        render_string("{{ ''.__class__.__mro__[1].__subclasses__() }}", {})


def test_legacy_single_file_template_still_renders(tmp_path):
    (tmp_path / "old.j2").write_text("File {{ filename }} status {{ status }} id {{ job_id }}")
    ctx = build_context(sender="a@b", subject="s", printer="p", mail_id="m1", timestamp="2026-01-01T00:00",
                        jobs=JOBS + [{"filename": "b.pdf", "status": "success", "reason": "", "detail": ""}])
    _, body, _ = render_confirmation(str(tmp_path), "old.j2", ctx)
    assert body == "File a.pdf, b.pdf status success id m1"


def test_broken_or_missing_template_falls_back(tmp_path):
    (tmp_path / "broken.j2").write_text("{% if %}")
    ctx = build_context(sender="a@b", subject="s", printer="p", mail_id="m1", timestamp="t", jobs=JOBS)
    _, body, _ = render_confirmation(str(tmp_path), "broken.j2", ctx, LOG)
    assert "a.pdf" in body
    _, body, _ = render_confirmation(str(tmp_path), "../../etc/passwd", ctx, LOG)
    assert "a.pdf" in body


@pytest.mark.parametrize("name", ["../x.j2", "/etc/passwd", "x.py", "..", "", "a/b.j2", "x.j2\x00.txt"])
def test_template_path_rejects(tmp_path, name):
    assert safe_template_path(str(tmp_path), name) is None


def test_template_path_prefix_trick(tmp_path):
    # old check: str(path).startswith("/app/templates") also matched /app/templates_default
    base = tmp_path / "templates"
    base.mkdir()
    assert safe_template_path(str(base), "../templates_default/x.j2") is None
    assert safe_template_path(str(base), "ok_de.j2") == os.path.realpath(base / "ok_de.j2")


def test_overall_status():
    mk = lambda *s: build_context(sender="", subject="", printer="", mail_id="", timestamp="",  # noqa: E731
                                  jobs=[{"filename": "f", "status": x, "reason": "", "detail": ""} for x in s])
    assert mk("success", "skipped")["overall"] == "success"
    assert mk("success", "failed")["overall"] == "partial"
    assert mk("failed")["overall"] == "failed"
    assert mk("success", "unknown")["overall"] == "unknown"
    assert mk("skipped")["overall"] == "nothing"
    assert mk()["overall"] == "nothing"


def _msg(*headers):
    m = Message()
    for h in headers:
        m["Authentication-Results"] = h
    return m


def test_sender_auth():
    good = "mx.provider.test; dkim=pass header.d=example.test; spf=pass smtp.mailfrom=alice@example.test"
    assert check_sender_auth(_msg(good), "alice@example.test")[0]
    assert check_sender_auth(_msg("mx.provider.test; dmarc=pass (p=reject) header.from=example.test"),
                             "alice@example.test")[0]
    # dkim pass for a foreign domain does not count
    assert not check_sender_auth(_msg("mx.provider.test; dkim=pass header.d=evil.test"), "alice@example.test")[0]
    # forged header further down is ignored without trusted id (only topmost counts)
    forged = _msg("mx.provider.test; dmarc=fail header.from=example.test", good)
    assert not check_sender_auth(forged, "alice@example.test")[0]
    # with trusted authserv-id only that server's verdict counts
    m = _msg("attacker.test; dmarc=pass header.from=example.test", "mx.provider.test; dmarc=fail")
    assert not check_sender_auth(m, "alice@example.test", "mx.provider.test")[0]
    assert check_sender_auth(_msg(good), "alice@example.test", "mx.provider.test")[0]


def test_config_sender_lists():
    env = dict(BASE_ENV)
    del env["ALLOWED_SENDERS"]
    c = load_config(dict(env, ALLOWED_RECIPIENTS="Alice@Example.test, @firma.test"))
    assert c.sender_allowed("alice@example.test") and c.sender_allowed("bob@firma.test")
    assert not c.sender_allowed("bob@evil.test") and not c.sender_allowed("x@sub.firma.test")
    assert any("deprecated" in w for w in c.warnings)
    # unset: old behaviour (open printer) with a security warning
    c = load_config(env)
    assert c.sender_allowed("anyone@x.test") and any("SECURITY" in w for w in c.warnings)
    # explicitly false (what .env.example ships): nothing is printed
    c = load_config(dict(env, ALLOW_ALL_SENDERS="false"))
    assert not c.sender_allowed("anyone@x.test") and any("nothing will be printed" in w for w in c.warnings)
    with pytest.raises(ConfigError):
        load_config({"IMAP_SERVER": "x"})
    with pytest.raises(ConfigError):
        load_config(dict(BASE_ENV, PRINT_TIMEOUT="abc"))


def test_jobs_json_migration(tmp_path):
    old = [{"id": "abc", "timestamp": "2025-01-01T10:00:00", "sender": "a@b", "filename": "x.pdf",
            "printer": "p", "status": "success", "template_used": "default.html", "error": ""},
           {"id": "def", "timestamp": "2025-01-02T10:00:00", "sender": "a@b", "filename": "y.pdf",
            "printer": "p", "status": "failed", "error": "boom"}]
    (tmp_path / "jobs.json").write_text(json.dumps(old))
    db = DB(str(tmp_path / "m.db"))
    assert db.migrate_json(str(tmp_path / "jobs.json")) == 2
    assert not (tmp_path / "jobs.json").exists() and (tmp_path / "jobs.json.migrated").exists()
    assert db.stats()["total"] == 2 and db.stats()["success"] == 1
    assert db.migrate_json(str(tmp_path / "jobs.json")) == 0


def test_install_templates_upgrades_only_untouched(tmp_path):
    dst, data = tmp_path / "tpl", tmp_path / "data"
    dst.mkdir()
    data.mkdir()
    old_en = (b'<!DOCTYPE html>\n')  # placeholder, replaced below with real old default
    import subprocess
    try:
        old_en = subprocess.run(["git", "-C", ROOT, "show", "c851c0d:templates/default_en.j2"],
                                capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git history not available")
    (dst / "default_en.j2").write_bytes(old_en.replace(b"\r\n", b"\n"))
    (dst / "default_de.j2").write_text("my own edited template {{ filename }}")
    (dst / "default.j2").write_bytes(old_en)
    (data / "active_template.txt").write_text("default.html")
    install(os.path.join(ROOT, "templates"), str(dst), str(data), log=lambda *_: None)
    assert "jobs" in (dst / "default_en.j2").read_text(encoding="utf-8")       # upgraded
    assert (dst / "default_de.j2").read_text() == "my own edited template {{ filename }}"  # kept
    assert (dst / "default_es.j2").exists()                                    # installed
    assert "jobs" in (dst / "default.j2").read_text(encoding="utf-8")         # kept + upgraded (may be configured)
    assert not (data / "active_template.txt").exists()                         # stale override set aside
    assert (data / "active_template.txt.bak").read_text() == "default.html"
