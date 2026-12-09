"""Test-only SMTP submission relay: STARTTLS + AUTH on port 587, forwards every
message unchanged to GreenMail (plain SMTP). Mimics a typical provider's
submission port so mail2print's STARTTLS/login code path is exercised."""
import os
import smtplib
import ssl
import time

from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult, LoginPassword

UPSTREAM = os.getenv("UPSTREAM_HOST", "greenmail")
UPSTREAM_PORT = int(os.getenv("UPSTREAM_PORT", "3025"))
USERS = dict(u.split(":", 1) for u in os.getenv("RELAY_USERS", "").split(",") if ":" in u)


def authenticator(server, session, envelope, mechanism, auth_data):
    if isinstance(auth_data, LoginPassword):
        user, pwd = auth_data.login.decode(), auth_data.password.decode()
        if USERS.get(user) == pwd:
            return AuthResult(success=True)
    return AuthResult(success=False, handled=False)


class Forwarder:
    async def handle_DATA(self, server, session, envelope):
        with smtplib.SMTP(UPSTREAM, UPSTREAM_PORT, timeout=20) as up:
            up.sendmail(envelope.mail_from, envelope.rcpt_tos, envelope.original_content)
        print(f"relayed {envelope.mail_from} -> {envelope.rcpt_tos}", flush=True)
        return "250 OK"


ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
ctx.load_cert_chain("/certs/server.pem", "/certs/server.key")
controller = Controller(
    Forwarder(), hostname="0.0.0.0", port=587, server_hostname="greenmail",
    tls_context=ctx, require_starttls=True, auth_required=True,
    authenticator=authenticator, auth_require_tls=True,
)
controller.start()
print("relay listening on 587", flush=True)
while True:
    time.sleep(3600)
