"""Every environment variable the backend reads, with its default and validation, in one place.

Values are read when used rather than cached at import, so tests can override them with monkeypatch.setenv.
validate() runs at startup: a missing or malformed setting stops the server instead of surfacing mid-request.
"""
import os
from pathlib import Path

from app.ingestion.limits import MAX_TALLY_RESPONSE_BYTES

MIN_SECRET_KEY_LENGTH = 32
_EXAMPLE_SECRET_KEY = "replace-with-a-long-random-value"  # the .env.example placeholder
EVIDENCE_MAX_BYTES_DEFAULT = 32 * 1024 * 1024
_LOG_LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}


def _int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or value < minimum:
        raise RuntimeError(f"{name} must be a whole number of at least {minimum}.")
    return value


def _list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


# --- Secrets and sign-in ---

def secret_key() -> str:
    secret = os.getenv("SECRET_KEY")
    if not secret:
        raise RuntimeError(
            "SECRET_KEY environment variable is not set. "
            "A valid SECRET_KEY must be provided for security-critical JWT signing."
        )
    if len(secret) < MIN_SECRET_KEY_LENGTH or secret == _EXAMPLE_SECRET_KEY:
        raise RuntimeError(
            f"SECRET_KEY must be a random value of at least {MIN_SECRET_KEY_LENGTH} characters. "
            'Generate one with: python3 -c "import secrets; print(secrets.token_hex(32))"'
        )
    return secret


def google_client_id() -> str:
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    if not client_id:
        raise RuntimeError(
            "GOOGLE_CLIENT_ID environment variable is not set. "
            "A valid GOOGLE_CLIENT_ID must be provided for Google Sign-In authentication."
        )
    return client_id


def bcrypt_rounds() -> int:
    # Cost 12 in production. Only the test suite lowers it (BCRYPT_ROUNDS=4); stored hashes carry their own cost.
    return _int("BCRYPT_ROUNDS", 12, minimum=4)


# --- Password reset email ---

def smtp_host() -> str | None:
    return os.getenv("SMTP_HOST") or None


def smtp_port() -> int:
    return _int("SMTP_PORT", 587)


def smtp_user() -> str | None:
    return os.getenv("SMTP_USER") or None


def smtp_password() -> str | None:
    return os.getenv("SMTP_PASSWORD") or None


def smtp_from() -> str | None:
    return os.getenv("SMTP_FROM") or None


def app_base_url() -> str | None:
    """Public address of the web app; links in emails point at it."""
    return (os.getenv("APP_BASE_URL") or "").rstrip("/") or None


def web_app_url() -> str | None:
    """Where the connector sends the user's browser: APP_BASE_URL, or without it the first frontend origin."""
    return app_base_url() or next((o.rstrip("/") for o in cors_origins() if o.startswith(("http://", "https://"))), None)


def email_outbox_dir() -> Path | None:
    """Development and end-to-end tests only: write each email as a file here instead of sending it."""
    value = os.getenv("EMAIL_OUTBOX_DIR", "").strip()
    return Path(value).expanduser().resolve() if value else None


def email_enabled() -> bool:
    """Outgoing email needs somewhere to send from and a link target. Without it there is no password sign-up
    (it needs a verification link) and no self-serve "Forgot password" (admins issue reset links)."""
    return bool(app_base_url() and (email_outbox_dir() or (smtp_host() and smtp_from())))


# --- Database ---

def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if not url:
        # No silent fallback: a missing setting must not quietly put production data in a local file.
        raise RuntimeError(
            "DATABASE_URL is not set. Use a postgresql+psycopg2:// URL in production; "
            "for local development, sqlite:///./ledger_scrutiny.db works."
        )
    return url


def db_pool_size() -> int:
    return _int("DB_POOL_SIZE", 5)


def db_max_overflow() -> int:
    return _int("DB_MAX_OVERFLOW", 10, minimum=0)


