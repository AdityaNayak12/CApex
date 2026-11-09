import logging
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv

# Load environment variables from .env file before app initialization
load_dotenv()

from fastapi import FastAPI, Request
from sqlalchemy import text
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from app.routers.auth import router as auth_router
from app.routers.scrutiny import router as scrutiny_router
from app.routers.entities import router as entities_router
from app.routers.uploads import router as uploads_router
from app.routers.engagements import router as engagements_router
from app.routers.evidence import router as evidence_router
from app.routers.findings import router as findings_router
from app.routers.analytics import router as analytics_router
from app.routers.reconciliations import router as reconciliations_router
from app.auth.security import get_secret_key, get_google_client_id
from app.errors import public_detail
from app.observability import configure_logging, request_context
from app.db import registry  # noqa: F401 - every table, before the routers use them
from app.db.session import engine
from app.routers.workpapers import router as workpapers_router
from app.routers.controls import router as controls_router
from app.routers.audit_packs import router as audit_packs_router
from app.routers.connector import router as connector_router
from app.routers.tds import router as tds_router
from app.routers.financials import router as financials_router
from app.routers.users import router as users_router
from app.routers.account import router as account_router

def _env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


def api_docs_urls() -> dict:
    """Interactive docs and the schema map every endpoint, so they are off unless ENABLE_API_DOCS=1."""
    if os.getenv("ENABLE_API_DOCS") == "1":
        return {}
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


configure_logging()
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    on_startup()
    yield


app = FastAPI(
    title="Audit Scrutiny Engine API",
    description="API for Tally XML ingestion and trial balance scrutiny engine with JWT authentication and Google GIS.",
    version="1.0.0",
    **api_docs_urls(),
    lifespan=lifespan,
)


# Registered first, so it sits inside the security headers and its 500s get them too.
app.middleware("http")(request_context)


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # Behind a TLS proxy, uvicorn needs --proxy-headers for the scheme to read as https.
    if request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.exception_handler(ValueError)
async def _value_error_handler(request: Request, exc: ValueError):
    """Map ORM immutability failures to the same public 409 contract."""
    detail = public_detail(exc)
    if "locked engagement" in detail.lower() or "immutable" in detail.lower() or "protected" in detail.lower():
        return JSONResponse(status_code=409, content={"detail": detail})
    return JSONResponse(status_code=422, content={"detail": detail})


@app.get("/health", tags=["operations"])
def healthcheck():
    """Liveness: the process is up. Does not touch the database."""
    return {"status": "ok", "service": "capex"}


@app.get("/health/ready", tags=["operations"])
def readiness():
    """Readiness: the database answers. 503 otherwise, so traffic is held back."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Readiness check: database unreachable")
        return JSONResponse(status_code=503, content={"status": "unavailable", "database": "unreachable"})
    return {"status": "ok", "database": "ok"}

# Fail fast on missing auth configuration (run by `lifespan`). The schema is owned by Alembic: run `alembic upgrade head` before starting.
def on_startup():
    get_secret_key()
    get_google_client_id()

# Explicit local origins keep credentialed browser requests standards-compliant.
cors_origins = _env_list("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count", "X-Request-ID"],  # readable by the frontend across origins
)
# Rejects requests whose Host header is not ours (host-header injection, DNS rebinding).
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_env_list("ALLOWED_HOSTS", "localhost,127.0.0.1"))

app.include_router(auth_router)
app.include_router(entities_router)
app.include_router(uploads_router)
app.include_router(scrutiny_router)
app.include_router(engagements_router)
app.include_router(evidence_router)
app.include_router(findings_router)
app.include_router(analytics_router)
app.include_router(reconciliations_router)
app.include_router(workpapers_router)
app.include_router(controls_router)
app.include_router(audit_packs_router)
app.include_router(connector_router)
app.include_router(tds_router)
app.include_router(financials_router)
app.include_router(users_router)
app.include_router(account_router)
