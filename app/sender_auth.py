"""Evaluation of Authentication-Results headers (RFC 8601).

The From header alone is trivially forged. When REQUIRE_SENDER_AUTH is on, a
mail is only accepted if the receiving mail server recorded a DMARC pass, or
a DKIM/SPF pass for a domain aligned with the From domain.

Anyone can put an Authentication-Results header into a mail they send, so we
only trust headers written by our own provider: either those whose authserv-id
matches TRUSTED_AUTHSERV_ID, or (without that setting) only the topmost one,
which the last receiving server prepends.
"""
from __future__ import annotations

import re
from email.message import Message


def _aligned(domain: str, from_domain: str) -> bool:
    domain, from_domain = domain.lower().strip("."), from_domain.lower().strip(".")
    return bool(domain) and (domain == from_domain or from_domain.endswith("." + domain)
                             or domain.endswith("." + from_domain))


def _results(header: str) -> tuple[str, list[dict]]:
    header = re.sub(r"\([^)]*\)", " ", header)  # strip RFC 5322 comments
    parts = [p.strip() for p in header.split(";")]
    authserv = parts[0].split()[0].lower() if parts and parts[0] else ""
    results = []
    for p in parts[1:]:
        m = re.match(r"(?P<method>[a-z0-9_-]+)\s*=\s*(?P<result>[a-z]+)(?P<props>.*)", p, re.I | re.S)
        if not m:
            continue
        props = dict((k.lower(), v.strip('"').lower())
                     for k, v in re.findall(r"([a-z0-9_.-]+)\s*=\s*(\"[^\"]*\"|\S+)", m.group("props"), re.I))
        results.append({"method": m.group("method").lower(), "result": m.group("result").lower(), **props})
    return authserv, results


def check_sender_auth(msg: Message, from_addr: str, trusted_authserv_id: str = "") -> tuple[bool, str]:
    """Returns (passed, explanation)."""
    headers = msg.get_all("Authentication-Results") or []
    if not headers:
        return False, "no Authentication-Results header"
    from_domain = from_addr.rsplit("@", 1)[-1].lower() if "@" in from_addr else ""
    if trusted_authserv_id:
        selected = [h for h in headers if _results(str(h))[0] == trusted_authserv_id.lower()]
        if not selected:
            return False, f"no Authentication-Results from {trusted_authserv_id}"
    else:
        selected = [headers[0]]
    for h in selected:
        _, results = _results(str(h))
        for r in results:
            if r["result"] != "pass":
                continue
            if r["method"] == "dmarc":
                hf = r.get("header.from", from_domain)
                if _aligned(hf, from_domain):
                    return True, "dmarc=pass"
            elif r["method"] == "dkim":
                d = r.get("header.d") or r.get("header.i", "").rsplit("@", 1)[-1]
                if _aligned(d, from_domain):
                    return True, f"dkim=pass ({d})"
            elif r["method"] == "spf":
                d = r.get("smtp.mailfrom", "").rsplit("@", 1)[-1]
                if _aligned(d, from_domain):
                    return True, f"spf=pass ({d})"
    return False, "no aligned dmarc/dkim/spf pass"
