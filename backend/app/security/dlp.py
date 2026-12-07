"""Pure-Python DLP scanner (regex + Luhn + BIN/IIN + context + allowlist) and formula sanitizer.

Designed for <=512 MB RAM environments (no spacy / presidio-analyzer).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Allowlisted internal/payment reference prefixes that may contain 13-19 digit sequences
ALLOWLISTED_ID_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:txn|arn|utr|ent|bat|int|dsp|sig|mer|acc|tok)[_-]$",
    re.IGNORECASE,
)

# Bounded, ReDoS-safe candidate PAN regex (grouped 4-4-4-x, Amex 4-6-5, or contiguous 13-19 digits)
PAN_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{1,7}"
    r"|\d{4}[ -]?\d{6}[ -]?\d{5}"
    r"|\d{13,19}"
    r")(?![A-Za-z0-9])"
)

CARD_CONTEXT_RE = re.compile(
    r"\b(?:card|pan|card_number|cc_num|credit_card|debit_card|visa|mastercard|amex|discover)\b",
    re.IGNORECASE,
)

SSN_RE = re.compile(
    r"(?<![A-Za-z0-9-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![A-Za-z0-9-])"
)

CVV_CONTEXT_RE = re.compile(
    r"\b(?:cvv2?|cvc2?|cid|security[\s_-]*code)\b[\"']?\s*[:=#]?\s*[\"']?\d{3,4}\b",
    re.IGNORECASE,
)

EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

FORMULA_PREFIX_CHARS: frozenset[str] = frozenset({
    "=", "+", "-", "@", "\t", "\r", "\n",
    "\uff1d",  # ＝ full-width equals
    "\uff0b",  # ＋ full-width plus
    "\uff0d",  # － full-width minus
    "\uff20",  # ＠ full-width at
})

CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def luhn_check(digits: str) -> bool:
    """Return True if a digit-only string satisfies the Luhn mod-10 checksum."""
    if not digits or not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = ord(ch) - 48
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


def detect_card_scheme(digits: str) -> str | None:
    """Validate BIN/IIN prefix and length against major payment card schemes."""
    n = len(digits)
    if digits.startswith("4") and n in (13, 16, 19):
        return "visa"
    if n == 16 and (
        ("51" <= digits[:2] <= "55") or (2221 <= int(digits[:4]) <= 2720)
    ):
        return "mastercard"
    if n == 15 and digits[:2] in ("34", "37"):
        return "amex"
    if n in (16, 19) and (
        digits.startswith("6011")
        or digits.startswith("65")
        or (644 <= int(digits[:3]) <= 649)
    ):
        return "discover"
    if 16 <= n <= 19 and (3528 <= int(digits[:4]) <= 3589):
        return "jcb"
    if 14 <= n <= 19 and (
        (300 <= int(digits[:3]) <= 305)
        or digits.startswith("36")
        or digits[:2] in ("38", "39")
    ):
        return "diners"
    if 16 <= n <= 19 and digits.startswith("62"):
        return "unionpay"
    return None


@dataclass(frozen=True)
class DlpFinding:
    finding_type: str
    scheme: str | None
    start: int
    end: int
    masked_preview: str


@dataclass
class DlpScanResult:
    redacted_text: str
    has_sensitive_data: bool
    findings: list[DlpFinding] = field(default_factory=list)


def scan_and_redact(text: str, *, redact_emails: bool = False) -> DlpScanResult:
    """Scan text for PANs (Luhn + BIN/context, exempting allowlisted IDs), SSNs, and CVVs."""
    if not text:
        return DlpScanResult(redacted_text=text, has_sensitive_data=False)

    replacements: list[tuple[int, int, str, DlpFinding]] = []

    for match in PAN_CANDIDATE_RE.finditer(text):
        prefix_slice = text[max(0, match.start() - 10) : match.start()]
        if ALLOWLISTED_ID_PREFIX_RE.search(prefix_slice):
            continue

        digits = re.sub(r"[ -]", "", match.group(0))
        if not (13 <= len(digits) <= 19):
            continue
        if not luhn_check(digits):
            continue

        scheme = detect_card_scheme(digits)
        context_window = text[max(0, match.start() - 32) : min(len(text), match.end() + 32)]
        has_context = bool(CARD_CONTEXT_RE.search(context_window))

        if scheme is None and not has_context:
            continue

        masked = f"{digits[:4]}****{digits[-4:]}"
        replacements.append((
            match.start(),
            match.end(),
            "[REDACTED_PAN]",
            DlpFinding(
                finding_type="PAN",
                scheme=scheme or "context_card",
                start=match.start(),
                end=match.end(),
                masked_preview=masked,
            ),
        ))

    for match in SSN_RE.finditer(text):
        replacements.append((
            match.start(),
            match.end(),
            "[REDACTED_SSN]",
            DlpFinding(
                finding_type="SSN",
                scheme=None,
                start=match.start(),
                end=match.end(),
                masked_preview="***-**-" + match.group(0)[-4:],
            ),
        ))

    for match in CVV_CONTEXT_RE.finditer(text):
        replacements.append((
            match.start(),
            match.end(),
            "[REDACTED_CVV]",
            DlpFinding(
                finding_type="CVV",
                scheme=None,
                start=match.start(),
                end=match.end(),
                masked_preview="***",
            ),
        ))

    if redact_emails:
        for match in EMAIL_RE.finditer(text):
            replacements.append((
                match.start(),
                match.end(),
                "[REDACTED_EMAIL]",
                DlpFinding(
                    finding_type="EMAIL",
                    scheme=None,
                    start=match.start(),
                    end=match.end(),
                    masked_preview="***@***",
                ),
            ))

    if not replacements:
        return DlpScanResult(redacted_text=text, has_sensitive_data=False)

    # Apply non-overlapping replacements from left to right
    replacements.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    out_parts: list[str] = []
    findings: list[DlpFinding] = []
    cursor = 0
    for start, end, token, finding in replacements:
        if start < cursor:
            continue
        out_parts.append(text[cursor:start])
        out_parts.append(token)
        findings.append(finding)
        cursor = end
    out_parts.append(text[cursor:])

    return DlpScanResult(
        redacted_text="".join(out_parts),
        has_sensitive_data=True,
        findings=findings,
    )


def contains_sensitive_pii(text: str, *, check_emails: bool = False) -> bool:
    """Return True if text contains unmasked PAN, SSN, or CVV (or email if enabled)."""
    return scan_and_redact(text, redact_emails=check_emails).has_sensitive_data


def sanitize_formula_string(value: str) -> str:
    """Neutralize spreadsheet CSV/Excel formula injection and strip dangerous control bytes.

    Handles ASCII (=, +, -, @, \\t, \\r, \\n) and full-width Unicode prefixes (＝, ＋, －, ＠),
    including cases disguised with leading spaces.
    """
    if not value:
        return value

    cleaned = CONTROL_CHAR_RE.sub("", value)
    if not cleaned:
        return ""

    first_char = cleaned[0]
    stripped_leading_ws = cleaned.lstrip()
    leading_non_space = stripped_leading_ws[0] if stripped_leading_ws else ""

    needs_quote = (
        first_char in FORMULA_PREFIX_CHARS
        or leading_non_space in FORMULA_PREFIX_CHARS
    )

    # Normalize tabs/newlines inside single-line cell strings to spaces so cells cannot break rows
    cleaned = cleaned.replace("\r", " ").replace("\n", " ").replace("\t", " ")

    if needs_quote and not cleaned.startswith("'"):
        return "'" + cleaned
    return cleaned
