"""Pluggable HTTPS (port 443) Email OTP delivery providers.

Render Free blocks outbound SMTP ports 25, 465, and 587, so production providers
strictly use HTTPS APIs: Gmail REST API (port 443) or Brevo REST API (port 443).
"""

from __future__ import annotations

import base64
import sys
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

import httpx

from app.auth.email_templates import SENDER_NAME, EmailContent, blocked_signin_message, invitation_message, otp_message, password_changed_message
from app.config import CONSOLE_OTP_ENVIRONMENTS, Settings
from app.metrics import ProviderError, Service, measure
from app.operations import Event, notice


class EmailDeliveryError(ProviderError):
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
        admin_login: bool = False,
        recovery: bool = False,
    ) -> str:
        """Deliver a 1-time verification code and return a provider receipt ID."""

    def send_workspace(self, *, to_email: str, message: EmailContent) -> str:
        ...

    def send_password_changed(self, *, to_email: str) -> None:
        ...

    def send_security_alert(self, *, to_email: str) -> None:
        """Notify the account owner when a sign-in code is locked."""

    def send_admin_invitation(self, *, to_email: str, link: str) -> None:
        """Deliver an administrator invitation to the intended email address."""


def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if len(local) <= 1:
        return f"*@{domain}"
    return f"{local[0]}***@{domain}"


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
        admin_login: bool = False,
        recovery: bool = False,
    ) -> str:
        masked = _mask_email(to_email)
        purpose = "DEV ROLE CHANGE OTP" if role_change else "DEV EMAIL OTP"
        # Only a developer at an interactive terminal should receive the code.
        if sys.stdout is not None and sys.stdout.isatty():
            print(f"[{purpose}] to={masked} otp={otp_code} (expires in {expires_minutes}m)", flush=True)
        else:
            raise EmailDeliveryError("Console OTP delivery requires an interactive terminal.")
        return f"console:{masked}"

    def send_workspace(self, *, to_email: str, message: EmailContent) -> str:
        return "development"

    def send_password_changed(self, *, to_email: str) -> None:
        return

    def send_security_alert(self, *, to_email: str) -> None:
        notice(Event.LOCKED)

    def send_admin_invitation(self, *, to_email: str, link: str) -> None:
        # The authorized operator receives the development link in the UI.
        notice(Event.INVITE)


@dataclass(frozen=True, repr=False)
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
        if not 200 <= resp.status_code < 300:
            raise EmailDeliveryError(f"Gmail OAuth token refresh failed ({resp.status_code}).", status=resp.status_code)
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
        admin_login: bool = False,
        recovery: bool = False,
    ) -> str:
        message = otp_message(
            username=username,
            otp_code=otp_code,
            expires_minutes=expires_minutes,
            role_change=role_change,
            admin_login=admin_login,
            recovery=recovery,
        )
        return self._send(to_email, message)

    def send_workspace(self, *, to_email: str, message: EmailContent) -> str:
        self._send(to_email, message)
        return "submitted"

    def send_password_changed(self, *, to_email: str) -> None:
        self._send(to_email, password_changed_message())

    def send_security_alert(self, *, to_email: str) -> None:
        self._send(to_email, blocked_signin_message())

    def send_admin_invitation(self, *, to_email: str, link: str) -> None:
        self._send(to_email, invitation_message(link))

    @measure(Service.GMAIL)
    def _send(self, to_email: str, message: EmailContent) -> str:
        if not all([self.sender_email, self.client_id, self.client_secret, self.refresh_token]):
            raise EmailDeliveryError("Gmail REST API credentials are incomplete in .env.")
        msg = EmailMessage()
        msg["To"] = to_email
        msg["From"] = f"{SENDER_NAME} <{self.sender_email}>"
        msg["Subject"] = message.subject
        msg.set_content(message.text)
        msg.add_alternative(message.html, subtype="html")
        encoded_raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")

        with httpx.Client(timeout=self.timeout_s, follow_redirects=False) as client:
            access_token = self._fetch_access_token(client)
            resp = client.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {access_token}"},
                json={"raw": encoded_raw},
            )
            if not 200 <= resp.status_code < 300:
                raise EmailDeliveryError(f"Gmail REST send failed ({resp.status_code}).", status=resp.status_code)
            msg_id = resp.json().get("id", "sent")
            return f"gmail:{msg_id}"


@dataclass(frozen=True, repr=False)
class BrevoRestOtpSender:
    """Send 1-time OTPs over HTTPS port 443 using Brevo v3 transactional API."""

    api_key: str
    sender_email: str
    sender_name: str = SENDER_NAME
    timeout_s: float = 10.0

    def send_otp(
        self,
        *,
        to_email: str,
        username: str,
        otp_code: str,
        expires_minutes: int,
        role_change: bool = False,
        admin_login: bool = False,
        recovery: bool = False,
    ) -> str:
        message = otp_message(
            username=username,
            otp_code=otp_code,
            expires_minutes=expires_minutes,
            role_change=role_change,
            admin_login=admin_login,
            recovery=recovery,
        )
        return self._send(to_email, message, username)

    def send_workspace(self, *, to_email: str, message: EmailContent) -> str:
        self._send(to_email, message)
        return "submitted"

    def send_password_changed(self, *, to_email: str) -> None:
        self._send(to_email, password_changed_message())

    def send_security_alert(self, *, to_email: str) -> None:
        self._send(to_email, blocked_signin_message())

    def send_admin_invitation(self, *, to_email: str, link: str) -> None:
        self._send(to_email, invitation_message(link))

    @measure(Service.BREVO)
    def _send(self, to_email: str, message: EmailContent, to_name: str | None = None) -> str:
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
                    "subject": message.subject,
                    "textContent": message.text,
                    "htmlContent": message.html,
                },
            )
            if not 200 <= resp.status_code < 300:
                raise EmailDeliveryError(f"Brevo REST send failed ({resp.status_code}).", status=resp.status_code)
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
