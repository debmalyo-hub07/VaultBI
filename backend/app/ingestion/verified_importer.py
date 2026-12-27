"""4-stage quarantine verified external data importer & synthetic double-entry acquiring seeder.

Stages:
1. Allowlisted HTTPS fetch (or deterministic offline snapshot) + SHA-256 hash into `ingestion_runs`.
2. Quarantine raw records into `raw_staging.*` (inaccessible to BI roles).
3. Pydantic validation (`Decimal -> BIGINT` minor units), pure-Python DLP quarantine, and formula neutralization.
4. Idempotent promotion into production tables + balanced double-entry postings.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import random
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from urllib.parse import urlparse

import httpx
import psycopg
from pydantic import BaseModel, Field, field_validator

from app.db.connection import connect_direct, set_search_path, set_tenant_context
from app.security.dlp import contains_sensitive_pii, sanitize_formula_string, scan_and_redact

# SSRF-safe allowlisted public data sources
ALLOWED_SOURCE_HOSTS: frozenset[str] = frozenset({
    "api.frankfurter.dev",
    "sanctionslist.ofac.treas.gov",
    "www.treasury.gov",
    "raw.githubusercontent.com",
})

FRANKFURTER_ECB_URL = "https://api.frankfurter.dev/v2/providers/ecb/rates"
MCC_GITHUB_URL = "https://raw.githubusercontent.com/greggles/mcc-codes/main/mcc_codes.json"
OFAC_SDN_CSV_URL = "https://sanctionslist.ofac.treas.gov/Sdn.csv"

# Authoritative ISO 4217 minor-unit exponents
ISO_4217_CURRENCIES: tuple[tuple[str, str, int], ...] = (
    ("USD", "US Dollar", 2),
    ("EUR", "Euro", 2),
    ("GBP", "Pound Sterling", 2),
    ("JPY", "Japanese Yen", 0),
    ("KRW", "South Korean Won", 0),
    ("KWD", "Kuwaiti Dinar", 3),
    ("BHD", "Bahraini Dinar", 3),
    ("CAD", "Canadian Dollar", 2),
    ("AUD", "Australian Dollar", 2),
    ("SGD", "Singapore Dollar", 2),
    ("CHF", "Swiss Franc", 2),
    ("INR", "Indian Rupee", 2),
    ("AED", "UAE Dirham", 2),
)

CURRENCY_EXPONENTS: dict[str, int] = {code: exp for code, _, exp in ISO_4217_CURRENCIES}

# Deterministic offline fallback snapshots (never Kaggle IEEE-CIS)
FALLBACK_FX_RATES_USD: dict[str, str] = {
    "USD": "1.00000000",
    "EUR": "1.08500000",
    "GBP": "1.26800000",
    "JPY": "0.00665000",
    "KRW": "0.00073000",
    "KWD": "3.26000000",
    "BHD": "2.65250000",
    "CAD": "0.73500000",
    "AUD": "0.65800000",
    "SGD": "0.74600000",
    "CHF": "1.13200000",
    "INR": "0.01195000",
    "AED": "0.27229408",
}

FALLBACK_MCC_CODES: tuple[dict[str, Any], ...] = (
    {"mcc": "5411", "description": "Grocery Stores, Supermarkets", "category_group": "retail", "is_high_risk": False},
    {"mcc": "5812", "description": "Eating Places, Restaurants", "category_group": "hospitality", "is_high_risk": False},
    {"mcc": "5999", "description": "Miscellaneous and Specialty Retail Stores", "category_group": "retail", "is_high_risk": False},
    {"mcc": "7372", "description": "Computer Programming, Data Processing, SaaS", "category_group": "software", "is_high_risk": False},
    {"mcc": "4829", "description": "Wire Transfer Money Orders", "category_group": "money_transfer", "is_high_risk": True},
    {"mcc": "7995", "description": "Betting, Casino Gaming Chips", "category_group": "gambling", "is_high_risk": True},
    {"mcc": "5912", "description": "Drug Stores and Pharmacies", "category_group": "healthcare", "is_high_risk": False},
    {"mcc": "4511", "description": "Airlines, Air Carriers", "category_group": "travel", "is_high_risk": False},
)

FALLBACK_OFAC_SDN: tuple[dict[str, Any], ...] = (
    {
        "source": "OFAC_SDN",
        "sdn_uid": "OFAC-DEMO-1001",
        "entity_name": "Kestrel Maritime Trading Ltd",
        "entity_type": "entity",
        "program": "SDGT",
        "country_code": "SY",
    },
    {
        "source": "OFAC_SDN",
        "sdn_uid": "OFAC-DEMO-1002",
        "entity_name": "Vanguard Meridian Holdings SA",
        "entity_type": "entity",
        "program": "CYBER2",
        "country_code": "RU",
    },
    {
        "source": "OFAC_SDN",
        "sdn_uid": "OFAC-DEMO-1003",
        "entity_name": "Solstice Shadow Exchange LLC",
        "entity_type": "entity",
        "program": "IRAN",
        "country_code": "IR",
    },
)


def deterministic_uuid(key: str) -> uuid.UUID:
    """Return a stable UUIDv5 for idempotent ingestion and synthetic seeding."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"fintech-bi-agent:{key}")


def validate_allowlisted_url(url: str) -> str:
    """Ensure ingestion only fetches HTTPS URLs from strictly allowlisted hosts."""
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Blocked non-HTTPS ingestion URL: {url}")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_SOURCE_HOSTS:
        raise ValueError(f"Blocked non-allowlisted ingestion host '{host}': {url}")
    return url


def decimal_to_minor_units(amount: Decimal | str | int, currency_code: str) -> int:
    """Convert a decimal major-unit amount into BIGINT minor units using ISO-4217 exponents.

    Strictly rejects `float` inputs to prevent binary floating-point rounding drift.
    """
    if isinstance(amount, float):
        raise TypeError("Float monetary inputs are forbidden; pass Decimal, str, or int.")
    code = currency_code.upper().strip()
    if code not in CURRENCY_EXPONENTS:
        raise ValueError(f"Unsupported ISO-4217 currency code: {currency_code}")

    exponent = CURRENCY_EXPONENTS[code]
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    scale = Decimal(10) ** exponent
    minor = (dec * scale).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(minor)


class StagedFxRate(BaseModel):
    base_currency: str = Field(min_length=3, max_length=3)
    quote_currency: str = Field(min_length=3, max_length=3)
    rate_date: date
    mid_rate: Decimal = Field(gt=Decimal("0"))
    source: str = Field(min_length=1, max_length=64)

    @field_validator("base_currency", "quote_currency")
    @classmethod
    def _upper_currency(cls, v: str) -> str:
        code = v.strip().upper()
        if code not in CURRENCY_EXPONENTS:
            raise ValueError(f"Unsupported currency {code}")
        return code


class StagedMcc(BaseModel):
    mcc: str = Field(pattern=r"^\d{4}$")
    description: str = Field(min_length=1, max_length=256)
    category_group: str = Field(min_length=1, max_length=64)
    is_high_risk: bool = False


