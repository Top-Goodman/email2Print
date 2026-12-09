FROM python:3.12-slim

# LibreOffice converts doc/docx/odt/xlsx/... to PDF before printing, because
# CUPS has no filter for office formats. Adds roughly 400 MB to the image;
# build with --build-arg INSTALL_LIBREOFFICE=false for a slim image without
# office support (office attachments are then reported as not convertible).
ARG INSTALL_LIBREOFFICE=true

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PUID=1000 \
    PGID=1000 \
    WEBUI_PORT=635 \
    WEBUI_ENABLED=true

RUN apt-get update \
 && apt-get install -y --no-install-recommends cups-client supervisor util-linux \
 && if [ "$INSTALL_LIBREOFFICE" = "true" ]; then \
      apt-get install -y --no-install-recommends \
        libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui \
        fonts-liberation2 fonts-dejavu-core fonts-crosextra-carlito fonts-crosextra-caladea ; \
    fi \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ app/
# Shipped templates live outside the volume; the entrypoint installs/upgrades
# them into /app/templates.
COPY templates/ templates_default/
COPY supervisord.conf /etc/supervisor/conf.d/mail2print.conf
COPY entrypoint.sh /entrypoint.sh
# Strip CR in case the build context was checked out with CRLF (Windows)
RUN sed -i 's/\r$//' /entrypoint.sh /etc/supervisor/conf.d/mail2print.conf \
 && chmod +x /entrypoint.sh \
 && mkdir -p /app/data /app/logs /app/templates

EXPOSE 635

HEALTHCHECK --interval=60s --timeout=10s --start-period=90s --retries=3 \
  CMD ["python", "-m", "app.healthcheck"]

CMD ["/entrypoint.sh"]
