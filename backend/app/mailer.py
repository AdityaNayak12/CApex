"""Outgoing email over SMTP. Only the password-reset message exists."""
import logging
import smtplib
from email.message import EmailMessage

from app.auth.invites import RESET_TTL
from app import settings

logger = logging.getLogger(__name__)
SMTP_TIMEOUT_SECONDS = 15


def send_password_reset(to: str, link: str) -> None:
    """Never raises: the caller has already answered the request, and a mail failure must not show who has an account."""
    message = EmailMessage()
    message["Subject"] = "Reset your CAPEX password"
    message["From"] = settings.smtp_from()
    message["To"] = to
    hours = int(RESET_TTL.total_seconds() // 3600)
    message.set_content(
        f"Someone asked to reset the password for this address.\n\nChoose a new password here (the link works once and expires in {hours} hours):\n{link}\n\n"
        "If this was not you, ignore this email. Your password has not changed."
    )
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
        logger.exception("Could not send the password reset email")
