"""Pluggable HTTPS (port 443) Email OTP delivery providers.

Render Free blocks outbound SMTP ports 25, 465, and 587, so production providers
strictly use HTTPS APIs: Gmail REST API (port 443) or Brevo REST API (port 443).
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

import httpx

from app.config import CONSOLE_OTP_ENVIRONMENTS, Settings

logger = logging.getLogger("fintech_bi.email_otp")


class EmailDeliveryError(RuntimeError):
    """Raised when an upstream HTTPS OTP email provider fails."""


class EmailOtpSender(Protocol):
    """Protocol implemented by all Email OTP delivery providers."""

    def send_otp(
        self,
        *,
        to_email: str,
        username: str,
        otp_code: str,
        expires_minutes: int,
        role_change: bool = False,
    ) -> str:
        """Deliver a 1-time verification code and return a provider receipt ID."""

    def send_admin_invitation(self, *, to_email: str, link: str) -> None:
        """Deliver an administrator invitation to the intended email address."""


def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if len(local) <= 1:
        return f"*@{domain}"
    return f"{local[0]}***@{domain}"


def _build_otp_message_text(
    *, username: str, otp_code: str, expires_minutes: int, role_change: bool = False,
) -> tuple[str, str]:
    if role_change:
        return (
            "Confirm a VaultBI role reassignment",
            f"Hello {username},\n\n"
            f"Your one-time role change code is {otp_code}. It expires in {expires_minutes} minutes.\n"
            "Only enter this code in VaultBI if you requested the role change. Do not share it.",
        )
    subject = "Verify your Fintech BI Agent account (1-Time OTP)"
    body = (
        f"Hello {username},\n\n"
        f"Your 1-time verification code is: {otp_code}\n\n"
        f"This code expires in {expires_minutes} minutes and can only be used once.\n"
        "If you did not create this account, you can safely ignore this email.\n"
    )
    return subject, body


class ConsoleEmailOtpSender:
    """OTP logger for development and test environments."""

    def send_otp(
        self,
        *,
        to_email: str,
        username: str,
        otp_code: str,
        expires_minutes: int,
        role_change: bool = False,
    ) -> str:
        masked = _mask_email(to_email)
        purpose = "DEV ROLE CHANGE OTP" if role_change else "DEV EMAIL OTP"
        banner = f"[{purpose}] to={masked} user={username} otp={otp_code} (expires in {expires_minutes}m)"
        logger.warning(banner)
        logging.getLogger("uvicorn.error").info(banner)
        print(f"\n{banner}\n", flush=True)
        return f"console:{masked}"

    def send_admin_invitation(self, *, to_email: str, link: str) -> None:
        # The authorized operator receives the development link in the UI.
        logger.info("Administrator invitation prepared for %s", _mask_email(to_email))


def _invitation_message(link: str) -> tuple[str, str]:
    return (
        "VaultBI administrator invitation",
        f"You were invited to administer a VaultBI workspace. Open this link within 24 hours:\n\n{link}\n\n"
        "If you did not expect this invitation, you can ignore this message.",
    )


@dataclass(frozen=True)
class GmailRestOtpSender:
    """Send 1-time OTPs over HTTPS port 443 using Google Cloud Console OAuth + Gmail REST API."""

    sender_email: str
    client_id: str
    client_secret: str
    refresh_token: str
    timeout_s: float = 10.0

    def _fetch_access_token(self, client: httpx.Client) -> str:
        resp = client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code >= 400:
            raise EmailDeliveryError(f"Gmail OAuth token refresh failed ({resp.status_code}).")
        token = resp.json().get("access_token")
        if not token:
            raise EmailDeliveryError("Gmail OAuth token response missing access_token.")
        return str(token)

    def send_otp(
        self,
        *,
        to_email: str,
        username: str,
        otp_code: str,
        expires_minutes: int,
        role_change: bool = False,
    ) -> str:
        subject, body = _build_otp_message_text(
            username=username,
            otp_code=otp_code,
            expires_minutes=expires_minutes,
            role_change=role_change,
        )
        return self._send(to_email, subject, body)

    def send_admin_invitation(self, *, to_email: str, link: str) -> None:
        self._send(to_email, *_invitation_message(link))

    def _send(self, to_email: str, subject: str, body: str) -> str:
        if not all([self.sender_email, self.client_id, self.client_secret, self.refresh_token]):
            raise EmailDeliveryError("Gmail REST API credentials are incomplete in .env.")
        msg = EmailMessage()
        msg["To"] = to_email
        msg["From"] = self.sender_email
        msg["Subject"] = subject
        msg.set_content(body)
        encoded_raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")

        with httpx.Client(timeout=self.timeout_s, follow_redirects=False) as client:
            access_token = self._fetch_access_token(client)
            resp = client.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {access_token}"},
                json={"raw": encoded_raw},
            )
            if resp.status_code >= 400:
                raise EmailDeliveryError(f"Gmail REST send failed ({resp.status_code}).")
            msg_id = resp.json().get("id", "sent")
            return f"gmail:{msg_id}"


@dataclass(frozen=True)
class BrevoRestOtpSender:
    """Send 1-time OTPs over HTTPS port 443 using Brevo v3 transactional API (requires custom domain)."""

    api_key: str
    sender_email: str
    sender_name: str = "Fintech BI Security"
    timeout_s: float = 10.0

    def send_otp(
        self,
        *,
        to_email: str,
        username: str,
        otp_code: str,
        expires_minutes: int,
        role_change: bool = False,
    ) -> str:
        subject, body = _build_otp_message_text(
            username=username,
            otp_code=otp_code,
            expires_minutes=expires_minutes,
            role_change=role_change,
        )
        return self._send(to_email, subject, body, username)

    def send_admin_invitation(self, *, to_email: str, link: str) -> None:
        self._send(to_email, *_invitation_message(link))

    def _send(self, to_email: str, subject: str, body: str, to_name: str | None = None) -> str:
        if not self.api_key or not self.sender_email:
            raise EmailDeliveryError("Brevo API credentials (BREVO_API_KEY, BREVO_SENDER_EMAIL) are missing.")
        recipient = {"email": to_email}
        if to_name:
            recipient["name"] = to_name
        with httpx.Client(timeout=self.timeout_s, follow_redirects=False) as client:
            resp = client.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={
                    "api-key": self.api_key,
                    "Accept": "application/json",
                },
                json={
                    "sender": {"name": self.sender_name, "email": self.sender_email},
                    "to": [recipient],
                    "subject": subject,
                    "textContent": body,
                },
            )
            if resp.status_code >= 400:
                raise EmailDeliveryError(f"Brevo REST send failed ({resp.status_code}).")
            msg_id = resp.json().get("messageId", "sent")
            return f"brevo:{msg_id}"


def get_email_otp_sender(settings: Settings) -> EmailOtpSender:
    """Instantiate the configured EmailOtpSender from settings."""
    if settings.email_otp_provider == "console":
        if settings.app_env not in CONSOLE_OTP_ENVIRONMENTS:
            raise EmailDeliveryError("Console OTP delivery is allowed only in development and test.")
        return ConsoleEmailOtpSender()
    if settings.email_otp_provider == "gmail_api":
        return GmailRestOtpSender(
            sender_email=settings.gmail_sender_email,
            client_id=settings.gmail_oauth_client_id,
            client_secret=settings.gmail_oauth_client_secret,
            refresh_token=settings.gmail_oauth_refresh_token,
        )
    if settings.email_otp_provider == "brevo":
        return BrevoRestOtpSender(
            api_key=settings.brevo_api_key,
            sender_email=settings.brevo_sender_email,
        )
    raise EmailDeliveryError("The configured email OTP provider is unsupported.")
