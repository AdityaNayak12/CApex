# Deployment

`docker-compose.yml` is the local development stack. Production uses the two images below; the host,
HTTPS proxy and database service are not chosen yet.

## Images

```bash
docker build -t capex-backend backend
docker build -t capex-frontend \
  --build-arg VITE_API_BASE_URL=https://api.example.com \
  --build-arg VITE_GOOGLE_CLIENT_ID=<client-id> \
  frontend
```

**Backend** (`backend/Dockerfile`, port 8000)
- Python 3.14, pinned and hash-checked dependencies, no compiler, runs as uid 10001.
- On start it runs `alembic upgrade head`, then one uvicorn worker. Keep one replica: the login rate
  limiter counts in process memory.
- Long runs (scrutiny) execute in a worker thread inside the API process; the request only queues a job
  in the `jobs` table and the browser polls `GET /jobs/{id}`. Queued jobs survive a restart and run when
  the process is back; jobs that were running when it stopped are marked failed and must be run again.
- Health check: `GET /health/ready` (checks the database). `GET /health` is liveness only.

**Frontend** (`frontend/Dockerfile`, port 8080)
- Static build served by unprivileged nginx, with client-side route fallback.
- `VITE_API_BASE_URL` is required at build time. It is baked into the bundle and its Content-Security-Policy,
  so build one image per API URL.
- Sends `frame-ancestors 'none'`, `X-Frame-Options`, `nosniff` and `Referrer-Policy`; hashed assets are
  cached for a year, `index.html` never.

## Backend environment

All of these except `FORWARDED_ALLOW_IPS` (read by uvicorn) are read in `backend/app/settings.py`. A missing or malformed value stops the server at startup, with the variable named in the error.

| Variable | Required | Notes |
|---|---|---|
| `DATABASE_URL` | yes | `postgresql+psycopg2://user:pass@host:5432/db` |
| `SECRET_KEY` | yes | Random, at least 32 characters; signs access tokens. `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `GOOGLE_CLIENT_ID` | yes | Same value as the frontend build arg |
| `ALLOWED_HOSTS` | yes | API hostname(s), comma-separated; other `Host` headers get 400 |
| `CORS_ORIGINS` | yes | Frontend origin(s), e.g. `https://app.example.com` |
| `FORWARDED_ALLOW_IPS` | behind a proxy | Proxy address(es) trusted for `X-Forwarded-*`; needed for HSTS and real client IPs |
| `EVIDENCE_STORAGE_ROOT` | no | Defaults to `/data/evidence`; mount a persistent volume there |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | no | Default 5 and 10 |
| `ENABLE_API_DOCS` | no | `1` serves `/docs`; leave unset in production |
| `LOG_LEVEL` | no | Default `INFO`. Each line carries the request ID, also returned as `X-Request-ID` |
| `EVIDENCE_MAX_UPLOAD_BYTES` | no | One evidence upload; default 32 MiB |
| `EVIDENCE_MAX_FILE_BYTES`, `EVIDENCE_MAX_ORG_BYTES` | no | Retained evidence per file and per firm; default 128 MiB and 512 MiB |
| `MAX_CONNECTOR_XML_BYTES` | no | Decompressed Tally connector upload; default 32 MiB |

## Upgrading an existing volume

Earlier images ran as root, so an existing evidence volume is owned by root and the non-root backend cannot
write to it. Fix the ownership once (safe to run before or after rebuilding):

```bash
docker compose run --rm --user root backend chown -R 10001:10001 /data/evidence
```

## Still to decide with the host

- An HTTPS proxy or load balancer in front of both containers. Neither image terminates TLS.
- Backups for Postgres and the evidence volume.
