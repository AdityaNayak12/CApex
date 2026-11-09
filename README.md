# CAPEX

An audit workspace for Indian chartered accountants. It ingests a client's books, runs deterministic scrutiny
checks, and carries the engagement through planning, evidence, findings, reconciliations, workpapers,
draft financial statements and a signed audit pack.

Design rules that shape the whole codebase:

- **No LLM or ML calls in the pipeline.** Every check is plain code, so the same input always gives the same
  output and a reviewer can defend any finding.
- **Source-agnostic core.** Tally, GL workbooks and other sources go through adapters into one canonical
  journal schema. Rules never see source-specific concepts.
- **Rules are independent functions.** Each takes normalized data and returns exceptions with a
  human-readable reason. A CA reviews and clears the list; the tool gives no verdict.

## What it does

| Area | Summary |
|---|---|
| Ingestion | Tally (connector upload or exported XML), GL `.xlsx` upload (plus signed prior-year trial balance baseline), SAP and Zoho adapters, bank statements, challans. Every batch is validated, reconciled and activated atomically. |
| Scrutiny rules | Rule packs `forensic_v1`, `manufacturing_v1` and `compliance_v1`: normal balance, opening/closing continuity, materiality filtering and more. |
| Engagements | Planning, materiality, controls and deficiencies, review points, partner sign-off, activity trail. |
| Evidence and findings | Evidence requests and uploads, finding states, evidence linked to findings. |
| Reconciliations | GST 2B purchase reconciliation, bank and other matching, with review and partner approval. |
| TDS and Clause 34 | Computes expected TDS from the books, matches 26AS, challans and returns, and reports for Form 3CD Clause 34. Rule packs for the 1961 and 2025 Acts. |
| Financial statements | Draft balance sheet, P&L and notes from the trial balance. Packs: Schedule III Div 1, ICAI non-corporate, ICAI LLP. Exports to PDF and XLSX. |
| Workpapers and audit pack | Workpaper flow (prepared, manager review, partner review, approved), partner opinion, issue and lock. |
| Access control | Email/password and Google sign-in, roles `admin`, `partner`, `manager`, `preparer`, `client`, invite links, multi-organization isolation. |

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI app (`app/`), Alembic migrations, pytest suite (`tests/`), Dockerfile. |
| `frontend/` | React 19 + Vite + TypeScript single-page app, Tailwind CSS 4, `wouter`. See [frontend/README.md](frontend/README.md). |
| `tally_connector/` | Windows desktop and CLI client that reads a local TallyPrime read-only and uploads to the server. See [tally_connector/README.md](tally_connector/README.md). |
| `tally_probe/` | Small tool a CA runs on the client's machine to capture Tally's export shape. |
| `sample_data/` | Sample Tally XML and GL workbook fixtures. |
| `docs/` | Architecture, PRDs, plans, deployment and workflow docs. |
| `docker-compose.yml` | Local development stack: Postgres 16, backend with reload, Vite dev server. |

## Quick start (Docker)

```bash
cp .env.example .env     # then edit: set SECRET_KEY and the Google client IDs
docker compose up --build
```

| Service | URL |
|---|---|
| Frontend | http://localhost:5173 |
| API | http://localhost:8000 |
| Postgres | `127.0.0.1:5433` |

The backend runs `alembic upgrade head` on start. Set `ENABLE_API_DOCS=1` to serve `/docs`.

The backend requires `SECRET_KEY` and `GOOGLE_CLIENT_ID` at startup. Email and password login works without
Google; the Google button needs an OAuth client ID set in both `GOOGLE_CLIENT_ID` and `VITE_GOOGLE_CLIENT_ID`.

## Running without Docker

Backend (Python 3.14, as in the Docker image):

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export DATABASE_URL=sqlite:///./ledger_scrutiny.db GOOGLE_CLIENT_ID=<id>
export SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")  # 32+ characters required
alembic upgrade head
uvicorn app.main:app --reload
```

Frontend:

```bash
cd frontend
npm install
npm run dev
```

## Configuration

Copy `.env.example` to `.env`. Main variables:

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | Signs access tokens. Required; random, at least 32 characters. |
| `DATABASE_URL` | SQLAlchemy URL. Compose supplies Postgres; SQLite works for local runs. |
| `GOOGLE_CLIENT_ID`, `VITE_GOOGLE_CLIENT_ID` | Google sign-in, backend and frontend. |
| `CORS_ORIGINS`, `ALLOWED_HOSTS` | Allowed frontend origins and API hostnames. |
| `VITE_API_BASE_URL` | Backend URL the frontend calls. |
| `ENABLE_API_DOCS` | `1` serves `/docs`, `/redoc`, `/openapi.json`. Keep `0` in shared deployments. |

The full production list is in [docs/deployment.md](docs/deployment.md).

## Tests

```bash
cd backend && PYTHONPATH=. pytest -q          # API, rules, ingestion, TDS, financials
cd frontend && npm test                       # node --test
cd frontend && npm run lint && npm run build  # oxlint, tsc + vite build
cd frontend && npm run e2e                     # Playwright: starts the backend (needs its deps) and the built app
python -m pytest -q tally_connector/tests     # connector (from repo root)
```

`backend/tests/test_audit_journey.py` drives a full engagement through the public API, from upload to a
locked audit pack. It is the best executable description of the workflow.

## Tally connector

TallyPrime must run as a server (F1 > Settings > Connectivity, port 9000). The connector only ever sends
Export requests, never Import, Alter, Create or Delete. GitHub Actions builds the Windows executables; see
the connector README for pairing, configuration and local builds.

## Deployment

Production uses two images: `backend/Dockerfile` (port 8000, non-root, one uvicorn worker) and
`frontend/Dockerfile` (port 8080, nginx). Keep a single backend replica, because the login rate limiter
counts in process memory. TLS, database hosting and backups are not decided yet. Details are in
[docs/deployment.md](docs/deployment.md).

## Documentation

- [docs/architecture.md](docs/architecture.md): ingestion pipeline, GL contract, signs, datasets, readiness.
- [docs/audit-platform-workflows.md](docs/audit-platform-workflows.md): the implemented engagement workflow.
- [docs/prd.md](docs/prd.md): original scrutiny engine spec.
- [docs/tds-reconciliation-prd.md](docs/tds-reconciliation-prd.md): TDS and Clause 34.
- [docs/financial-statements-prd.md](docs/financial-statements-prd.md): draft financial statements.
- [docs/tally-connector.md](docs/tally-connector.md): connector design.
