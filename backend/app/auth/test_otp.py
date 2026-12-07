"""CLI helper to test configured HTTPS Email OTP delivery (Brevo / Gmail REST API / Console)."""

from __future__ import annotations

import argparse
import sys

from app.auth.email_otp import EmailDeliveryError, get_email_otp_sender
from app.auth.security import generate_numeric_otp
from app.config import get_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test configured HTTPS Email OTP delivery")
    parser.add_argument("--to", required=True, help="Recipient email address for test OTP")
    parser.add_argument("--username", default="admin_diagnostic", help="Display username in email body")
    args = parser.parse_args(argv)

    settings = get_settings()
    sender = get_email_otp_sender(settings)
    code = generate_numeric_otp(6)
    print(f"Testing OTP delivery via provider={settings.email_otp_provider!r} to={args.to!r}...")
    try:
        receipt = sender.send_otp(
            to_email=args.to.strip(),
            username=args.username.strip(),
            otp_code=code,
            expires_minutes=settings.otp_ttl_minutes,
        )
    except EmailDeliveryError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1

    print(f"SUCCESS: receipt={receipt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
