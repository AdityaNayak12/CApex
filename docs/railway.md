# Deploying on Railway

A pilot setup: Postgres, the backend and the frontend, with no Redis and no worker (uploads and scrutiny runs
run inside the request; see "Background jobs" in [deployment.md](deployment.md)). The images and environment
variables are the ones described there. This page covers what is specific to Railway.

`backend/railway.json` and `frontend/railway.json` hold the build and health-check settings.

## Services

Create one Railway project from the GitHub repo, then add three services.

| Service | Source | Settings |
|---|---|---|
| `Postgres` | Railway's Postgres template | none |
| `backend` | the repo | Root Directory `backend`, Config file path `/backend/railway.json`, a volume mounted at `/data/evidence` |
| `frontend` | the repo | Root Directory `frontend`, Config file path `/frontend/railway.json` |
| `model` | the repo | Root Directory `model-server`; no public domain, ever: it has no login |

Name the services exactly `Postgres`, `backend` and `frontend`: the variables below refer to them by name.
Generate a public domain for `backend` and for `frontend` (Settings > Networking) before the first real deploy.

## Variables

**backend**

```
PORT=8000
DATABASE_URL=postgresql+psycopg2://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}
SECRET_KEY=<python3 -c "import secrets; print(secrets.token_hex(32))">
GOOGLE_CLIENT_ID=unused-email-login-only
ALLOWED_HOSTS=${{RAILWAY_PUBLIC_DOMAIN}},healthcheck.railway.app
CORS_ORIGINS=https://${{frontend.RAILWAY_PUBLIC_DOMAIN}}
FORWARDED_ALLOW_IPS=*
RAILWAY_RUN_UID=0
```

- `healthcheck.railway.app` must be in `ALLOWED_HOSTS`, or the health check gets a 400 and the deploy fails.
- `RAILWAY_RUN_UID=0` lets the backend write to the volume. The image runs as uid 10001 and Railway mounts
  volumes as root. If the container starts and evidence uploads still fail, check this first.
- `FORWARDED_ALLOW_IPS=*` trusts `X-Forwarded-*` from any caller. Only Railway's edge reaches the container,
  but the login rate limiter reads the client IP from that header.
- Leave `ENABLE_API_DOCS` and `REDIS_URL` unset.

**model** (optional: suggests statement heads)

```
PORT=8080
LLAMA_ARG_THREADS=8
```

and on **backend**, `HEAD_MODEL_URL=http://${{model.RAILWAY_PRIVATE_DOMAIN}}:8080`. Remove that variable to turn the
suggestions off. A cold start loads the model for about a minute; it unloads itself after 10 idle minutes.

**frontend** (the value is baked into the bundle at build time; deploy the backend and generate its domain first)

```
PORT=8080
VITE_API_BASE_URL=https://${{backend.RAILWAY_PUBLIC_DOMAIN}}
```

Change the backend's domain and the frontend must be redeployed.

## First use

1. Open the frontend's public URL and sign up. Sign-up creates a new firm and makes you its admin. It is open to
   anyone who finds the URL (firms are isolated from each other, and it is limited to 5 per IP per hour), so keep
   the URL private. Add the CA with a Team invite link rather than sharing your login.
2. Settings > Tally connector > create a token.
3. On the Tally PC, run `TallyConnector.exe`, set Server URL to the backend's `https://` URL, paste the token,
   and pair. See [tally-connector/RUNBOOK.md](tally-connector/RUNBOOK.md).

## Before real client data

- Turn on Postgres backups for the `Postgres` service, and snapshot the evidence volume.
- Railway offers a fixed set of regions; confirm yours is acceptable for client data.
- Run one sync of `sample_data/` end to end first.