class StagedSanction(BaseModel):
    source: str = Field(min_length=1, max_length=32)
    sdn_uid: str = Field(min_length=1, max_length=64)
    entity_name: str = Field(min_length=1, max_length=256)
    entity_type: str = Field(min_length=1, max_length=32)
    program: str | None = None
    country_code: str | None = Field(default=None, min_length=2, max_length=2)


class StagedMerchantEvent(BaseModel):
    merchant_code: str = Field(min_length=2, max_length=64)
    legal_name: str = Field(min_length=1, max_length=256)
    mcc: str = Field(pattern=r"^\d{4}$")
    merchant_tier: str = Field(pattern=r"^(enterprise|growth|smb)$")
    country_code: str = Field(pattern=r"^[A-Z]{2}$")
    risk_tier: str = Field(pattern=r"^(low|medium|high)$")
    onboarding_status: str = Field(default="active", pattern=r"^(active|review|suspended|closed)$")


@dataclass
class QuarantineValidationResult:
    valid_records: list[dict[str, Any]]
    rejected_records: list[tuple[dict[str, Any], str]]
    rejected_indices: list[int] = field(default_factory=list)


def _redact_payload_for_quarantine(obj: Any) -> Any:
    """Recursively redact any sensitive PII from a quarantined payload before storing."""
    if isinstance(obj, str):
        return scan_and_redact(obj).redacted_text
    if isinstance(obj, list):
        return [_redact_payload_for_quarantine(item) for item in obj]
    if isinstance(obj, dict):
        return {str(k): _redact_payload_for_quarantine(v) for k, v in obj.items()}
    return obj


def validate_and_sanitize_records(
    records: list[dict[str, Any]],
    model_cls: type[BaseModel],
    *,
    text_fields: tuple[str, ...],
) -> QuarantineValidationResult:
    """Stage 3 pure-Python validation: DLP reject on raw PII + formula neutralization + Pydantic check."""
    valid: list[dict[str, Any]] = []
    rejected: list[tuple[dict[str, Any], str]] = []
    rejected_indices: list[int] = []

    for idx, raw in enumerate(records):
        serialized = json.dumps(raw, sort_keys=True, default=str)
        if contains_sensitive_pii(serialized):
            rejected.append((raw, "DLP_BLOCKED_SENSITIVE_PII"))
            rejected_indices.append(idx)
            continue

        sanitized = dict(raw)
        for field_name in text_fields:
            if field_name in sanitized and isinstance(sanitized[field_name], str):
                sanitized[field_name] = sanitize_formula_string(sanitized[field_name])

        try:
            validated = model_cls.model_validate(sanitized)
        except Exception as exc:
            rejected.append((raw, f"PYDANTIC_VALIDATION_ERROR: {exc}"))
            rejected_indices.append(idx)
            continue

        valid.append(validated.model_dump())

    return QuarantineValidationResult(
        valid_records=valid,
        rejected_records=rejected,
        rejected_indices=rejected_indices,
    )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch_frankfurter_fx_records(
    *,
    rate_date: date | None = None,
    offline: bool = False,
    timeout_s: float = 8.0,
) -> tuple[bytes, str, list[dict[str, Any]]]:
    """Fetch ECB FX rates from Frankfurter (allowlisted HTTPS) or verified fallback snapshot."""
    target_date = rate_date or date.today()
    if not offline:
        url = validate_allowlisted_url(FRANKFURTER_ECB_URL)
        try:
            with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
                resp = client.get(url)
                resp.raise_for_status()
                raw_bytes = resp.content
                parsed = resp.json()
                records = _parse_frankfurter_payload(parsed, fallback_date=target_date)
                if records:
                    return raw_bytes, url, records
        except Exception:
            pass

    fallback_rows = [
        {
            "base_currency": base,
            "quote_currency": "USD",
            "rate_date": (target_date - timedelta(days=offset)).isoformat(),
            "mid_rate": rate_str,
            "source": "ecb_frankfurter_snapshot",
        }
        for offset in range(15)
        for base, rate_str in FALLBACK_FX_RATES_USD.items()
    ]
    raw_bytes = json.dumps(fallback_rows, sort_keys=True).encode("utf-8")
    return raw_bytes, "snapshot://ecb_frankfurter_v2", fallback_rows


def _parse_frankfurter_payload(payload: Any, *, fallback_date: date) -> list[dict[str, Any]]:
    """Support both Frankfurter v2 list payloads and v1 base/rates dict payloads."""
    out: list[dict[str, Any]] = []
    if isinstance(payload, list):
        # e.g. [{"date": "...", "base": "EUR", "quote": "USD", "rate": 1.08}, ...]
        eur_rates: dict[str, Decimal] = {"EUR": Decimal("1")}
        latest_date = fallback_date.isoformat()
        for item in payload:
            if not isinstance(item, dict):
                continue
            base = str(item.get("base", "EUR")).upper()
            if base != "EUR":
                continue
            quote = str(item.get("quote") or item.get("currency") or "").upper()
            rate_val = item.get("rate")
            if quote in CURRENCY_EXPONENTS and rate_val is not None:
                eur_rates[quote] = Decimal(str(rate_val))
            if item.get("date"):
                latest_date = str(item["date"])
        usd_per_eur = eur_rates.get("USD")
        if usd_per_eur and usd_per_eur > 0:
            for base, quote_per_eur in eur_rates.items():
                if quote_per_eur > 0:
                    usd_rate = (usd_per_eur / quote_per_eur).quantize(Decimal("0.00000001"))
                    out.append({
                        "base_currency": base,
                        "quote_currency": "USD",
                        "rate_date": latest_date,
                        "mid_rate": str(usd_rate),
                        "source": "ecb_frankfurter_v2",
                    })
    elif isinstance(payload, dict) and isinstance(payload.get("rates"), dict):
        base_ccy = str(payload.get("base", "EUR")).upper()
        dt = str(payload.get("date") or fallback_date.isoformat())
        rates = {k.upper(): Decimal(str(v)) for k, v in payload["rates"].items() if k.upper() in CURRENCY_EXPONENTS}
        rates[base_ccy] = Decimal("1")
        usd_per_base = rates.get("USD")
        if usd_per_base and usd_per_base > 0:
            for ccy, ccy_per_base in rates.items():
                if ccy_per_base > 0:
                    usd_rate = (usd_per_base / ccy_per_base).quantize(Decimal("0.00000001"))
                    out.append({
                        "base_currency": ccy,
                        "quote_currency": "USD",
                        "rate_date": dt,
                        "mid_rate": str(usd_rate),
                        "source": "ecb_frankfurter_v1",
                    })
    return out


