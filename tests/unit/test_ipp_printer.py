import struct

from unit.helpers import FakeIPP

from app import ipp, printer


def _response(status, attrs):
    out = struct.pack(">BBHi", 1, 1, status, 1) + bytes([0x01])
    out += ipp._attr(ipp.TAG_CHARSET, "attributes-charset", "utf-8")
    out += bytes([0x02])  # job attributes group
    for tag, name, value in attrs:
        if isinstance(value, list):
            for i, v in enumerate(value):
                out += ipp._attr(tag, name if i == 0 else "", v)
        else:
            out += ipp._attr(tag, name, value)
    return out + bytes([0x03])


def test_decode_job_state_and_1setof():
    data = _response(0, [(ipp.TAG_ENUM, "job-state", 8),
                         (ipp.TAG_KEYWORD, "job-state-reasons", ["job-aborted-by-system", "printer-stopped"]),
                         (0x41, "job-printer-state-message", "Paper jam")])
    r = ipp.decode_response(data)
    assert r.ok
    assert r.attributes["job-state"] == 8
    assert r.attributes["job-state-reasons"] == ["job-aborted-by-system", "printer-stopped"]
    assert r.attributes["job-printer-state-message"] == "Paper jam"


def test_encode_request_roundtrip_header():
    data = ipp.encode_request(ipp.OP_GET_JOB_ATTRIBUTES, [(ipp.TAG_INTEGER, "job-id", 42)], request_id=7)
    assert data[:8] == struct.pack(">BBHi", 1, 1, ipp.OP_GET_JOB_ATTRIBUTES, 7)
    assert b"job-id" in data and data.endswith(b"\x03")


def test_decode_error_status():
    assert not ipp.decode_response(_response(0x0406, [])).ok


def test_parse_server():
    assert ipp.parse_server("") == ("localhost", 631)
    assert ipp.parse_server("cups:6310/version=1.1") == ("cups", 6310)
    assert ipp.parse_server("printhost") == ("printhost", 631)
    assert ipp.parse_server("[::1]:631") == ("::1", 631)
    assert ipp.parse_server("/run/cups/cups.sock") == ("/run/cups/cups.sock", None)


def test_request_id_parsing():
    assert printer.parse_request_id("request id is testprinter-12 (1 file(s))\n") == 12
    assert printer.parse_request_id("request id is My-Office-Printer-7 (1 file(s))") == 7
    assert printer.parse_request_id("lp: Error - The printer or class does not exist.") is None


def test_lp_command():
    assert printer.cups_server_arg("cups:631") == "cups:631/version=1.1"
    assert printer.cups_server_arg("cups:631/version=1.1") == "cups:631/version=1.1"
    assert printer.cups_server_arg("") == ""
    cmd = printer.build_lp_cmd("localhost", "q", "/tmp/a.pdf", "Rechnung ä.pdf")
    assert cmd == ["lp", "-h", "localhost/version=1.1", "-d", "q", "-t", "Rechnung ä.pdf", "/tmp/a.pdf"]


def test_job_state_mapping():
    c = FakeIPP({1: 9, 2: 8, 3: 7, 4: 3, 5: "error"})
    assert printer.get_job_state(c, "q", 1).name == "completed"
    assert printer.get_job_state(c, "q", 1).final
    assert printer.get_job_state(c, "q", 2).name == "aborted"
    assert printer.get_job_state(c, "q", 3).name == "canceled"
    assert not printer.get_job_state(c, "q", 4).final
    assert printer.get_job_state(c, "q", 5).state is None
    assert printer.get_job_state(c, "q", 99).name == "not-found"


def test_submit_reports_lp_failure(monkeypatch):
    import logging
    import subprocess

    def fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, "", "lp: Error - The printer or class does not exist.")
    monkeypatch.setattr(subprocess, "run", fake_run)
    r = printer.submit("/tmp/x.pdf", "q", "x.pdf", "", logging.getLogger())
    assert not r.ok and "does not exist" in r.error
