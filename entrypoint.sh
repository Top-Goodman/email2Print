#!/bin/sh
set -e

# ── CUPS client config (only for manual 'lpstat' etc.; the app passes -h itself)
if [ -n "${CUPS_SERVER}" ]; then
    SERVER="${CUPS_SERVER}"
    case "${SERVER}" in
        /*|*/version=*) ;;
        *) SERVER="${SERVER}/version=1.1" ;;
    esac
    mkdir -p /etc/cups
    echo "ServerName ${SERVER}" > /etc/cups/client.conf 2>/dev/null || true
    echo "[entrypoint] CUPS client configured: ServerName ${SERVER}"
else
    echo "[entrypoint] CUPS_SERVER not set, using localhost."
fi

# ── normalize web UI settings
case "$(echo "${WEBUI_ENABLED:-true}" | tr 'A-Z' 'a-z')" in
    false|0|no|off) export WEBUI_ENABLED=false ;;
    *) export WEBUI_ENABLED=true ;;
esac
export WEBUI_PORT="${WEBUI_PORT:-635}"

mkdir -p /app/data /app/logs /app/templates
python -m app.install_templates /app/templates_default /app/templates /app/data

# ── drop root privileges (PUID=0 keeps the old behaviour)
can_write_as() {
    for d in /app/data /app/logs /app/templates; do
        setpriv --reuid="$1" --regid="$2" --clear-groups sh -c "touch '$d/.m2p-write-test' && rm -f '$d/.m2p-write-test'" \
            2>/dev/null || return 1
    done
}

if [ "$(id -u)" = "0" ] && [ "${PUID:-1000}" != "0" ]; then
    chown -R "${PUID}:${PGID:-${PUID}}" /app/data /app/logs /app/templates 2>/dev/null || \
        echo "[entrypoint] WARNING: could not chown volumes to ${PUID}:${PGID}"
    if ! can_write_as "${PUID}" "${PGID:-${PUID}}"; then
        # e.g. rootless Docker or NAS/SMB mounts without chown support: keep
        # the old behaviour instead of failing.
        echo "[entrypoint] WARNING: volumes are not writable for uid ${PUID}; running as root like before. Set PUID=0 to silence this."
        exec python -m app.run
    fi
    echo "[entrypoint] Running as uid ${PUID} gid ${PGID:-${PUID}}"
    # Keep CAP_NET_BIND_SERVICE so the web UI can still bind port 635 (< 1024)
    # with network_mode: host. Falls back to plain privilege drop if the
    # container was started without that capability.
    if setpriv --reuid="${PUID}" --regid="${PGID:-${PUID}}" --clear-groups \
         --inh-caps=-all,+net_bind_service --ambient-caps=-all,+net_bind_service true 2>/dev/null; then
        exec setpriv --reuid="${PUID}" --regid="${PGID:-${PUID}}" --clear-groups \
            --inh-caps=-all,+net_bind_service --ambient-caps=-all,+net_bind_service \
            --bounding-set=-all,+net_bind_service \
            python -m app.run
    fi
    echo "[entrypoint] WARNING: CAP_NET_BIND_SERVICE not available; use WEBUI_PORT >= 1024 if the web UI fails to start"
    exec setpriv --reuid="${PUID}" --regid="${PGID:-${PUID}}" --clear-groups --inh-caps=-all \
        python -m app.run
fi

exec python -m app.run