def fetch_mcc_records(*, offline: bool = False, timeout_s: float = 8.0) -> tuple[bytes, str, list[dict[str, Any]]]:
    """Fetch ISO 18245 MCC codes from allowlisted GitHub mirror or fallback snapshot."""
    high_risk_mccs = {"4829", "5962", "5966", "5967", "6051", "7273", "7995"}
    if not offline:
        url = validate_allowlisted_url(MCC_GITHUB_URL)
        try:
            with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
                resp = client.get(url)
                resp.raise_for_status()
                raw_bytes = resp.content
                parsed = resp.json()
                rows: list[dict[str, Any]] = []
                if isinstance(parsed, list):
                    for item in parsed[:250]:
                        mcc_val = str(item.get("mcc", "")).strip()
                        desc = str(item.get("edited_description") or item.get("irs_description") or item.get("description") or "").strip()
                        if len(mcc_val) == 4 and mcc_val.isdigit() and desc:
                            rows.append({
                                "mcc": mcc_val,
                                "description": desc[:256],
                                "category_group": "high_risk" if mcc_val in high_risk_mccs else "general",
                                "is_high_risk": mcc_val in high_risk_mccs,
                            })
                if rows:
                    # Ensure core fallback MCCs are always included for deterministic synthetic seeding
                    seen = {r["mcc"] for r in rows}
                    for fb in FALLBACK_MCC_CODES:
                        if fb["mcc"] not in seen:
                            rows.append(dict(fb))
                    return raw_bytes, url, rows
        except Exception:
            pass

    rows = [dict(r) for r in FALLBACK_MCC_CODES]
    return json.dumps(rows, sort_keys=True).encode("utf-8"), "snapshot://iso18245_mcc", rows


def fetch_ofac_sdn_records(*, offline: bool = False, timeout_s: float = 10.0) -> tuple[bytes, str, list[dict[str, Any]]]:
    """Fetch U.S. Treasury OFAC SDN watchlist CSV (bounded sample for $0/mo Neon storage) or fallback."""
    if not offline:
        url = validate_allowlisted_url(OFAC_SDN_CSV_URL)
        try:
            with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
                resp = client.get(url)
                resp.raise_for_status()
                raw_bytes = resp.content
                text = raw_bytes.decode("utf-8", errors="replace")
                reader = csv.reader(io.StringIO(text))
                rows: list[dict[str, Any]] = []
                for idx, cols in enumerate(reader):
                    if idx >= 200:
                        break
                    if len(cols) < 4:
                        continue
                    uid, name, ent_type, program = cols[0].strip(), cols[1].strip(), cols[2].strip(), cols[3].strip()
                    if not uid or not name or uid == "-0-":
                        continue
                    norm_type = "entity" if ent_type in ("", "-0-") else ent_type
                    norm_prog = None if program in ("", "-0-") else program
                    rows.append({
                        "source": "OFAC_SDN",
                        "sdn_uid": uid[:64],
                        "entity_name": name[:256],
                        "entity_type": norm_type[:32],
                        "program": norm_prog,
                        "country_code": None,
                    })
                if rows:
                    return raw_bytes, url, rows
        except Exception:
            pass

    rows = [dict(r) for r in FALLBACK_OFAC_SDN]
    return json.dumps(rows, sort_keys=True).encode("utf-8"), "snapshot://ofac_sdn", rows


def _insert_ingestion_run(
    conn: psycopg.Connection,
    *,
    run_id: uuid.UUID,
    source_name: str,
    source_url: str,
    payload_sha256: str,
) -> None:
    conn.execute(
        """
        INSERT INTO fintech_core.ingestion_runs (run_id, source_name, source_url, payload_sha256, status)
        VALUES (%s, %s, %s, %s, 'started')
        """,
        (run_id, source_name, source_url, payload_sha256),
    )


