import logging
import threading
from contextlib import asynccontextmanager

from dotenv import load_dotenv

# Load environment variables from .env file before app initialization
load_dotenv()

from fastapi import FastAPI, Request
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES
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
from app import build_process, prepared_reports, settings
from app.audit.evidence import collect_orphaned_evidence
from app.jobs.runner import fail_orphaned_thread_jobs
from app.errors import public_detail
from app.observability import configure_logging, request_context
from app.db import registry  # noqa: F401 - every table, before the routers use them
from app.db.session import engine
from app.routers.workpapers import router as workpapers_router
from app.routers.controls import router as controls_router
from app.routers.audit_packs import router as audit_packs_router
from app.routers.connector import router as connector_router
from app.routers.tds import router as tds_router
from app.routers.payroll import router as payroll_router
from app.routers.ais import router as ais_router
from app.routers.financials import router as financials_router
from app.routers.users import router as users_router
from app.routers.account import router as account_router
from app.routers.jobs import router as jobs_router
from app.routers.notifications import router as notifications_router
from app.routers.search import router as search_router

def api_docs_urls() -> dict:
    if settings.api_docs_enabled():
        return {}
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


configure_logging()
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    on_startup()
    try:  # without Redis a connector import runs in a thread of this process, so one left open was cut off
        fail_orphaned_thread_jobs()
    except Exception:
        logging.getLogger(__name__).exception("Could not close connector imports interrupted by a restart")
    if settings.evidence_gc_on_start():
        # Off the event loop and off the startup path: it lists the evidence directory and reads every version key.
        threading.Thread(target=collect_orphaned_evidence, name="evidence-gc", daemon=True).start()
    build_process.start()
    prepared_reports.start()
    yield
    prepared_reports.stop()  # first, or it would start another build process
    build_process.stop()


app = FastAPI(
    title="CAPEX API",
    description="Audit workspace API: ingestion, scrutiny, evidence, workpapers, reconciliations and audit packs.",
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


@app.exception_handler(IntegrityError)
async def _integrity_error_handler(request: Request, exc: IntegrityError):
    """Any unhandled unique/foreign-key violation is a client conflict; never echo constraint or SQL text.

    The request's session is rolled back when get_db closes it.
    """
    logger.warning("IntegrityError mapped to 409 on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=409, content={"detail": "Conflict: the request conflicts with existing data"})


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
    settings.validate()

# JSON shrinks ~17x (the analytics report: 25 MB to 1.4 MB). Level 6 is near level 9's size at a fraction of its CPU;
# downloads that are already compressed or binary (the connector exe) are left alone.
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6, exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, "application/octet-stream"))
# Explicit local origins keep credentialed browser requests standards-compliant.
cors_origins = settings.cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count", "X-Request-ID"],  # readable by the frontend across origins
)
# Rejects requests whose Host header is not ours (host-header injection, DNS rebinding).
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts())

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
app.include_router(payroll_router)
app.include_router(ais_router)
app.include_router(financials_router)
app.include_router(users_router)
app.include_router(account_router)
app.include_router(jobs_router)
app.include_router(notifications_router)
app.include_router(search_router)
