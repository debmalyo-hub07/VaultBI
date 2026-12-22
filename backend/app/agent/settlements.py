"""Resolve standard calendar-based settled volume requests before SQL validation."""

import re
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from app.agent.llm_router import SqlGenerationDecision
from app.auth.rbac import AppRole


_METRIC = "Settled payment volume"
_WINDOW = re.compile(
    r"\b(?:(?:last|past|previous) (?P<days>[0-9]{1,4})\s*(?:calendar )?d(?:ays?)?"
    r"(?: (?P<ending>including today|excluding today|through yesterday))?"
    r"|(?P<single>today|yesterday)"
    r"|(?P<which>this|current|previous|last) (?:calendar )?(?P<unit>week|month|quarter|year)"
    r"|(?:from |between )?(?P<start>\d{4}-\d{2}-\d{2}) (?:to|through|and) (?P<end>\d{4}-\d{2}-\d{2}))\b"
)
_LEADING_END = re.compile(
    r"\b(through yesterday|excluding today|including today) (?:for |over )?(?:the )?"
    r"((?:last|past|previous) [0-9]{1,4}\s*(?:calendar )?d(?:ays?)?)\b"
)
_COMPARE = re.compile(r"\b(?:vs|versus|compared (?:to|with)|against) (?:the )?(?:previous|prior) period\b")
_RANK = re.compile(r"\btop ([1-9]\d{0,3}) (merchants|merchant tiers) by\b")


@dataclass(frozen=True)
class _Bounds:
    start: str
    end: str
    previous_start: str
    max_days: int
    label: str


def _bounds(window: re.Match[str]) -> _Bounds:
    """Use the database reporting clock. Both endpoints are inclusive."""
    if window["start"]:
        first, last = date.fromisoformat(window["start"]), date.fromisoformat(window["end"])
        days = (last - first).days + 1
        start = f"DATE '{first}'"
        return _Bounds(start, f"DATE '{last}'", f"{start} - {days}", days, f"{first} through {last}")
    if unit := window["unit"]:
        boundary = f"date_trunc('{unit}', CURRENT_DATE)::date"
        span = {"week": "7 days", "month": "1 month", "quarter": "3 months", "year": "1 year"}[unit]
        maximum = {"week": 7, "month": 31, "quarter": 92, "year": 366}[unit]
        if window["which"] in ("this", "current"):
            return _Bounds(boundary, "CURRENT_DATE", f"{boundary} - (CURRENT_DATE - {boundary} + 1)",
                           maximum, f"Current {unit} through today")
        start = f"({boundary} - INTERVAL '{span}')::date"
        return _Bounds(start, f"{boundary} - 1", f"({start} - INTERVAL '{span}')::date",
                       maximum, f"Previous calendar {unit}")
    days = int(window["days"] or 1)
    offset = int(window["single"] == "yesterday" or window["ending"] in ("excluding today", "through yesterday"))
    ending = "through yesterday" if offset else "including today"
    return _Bounds(f"CURRENT_DATE - {days - 1 + offset}", f"CURRENT_DATE - {offset}",
                   f"CURRENT_DATE - {2 * days - 1 + offset}", days,
                   window["single"] or f"Last {days} calendar days {ending}")


_VOLUME = re.compile(
    r"\b(?:settled (?:gross )?(?:payment )?volume|settled gpv|gpv|gross payment volume|"
    r"how much (?:did we settle|was settled))\b"
)
_FOLLOW_UP = re.compile(r"\b(?:same metric(?: and currency)?|same currency|what about|how about|that|it)\b")
_DAILY = re.compile(r"\b(?:daily|each day|by day|per day|day by day|line chart|trend|break down by day)\b")
_DATE_ALIAS_REQUEST = re.compile(
    r"\b(?:should|can|may) (?:we|i) use kpi_date"
    r"(?: as (?:the )?(?:reporting )?date(?: column)?| instead of effective_date)?"
    r"(?: for (?:the )?daily (?:totals|chart))?\?$"
)
_CURRENCY = re.compile(r"\b(?:usd|eur|gbp|jpy|kwd|inr|cad|aud|chf|sgd|hkd|cny|krw|bhd|omr|jod|tnd|vnd|clp)\b")
# Anything left (such as a merchant, comparison or extra metric) needs the full planner.
_FILLER = re.compile(
    r"\b(?:show|give|me|please|calculate|report|plot|chart|use|the|a|for|over|in|as|of|during|"
    r"totals?|what is|what was|using settlement reporting dates|minor units|settlement dates?|"
    r"with|and|columns|effective_date|currency|gpv_minor|by currency)\b"
)


