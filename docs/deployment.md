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
- The same image runs the background worker with the command `python -m app.jobs.worker` (no port; disable the
  image's health check for it, which probes the API port).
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
| `ALLOW_REGISTRATION` | no | Default open: anyone with the URL can create a firm. `0` closes it (`/auth/register` and new-firm Google sign-up answer 403); invite links still work. Create the first admin first, then set `0`. |
| `LOG_LEVEL` | no | Default `INFO`. Each line carries the request ID, also returned as `X-Request-ID` |
| `EVIDENCE_MAX_UPLOAD_BYTES` | no | One evidence upload; default 32 MiB |
| `EVIDENCE_MAX_FILE_BYTES`, `EVIDENCE_MAX_ORG_BYTES` | no | Retained evidence per file and per firm; default 128 MiB and 512 MiB |
| `EVIDENCE_GC_ON_START` | no | Default on. When the API starts it removes evidence files no version points to, but only ones older than 24 hours that are named like a storage key, and never when more than half of the stored files would go (that points at the wrong database: it logs a warning instead). `0` turns it off; `python -m app.audit.evidence_gc [--dry-run] [--force]` runs it by hand or from cron. Set it to `0` for the first start after a restore (see [Backup and restore](#backup-and-restore)) |
| `HEAVY_BUILD_PROCESS` | no | Default on. The API builds full-year reports and exports in one child process, so other requests stay fast; allow about 700 MB of memory for it. After every import, and as it starts, the API builds each client's reports ahead of the first visit; with `REDIS_URL` set, only at start. Set `0` to build them in the API process |
| `MAX_CONNECTOR_XML_BYTES` | no | Decompressed Tally connector upload; default 32 MiB |
| `CONNECTOR_GITHUB_TOKEN` | no | Turns on the **Download TallyConnector.exe** button on Import data. A fine-grained GitHub token with read-only **Contents** access to the repo; the backend fetches `TallyConnector.exe` from its `tally-connector` release, which the Windows build workflow updates on every push to `main` that changes `tally_connector/`. Unset: the button answers "not set up" |
| `CONNECTOR_RELEASE_REPO` | no | `owner/name` of that repo; default `AdityaNayak12/CApex` |
| `SMTP_HOST`, `SMTP_FROM`, `APP_BASE_URL` | for password sign-up | Together they turn on email: the sign-up confirmation link and the "Forgot password" email. `APP_BASE_URL` is the public web app address the links point at (e.g. `https://app.example.com`); the Tally Connector also opens the browser there when a sync starts (unset: the first `CORS_ORIGINS` entry). Also `SMTP_PORT` (default 587, STARTTLS; 465 uses implicit TLS), `SMTP_USER`, `SMTP_PASSWORD`. A password sign-up cannot sign in until its address is confirmed. Unset: password sign-up answers 503 (people sign up with Google or join by invite), and "Forgot password" answers 503 (an admin issues a reset link) |
| `EMAIL_OUTBOX_DIR` | no | Development and end-to-end tests only: each email is written to a text file in this directory instead of being sent, and counts as email being set up (with `APP_BASE_URL`). Never set it in production |
| `REDIS_URL` | no | e.g. `redis://redis:6379/0`. Set: slow work goes to the worker (see below). Unset: it runs inside the request |
| `HEAD_MODEL_URL` | no | Base URL of the suggestion model service (below), e.g. `http://model:8080`. Set it on the API and the worker. Unset: the statement mapping page does not offer model suggestions |
| `SENTRY_DSN` | no | Set on the API and the worker: unhandled request errors, failed background jobs and every other `ERROR` log line go to Sentry as issues. Unset: errors stay in the container logs only. Only the error type, stack frames, method and path are sent: exception messages (they can quote client ledger data), query strings, headers, cookies, bodies, user details, SQL parameters, job arguments and local variables are not. Also `SENTRY_ENVIRONMENT` (default `production`) and `SENTRY_RELEASE`. In Sentry, add an alert rule "a new issue is created → email" so someone hears about failures |

## Background jobs (Redis + worker)

The Tally XML upload (`POST /entities/{id}/upload`), the GL workbook confirm (`POST /entities/{id}/upload-xlsx/confirm`)
and the scrutiny run (`POST /entities/{id}/scrutiny-run`) can take several seconds on large ledgers.

- **`REDIS_URL` unset (inline mode, the default):** these routes do the work in the request and answer 200 as before.
  Development, SQLite and the test suite use this mode.
- **`REDIS_URL` set (async mode):** the route still checks the caller, the entity, the file type and size limit, the
  engagement lock and the request fields at once (those errors come back as 4xx immediately), then stores a
  `background_jobs` row and answers `202 {"job_id", "status": "queued", "status_url": "/jobs/{id}"}`. Poll
  `GET /jobs/{id}` until `status` is `succeeded` (`result` holds the body the inline route would have returned) or
  `failed` (`error.status_code` and `error.detail` are what the inline route would have answered). The frontend does
  this itself. Redis carries only the job id; the uploaded file waits in the database row and is deleted when the job
  finishes. If Redis cannot be reached the route answers 503.
- **Worker:** run `python -m app.jobs.worker` from the backend image with the same environment as the backend plus
  `REDIS_URL` (queue `capex`, 30-minute job timeout). It re-checks the engagement lock before writing. Run at least one
  worker whenever `REDIS_URL` is set, or jobs stay `queued`. `docker-compose.yml` starts `redis` and `worker` for
  local development.
- The baseline upload, SAP/Zoho source upload and connector routes still run inline in both modes.
- Each user can have at most 5 jobs queued or running; a sixth request answers 429.
- **Stuck jobs:** the database row, not Redis, is the record of a job. Give Redis persistence (`--appendonly yes`
  on a persistent volume, as in `docker-compose.yml`). If Redis loses its data, queued job ids are gone and those
  jobs never run; nothing else is lost, and the user uploads the file again. Each worker sweeps on start: a job
  `running` for more than the job timeout plus 5 minutes (its worker died) or `queued` for more than 24 hours is
  marked `failed` with "The background job did not finish."

## Suggestion model

`model-server/` is an optional service: a small language model (Qwen3.5-2B, 4-bit, run by llama.cpp on the CPU) that
picks a statement head for ledgers no rule covers. Ledger names, group names, a few names from the same group and the
side of the balance are sent to it, amounts are not. Suspense ledgers are never sent: they wait for a person. A run maps the heads it is sure of as it goes; they stay marked as the model's, for a reviewer to check.

- Build it with `docker build model-server`; the 1.3 GB model is downloaded once and checked against its SHA-256.
- It has no login. Keep it on the private network and never give it a public address.
- It takes about 3 GB of memory while working, and unloads the model after 10 idle minutes. Set `LLAMA_ARG_THREADS` to
  the CPUs it may use. On 4 CPUs of a laptop a ledger takes about a second.
- Runs go through the background jobs above; without `REDIS_URL` they run in a thread of the API process, and a
  restart ends the run. Suggestions already saved stay.
- Before changing the model, the prompt or the hints, score them with `backend/evals/statement_heads/run.py`.

## Upgrading an existing volume

Earlier images ran as root, so an existing evidence volume is owned by root and the non-root backend cannot
write to it. Fix the ownership once (safe to run before or after rebuilding):

```bash
docker compose run --rm --user root backend chown -R 10001:10001 /data/evidence
```

## Backup and restore

Two things hold data: the Postgres database (everything except file contents) and the evidence volume
(`EVIDENCE_STORAGE_ROOT`, `/data/evidence`), which holds uploaded evidence files. Back up both, together.
Redis needs no backup: it only queues job ids, the jobs themselves are rows in Postgres, and the worker marks any
stuck job failed when it starts. Keep `SECRET_KEY` and the other settings in your secret store; losing
`SECRET_KEY` only signs everyone out.

The commands below are for the `docker compose` stack and run from the directory with `docker-compose.yml`. On
another host, run the same `pg_dump`, `pg_restore` and `tar` against your database and evidence directory. They
were checked by a drill on the production backend image: a database restored to an earlier point with the volume
kept, and a restore after losing both volumes.

### Back up

Dump the database first, then copy the evidence files. A file is written before its row is committed and never
changes afterwards, so every file the dump points at is already on disk when the copy runs.

```bash
STAMP=$(date +%Y%m%d-%H%M)
mkdir -p backups
docker compose exec -T db pg_dump -U postgres -Fc ledger_scrutiny > backups/db-$STAMP.dump
docker compose run --rm --no-deps --user root -v "$PWD/backups:/backups" backend \
  tar -C /data/evidence -czf /backups/evidence-$STAMP.tar.gz .
```

Run it daily, keep at least 14 days, and copy `backups/` off the host. Managed Postgres with point-in-time
recovery can replace the dump; the evidence copy is still needed.

### Restore

Order matters. When the API starts it deletes evidence files that no row in its database points to (once they are
over 24 hours old). Against a database restored to an earlier point, every file uploaded after that point looks
like such an orphan. So restore the database before the API starts, and start it the first time with that cleanup
turned off, until you have looked at what it would remove.

1. Stop the API and the worker, so nothing writes while you restore:
   ```bash
   docker compose stop backend worker
   ```
   After losing the database volume, start only the database instead: `docker compose up -d --wait db`.
2. Replace the database with the backup (`STAMP` is the backup to restore, e.g. `20261206-1418`):
   ```bash
   docker compose exec -T db dropdb -U postgres --force ledger_scrutiny
   docker compose exec -T db createdb -U postgres ledger_scrutiny
   docker compose exec -T db pg_restore -U postgres -d ledger_scrutiny --no-owner < backups/db-$STAMP.dump
   ```
3. Put the evidence files back. This adds the backed-up files and keeps any newer ones:
   ```bash
   docker compose run --rm --no-deps --user root -v "$PWD/backups:/backups:ro" backend \
     sh -c "tar -C /data/evidence -xzf /backups/evidence-$STAMP.tar.gz && chown -R 10001:10001 /data/evidence"
   ```
4. Start with the evidence cleanup off. The API runs `alembic upgrade head` first, so an older backup is brought up
   to the current schema:
   ```bash
   EVIDENCE_GC_ON_START=0 docker compose up -d --wait backend worker
   ```
5. Check it: `GET /health/ready` answers ok, you can sign in, and an evidence file downloads. Then list the files
   the restored database does not know (uploaded after the backup):
   ```bash
   docker compose exec backend python -m app.audit.evidence_gc --dry-run --min-age-hours 0
   ```
   Keep them while anyone might still need them: they are the only copy of what was uploaded after the backup.
6. Turn the cleanup back on by restarting the API without the override: `docker compose up -d --wait backend`.
   It then removes orphans older than 24 hours on each start.

## Still to decide with the host

- An HTTPS proxy or load balancer in front of both containers. Neither image terminates TLS.
- Where backups are stored and how they are scheduled (see [Backup and restore](#backup-and-restore)).