def redis_url() -> str | None:
    """Set: slow uploads and scrutiny runs go to the RQ worker and the routes answer 202. Unset: they run inline."""
    return os.getenv("REDIS_URL") or None


def head_model_url() -> str | None:
    """Base URL of the model service (model-server/) that suggests statement heads. Unset: the page does not offer it."""
    return (os.getenv("HEAD_MODEL_URL") or "").strip().rstrip("/") or None


# --- HTTP ---

def allowed_hosts() -> list[str]:
    return _list("ALLOWED_HOSTS", "localhost,127.0.0.1")


def cors_origins() -> list[str]:
    return _list("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")


def registration_enabled() -> bool:
    """Open by default. ALLOW_REGISTRATION=0 stops anyone creating a new firm (by password or Google); invites still work."""
    return os.getenv("ALLOW_REGISTRATION", "1").strip().lower() not in {"0", "false", "no", "off"}


def api_docs_enabled() -> bool:
    """Interactive docs and the schema map every endpoint, so they are off unless ENABLE_API_DOCS=1."""
    return os.getenv("ENABLE_API_DOCS") == "1"


def log_level() -> str:
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    if level not in _LOG_LEVELS:
        raise RuntimeError(f"LOG_LEVEL must be one of {', '.join(sorted(_LOG_LEVELS))}.")
    return level


def sentry_dsn() -> str | None:
    """Errors go to Sentry only when SENTRY_DSN is set. The SDK reads SENTRY_ENVIRONMENT and SENTRY_RELEASE itself."""
    return os.getenv("SENTRY_DSN", "").strip() or None


# --- Tally Connector download ---

def connector_github_token() -> str | None:
    # Read-only token for the private repo's GitHub Release that holds TallyConnector.exe; unset turns the download off.
    return os.getenv("CONNECTOR_GITHUB_TOKEN") or None


def connector_release_repo() -> str:
    return os.getenv("CONNECTOR_RELEASE_REPO", "AdityaNayak12/CApex")


# --- Uploads and evidence storage ---

def evidence_storage_root() -> Path:
    return Path(os.getenv("EVIDENCE_STORAGE_ROOT", ".evidence-storage")).expanduser().resolve()


def evidence_gc_on_start() -> bool:
    """Remove orphaned evidence files (older than a day) once when the API starts. Set EVIDENCE_GC_ON_START=0 to turn it off."""
    return os.getenv("EVIDENCE_GC_ON_START", "1") != "0"


def heavy_build_process() -> bool:
    """Build full-year reports in a child process, so other requests stay fast. HEAVY_BUILD_PROCESS=0 builds them in the web process."""
    return os.getenv("HEAVY_BUILD_PROCESS", "1") != "0"


def evidence_max_upload_bytes() -> int:
    if os.getenv("EVIDENCE_MAX_UPLOAD_BYTES"):
        return _int("EVIDENCE_MAX_UPLOAD_BYTES", EVIDENCE_MAX_BYTES_DEFAULT)
    return _int("EVIDENCE_MAX_BYTES", EVIDENCE_MAX_BYTES_DEFAULT)  # older name, still honoured


def evidence_max_file_bytes() -> int:
    """All retained versions of one evidence file."""
    return _int("EVIDENCE_MAX_FILE_BYTES", 128 * 1024 * 1024)


def evidence_max_org_bytes() -> int:
    """All retained evidence of one firm."""
    return _int("EVIDENCE_MAX_ORG_BYTES", 512 * 1024 * 1024)


def max_connector_xml_bytes() -> int:
    return _int("MAX_CONNECTOR_XML_BYTES", MAX_TALLY_RESPONSE_BYTES)


def validate() -> None:
    """Read every setting once so a bad value stops startup."""
    for read in (secret_key, google_client_id, bcrypt_rounds, smtp_port, database_url, db_pool_size, db_max_overflow,
                 log_level, evidence_max_upload_bytes, evidence_max_file_bytes, evidence_max_org_bytes,
                 max_connector_xml_bytes):
        read()

