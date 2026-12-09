FROM python:3.12-alpine
RUN pip install --no-cache-dir aiosmtpd==1.4.6
COPY relay.py /relay.py
CMD ["python", "-u", "/relay.py"]
