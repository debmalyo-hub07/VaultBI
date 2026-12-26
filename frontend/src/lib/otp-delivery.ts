import type { AdminTelemetryPayload } from "@/lib/types";

export function otpDeliveryStatus(status: AdminTelemetryPayload["email_otp_status"]) {
  switch (status.provider) {
    case "console":
      return {
        label: "Development console",
        detail: status.configured
          ? "Test codes require an interactive terminal. Configure Gmail API or Brevo for inbox delivery."
          : "Console delivery is available only in development and test.",
      };
    case "gmail_api":
      return {
        label: "Gmail API",
        detail: status.configured
          ? `Ready to test delivery from ${status.sender_email}.`
          : "Set the Gmail sender address and OAuth client ID, client secret, and refresh token in the backend environment.",
      };
    case "brevo":
      return {
        label: "Brevo",
        detail: status.configured
          ? `Ready to test delivery from ${status.sender_email}.`
          : "Set the Brevo sender address and API key in the backend environment.",
      };
    default:
      return { label: "Email provider unavailable", detail: "Select a supported email provider in the backend environment." };
  }
}
