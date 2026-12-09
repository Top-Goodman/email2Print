import base64
import importlib
import os
import shutil

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    for k, v in {"DATA_DIR": tmp_path / "data", "LOG_DIR": tmp_path / "logs",
                 "TEMPLATES_DIR": tmp_path / "templates", "PRINTER_NAME": "testprinter",
                 "CUPS_SERVER": "127.0.0.1:9", "CONFIRM_TEMPLATE": "default_en.j2"}.items():
        monkeypatch.setenv(k, str(v))
    monkeypatch.delenv("WEBUI_PASSWORD", raising=False)
    shutil.copytree(os.path.join(ROOT, "templates"), tmp_path / "templates")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "email2print.log").write_text("\n".join(f"line {i}" for i in range(1000)) + "\n")
    import app.webui.server as server
    server = importlib.reload(server)
    db = server.db()
    mid = db.add_mail("k1", "<m1@x>", "alice@example.test", "Rechnung", "confirmed")
    db.add_job(mid, "alice@example.test", "Rechnung.pdf", "testprinter", "success", cups_job_id=5)
    db.add_job(mid, "alice@example.test", "setup.exe", "testprinter", "skipped", reason="type_not_allowed")
    db.add_job(mid, "alice@example.test", "Foto.jpg", "testprinter", "unknown", reason="timeout",
               error="printer stopped")
    return TestClient(server.app), server


def test_pages_render(client):
    c, _ = client
    for path in ("/", "/jobs", "/mail-templates", "/logs", "/settings"):
        r = c.get(path)
        assert r.status_code == 200, path
    jobs = c.get("/jobs").text
    assert "Rechnung.pdf" in jobs and "CUPS #5" in jobs and "printer stopped" in jobs
    assert "Foto.jpg" in c.get("/jobs?status=unknown").text
    assert "Rechnung.pdf" not in c.get("/jobs?status=unknown").text
    # printer unreachable is shown, not a crash
    assert "Printer Status" in c.get("/settings").text


def test_stats(client):
    c, _ = client
    s = c.get("/api/stats").json()
    assert s["total"] == 2 and s["success"] == 1 and s["unknown"] == 1  # skipped not counted


def test_template_edit_cycle(client):
    c, server = client
    assert c.get("/mail-templates/default_de.j2/content").json()["content"].startswith("{#-")
    assert c.post("/mail-templates/new", json={"name": "mine_de", "content": "Hallo {{ sender }}"}).json()["ok"]
    assert c.put("/mail-templates/mine_de.j2/save", json={"content": "Neu {{ jobs|length }}"}).status_code == 200
    r = c.post("/mail-templates/preview", json={"content": "{% for j in jobs %}{{ j.filename }};{% endfor %}"})
    assert "Rechnung_2026.pdf;" in r.json()["html"]
    assert c.post("/mail-templates/activate/mine_de.j2").json()["active"] == "mine_de.j2"
    assert c.delete("/mail-templates/mine_de.j2").status_code == 409  # active
    c.post("/mail-templates/activate/default_en.j2")
    assert c.delete("/mail-templates/mine_de.j2").json()["ok"]


def test_template_endpoints_reject_bad_input(client):
    c, _ = client
    assert c.put("/mail-templates/evil.py/save", json={"content": "x"}).status_code == 400
    assert c.get("/mail-templates/..%2F..%2Fetc%2Fpasswd/content").status_code == 404
    assert c.post("/mail-templates/new", json={"name": "../escape"}).status_code == 400
    r = c.put("/mail-templates/default_en.j2/save", json={"content": "{% if %}"})
    assert r.status_code == 400 and "template error" in r.json()["error"]
    r = c.post("/mail-templates/preview", json={"content": "{{ cycler.__init__.__globals__ }}"})
    assert r.status_code == 400


def test_log_tail():
    import tempfile
    from pathlib import Path

    from app.webui.server import tail_lines
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.log"
        p.write_text("".join(f"{i}\n" for i in range(100000)))
        assert tail_lines(p, 3, block=1024) == ["99997", "99998", "99999"]
        assert tail_lines(Path(d) / "missing.log") == []


def test_basic_auth(tmp_path, monkeypatch, client):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("WEBUI_PASSWORD", "s3cret")
    import app.webui.server as server
    server = importlib.reload(server)
    c = TestClient(server.app)
    assert c.get("/").status_code == 401
    assert c.get("/healthz").status_code == 200
    auth = {"Authorization": "Basic " + base64.b64encode(b"admin:s3cret").decode()}
    assert c.get("/api/stats", headers=auth).status_code == 200
    bad = {"Authorization": "Basic " + base64.b64encode(b"admin:nope").decode()}
    assert c.get("/api/stats", headers=bad).status_code == 401
