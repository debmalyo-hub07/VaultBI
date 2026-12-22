"""Level-2 Zero-LLM-Math formatter, Vega-Lite builder and audit receipt."""

from __future__ import annotations

import csv
import datetime
import decimal
import hashlib
import io
import re
import uuid
from dataclasses import dataclass
from typing import Any

from app.db.connection import actor_transaction
from app.security.dlp import sanitize_formula_string, scan_and_redact


@dataclass(frozen=True)
class QueryResultSnapshot:
    csv_bytes: bytes
    sha256: str


def build_query_result_snapshot(
    columns: list[str], rows: list[tuple[Any, ...]],
) -> QueryResultSnapshot | None:
    """Serialize a bounded, redacted export while the original rows are available."""
    output = io.StringIO()
    writer = csv.writer(output)
    def safe_field(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, (int, decimal.Decimal)):
            return str(value)
        return sanitize_formula_string(scan_and_redact(str(value), redact_emails=True).redacted_text)

    writer.writerow([safe_field(column) for column in columns])
    for row in rows:
        writer.writerow([safe_field(value) for value in row])
        if output.tell() > 2_000_000:
            return None
    csv_bytes = output.getvalue().encode("utf-8")
    if len(csv_bytes) > 2_000_000:
        return None
    return QueryResultSnapshot(csv_bytes, hashlib.sha256(csv_bytes).hexdigest())

_CURRENCY_EXPONENTS: dict[str, int] = {
    "JPY": 0,
    "KRW": 0,
    "VND": 0,
    "CLP": 0,
    "KWD": 3,
    "BHD": 3,
    "OMR": 3,
    "JOD": 3,
    "TND": 3,
}

_DATE_COL_HINTS = ("kpi_date", "settlement_date", "effective_date", "posted_at", "authorized_at", "paid_at")
_DIMENSION_COL_HINTS = (
    "currency",
    "payout_currency",
    "card_brand",
    "payment_method",
    "merchant_code",
    "legal_name",
    "reason_code",
    "merchant_tier",
    "aml_typology",
    "record_type",
    "status",
    "mcc_category_group",
)
_COUNT_COL_HINTS = (
    "count",
    "txns",
    "total_auths",
    "approved_auths",
    "distinct_merchants",
    "settled_txn_count",
    "dispute_count",
    "signal_count",
    "sanctions_hits",
)


@dataclass(frozen=True)
class ZeroLlmMathResult:
    """Deterministic Python-calculated KPI summary + JSON-safe preview rows."""

    row_count: int
    columns: tuple[str, ...]
    preview_rows: list[dict[str, Any]]
    currency_totals: dict[str, dict[str, str]]
    kpi_cards: list[dict[str, str]]
    metrics_payload: dict[str, Any]
    fallback_summary: str


def _json_safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return str(value)


def _format_major(minor_sum: int, exponent: int) -> str:
    scale = decimal.Decimal(10) ** exponent
    major = (decimal.Decimal(minor_sum) / scale).quantize(
        decimal.Decimal(1) / scale if exponent > 0 else decimal.Decimal("1")
    )
    return f"{major:,.{exponent}f}"


