"""VaultBI transactional emails. Keep essential styles inline for mail clients."""

from dataclasses import dataclass
from html import escape


SENDER_NAME = "VaultBI Security"


@dataclass(frozen=True)
class EmailContent:
    subject: str
    text: str
    html: str


def _message(
    *, subject: str, title: str, introduction: str, action_text: str,
    action_html: str, expiry: str, guidance: str,
) -> EmailContent:
    text = f"{title}\n\n{introduction}\n\n{action_text}\n\n{expiry}\n\n{guidance}\n\n{SENDER_NAME}"
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(subject)}</title>
  <style>
    @media only screen and (max-width:480px) {{
      .outer {{ padding:16px 10px !important }}
      .inset {{ padding-left:20px !important; padding-right:20px !important }}
      h1 {{ font-size:25px !important; line-height:31px !important }}
    }}
  </style>
</head>
<body style="margin:0;background:#eef1f8;font-family:'Segoe UI',Arial,sans-serif;color:#111c39">
  <div style="display:none;max-height:0;overflow:hidden;mso-hide:all">{escape(expiry)} {escape(guidance)}</div>
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" bgcolor="#eef1f8">
    <tr><td class="outer" align="center" style="padding:40px 16px">
      <table role="presentation" width="560" cellspacing="0" cellpadding="0" bgcolor="#ffffff"
             style="width:100%;max-width:560px;border:1px solid #dce1ef;border-radius:18px">
        <tr><td class="inset" bgcolor="#101a38"
                style="padding:23px 36px;border-radius:17px 17px 0 0;border-bottom:3px solid #99aaff">
          <table role="presentation" cellspacing="0" cellpadding="0">
            <tr>
              <td width="34" height="34" align="center" bgcolor="#bcc8ff"
                  style="border-radius:10px;color:#14204b;font:bold 23px Arial">V</td>
              <td style="padding-left:10px;font-size:23px;font-weight:700;letter-spacing:-0.7px;color:#ffffff">
                Vault<span style="color:#bcc8ff">BI</span>
              </td>
            </tr>
          </table>
        </td></tr>
        <tr><td class="inset" style="padding:32px 36px 28px;overflow-wrap:anywhere">
          <h1 style="margin:0 0 14px;font-size:30px;line-height:37px;letter-spacing:-0.8px">{escape(title)}</h1>
          <p style="margin:0 0 24px;font-size:16px;line-height:25px;color:#42506b">{escape(introduction)}</p>
          {action_html}
          <p style="margin:15px 0 0;font-size:14px;line-height:21px;color:#475678">{escape(expiry)}</p>
        </td></tr>
        <tr><td class="inset" bgcolor="#f8f9fe"
                style="border-top:1px solid #e2e6f2;padding:20px 36px;border-radius:0 0 17px 17px">
          <p style="margin:0 0 5px;font-size:14px;font-weight:bold;color:#29385c">{SENDER_NAME}</p>
          <p style="margin:0;font-size:14px;line-height:21px;color:#52617b">{escape(guidance)}</p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""
    return EmailContent(subject, text, html)


def otp_message(*, username: str, otp_code: str, expires_minutes: int, role_change: bool = False, admin_login: bool = False, recovery: bool = False) -> EmailContent:
    if recovery:
        title = "Reset your VaultBI password"
        instruction = "use this code only on the VaultBI recovery page to choose a new password."
        guidance = "Never share this code. If you did not request a reset, ignore this email. Your password has not changed."
    elif admin_login:
        title = "Confirm your VaultBI sign-in"
        instruction = "your password was accepted. Enter this code only in the browser where you started signing in."
        guidance = ("If this wasn't you, someone may know your password. Do not share this code. "
                    "Review your sessions and contact your trusted operator to reset access immediately.")
    elif role_change:
        title = "Confirm a role change"
        instruction = "review the account and new role in VaultBI before entering this code to approve the change."
        guidance = "Keep this code private. If you did not request this change, leave it unapproved."
    else:
        title = "Verify your email"
        instruction = "enter this code in VaultBI to verify your email address and finish setting up your account."
        guidance = "Never share this code. If you did not sign up for VaultBI, you can ignore this email."

    unit = "minute" if expires_minutes == 1 else "minutes"
    return _message(
        subject=title if admin_login or recovery else "Confirm a VaultBI role change" if role_change else "Verify your VaultBI email address",
        title=title,
        introduction=f"Hello {username}, {instruction}",
        action_text=otp_code,
        action_html=f"""<div style="background:#eef1ff;border:1px solid #cdd6ff;border-radius:12px;
            text-align:center;padding:20px 0;font:bold 34px/42px Consolas,monospace;
            letter-spacing:5px;color:#263e96">{escape(otp_code)}</div>""",
        expiry=f"This code expires in {expires_minutes} {unit} and works once.",
        guidance=guidance,
    )


