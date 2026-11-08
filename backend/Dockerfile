FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/backend \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    EVIDENCE_STORAGE_ROOT=/data/evidence

WORKDIR /backend

# Pinned, hash-checked runtime dependencies; all ship as wheels, so no compiler in the image.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Fixed ids, so volumes can be prepared with `chown 10001:10001` from any image.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /backend --shell /usr/sbin/nologin app \
    && mkdir -p /data/evidence && chown app:app /data/evidence
COPY --chown=root:root . .
USER app

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health/ready', timeout=2)"]

# Migrate, then serve. One worker: the rate limiter counts in process memory (move it to Redis before scaling out).
# FORWARDED_ALLOW_IPS lists the proxy addresses trusted for X-Forwarded-Proto/For (needed for HSTS and client IPs).
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log --proxy-headers --forwarded-allow-ips=\"${FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
