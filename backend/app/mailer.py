"""Outgoing email over SMTP: password resets and sign-up email verification."""
import logging
import smtplib
import uuid
from email.message import EmailMessage

from app.auth.invites import RESET_TTL, VERIFY_TTL
from app import settings

logger = logging.getLogger(__name__)
SMTP_TIMEOUT_SECONDS = 15


def send_password_reset(to: str, link: str) -> None:
    hours = int(RESET_TTL.total_seconds() // 3600)
    _send(to, "Reset your CAPEX password",
          f"Someone asked to reset the password for this address.\n\nChoose a new password here (the link works once and expires in {hours} hours):\n{link}\n\n"
          "If this was not you, ignore this email. Your password has not changed.",
          "password reset")


def send_email_verification(to: str, link: str) -> None:
    hours = int(VERIFY_TTL.total_seconds() // 3600)
    _send(to, "Confirm your email for CAPEX",
          f"Someone signed up for CAPEX with this address.\n\nConfirm it here to finish signing up (the link works once and expires in {hours} hours):\n{link}\n\n"
          "If this was not you, ignore this email and do not open the link. No account is usable until the address is confirmed.",
          "email verification")


def _send(to: str, subject: str, body: str, what: str) -> None:
    """Never raises: the caller has already answered the request, and a mail failure must not show who has an account."""
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.smtp_from() or "capex@localhost"
    message["To"] = to
    message.set_content(body)
    outbox = settings.email_outbox_dir()
    if outbox is not None:
        outbox.mkdir(parents=True, exist_ok=True)
        # Plain text, not MIME: MIME may wrap or encode the link, and readers grep for it.
        (outbox / f"{uuid.uuid4().hex}.txt").write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n")
        return
    try:
        port = settings.smtp_port()
        # shortcut: port 465 means implicit TLS, anything else upgrades with STARTTLS; no plaintext option, upgrade if a relay needs one.
        if port == 465:
            server = smtplib.SMTP_SSL(settings.smtp_host(), port, timeout=SMTP_TIMEOUT_SECONDS)
        else:
            server = smtplib.SMTP(settings.smtp_host(), port, timeout=SMTP_TIMEOUT_SECONDS)
        with server:
            if port != 465:
                server.starttls()
            if settings.smtp_user():
                server.login(settings.smtp_user(), settings.smtp_password() or "")
            server.send_message(message)
    except (OSError, smtplib.SMTPException):
        logger.exception("Could not send the %s email", what)