def invitation_message(link: str) -> EmailContent:
    return _message(
        subject="VaultBI administrator invitation",
        title="Your administrator invitation",
        introduction="You have been invited to manage a VaultBI workspace. Open your invitation to review and accept access.",
        action_text=link,
        action_html=f"""<table role="presentation" cellpadding="0" cellspacing="0">
            <tr><td bgcolor="#354cbd" style="border-radius:10px;mso-padding-alt:15px 24px">
              <a href="{escape(link)}" style="display:inline-block;padding:15px 24px;color:#ffffff;
                  font-size:16px;font-weight:bold;text-decoration:none">Review invitation &rarr;</a>
            </td></tr></table>""",
        expiry="This invitation expires in 24 hours.",
        guidance="Keep this link private. If you were not expecting an invitation, ignore this email.",
    )


def blocked_signin_message() -> EmailContent:
    return _message(
        subject="VaultBI security alert · Sign-in blocked",
        title="We blocked a sign-in",
        introduction="Your password was accepted, but too many incorrect verification codes were entered.",
        action_text="This sign-in code can no longer be used.",
        action_html="<strong>This sign-in code can no longer be used.</strong>",
        expiry="If this was you, restart sign-in from your saved address.",
        guidance="If this was unexpected, end other sessions and contact your trusted operator for a password reset. Never share codes.",
    )


def password_changed_message() -> EmailContent:
    return _message(
        subject="VaultBI security alert - Password updated",
        title="Your password was updated",
        introduction="Your VaultBI password has changed. All previous sessions have ended.",
        action_text="Sign in again from your saved VaultBI address.",
        action_html="<strong>Sign in again from your saved VaultBI address.</strong>",
        expiry="If you did not make this change, contact your workspace support team immediately.",
        guidance="Secure your email account and never share verification codes.",
    )


def workspace_message(event: str, origin: str) -> EmailContent:
    title, intro, action, path = {
        "invite": ("Join your VaultBI workspace", "Use this exact email address for email or Google signup. "
                   "If you already started, return to email verification and request a fresh code.",
                   "Start signup", "/signup"),
        "review": ("Membership review requested", "A verified member is waiting for a workspace decision.",
                   "Open Users & Access from your saved private address.", ""),
        "pending": ("Workspace approval pending", "Your request is waiting for a workspace decision.",
                    "Review next steps", "/pending"),
        "approved": ("Workspace access approved", "Sign in to see the reports available to your role. "
                     "Start with Overview, then try a suggested question in Copilot.", "Sign in", "/login"),
        "suspended": ("Workspace access suspended", "Access is paused and your previous sessions have ended.",
                      "Contact your workspace organizer for assistance.", ""),
        "declined": ("Workspace request declined", "Your request to join the workspace was declined.",
                     "Contact your workspace organizer if you need a review.", ""),
        "removed": ("Workspace access removed", "Your account has no access to this workspace.",
                    "Contact your workspace organizer if you need a review.", ""),
    }[event]
    url = origin.rstrip("/") + path
    return _message(
        subject=title, title=title, introduction=intro,
        action_text=f"{action} - {url}" if path else action,
        action_html=f'<a href="{escape(url)}">{escape(action)}</a>' if path else escape(action),
        expiry=("This invitation expires in 48 hours. Verification and workspace approval are required."
                if event == "invite" else "Your current workspace permissions determine access."),
        guidance="Never send passwords or verification codes by email.",
    )
