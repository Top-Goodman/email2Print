"""Minimal IPP/1.1 client (RFC 8010/8011) for reading job and printer state
from CUPS. Only what mail2print needs: Get-Job-Attributes and
Get-Printer-Attributes. Pure standard library, so no libcups/pycups build
dependency in the image.
"""
from __future__ import annotations

import http.client
import itertools
import socket
import struct
from dataclasses import dataclass, field

OP_GET_JOB_ATTRIBUTES = 0x0009
OP_GET_PRINTER_ATTRIBUTES = 0x000B

TAG_OPERATION = 0x01
TAG_END = 0x03
TAG_INTEGER, TAG_BOOLEAN, TAG_ENUM = 0x21, 0x22, 0x23
TAG_URI, TAG_CHARSET, TAG_LANGUAGE, TAG_KEYWORD = 0x45, 0x47, 0x48, 0x44
TAG_NAME = 0x42

JOB_PENDING, JOB_HELD, JOB_PROCESSING, JOB_STOPPED = 3, 4, 5, 6
JOB_CANCELED, JOB_ABORTED, JOB_COMPLETED = 7, 8, 9
FINAL_JOB_STATES = {JOB_CANCELED, JOB_ABORTED, JOB_COMPLETED}
JOB_STATE_NAMES = {3: "pending", 4: "pending-held", 5: "processing", 6: "processing-stopped",
                   7: "canceled", 8: "aborted", 9: "completed"}
PRINTER_STATE_NAMES = {3: "idle", 4: "processing", 5: "stopped"}

_request_ids = itertools.count(1)


class IPPError(Exception):
    pass


@dataclass
class IPPResponse:
    status: int
    attributes: dict = field(default_factory=dict)  # name -> value or list of values

    @property
    def ok(self) -> bool:
        return self.status < 0x0100


def _attr(tag: int, name: str, value) -> bytes:
    if tag in (TAG_INTEGER, TAG_ENUM):
        raw = struct.pack(">i", value)
    elif tag == TAG_BOOLEAN:
        raw = b"\x01" if value else b"\x00"
    else:
        raw = str(value).encode("utf-8")
    n = name.encode()
    return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(raw)) + raw


def encode_request(op: int, attrs: list[tuple[int, str, object]], request_id: int | None = None) -> bytes:
    rid = request_id if request_id is not None else next(_request_ids)
    out = struct.pack(">BBHi", 1, 1, op, rid) + bytes([TAG_OPERATION])
    out += _attr(TAG_CHARSET, "attributes-charset", "utf-8")
    out += _attr(TAG_LANGUAGE, "attributes-natural-language", "en")
    for tag, name, value in attrs:
        if isinstance(value, (list, tuple)):
            for i, v in enumerate(value):
                out += _attr(tag, name if i == 0 else "", v)
        else:
            out += _attr(tag, name, value)
    return out + bytes([TAG_END])


def decode_response(data: bytes) -> IPPResponse:
    if len(data) < 8:
        raise IPPError("short IPP response")
    status = struct.unpack(">H", data[2:4])[0]
    attrs: dict = {}
    pos, last = 8, None
    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == TAG_END:
            break
        if tag < 0x10:  # begin of an attribute group
            continue
        if pos + 2 > len(data):
            raise IPPError("truncated IPP response")
        nlen = struct.unpack(">H", data[pos:pos + 2])[0]
        name = data[pos + 2:pos + 2 + nlen].decode("utf-8", "replace")
        pos += 2 + nlen
        vlen = struct.unpack(">H", data[pos:pos + 2])[0]
        raw = data[pos + 2:pos + 2 + vlen]
        pos += 2 + vlen
        if tag in (TAG_INTEGER, TAG_ENUM) and vlen == 4:
            value = struct.unpack(">i", raw)[0]
        elif tag == TAG_BOOLEAN and vlen == 1:
            value = raw != b"\x00"
        elif 0x40 <= tag <= 0x4F or tag in (0x35, 0x36):
            value = raw.decode("utf-8", "replace")
        else:
            value = raw
        if name:
            last = name
            attrs[name] = value
        elif last is not None:  # additional value of a 1setOf attribute
            prev = attrs[last]
            attrs[last] = (prev if isinstance(prev, list) else [prev]) + [value]
    return IPPResponse(status=status, attributes=attrs)


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def parse_server(server: str) -> tuple[str, int | None]:
    """'host', 'host:port', 'host:port/version=1.1' or '/run/cups/cups.sock'."""
    server = (server or "localhost").split("/version=")[0].strip()
    if server.startswith("/"):
        return server, None
    if server.startswith("[") and "]" in server:  # [ipv6]:port
        host, _, rest = server[1:].partition("]")
        return host, int(rest.lstrip(":") or 631)
    if server.count(":") == 1:
        host, port = server.split(":")
        return host, int(port or 631)
    return server, 631


class IPPClient:
    def __init__(self, server: str = "", timeout: float = 10.0):
        self.host, self.port = parse_server(server)
        self.timeout = timeout

    def _uri(self, path: str) -> str:
        host = "localhost" if self.port is None else self.host
        port = 631 if self.port is None else self.port
        if ":" in host:
            host = f"[{host}]"
        return f"ipp://{host}:{port}{path}"

    def request(self, op: int, path: str, attrs: list) -> IPPResponse:
        body = encode_request(op, attrs)
        if self.port is None:
            conn: http.client.HTTPConnection = _UnixHTTPConnection(self.host, self.timeout)
        else:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            conn.request("POST", path, body=body, headers={"Content-Type": "application/ipp"})
            resp = conn.getresponse()
            data = resp.read()
            if resp.status != 200:
                raise IPPError(f"HTTP {resp.status} {resp.reason}")
            return decode_response(data)
        except (OSError, http.client.HTTPException) as exc:
            raise IPPError(str(exc)) from exc
        finally:
            conn.close()

    def get_job(self, printer: str, job_id: int) -> IPPResponse:
        return self.request(OP_GET_JOB_ATTRIBUTES, f"/printers/{printer}", [
            (TAG_URI, "printer-uri", self._uri(f"/printers/{printer}")),
            (TAG_INTEGER, "job-id", job_id),
            (TAG_NAME, "requesting-user-name", "mail2print"),
            (TAG_KEYWORD, "requested-attributes",
             ["job-state", "job-state-reasons", "job-state-message", "job-printer-state-message"]),
        ])

    def get_printer(self, printer: str) -> IPPResponse:
        return self.request(OP_GET_PRINTER_ATTRIBUTES, f"/printers/{printer}", [
            (TAG_URI, "printer-uri", self._uri(f"/printers/{printer}")),
            (TAG_NAME, "requesting-user-name", "mail2print"),
            (TAG_KEYWORD, "requested-attributes",
             ["printer-state", "printer-state-reasons", "printer-state-message",
              "printer-is-accepting-jobs", "marker-names", "marker-levels", "printer-make-and-model"]),
        ])