def _update_ingestion_run(
    conn: psycopg.Connection,
    *,
    run_id: uuid.UUID,
    status: str,
    record_count: int | None = None,
    rejected_count: int | None = None,
    error_summary: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE fintech_core.ingestion_runs
           SET status = %s,
               record_count = COALESCE(%s, record_count),
               rejected_count = COALESCE(%s, rejected_count),
               error_summary = COALESCE(%s, error_summary),
               completed_at = CASE WHEN %s IN ('committed', 'failed') THEN now() ELSE completed_at END
         WHERE run_id = %s
        """,
        (status, record_count, rejected_count, error_summary, status, run_id),
    )


def run_reference_ingestion(
    conn: psycopg.Connection,
    *,
    offline: bool = True,
    as_of_date: date | None = None,
) -> dict[str, dict[str, Any]]:
    """Run Stages 1-4 for ISO 4217 currencies, ISO 18245 MCCs, Frankfurter FX, and OFAC SDN."""
    summary: dict[str, dict[str, Any]] = {}
    target_date = as_of_date or date.today()

    # Ensure ISO 4217 currencies exist first
    with conn.transaction():
        set_search_path(conn, local=True)
        for code, name, exp in ISO_4217_CURRENCIES:
            conn.execute(
                """
                INSERT INTO fintech_core.currencies (currency_code, currency_name, minor_unit_exponent)
                VALUES (%s, %s, %s)
                ON CONFLICT (currency_code) DO UPDATE
                    SET currency_name = EXCLUDED.currency_name,
                        minor_unit_exponent = EXCLUDED.minor_unit_exponent,
                        updated_at = now()
                """,
                (code, name, exp),
            )

    # 1. MCC Reference
    mcc_bytes, mcc_url, mcc_raw = fetch_mcc_records(offline=offline)
    mcc_run_id = uuid.uuid4()
    mcc_sha = _sha256_bytes(mcc_bytes)
    with conn.transaction():
        set_search_path(conn, local=True)
        _insert_ingestion_run(conn, run_id=mcc_run_id, source_name="iso_18245_mcc", source_url=mcc_url, payload_sha256=mcc_sha)
        mcc_stage_ids: list[int] = []
        for row in mcc_raw:
            stage_row = conn.execute(
                "INSERT INTO raw_staging.mcc_stage (run_id, raw_payload) VALUES (%s, %s::jsonb) RETURNING stage_id",
                (mcc_run_id, json.dumps(row)),
            ).fetchone()
            assert stage_row is not None
            mcc_stage_ids.append(stage_row[0])
        _update_ingestion_run(conn, run_id=mcc_run_id, status="staged")

        res = validate_and_sanitize_records(mcc_raw, StagedMcc, text_fields=("description", "category_group"))
        for bad_idx, (bad_row, reason) in zip(res.rejected_indices, res.rejected_records):
            redacted = _redact_payload_for_quarantine(bad_row)
            conn.execute(
                "UPDATE raw_staging.mcc_stage SET raw_payload = %s::jsonb, quarantined = true, reject_reason = %s WHERE stage_id = %s",
                (json.dumps(redacted, default=str), reason, mcc_stage_ids[bad_idx]),
            )
        _update_ingestion_run(conn, run_id=mcc_run_id, status="validated")

        for item in res.valid_records:
            conn.execute(
                """
                INSERT INTO fintech_core.mcc_reference (mcc, description, category_group, is_high_risk)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (mcc) DO UPDATE
                    SET description = EXCLUDED.description,
                        category_group = EXCLUDED.category_group,
                        is_high_risk = EXCLUDED.is_high_risk,
                        updated_at = now()
                """,
                (item["mcc"], item["description"], item["category_group"], item["is_high_risk"]),
            )
        _update_ingestion_run(
            conn,
            run_id=mcc_run_id,
            status="committed",
            record_count=len(res.valid_records),
            rejected_count=len(res.rejected_records),
        )
    summary["mcc"] = {"run_id": str(mcc_run_id), "sha256": mcc_sha, "committed": len(res.valid_records), "rejected": len(res.rejected_records)}

    # 2. Frankfurter ECB FX Rates
    fx_bytes, fx_url, fx_raw = fetch_frankfurter_fx_records(rate_date=target_date, offline=offline)
    fx_run_id = uuid.uuid4()
    fx_sha = _sha256_bytes(fx_bytes)
    with conn.transaction():
        set_search_path(conn, local=True)
        _insert_ingestion_run(conn, run_id=fx_run_id, source_name="frankfurter_ecb_fx", source_url=fx_url, payload_sha256=fx_sha)
        fx_stage_ids: list[int] = []
        for row in fx_raw:
            stage_row = conn.execute(
                "INSERT INTO raw_staging.fx_rates_stage (run_id, raw_payload) VALUES (%s, %s::jsonb) RETURNING stage_id",
                (fx_run_id, json.dumps(row)),
            ).fetchone()
            assert stage_row is not None
            fx_stage_ids.append(stage_row[0])
        _update_ingestion_run(conn, run_id=fx_run_id, status="staged")

        res_fx = validate_and_sanitize_records(fx_raw, StagedFxRate, text_fields=("source",))
        for bad_idx, (bad_row, reason) in zip(res_fx.rejected_indices, res_fx.rejected_records):
            redacted = _redact_payload_for_quarantine(bad_row)
            conn.execute(
                "UPDATE raw_staging.fx_rates_stage SET raw_payload = %s::jsonb, quarantined = true, reject_reason = %s WHERE stage_id = %s",
                (json.dumps(redacted, default=str), reason, fx_stage_ids[bad_idx]),
            )
        _update_ingestion_run(conn, run_id=fx_run_id, status="validated")

        for item in res_fx.valid_records:
            conn.execute(
                """
                INSERT INTO fintech_core.fx_rates_daily (base_currency, quote_currency, rate_date, mid_rate, source)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (base_currency, quote_currency, rate_date) DO UPDATE
                    SET mid_rate = EXCLUDED.mid_rate,
                        source = EXCLUDED.source,
                        loaded_at = now()
                """,
                (item["base_currency"], item["quote_currency"], item["rate_date"], item["mid_rate"], item["source"]),
            )
        _update_ingestion_run(
            conn,
            run_id=fx_run_id,
            status="committed",
            record_count=len(res_fx.valid_records),
            rejected_count=len(res_fx.rejected_records),
        )
    summary["fx"] = {"run_id": str(fx_run_id), "sha256": fx_sha, "committed": len(res_fx.valid_records), "rejected": len(res_fx.rejected_records)}

    # 3. OFAC SDN Watchlist
    sdn_bytes, sdn_url, sdn_raw = fetch_ofac_sdn_records(offline=offline)
    sdn_run_id = uuid.uuid4()
    sdn_sha = _sha256_bytes(sdn_bytes)
    with conn.transaction():
        set_search_path(conn, local=True)
        _insert_ingestion_run(conn, run_id=sdn_run_id, source_name="ofac_sdn", source_url=sdn_url, payload_sha256=sdn_sha)
        sdn_stage_ids: list[int] = []
        for row in sdn_raw:
            stage_row = conn.execute(
                "INSERT INTO raw_staging.sanctions_stage (run_id, raw_payload) VALUES (%s, %s::jsonb) RETURNING stage_id",
                (sdn_run_id, json.dumps(row)),
            ).fetchone()
            assert stage_row is not None
            sdn_stage_ids.append(stage_row[0])
        _update_ingestion_run(conn, run_id=sdn_run_id, status="staged")

        res_sdn = validate_and_sanitize_records(sdn_raw, StagedSanction, text_fields=("entity_name", "program"))
        for bad_idx, (bad_row, reason) in zip(res_sdn.rejected_indices, res_sdn.rejected_records):
            redacted = _redact_payload_for_quarantine(bad_row)
            conn.execute(
                "UPDATE raw_staging.sanctions_stage SET raw_payload = %s::jsonb, quarantined = true, reject_reason = %s WHERE stage_id = %s",
                (json.dumps(redacted, default=str), reason, sdn_stage_ids[bad_idx]),
            )
        _update_ingestion_run(conn, run_id=sdn_run_id, status="validated")

        for item in res_sdn.valid_records:
            wid = deterministic_uuid(f"sdn:{item['source']}:{item['sdn_uid']}")
            norm_name = " ".join(item["entity_name"].upper().split())
            conn.execute(
                """
                INSERT INTO fintech_core.sanctions_watchlist (
                    watchlist_id, source, sdn_uid, entity_name, entity_type, program, country_code, normalized_name
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (source, sdn_uid) DO UPDATE
                    SET entity_name = EXCLUDED.entity_name,
                        entity_type = EXCLUDED.entity_type,
                        program = EXCLUDED.program,
                        country_code = EXCLUDED.country_code,
                        normalized_name = EXCLUDED.normalized_name,
                        loaded_at = now()
                """,
                (
                    wid,
                    item["source"],
                    item["sdn_uid"],
                    item["entity_name"],
                    item["entity_type"],
                    item["program"],
                    item["country_code"],
                    norm_name,
                ),
            )
        _update_ingestion_run(
            conn,
            run_id=sdn_run_id,
            status="committed",
            record_count=len(res_sdn.valid_records),
            rejected_count=len(res_sdn.rejected_records),
        )
    summary["sanctions"] = {"run_id": str(sdn_run_id), "sha256": sdn_sha, "committed": len(res_sdn.valid_records), "rejected": len(res_sdn.rejected_records)}

    return summary


def _require_synthetic_environment() -> None:
    if os.getenv("APP_ENV", "development").strip().lower() not in {"development", "test", "preview", "staging"}:
        raise RuntimeError("Synthetic ingestion is disabled in this environment.")


def seed_synthetic_acquiring_ledger(
    conn: psycopg.Connection,
    *,
    tenant_id: uuid.UUID,
    as_of_date: date | None = None,
    seed: int = 20260401,
    extra_staging_merchants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Stage 2-4 synthetic PaySim/AMLSim-patterned acquiring + balanced double-entry ledger seeder.

    Creates 18 clean merchants (6 enterprise, 6 growth, 6 smb) so v_bi_exec_kpis (>=5 distinct
    merchants/bucket) populates cleanly, plus optional test staging records to exercise quarantine.
    Re-running with identical inputs produces zero duplicate ledger postings.
    """
    _require_synthetic_environment()
    rng = random.Random(seed)
    target_date = as_of_date or date.today()
    hmac_secret = b"synthetic-portfolio-hmac-key"

    tiers = ("enterprise", "growth", "smb")
    mccs = ("5411", "5812", "5999", "7372", "4829", "7995")
    countries = ("US", "GB", "DE", "SG", "JP")
    card_brands = ("visa", "mastercard", "amex")
    funding_types = ("credit", "debit", "prepaid")

    merchant_specs: list[dict[str, Any]] = []
    for tier_idx, tier in enumerate(tiers):
        for i in range(6):
            idx = tier_idx * 6 + i + 1
            merchant_specs.append({
                "merchant_code": f"MER-{tier[:3].upper()}-{idx:03d}",
                "legal_name": f"Aurora {tier.title()} Commerce #{idx:02d}",
                "mcc": mccs[(idx - 1) % len(mccs)],
                "merchant_tier": tier,
                "country_code": countries[(idx - 1) % len(countries)],
                "risk_tier": "high" if mccs[(idx - 1) % len(mccs)] in ("4829", "7995") else "low",
                "onboarding_status": "active",
            })

    if extra_staging_merchants:
        merchant_specs.extend(extra_staging_merchants)

    raw_bytes = json.dumps(merchant_specs, sort_keys=True, default=str).encode("utf-8")
    payload_sha = _sha256_bytes(raw_bytes)
    run_id = uuid.uuid4()

    with conn.transaction():
        set_search_path(conn, local=True)
        set_tenant_context(conn, tenant_id)
        _insert_ingestion_run(
            conn,
            run_id=run_id,
            source_name="synthetic_paysim_amlsim_ledger",
            source_url=f"synthetic://seed/{seed}",
            payload_sha256=payload_sha,
        )

        # Stage 2: quarantine raw records
        merchant_stage_ids: list[int] = []
        for spec in merchant_specs:
            stage_row = conn.execute(
                """
                INSERT INTO raw_staging.synthetic_events_stage (run_id, tenant_id, event_kind, raw_payload)
                VALUES (%s, %s, 'merchant', %s::jsonb)
                RETURNING stage_id
                """,
                (run_id, tenant_id, json.dumps(spec, default=str)),
            ).fetchone()
            assert stage_row is not None
            merchant_stage_ids.append(stage_row[0])
        _update_ingestion_run(conn, run_id=run_id, status="staged")

        # Stage 3: DLP + Formula Sanitization + Pydantic (quarantine & redact rejected rows in place)
        qres = validate_and_sanitize_records(
            merchant_specs,
            StagedMerchantEvent,
            text_fields=("legal_name", "merchant_code"),
        )
        for bad_idx, (bad_row, reason) in zip(qres.rejected_indices, qres.rejected_records):
            redacted = _redact_payload_for_quarantine(bad_row)
            conn.execute(
                """
                UPDATE raw_staging.synthetic_events_stage
                   SET raw_payload = %s::jsonb,
                       quarantined = true,
                       reject_reason = %s
                 WHERE stage_id = %s
                """,
                (json.dumps(redacted, default=str), reason, merchant_stage_ids[bad_idx]),
            )
        _update_ingestion_run(conn, run_id=run_id, status="validated")

        # Stage 4: Idempotent production promotion
        merchant_ids: list[tuple[uuid.UUID, dict[str, Any]]] = []
        for item in qres.valid_records:
            mid = deterministic_uuid(f"merchant:{tenant_id}:{item['merchant_code']}")
            conn.execute(
                """
                INSERT INTO fintech_core.merchants (
                    merchant_id, tenant_id, merchant_code, legal_name, mcc,
                    merchant_tier, country_code, risk_tier, onboarding_status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, merchant_code) DO UPDATE
                    SET legal_name = EXCLUDED.legal_name,
                        mcc = EXCLUDED.mcc,
                        merchant_tier = EXCLUDED.merchant_tier,
                        country_code = EXCLUDED.country_code,
                        risk_tier = EXCLUDED.risk_tier,
                        onboarding_status = EXCLUDED.onboarding_status
                """,
                (
                    mid,
                    tenant_id,
                    item["merchant_code"],
                    item["legal_name"],
                    item["mcc"],
                    item["merchant_tier"],
                    item["country_code"],
                    item["risk_tier"],
                    item["onboarding_status"],
                ),
            )
            merchant_ids.append((mid, item))

        # Platform accounts (USD & JPY)
        platform_accounts: dict[tuple[str, str], uuid.UUID] = {}
        platform_acct_rows: list[tuple[Any, ...]] = []
        for ccy in ("USD", "JPY"):
            for acct_type in ("platform_fee_revenue", "scheme_clearing", "fx_clearing"):
                aid = deterministic_uuid(f"acct:platform:{tenant_id}:{acct_type}:{ccy}")
                platform_acct_rows.append((aid, tenant_id, acct_type, ccy))
                platform_accounts[(acct_type, ccy)] = aid

        # Merchant accounts + synthetic vault token reference
        merchant_accounts: dict[tuple[uuid.UUID, str, str], uuid.UUID] = {}
        merchant_acct_rows: list[tuple[Any, ...]] = []
        for mid, _ in merchant_ids:
            for ccy in ("USD", "JPY"):
                for acct_type in ("merchant_payable", "merchant_reserve", "chargeback_receivable"):
                    aid = deterministic_uuid(f"acct:{tenant_id}:{mid}:{acct_type}:{ccy}")
                    merchant_acct_rows.append((aid, tenant_id, mid, acct_type, ccy))
                    merchant_accounts[(mid, acct_type, ccy)] = aid

        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO fintech_core.accounts (account_id, tenant_id, merchant_id, account_type, currency)
                VALUES (%s, %s, NULL, %s, %s)
                ON CONFLICT (account_id) DO NOTHING
                """,
                platform_acct_rows,
            )
            cur.executemany(
                """
                INSERT INTO fintech_core.accounts (account_id, tenant_id, merchant_id, account_type, currency)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, merchant_id, account_type, currency) DO NOTHING
                """,
                merchant_acct_rows,
            )

        vault_id = deterministic_uuid(f"vault:{tenant_id}:demo-card-1")
        pan_token_ref = f"tok_{tenant_id.hex}_0001"
        conn.execute(
            """
            INSERT INTO secure_vault.cardholder_pii (
                vault_id, tenant_id, pan_token_ref, card_last4, encrypted_cardholder_name
            )
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (pan_token_ref) DO NOTHING
            """,
            (vault_id, tenant_id, pan_token_ref, "4242", b"enc_demo_placeholder"),
        )

        # Build batched synthetic transactions, risk signals, disputes, double-entry postings & batches
        intent_rows: list[tuple[Any, ...]] = []
        txn_rows: list[tuple[Any, ...]] = []
        risk_rows: list[tuple[Any, ...]] = []
        dispute_rows: list[tuple[Any, ...]] = []
        entry_rows: list[tuple[Any, ...]] = []
        postings_by_entry: dict[uuid.UUID, list[tuple[Any, ...]]] = {}
        batch_rows: list[tuple[Any, ...]] = []

        for idx, (mid, spec) in enumerate(merchant_ids):
            # Primary USD transactions on target_date (all 18 merchants -> 6 per tier >= 5 for v_bi_exec_kpis)
            # Plus 2 merchants in JPY on target_date - 1 day (intentionally < 5 merchants for k-anonymity test)
            tx_configs = [("USD", target_date, 2)]
            if idx < 2:
                tx_configs.append(("JPY", target_date - timedelta(days=1), 1))

            usd_gross_sum = 0
            usd_fees_sum = 0

            for ccy, eff_date, count_per_merchant in tx_configs:
                for seq in range(count_per_merchant):
                    key_base = f"{tenant_id}:{spec['merchant_code']}:{ccy}:{eff_date.isoformat()}:{seq}"
                    intent_id = deterministic_uuid(f"intent:{key_base}")
                    txn_id = deterministic_uuid(f"txn:{key_base}")
                    entry_id = deterministic_uuid(f"entry:{key_base}")
                    idem_key = f"idem_settle_{key_base}"

                    if ccy == "USD":
                        if spec["mcc"] == "4829" and seq == 0:
                            gross_minor = decimal_to_minor_units(Decimal("9850.00"), "USD")
                            aml_flag = True
                            aml_typology = "structuring"
                            risk_score = 88
                        else:
                            dollars = Decimal(rng.randint(45, 450)) + Decimal("0.50")
                            gross_minor = decimal_to_minor_units(dollars, "USD")
                            aml_flag = idx % 7 == 0 and seq == 1
                            aml_typology = "velocity_burst" if aml_flag else "none"
                            risk_score = 76 if aml_flag else rng.randint(5, 35)
                    else:
                        gross_minor = decimal_to_minor_units(Decimal(rng.randint(3500, 25000)), "JPY")
                        aml_flag = False
                        aml_typology = "none"
                        risk_score = 15

                    interchange_minor = max(1, (gross_minor * 140) // 10000)
                    scheme_minor = max(1, (gross_minor * 20) // 10000)
                    markup_minor = max(1, (gross_minor * 45) // 10000)
                    total_fees = interchange_minor + scheme_minor + markup_minor
                    net_minor = gross_minor - total_fees
                    if ccy == "USD":
                        usd_gross_sum += gross_minor
                        usd_fees_sum += total_fees

                    auth_ts = datetime.combine(eff_date, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=9, minutes=idx * 3 + seq)
                    cap_ts = auth_ts + timedelta(minutes=2)
                    settle_ts = auth_ts + timedelta(hours=24)
                    cust_hash = hmac.new(hmac_secret, f"cust-{idx}-{seq}".encode(), hashlib.sha256).hexdigest()

                    intent_rows.append((
                        intent_id,
                        tenant_id,
                        mid,
                        cust_hash,
                        card_brands[(idx + seq) % len(card_brands)],
                        funding_types[(idx + seq) % len(funding_types)],
                        gross_minor,
                        ccy,
                        auth_ts,
                    ))
                    txn_rows.append((
                        txn_id,
                        tenant_id,
                        intent_id,
                        mid,
                        gross_minor,
                        ccy,
                        interchange_minor,
                        scheme_minor,
                        markup_minor,
                        ccy,
                        net_minor,
                        cap_ts,
                        settle_ts,
                        eff_date,
                    ))
                    risk_rows.append((
                        deterministic_uuid(f"signal:{key_base}"),
                        tenant_id,
                        intent_id,
                        risk_score,
                        spec["country_code"],
                        spec["country_code"],
                        12 if aml_flag else 1,
                        aml_flag,
                        aml_typology,
                        spec["mcc"] == "7995" and seq == 0,
                        auth_ts,
                    ))

                    if idx % 5 == 0 and seq == 0 and ccy == "USD":
                        dispute_rows.append((
                            deterministic_uuid(f"dispute:{key_base}"),
                            tenant_id,
                            txn_id,
                            mid,
                            "tc40_fraud_report" if idx % 10 == 0 else "tc15_dispute",
                            gross_minor,
                            ccy,
                            idx % 10 == 0,
                            settle_ts + timedelta(days=1),
                        ))

                    entry_rows.append((entry_id, tenant_id, idem_key, settle_ts))
                    postings_by_entry[entry_id] = [
                        (
                            tenant_id,
                            entry_id,
                            platform_accounts[("scheme_clearing", ccy)],
                            mid,
                            ccy,
                            -1,
                            gross_minor,
                            pan_token_ref,
                            settle_ts,
                        ),
                        (
                            tenant_id,
                            entry_id,
                            merchant_accounts[(mid, "merchant_payable", ccy)],
                            mid,
                            ccy,
                            1,
                            net_minor,
                            pan_token_ref,
                            settle_ts,
                        ),
                        (
                            tenant_id,
                            entry_id,
                            platform_accounts[("platform_fee_revenue", ccy)],
                            mid,
                            ccy,
                            1,
                            total_fees,
                            None,
                            settle_ts,
                        ),
                    ]

            reserve_hold_minor = (usd_gross_sum * 500) // 10000
            net_payout_minor = usd_gross_sum - usd_fees_sum - reserve_hold_minor
            batch_id = deterministic_uuid(f"batch:{tenant_id}:{spec['merchant_code']}:{target_date.isoformat()}")
            batch_rows.append((
                batch_id,
                tenant_id,
                mid,
                usd_gross_sum,
                usd_fees_sum,
                reserve_hold_minor,
                net_payout_minor,
                target_date,
                datetime.combine(target_date + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc),
            ))

        existing_entry_ids = {
            r[0]
            for r in conn.execute(
                "SELECT entry_id FROM fintech_core.ledger_entries WHERE tenant_id = %s",
                (tenant_id,),
            ).fetchall()
        }
        new_entry_rows = [row for row in entry_rows if row[0] not in existing_entry_ids]
        new_posting_rows = [prow for row in new_entry_rows for prow in postings_by_entry[row[0]]]

        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO fintech_core.payment_intents (
                    intent_id, tenant_id, merchant_id, customer_ref_hash, payment_method,
                    card_brand, funding_type, is_cnp, auth_amount_minor, currency,
                    auth_status, three_ds_status, authorized_at
                )
                VALUES (%s, %s, %s, %s, 'card', %s, %s, true, %s, %s, 'approved', 'authenticated', %s)
                ON CONFLICT (intent_id) DO NOTHING
                """,
                intent_rows,
            )
            cur.executemany(
                """
                INSERT INTO fintech_core.transactions (
                    txn_id, tenant_id, intent_id, merchant_id, txn_type, gross_amount_minor,
                    currency, interchange_fee_minor, scheme_fee_minor, acquirer_markup_minor,
                    settlement_currency, fx_rate_applied, net_settled_minor, status,
                    captured_at, settled_at, effective_date
                )
                VALUES (%s, %s, %s, %s, 'sale', %s, %s, %s, %s, %s, %s, 1.0, %s, 'settled', %s, %s, %s)
                ON CONFLICT (txn_id) DO NOTHING
                """,
                txn_rows,
            )
            cur.executemany(
                """
                INSERT INTO fintech_core.risk_signals (
                    signal_id, tenant_id, intent_id, risk_score, device_type, ip_country,
                    card_bin_country, velocity_1h_count, aml_alert_flag, aml_typology,
                    sanctions_match_flag, created_at
                )
                VALUES (%s, %s, %s, %s, 'desktop', %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (signal_id) DO NOTHING
                """,
                risk_rows,
            )
            if dispute_rows:
                cur.executemany(
                    """
                    INSERT INTO fintech_core.disputes_chargebacks (
                        dispute_id, tenant_id, txn_id, merchant_id, record_type, reason_code,
                        disputed_amount_minor, currency, status, ce3_eligible, opened_at
                    )
                    VALUES (%s, %s, %s, %s, %s, '10.4', %s, %s, 'open', %s, %s)
                    ON CONFLICT (dispute_id) DO NOTHING
                    """,
                    dispute_rows,
                )
            if new_entry_rows:
                cur.executemany(
                    """
                    INSERT INTO fintech_core.ledger_entries (entry_id, tenant_id, idempotency_key, entry_type, posted_at)
                    VALUES (%s, %s, %s, 'settlement', %s)
                    ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                    """,
                    new_entry_rows,
                )
                cur.executemany(
                    """
                    INSERT INTO fintech_core.ledger_postings (
                        tenant_id, entry_id, account_id, merchant_id, currency,
                        direction, amount_minor, pan_token_ref, posted_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    new_posting_rows,
                )
            cur.executemany(
                """
                INSERT INTO fintech_core.settlement_batches (
                    batch_id, tenant_id, merchant_id, payout_currency, gross_minor,
                    fees_minor, refunds_minor, chargebacks_minor, reserve_hold_minor,
                    net_payout_minor, payout_status, settlement_date, paid_at
                )
                VALUES (%s, %s, %s, 'USD', %s, %s, 0, 0, %s, %s, 'paid', %s, %s)
                ON CONFLICT (batch_id) DO NOTHING
                """,
                batch_rows,
            )

        new_ledger_entries = len(new_entry_rows)
        new_postings = len(new_posting_rows)

        _update_ingestion_run(
            conn,
            run_id=run_id,
            status="committed",
            record_count=len(qres.valid_records),
            rejected_count=len(qres.rejected_records),
        )

    return {
        "run_id": str(run_id),
        "payload_sha256": payload_sha,
        "merchants_committed": len(qres.valid_records),
        "merchants_rejected": len(qres.rejected_records),
        "new_ledger_entries": new_ledger_entries,
        "new_postings": new_postings,
    }


def seed_rich_bi_timeseries(
    conn: psycopg.Connection,
    *,
    tenant_id: uuid.UUID,
    days: int = 30,
    as_of_date: date | None = None,
    seed: int = 20260430,
) -> dict[str, Any]:
    """Seed 30 days of multi-currency (USD, EUR, GBP) acquiring & ledger time-series data.

    Preserves Phase 1 k-anonymity invariants: USD spans all 18 merchants (6/tier >= 5),
    while EUR and GBP stay strictly < 5 merchants per tier so executive KPI rollups
    remain USD-only while row-level BI views display rich multi-currency trends.
    """
    base_summary = seed_synthetic_acquiring_ledger(conn, tenant_id=tenant_id, as_of_date=as_of_date)
    rng = random.Random(seed)
    target_date = as_of_date or date.today()
    hmac_secret = b"synthetic-portfolio-hmac-key"
    card_brands = ("visa", "mastercard", "amex")
    funding_types = ("credit", "debit", "prepaid")
    pan_token_ref = f"tok_{tenant_id.hex}_0001"

    with conn.transaction():
        set_search_path(conn, local=True)
        set_tenant_context(conn, tenant_id)

        merchants = conn.execute(
            """
            SELECT merchant_id, merchant_code, mcc, merchant_tier, country_code
            FROM fintech_core.merchants
            WHERE tenant_id = %s
            ORDER BY merchant_code ASC
            """,
            (tenant_id,),
        ).fetchall()
        if not merchants:
            return {**base_summary, "rich_new_entries": 0}

        platform_accounts: dict[tuple[str, str], uuid.UUID] = {}
        platform_acct_rows: list[tuple[Any, ...]] = []
        merchant_accounts: dict[tuple[uuid.UUID, str, str], uuid.UUID] = {}
        merchant_acct_rows: list[tuple[Any, ...]] = []

        for ccy in ("USD", "EUR", "GBP"):
            for acct_type in ("platform_fee_revenue", "scheme_clearing", "fx_clearing"):
                aid = deterministic_uuid(f"acct:platform:{tenant_id}:{acct_type}:{ccy}")
                platform_acct_rows.append((aid, tenant_id, acct_type, ccy))
                platform_accounts[(acct_type, ccy)] = aid
            for mid, *_ in merchants:
                for acct_type in ("merchant_payable", "merchant_reserve", "chargeback_receivable"):
                    aid = deterministic_uuid(f"acct:{tenant_id}:{mid}:{acct_type}:{ccy}")
                    merchant_acct_rows.append((aid, tenant_id, mid, acct_type, ccy))
                    merchant_accounts[(mid, acct_type, ccy)] = aid

        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO fintech_core.accounts (account_id, tenant_id, merchant_id, account_type, currency)
                VALUES (%s, %s, NULL, %s, %s)
                ON CONFLICT (account_id) DO NOTHING
                """,
                platform_acct_rows,
            )
            cur.executemany(
                """
                INSERT INTO fintech_core.accounts (account_id, tenant_id, merchant_id, account_type, currency)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, merchant_id, account_type, currency) DO NOTHING
                """,
                merchant_acct_rows,
            )

        intent_rows: list[tuple[Any, ...]] = []
        txn_rows: list[tuple[Any, ...]] = []
        risk_rows: list[tuple[Any, ...]] = []
        entry_rows: list[tuple[Any, ...]] = []
        postings_by_entry: dict[uuid.UUID, list[tuple[Any, ...]]] = {}

        # Subset indices for EUR/GBP (<5 per tier: max 2 per tier)
        eur_merchants = {0, 1, 6, 7}
        gbp_merchants = {2, 3, 12, 13}

        for day_offset in range(1, days):
            eff_date = target_date - timedelta(days=day_offset)
            for idx, (mid, mcode, mcc, _tier, ctry) in enumerate(merchants):
                ccys = ["USD"]
                if idx in eur_merchants and day_offset % 2 == 0:
                    ccys.append("EUR")
                if idx in gbp_merchants and day_offset % 3 == 0:
                    ccys.append("GBP")

                for ccy in ccys:
                    key_base = f"rich:{tenant_id}:{mcode}:{ccy}:{eff_date.isoformat()}"
                    intent_id = deterministic_uuid(f"intent:{key_base}")
                    txn_id = deterministic_uuid(f"txn:{key_base}")
                    entry_id = deterministic_uuid(f"entry:{key_base}")
                    idem_key = f"idem_rich_{key_base}"

                    amount_dec = Decimal(rng.randint(85, 780)) + Decimal("0.25")
                    gross_minor = decimal_to_minor_units(amount_dec, ccy)
                    interchange_minor = max(1, (gross_minor * 140) // 10000)
                    scheme_minor = max(1, (gross_minor * 20) // 10000)
                    markup_minor = max(1, (gross_minor * 45) // 10000)
                    total_fees = interchange_minor + scheme_minor + markup_minor
                    net_minor = gross_minor - total_fees

                    auth_ts = datetime.combine(eff_date, datetime.min.time(), tzinfo=timezone.utc) + timedelta(
                        hours=10, minutes=(idx * 7) % 55
                    )
                    cap_ts = auth_ts + timedelta(minutes=2)
                    settle_ts = auth_ts + timedelta(hours=12)
                    cust_hash = hmac.new(hmac_secret, f"rich-{idx}-{day_offset}".encode(), hashlib.sha256).hexdigest()

                    is_declined = (day_offset + idx) % 13 == 0
                    auth_status = "declined" if is_declined else "approved"
                    decline_reason = "do_not_honor" if is_declined else None
                    three_ds = "failed" if is_declined else "authenticated"

                    intent_rows.append((
                        intent_id,
                        tenant_id,
                        mid,
                        cust_hash,
                        card_brands[(idx + day_offset) % len(card_brands)],
                        funding_types[(idx + day_offset) % len(funding_types)],
                        gross_minor,
                        ccy,
                        auth_status,
                        decline_reason,
                        three_ds,
                        auth_ts,
                    ))

                    if not is_declined:
                        txn_rows.append((
                            txn_id,
                            tenant_id,
                            intent_id,
                            mid,
                            gross_minor,
                            ccy,
                            interchange_minor,
                            scheme_minor,
                            markup_minor,
                            ccy,
                            net_minor,
                            cap_ts,
                            settle_ts,
                            eff_date,
                        ))
                        entry_rows.append((entry_id, tenant_id, idem_key, settle_ts))
                        postings_by_entry[entry_id] = [
                            (tenant_id, entry_id, platform_accounts[("scheme_clearing", ccy)], mid, ccy, -1, gross_minor, pan_token_ref, settle_ts),
                            (tenant_id, entry_id, merchant_accounts[(mid, "merchant_payable", ccy)], mid, ccy, 1, net_minor, pan_token_ref, settle_ts),
                            (tenant_id, entry_id, platform_accounts[("platform_fee_revenue", ccy)], mid, ccy, 1, total_fees, None, settle_ts),
                        ]

                    aml_flag = mcc in ("4829", "7995") and day_offset % 9 == 0
                    ip_ctry = "NG" if aml_flag else ctry
                    risk_rows.append((
                        deterministic_uuid(f"signal:{key_base}"),
                        tenant_id,
                        intent_id,
                        82 if aml_flag else rng.randint(8, 38),
                        ip_ctry,
                        ctry,
                        7 if aml_flag else 1,
                        aml_flag,
                        "velocity_burst" if aml_flag else "none",
                        False,
                        auth_ts,
                    ))

        existing_entry_ids = {
            r[0]
            for r in conn.execute(
                "SELECT entry_id FROM fintech_core.ledger_entries WHERE tenant_id = %s",
                (tenant_id,),
            ).fetchall()
        }
        new_entry_rows = [row for row in entry_rows if row[0] not in existing_entry_ids]
        new_posting_rows = [prow for row in new_entry_rows for prow in postings_by_entry[row[0]]]

        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO fintech_core.payment_intents (
                    intent_id, tenant_id, merchant_id, customer_ref_hash, payment_method,
                    card_brand, funding_type, is_cnp, auth_amount_minor, currency,
                    auth_status, decline_reason_code, three_ds_status, authorized_at
                )
                VALUES (%s, %s, %s, %s, 'card', %s, %s, true, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (intent_id) DO NOTHING
                """,
                intent_rows,
            )
            cur.executemany(
                """
                INSERT INTO fintech_core.transactions (
                    txn_id, tenant_id, intent_id, merchant_id, txn_type, gross_amount_minor,
                    currency, interchange_fee_minor, scheme_fee_minor, acquirer_markup_minor,
                    settlement_currency, fx_rate_applied, net_settled_minor, status,
                    captured_at, settled_at, effective_date
                )
                VALUES (%s, %s, %s, %s, 'sale', %s, %s, %s, %s, %s, %s, 1.0, %s, 'settled', %s, %s, %s)
                ON CONFLICT (txn_id) DO NOTHING
                """,
                txn_rows,
            )
            cur.executemany(
                """
                INSERT INTO fintech_core.risk_signals (
                    signal_id, tenant_id, intent_id, risk_score, device_type, ip_country,
                    card_bin_country, velocity_1h_count, aml_alert_flag, aml_typology,
                    sanctions_match_flag, created_at
                )
                VALUES (%s, %s, %s, %s, 'desktop', %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (signal_id) DO NOTHING
                """,
                risk_rows,
            )
            if new_entry_rows:
                cur.executemany(
                    """
                    INSERT INTO fintech_core.ledger_entries (entry_id, tenant_id, idempotency_key, entry_type, posted_at)
                    VALUES (%s, %s, %s, 'settlement', %s)
                    ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                    """,
                    new_entry_rows,
                )
                cur.executemany(
                    """
                    INSERT INTO fintech_core.ledger_postings (
                        tenant_id, entry_id, account_id, merchant_id, currency,
                        direction, amount_minor, pan_token_ref, posted_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    new_posting_rows,
                )

    return {
        **base_summary,
        "rich_days": days,
        "rich_intents_processed": len(intent_rows),
        "rich_new_entries": len(new_entry_rows),
    }


def run_verified_ingestion_pipeline(
    *,
    tenant_id: uuid.UUID | None = None,
    offline: bool | None = None,
    rich_trends: bool = False,
) -> dict[str, Any]:
    """Execute the full Phase 1 reference + synthetic double-entry quarantine ingestion."""
    _require_synthetic_environment()
    resolved_tenant = tenant_id or uuid.UUID(
        os.getenv("DEFAULT_TENANT_ID", "11111111-1111-4111-8111-111111111111")
    )
    if offline is None:
        offline = os.getenv("INGESTION_OFFLINE_FALLBACK", "true").lower() in ("1", "true", "yes")

    with connect_direct() as conn:
        ref_summary = run_reference_ingestion(conn, offline=offline)
        ledger_summary = (
            seed_rich_bi_timeseries(conn, tenant_id=resolved_tenant)
            if rich_trends
            else seed_synthetic_acquiring_ledger(conn, tenant_id=resolved_tenant)
        )

    return {"reference": ref_summary, "ledger": ledger_summary}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Verified external & synthetic fintech ingestion CLI.")
    parser.add_argument("--rich-trends", action="store_true", help="Seed 30-day USD/EUR/GBP trend dataset.")
    args = parser.parse_args(argv)
    result = run_verified_ingestion_pipeline(rich_trends=args.rich_trends)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
