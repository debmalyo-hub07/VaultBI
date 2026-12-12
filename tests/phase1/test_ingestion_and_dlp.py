"""Phase 1 tests for pure-Python DLP, formula neutralization, and 4-stage quarantine ingestion."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.db.connection import connect_direct, set_tenant_context
from app.db.migrate import apply_migrations
from app.ingestion.verified_importer import (
    StagedMerchantEvent,
    decimal_to_minor_units,
    run_reference_ingestion,
    seed_synthetic_acquiring_ledger,
    validate_allowlisted_url,
    validate_and_sanitize_records,
)
from app.security.dlp import (
    contains_sensitive_pii,
    luhn_check,
    sanitize_formula_string,
    scan_and_redact,
)

# ---------------------------------------------------------------------------
# Pure-Python DLP & Formula Neutralization Unit Tests (always run)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pan_text",
    [
        "Customer paid with 4111111111111111 yesterday",
        "Card 4111-1111-1111-1111 failed auth",
        "MC 5500 0000 0000 0004 was declined",
        "Amex 3782 822463 10005 used on web",
        "Visa 4532011234567895 settled",
    ],
)
def test_dlp_blocks_real_luhn_valid_pans(pan_text: str) -> None:
    assert luhn_check("4532011234567895")
    result = scan_and_redact(pan_text)
    assert result.has_sensitive_data is True
    assert "[REDACTED_PAN]" in result.redacted_text
    assert any(f.finding_type == "PAN" for f in result.findings)


@pytest.mark.parametrize(
    "safe_ref",
    [
        "Lookup arn_4532011234567890 for chargeback",
        "Lookup arn_4532011234567895 for settlement",
        "Trace utr_4111111111111111 across NEFT",
        "Internal txn_5500000000000004 and ent_378282246310005",
        "Non-Luhn ref 4532011234567890 without card prefix",
    ],
)
def test_dlp_allows_internal_arn_utr_txn_ids_without_false_positives(safe_ref: str) -> None:
    result = scan_and_redact(safe_ref)
    assert result.has_sensitive_data is False
    assert result.redacted_text == safe_ref


def test_dlp_redacts_ssn_and_cvv() -> None:
    res = scan_and_redact("Owner SSN 123-45-6789 with cvv: 412")
    assert res.has_sensitive_data is True
    assert "[REDACTED_SSN]" in res.redacted_text
    assert "[REDACTED_CVV]" in res.redacted_text

    json_cvv = scan_and_redact('{"cvv": "412", "merchant": "Acme"}')
    assert json_cvv.has_sensitive_data is True
    assert "[REDACTED_CVV]" in json_cvv.redacted_text


@pytest.mark.parametrize(
    ("raw_val", "expected_prefix"),
    [
        ("=CMD|'/C calc'!A0", "'=CMD"),
        ("+SUM(1,2)", "'+SUM"),
        ("-1+1", "'-1+1"),
        ("@SUM(A1:A2)", "'@SUM"),
        ("\t=1+1", "' =1+1"),
        ("\r\n=1+1", "'  =1+1"),
        ("\uff1dSUM(1,2)", "'\uff1dSUM(1,2)"),
        ("\uff0b1", "'\uff0b1"),
        ("\uff0d1", "'\uff0d1"),
        ("\uff20SUM", "'\uff20SUM"),
        ("  =HYPERLINK(\"http://evil\")", "'  =HYPERLINK"),
        ("\u00a0=CMD|'/C calc'!A0", "'\u00a0=CMD"),
    ],
)
def test_formula_injection_neutralized(raw_val: str, expected_prefix: str) -> None:
    sanitized = sanitize_formula_string(raw_val)
    assert sanitized.startswith(expected_prefix)


def test_formula_sanitizer_preserves_benign_merchant_names() -> None:
    assert sanitize_formula_string("Acme - West Coast Foods") == "Acme - West Coast Foods"
    assert sanitize_formula_string("Café Aurora LLC") == "Café Aurora LLC"


def test_decimal_to_minor_units_and_ssrf_allowlist() -> None:
    assert decimal_to_minor_units(Decimal("12.34"), "USD") == 1234
    assert decimal_to_minor_units("1500", "JPY") == 1500
    assert decimal_to_minor_units(Decimal("1.234"), "KWD") == 1234
    with pytest.raises(TypeError):
        decimal_to_minor_units(12.34, "USD")  # type: ignore[arg-type]

    assert validate_allowlisted_url("https://api.frankfurter.dev/v2/providers/ecb/rates").startswith("https://")
    with pytest.raises(ValueError):
        validate_allowlisted_url("http://api.frankfurter.dev/v2/providers/ecb/rates")
    with pytest.raises(ValueError):
        validate_allowlisted_url("https://169.254.169.254/latest/meta-data/")


def test_stage3_quarantine_blocks_pan_and_neutralizes_formula() -> None:
    records = [
        {
            "merchant_code": "MER-GOOD-001",
            "legal_name": "=CMD|'/C calc'!A0",
            "mcc": "5411",
            "merchant_tier": "smb",
            "country_code": "US",
            "risk_tier": "low",
        },
        {
            "merchant_code": "MER-BAD-PAN",
            "legal_name": "Leaked 4111111111111111 Store",
            "mcc": "5411",
            "merchant_tier": "smb",
            "country_code": "US",
            "risk_tier": "low",
        },
    ]
    qres = validate_and_sanitize_records(
        records,
        StagedMerchantEvent,
        text_fields=("legal_name", "merchant_code"),
    )
    assert len(qres.valid_records) == 1
    assert qres.valid_records[0]["legal_name"] == "'=CMD|'/C calc'!A0"
    assert len(qres.rejected_records) == 1
    assert qres.rejected_records[0][1] == "DLP_BLOCKED_SENSITIVE_PII"
    assert qres.rejected_indices == [1]


def test_antigravity_safety_gate_blocks_env_ledger_mutation_and_pans() -> None:
    import importlib.util
    from pathlib import Path

    gate_path = Path(__file__).resolve().parents[2] / ".agents" / "hooks" / "safety_gate.py"
    if not gate_path.is_file():
        pytest.skip("The local Antigravity IDE hook is intentionally excluded from the app checkout.")
    spec = importlib.util.spec_from_file_location("safety_gate", gate_path)
    assert spec is not None and spec.loader is not None
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)

    def run_gate(cmd: str) -> dict:
        return gate.handle_pre_tool_use({
            "hookEventName": "PreToolUse",
            "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
        })

    assert run_gate("git add .env")["decision"] == "deny"
    assert run_gate("git add .env.local")["decision"] == "deny"
    assert run_gate("git add .env.example")["decision"] == "allow"
    assert run_gate("psql -c \"DELETE FROM ledger_entries\"")["decision"] == "deny"
    assert run_gate("psql -c \"DELETE FROM fintech_core.ledger_entries\"")["decision"] == "deny"
    assert run_gate("psql -c \"UPDATE ledger_postings SET amount_minor = 1\"")["decision"] == "deny"
    assert run_gate("psql -c \"UPDATE fintech_core.ledger_postings SET amount_minor = 1\"")["decision"] == "deny"
    assert run_gate("psql -c \"DROP TABLE IF EXISTS fintech_core.ledger_entries\"")["decision"] == "deny"
    assert run_gate("echo 4111-1111-1111-1111")["decision"] == "deny"
    assert run_gate("echo arn_4532011234567895")["decision"] == "allow"


# ---------------------------------------------------------------------------
# Live Neon PG 18 Quarantine & Idempotency Integration Tests
# ---------------------------------------------------------------------------


@pytest.mark.db
def test_verified_importer_quarantine_and_idempotency_on_neon() -> None:
    # Fresh isolated tenant UUID so repeated pytest runs remain idempotent
    tenant_id = uuid.uuid4()
    with connect_direct() as conn:
        apply_migrations(conn)
        run_reference_ingestion(conn, offline=True)

        extra = [
            {
                "merchant_code": "MER-FORMULA-901",
                "legal_name": "\uff1dSUM(1,2)",
                "mcc": "5411",
                "merchant_tier": "smb",
                "country_code": "US",
                "risk_tier": "low",
                "onboarding_status": "active",
            },
            {
                "merchant_code": "MER-PAN-902",
                "legal_name": "Toxic 4111111111111111 LLC",
                "mcc": "5411",
                "merchant_tier": "smb",
                "country_code": "US",
                "risk_tier": "low",
                "onboarding_status": "active",
            },
        ]

        first = seed_synthetic_acquiring_ledger(
            conn, tenant_id=tenant_id, extra_staging_merchants=extra
        )
        assert first["merchants_rejected"] == 1
        assert first["new_ledger_entries"] > 0
        assert first["new_postings"] > 0

        with conn.transaction():
            set_tenant_context(conn, tenant_id)
            row_formula = conn.execute(
                "SELECT legal_name FROM merchants WHERE merchant_code = 'MER-FORMULA-901'"
            ).fetchone()
            assert row_formula is not None
            assert row_formula[0] == "'\uff1dSUM(1,2)"

            row_pan = conn.execute(
                "SELECT 1 FROM merchants WHERE merchant_code = 'MER-PAN-902'"
            ).fetchone()
            assert row_pan is None

            quarantined_row = conn.execute(
                """
                SELECT raw_payload::text, reject_reason
                FROM raw_staging.synthetic_events_stage
                WHERE run_id = %s AND quarantined = true
                """,
                (uuid.UUID(first["run_id"]),),
            ).fetchone()
            assert quarantined_row is not None
            assert "[REDACTED_PAN]" in quarantined_row[0]
            assert "4111111111111111" not in quarantined_row[0]
            assert quarantined_row[1] == "DLP_BLOCKED_SENSITIVE_PII"

            total_entries_before = conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0]
            total_postings_before = conn.execute("SELECT COUNT(*) FROM ledger_postings").fetchone()[0]

        # Re-run identical seed -> must produce ZERO duplicate entries or postings
        second = seed_synthetic_acquiring_ledger(
            conn, tenant_id=tenant_id, extra_staging_merchants=extra
        )
        assert second["new_ledger_entries"] == 0
        assert second["new_postings"] == 0

        with conn.transaction():
            set_tenant_context(conn, tenant_id)
            total_entries_after = conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0]
            total_postings_after = conn.execute("SELECT COUNT(*) FROM ledger_postings").fetchone()[0]
            assert total_entries_after == total_entries_before
            assert total_postings_after == total_postings_before

        # Verify ingestion_runs logged payload_sha256
        sha_count = conn.execute(
            "SELECT COUNT(*) FROM ingestion_runs WHERE payload_sha256 ~ '^[0-9a-f]{64}$' AND status = 'committed'"
        ).fetchone()[0]
        assert sha_count >= 4
