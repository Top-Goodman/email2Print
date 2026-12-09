#!/bin/sh
# Generates a throw-away test CA and a TLS certificate for the "greenmail"
# host so mail2print can talk IMAPS/STARTTLS with full certificate checks.
set -e
OUT=/certs
# bump CERT_VERSION to regenerate (e.g. after adding a host name)
CERT_VERSION=2
[ "$(cat "$OUT/version" 2>/dev/null)" = "$CERT_VERSION" ] && { echo "certs exist"; exit 0; }
apk add --no-cache openssl >/dev/null
cd "$OUT"
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=mail2print test CA" \
  -keyout ca.key -out ca.pem
openssl req -newkey rsa:2048 -nodes -subj "/CN=greenmail" -keyout server.key -out server.csr
printf "subjectAltName=DNS:greenmail,DNS:smtp-relay,DNS:localhost,IP:127.0.0.1\n" > ext.cnf
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 3650 \
  -extfile ext.cnf -out server.pem
openssl pkcs12 -export -name greenmail -inkey server.key -in server.pem -certfile ca.pem \
  -passout pass:changeit -out greenmail.p12
echo "$CERT_VERSION" > version
chmod 0644 ./*
echo "certs generated"
