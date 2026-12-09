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

# ── normalize settings used by supervisord
case "$(echo "${WEBUI_ENABLED:-true}" | tr 'A-Z' 'a-z')" in
    false|0|no|off) export WEBUI_ENABLED=false ;;
    *) export WEBUI_ENABLED=true ;;
esac
export WEBUI_PORT="${WEBUI_PORT:-635}"

mkdir -p /app/data /app/logs /app/templates
python -m app.install_templates /app/templates_default /app/templates /app/data

# ── drop root privileges (PUID=0 keeps the old behaviour)
if [ "$(id -u)" = "0" ] && [ "${PUID:-1000}" != "0" ]; then
    chown -R "${PUID}:${PGID:-${PUID}}" /app/data /app/logs /app/templates 2>/dev/null || \
        echo "[entrypoint] WARNING: could not chown volumes to ${PUID}:${PGID}"
    echo "[entrypoint] Running as uid ${PUID} gid ${PGID:-${PUID}}"
    # Keep CAP_NET_BIND_SERVICE so the web UI can still bind port 635 (< 1024)
    # with network_mode: host. Falls back to plain privilege drop if the
    # container was started without that capability.
    if setpriv --reuid="${PUID}" --regid="${PGID:-${PUID}}" --clear-groups \
         --inh-caps=-all,+net_bind_service --ambient-caps=-all,+net_bind_service true 2>/dev/null; then
        exec setpriv --reuid="${PUID}" --regid="${PGID:-${PUID}}" --clear-groups \
            --inh-caps=-all,+net_bind_service --ambient-caps=-all,+net_bind_service \
            --bounding-set=-all,+net_bind_service \
            /usr/bin/supervisord -n -c /etc/supervisor/conf.d/mail2print.conf
    fi
    echo "[entrypoint] WARNING: CAP_NET_BIND_SERVICE not available; use WEBUI_PORT >= 1024 if the web UI fails to start"
    exec setpriv --reuid="${PUID}" --regid="${PGID:-${PUID}}" --clear-groups --inh-caps=-all \
        /usr/bin/supervisord -n -c /etc/supervisor/conf.d/mail2print.conf
fi

exec /usr/bin/supervisord -n -c /etc/supervisor/conf.d/mail2print.conf