def _clarify(plan: SqlGenerationDecision, question: str, choices: tuple[str, ...]) -> SqlGenerationDecision:
    return replace(plan, status="clarify", sql="", clarification_question=question, clarification_chips=choices)


def executive_daily_follow_up(
    question: str, context: dict[str, Any], role: AppRole, max_rows: int,
) -> SqlGenerationDecision | None:
    """Resolve explicit reuse of one unfiltered executive metric without a model round trip."""
    if (role != "executive_viewer" or context.get("role") != role or context.get("version") != 1
            or context.get("metric") != _METRIC or context.get("sources") != ["bi_views.v_bi_exec_kpis"]
            or context.get("filters") != {} or not isinstance(context.get("currency"), str)
            or not _CURRENCY.fullmatch(context["currency"].lower())):
        return None
    text = " ".join(re.sub(r"[,.?!()]", " ", question.lower()).split())
    if (not re.search(r"\bsame metric and currency\b", text) or not _DAILY.search(text)
            or _VOLUME.search(text) or _CURRENCY.search(text) or _COMPARE.search(text) or _RANK.search(text)):
        return None
    # The shared parser must consume the entire request and generate the SQL.
    # Empty SQL indicates an unsupported request and must never reach execution.
    seed = SqlGenerationDecision(
        status="sql", sql="", clarification_question="", clarification_chips=(), reason="",
        target_view="", metric_focus="", date_window_label="", preferred_chart_type="auto",
        provider="local", model="settlement-calendar",
    )
    result = resolve_settlements(seed, question, context, role, max_rows)
    return result if result.sql or result.status == "clarify" else None