def compute_deterministic_metrics(
    columns: list[str],
    raw_rows: list[tuple[Any, ...]],
    *,
    preview_limit: int = 50,
) -> ZeroLlmMathResult:
    """Aggregate monetary totals strictly in Decimal minor units per currency."""
    cols = list(columns)
    dict_rows: list[dict[str, Any]] = []
    for row in raw_rows:
        item = {col: _json_safe_value(val) for col, val in zip(cols, row, strict=False)}
        dict_rows.append(item)

    currency_col = "currency" if "currency" in cols else ("payout_currency" if "payout_currency" in cols else None)
    minor_cols = [c for c in cols if c.endswith("_minor")]
    usd_cols = [c for c in cols if c.endswith("_usd")]
    count_cols = [c for c in cols if any(c == h or c.endswith(f"_{h}") for h in _COUNT_COL_HINTS)]

    currency_minor_sums: dict[str, dict[str, int]] = {}
    currency_exponents: dict[str, int] = {}
    usd_totals: dict[str, decimal.Decimal] = {}
    count_totals: dict[str, int] = {}

    for row_tuple in raw_rows:
        row_map = dict(zip(cols, row_tuple, strict=False))
        ccy = str(row_map.get(currency_col) or "MULTI").upper() if currency_col else "MULTI"
        if "minor_unit_exponent" in row_map and row_map["minor_unit_exponent"] is not None:
            exp = int(row_map["minor_unit_exponent"])
        else:
            exp = _CURRENCY_EXPONENTS.get(ccy, 2)
        currency_exponents[ccy] = exp
        bucket = currency_minor_sums.setdefault(ccy, {})

        for c in minor_cols:
            val = row_map.get(c)
            if val is not None:
                bucket[c] = bucket.get(c, 0) + int(decimal.Decimal(str(val)))

        for c in usd_cols:
            val = row_map.get(c)
            if val is not None:
                usd_totals[c] = usd_totals.get(c, decimal.Decimal(0)) + decimal.Decimal(str(val))

        for c in count_cols:
            val = row_map.get(c)
            if val is not None and not isinstance(val, bool):
                if c != "distinct_merchants" or len(raw_rows) == 1:
                    count_totals[c] = count_totals.get(c, 0) + int(decimal.Decimal(str(val)))

    currency_totals: dict[str, dict[str, str]] = {}
    for ccy, sums in currency_minor_sums.items():
        if not sums:
            continue
        exp = currency_exponents.get(ccy, 2)
        formatted: dict[str, str] = {}
        for col_name, minor_val in sums.items():
            major_key = re.sub(r"_minor$", "_major", col_name)
            formatted[col_name] = str(minor_val)
            formatted[major_key] = _format_major(minor_val, exp)
        currency_totals[ccy] = formatted

    kpi_cards: list[dict[str, str]] = [{"label": "Rows Returned", "value": f"{len(raw_rows):,}"}]
    for col_name, total_usd in usd_totals.items():
        if total_usd != 0 or raw_rows:
            kpi_cards.append(
                {
                    "label": col_name.replace("_", " ").title(),
                    "value": f"${total_usd.quantize(decimal.Decimal('0.01')):,.2f}",
                }
            )

    if len(currency_totals) == 1:
        ccy, c_data = next(iter(currency_totals.items()))
        for col_name in [c for c in minor_cols if c in c_data][:2]:
            major_key = re.sub(r"_minor$", "_major", col_name)
            prefix = "" if ccy == "MULTI" else f"{ccy} "
            kpi_cards.append(
                {
                    "label": col_name.replace("_minor", "").replace("_", " ").title(),
                    "value": f"{prefix}{c_data[major_key]}",
                }
            )
    elif len(currency_totals) > 1 and minor_cols:
        primary_col = minor_cols[0]
        major_key = re.sub(r"_minor$", "_major", primary_col)
        parts = [f"{ccy} {vals.get(major_key, 'N/A')}" for ccy, vals in currency_totals.items()]
        kpi_cards.append(
            {
                "label": primary_col.replace("_minor", "").replace("_", " ").title() + " (By Currency)",
                "value": " | ".join(parts),
            }
        )

    # A percentage cannot be added across merchants, dates or currencies.
    if len(dict_rows) == 1 and "growth_pct" in cols:
        growth = dict_rows[0]["growth_pct"]
        value = "Unavailable" if growth is None else f"{decimal.Decimal(str(growth)):,.2f}%"
        kpi_cards.append({"label": "Growth", "value": value})

    for col_name in list(count_totals)[:2]:
        kpi_cards.append(
            {"label": col_name.replace("_", " ").title(), "value": f"{count_totals[col_name]:,}"}
        )

    metrics_payload: dict[str, Any] = {
        "row_count": len(raw_rows),
        "currency_totals": currency_totals,
        "usd_totals": {k: str(v.quantize(decimal.Decimal("0.01"))) for k, v in usd_totals.items()},
        "count_totals": count_totals,
    }

    summary_parts = [f"Returned {len(raw_rows):,} row(s)."]
    if kpi_cards[1:]:
        summary_parts.append(" ".join(f"{c['label']}: {c['value']}." for c in kpi_cards[1:4]))

    return ZeroLlmMathResult(
        row_count=len(raw_rows),
        columns=tuple(cols),
        preview_rows=dict_rows[:preview_limit],
        currency_totals=currency_totals,
        kpi_cards=kpi_cards[:5],
        metrics_payload=metrics_payload,
        fallback_summary=" ".join(summary_parts),
    )