def resolve_settlements(
    plan: SqlGenerationDecision, question: str, context: dict[str, Any], role: AppRole, max_rows: int,
) -> SqlGenerationDecision:
    """Use a fixed query only for an unambiguous, unfiltered settlement request."""
    # Only resolve the known executive reporting-date alias. Never execute
    # provider text or infer a new metric, currency or source from a clarification.
    alias_question = plan.status == "clarify"
    if alias_question:
        prompt = " ".join(plan.clarification_question.lower().replace("`", "").split())
        if (role != "executive_viewer" or plan.sql or plan.filters
                or plan.target_view not in ("", "bi_views.v_bi_exec_kpis")
                or not re.search(r"\beffective_date\b", prompt)
                or not _DATE_ALIAS_REQUEST.search(prompt)
                or prompt.count("?") != 1):
            return plan
    elif plan.status != "sql":
        return plan
    text = " ".join(re.sub(r"[,.?!()]", " ", question.lower()).split())
    text = _LEADING_END.sub(r"\2 \1", text)
    text = re.sub(r"\bbreak (it|that) down by day\b", r"\1 by day", text)
    metric_text = " ".join(_CURRENCY.sub("", text).split())
    if _VOLUME.search(metric_text) and re.search(r"\b(?:fiscal|financial) (?:year|quarter)\b", text):
        return _clarify(plan, "What are the fiscal start and end dates? Use YYYY-MM-DD through YYYY-MM-DD.",
                        ("Previous calendar quarter", "Previous calendar year"))
    windows = list(_WINDOW.finditer(text))
    if ("including today" in text and ("excluding today" in text or "through yesterday" in text)
            and (_VOLUME.search(metric_text) or _FOLLOW_UP.search(text))):
        return _clarify(plan, "When should the reporting period end?", ("Include today", "Through yesterday"))
    if len(windows) != 1:
        return plan
    window = windows[0]
    rest = _WINDOW.sub(" ", text)
    ranking = _RANK.search(rest)
    if ranking:
        rest = _RANK.sub(" ", rest, count=1)
    compare = bool(_COMPARE.search(rest))
    if compare:
        rest = _COMPARE.sub(" ", rest).removeprefix("compare ")
    currencies = set(_CURRENCY.findall(rest))
    rest = " ".join(_CURRENCY.sub(" ", rest).split())
    if len(currencies) > 1:
        rest = re.sub(r"\bsettled (?:and )+", "settled ", rest.removeprefix("compare "))
    direct = _VOLUME.search(rest)
    follow_up = _FOLLOW_UP.search(rest)
    daily = bool(_DAILY.search(rest))
    if alias_question and (
        not daily or direct or currencies or compare or ranking
        or not re.search(r"\bsame metric and currency\b", rest)
        or not re.search(r"\beffective_date\b", rest)
        or not isinstance(context.get("currency"), str) or not context["currency"]
        or (plan.currency and plan.currency.upper() != context["currency"].upper())
    ):
        return plan
    for pattern in (_VOLUME, _FOLLOW_UP, _DAILY):
        rest = pattern.sub(" ", rest)
    if _FILLER.sub("", rest).strip():
        return plan

    executive = role == "executive_viewer"
    view = "bi_views.v_bi_exec_kpis" if executive else "bi_views.v_bi_txn_summary"
    if ranking:
        if not direct or compare or daily:
            return plan
        if executive and ranking[2] == "merchants":
            return replace(plan, status="out_of_scope", sql="")
        if len(currencies) != 1:
            return _clarify(plan, "Which single currency should I rank by?", ("USD", "EUR", "GBP"))
        if int(ranking[1]) > max_rows:
            return _clarify(plan, "How many results should I include within the row limit?", ("Top 5", "Top 10"))
    if not direct:
        if not follow_up and not daily and not context:
            return plan
        if not context:
            return _clarify(plan, "Which metric and currency should I use?", ("Settled USD volume", "Settled EUR volume"))
        if context.get("metric") != _METRIC or context.get("sources") != [view] or context.get("filters"):
            return plan
        if not currencies:
            if context.get("currency"):
                currencies.add(context["currency"].lower())
            elif "same currency" in text or "same metric and currency" in text:
                return _clarify(plan, "Which currency should I use?", ("USD", "EUR", "GBP"))

    if compare and daily:
        return plan
    try:
        bounds = _bounds(window)
    except ValueError:
        bounds = None
    if bounds is None or bounds.max_days < 1:
        return _clarify(plan, "Which valid start and end dates should I use?", ("Last 7 days", "Last 30 days"))
    if (bounds.max_days if daily else 1) * max(1, len(currencies)) > max_rows:
        return _clarify(plan, "Choose a reporting period within the row limit.", ("Last 7 days", "Last 30 days"))
    if daily and not currencies:
        return _clarify(plan, "Which currency should I chart?", ("USD", "EUR", "GBP"))
    if any(not _CURRENCY.fullmatch(code) for code in currencies):
        return plan

    date = "kpi_date" if executive else "effective_date"
    amount = "gpv_minor" if executive else "gross_amount_minor"
    start = bounds.previous_start if compare else bounds.start
    predicates = [f"{date} BETWEEN {start} AND {bounds.end}"]
    if not executive:
        predicates.extend(["status = 'settled'", "txn_type IN ('capture', 'sale')"])
    codes = sorted(code.upper() for code in currencies)
    if codes:
        literals = ", ".join(f"'{code}'" for code in codes)
        predicates.append(f"currency IN ({literals})")
    group = f"{date}, currency" if daily else "currency"
    dimension_column = f"{date} AS effective_date, " if daily else ""
    order, limit = group, max_rows
    if ranking:
        dimension = "merchant_code" if ranking[2] == "merchants" else "merchant_tier"
        dimension_column = f"{dimension}, "
        group = f"{dimension}, currency"
        order, limit = f"gpv_minor DESC, {dimension}", int(ranking[1])
    metrics = f"SUM({amount}) AS gpv_minor"
    label = bounds.label
    if compare:
        current = f"SUM({amount}) FILTER (WHERE {date} >= {bounds.start})"
        previous = f"SUM({amount}) FILTER (WHERE {date} < {bounds.start})"
        metrics = (f"{current} AS gpv_minor, {previous} AS previous_gpv_minor, "
                   f"ROUND(100.0 * ({current} - {previous}) / NULLIF({previous}, 0), 2) AS growth_pct")
        label += " vs previous period"
    sql = (
        f"SELECT {dimension_column}currency, {metrics}, MAX(minor_unit_exponent) AS minor_unit_exponent "
        f"FROM {view} WHERE {' AND '.join(predicates)} GROUP BY {group} ORDER BY {order} LIMIT {limit}"
    )
    if alias_question:
        plan = replace(plan, status="sql", clarification_question="", clarification_chips=(), reason="")
    return replace(
        plan, sql=sql, target_view=view, metric_focus=_METRIC if not ranking else f"Top {limit} {ranking[2]} by GPV",
        date_window_label=label,
        preferred_chart_type="line" if daily else "table",
        currency=codes[0] if len(codes) == 1 else "", filters=(),
    )