def build_inline_vega_lite_spec(
    columns: list[str],
    raw_rows: list[tuple[Any, ...]],
    *,
    title: str,
    preferred_chart_type: str = "auto",
    preview_limit: int = 50,
) -> dict[str, Any] | None:
    """Build an inline-data Vega-Lite v5 spec without external URL fetches."""
    if not raw_rows or preferred_chart_type in ("kpi", "table"):
        return None

    # Find temporal or categorical x column and first numeric y column
    x_date = next((c for c in columns if c in _DATE_COL_HINTS), None)
    x_dim = next((c for c in columns if c in _DIMENSION_COL_HINTS), None)

    numeric_cols = [
        c
        for i, c in enumerate(columns)
        if c not in ("minor_unit_exponent", "mcc")
        and any(isinstance(row[i], (int, float, decimal.Decimal)) and not isinstance(row[i], bool)
                for row in raw_rows[:preview_limit])
    ]
    if not numeric_cols:
        return None

    y_col = next(
        (c for c in numeric_cols if c.endswith("_usd") or c.endswith("_pct") or c.endswith("_minor")),
        numeric_cols[0],
    )

    if preferred_chart_type == "line" or (preferred_chart_type == "auto" and x_date is not None and len(raw_rows) > 1):
        x_col = x_date or x_dim
        if x_col is None:
            return None
        x_type = "temporal" if x_col == x_date else "nominal"
        mark = "line"
    else:
        x_col = x_dim or x_date
        if x_col is None or len(raw_rows) < 2:
            return None
        x_type = "nominal"
        mark = "bar"

    values: list[dict[str, Any]] = []
    for row in raw_rows[:preview_limit]:
        rmap = dict(zip(columns, row, strict=False))
        y_raw = rmap.get(y_col)
        y_val: float | int | None = None
        if y_raw is not None:
            if y_col.endswith("_minor"):
                exponent = rmap.get("minor_unit_exponent")
                currency = str(rmap.get("currency") or rmap.get("payout_currency") or "").upper()
                exp = int(exponent) if exponent is not None else _CURRENCY_EXPONENTS.get(currency, 2)
                y_val = float(decimal.Decimal(str(y_raw)) / (decimal.Decimal(10) ** exp))
            else:
                y_val = float(y_raw)
        row_out = {x_col: _json_safe_value(rmap.get(x_col)), y_col: y_val}
        if "currency" in rmap and "currency" != x_col:
            row_out["currency"] = _json_safe_value(rmap.get("currency"))
        if "merchant_tier" in rmap and x_date:
            row_out["merchant_tier"] = rmap["merchant_tier"]
        values.append(row_out)

    y_title = re.sub(r"_minor$", "", y_col).replace("_", " ").title()
    encoding: dict[str, Any] = {
        "x": {"field": x_col, "type": x_type, "title": x_col.replace("_", " ").title()},
        "y": {"field": y_col, "type": "quantitative", "title": y_title},
    }
    if "currency" in columns and "currency" != x_col:
        encoding["color"] = {"field": "currency", "type": "nominal"}
    if "merchant_tier" in columns and x_date:
        encoding["detail"] = {"field": "merchant_tier", "type": "nominal"}

    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "title": title[:80],
        "data": {"values": values},
        "mark": {"type": mark, "tooltip": True},
        "encoding": encoding,
        "width": "container",
        "height": 240,
    }


_DOMAIN_LABELS: dict[str, str] = {
    "bi_views.v_bi_txn_summary": "Transactions & Settlements",
    "bi_views.v_bi_ledger_postings": "Double-Entry Ledger",
    "bi_views.v_bi_settlement_batches": "Merchant Payout Batches",
    "bi_views.v_bi_vamp_disputes": "Disputes & Chargebacks",
    "bi_views.v_bi_compliance_risk": "Compliance & Risk Signals",
    "bi_views.v_bi_exec_kpis": "Executive KPI Cohorts",
}


def query_source_labels(referenced_views: tuple[str, ...]) -> list[str]:
    return list(dict.fromkeys(_DOMAIN_LABELS.get(view, "Financial dataset") for view in referenced_views))


def explain_sql_plain_english(
    *,
    referenced_views: tuple[str, ...],
    limit_applied: int,
    row_count: int,
) -> str:
    """Create a business-friendly provenance summary without leaking schema/table names."""
    domains_label = ", ".join(query_source_labels(referenced_views))
    return (
        f"Read-only analysis completed across [{domains_label}] with tenant isolation "
        f"enforced, a bounded date window, and a {limit_applied}-row ceiling ({row_count} row(s) returned)."
    )


def write_query_audit_log(
    conn: Any,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    user_role: str,
    question_redacted: str,
    sql_hash_sha256: str,
    executed_sql: str,
    row_count: int | None,
    db_execution_ms: float | None,
    gate_decision: str,
    block_reason: str | None = None,
    snapshot: QueryResultSnapshot | None = None,
) -> uuid.UUID:
    """Write immutable provenance row into fintech_core.bi_query_audit_log under tenant RLS."""
    audit_id = uuid.uuid4()
    with actor_transaction(conn, tenant_id, user_id, user_role):
        conn.execute(
            """
            INSERT INTO fintech_core.bi_query_audit_log (
                audit_id, tenant_id, user_id, user_role, question_redacted,
                sql_hash_sha256, executed_sql, row_count, db_execution_ms,
                gate_decision, block_reason, result_csv, result_sha256
            )
            VALUES (
                %s::uuid, %s::uuid, %s::uuid, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s
            )
            """,
            (
                str(audit_id),
                str(tenant_id),
                str(user_id),
                user_role,
                question_redacted,
                sql_hash_sha256,
                executed_sql,
                row_count,
                round(db_execution_ms, 2) if db_execution_ms is not None else None,
                gate_decision,
                block_reason,
                snapshot.csv_bytes if snapshot else None,
                snapshot.sha256 if snapshot else None,
            ),
        )
    return audit_id
