"""Deterministic 4-role RBAC capability registry (never delegated to LLM decisions)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

AppRole = Literal["admin", "finance_analyst", "compliance_officer", "executive_viewer"]

VALID_ROLES: tuple[AppRole, ...] = (
    "admin",
    "finance_analyst",
    "compliance_officer",
    "executive_viewer",
)


@dataclass(frozen=True)
class RoleCapability:
    """Authoritative server-side permissions bound to a verified user role."""

    role: AppRole
    db_role: str
    allowed_views: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    can_export_csv: bool
    can_manage_roles: bool
    can_trigger_ingestion: bool
    description: str


ROLE_CAPABILITIES: dict[AppRole, RoleCapability] = {
    "admin": RoleCapability(
        role="admin",
        db_role="bi_admin_role",
        allowed_views=(
            "bi_views.v_bi_txn_summary",
            "bi_views.v_bi_ledger_postings",
            "bi_views.v_bi_settlement_batches",
            "bi_views.v_bi_vamp_disputes",
            "bi_views.v_bi_compliance_risk",
            "bi_views.v_bi_exec_kpis",
        ),
        allowed_tools=(
            "run_bi_query",
            "export_csv",
            "approve_compliance_scan",
            "manage_user_roles",
            "view_audit_logs",
        ),
        can_export_csv=True,
        can_manage_roles=True,
        can_trigger_ingestion=False,
        description="Full BI view access, ingestion telemetry, audit oversight, and user role governance.",
    ),
    "finance_analyst": RoleCapability(
        role="finance_analyst",
        db_role="bi_finance_role",
        allowed_views=(
            "bi_views.v_bi_txn_summary",
            "bi_views.v_bi_ledger_postings",
            "bi_views.v_bi_settlement_batches",
        ),
        allowed_tools=("run_bi_query", "export_csv"),
        can_export_csv=True,
        can_manage_roles=False,
        can_trigger_ingestion=False,
        description="Financial settlements, take-rate margins, and double-entry ledger reconciliation.",
    ),
    "compliance_officer": RoleCapability(
        role="compliance_officer",
        db_role="bi_compliance_role",
        allowed_views=(
            "bi_views.v_bi_vamp_disputes",
            "bi_views.v_bi_compliance_risk",
            "bi_views.v_bi_txn_summary",
        ),
        allowed_tools=("run_bi_query", "export_csv", "approve_compliance_scan"),
        can_export_csv=True,
        can_manage_roles=False,
        can_trigger_ingestion=False,
        description="Visa VAMP dispute ratios, AML velocity/structuring signals, and high-cost scan review.",
    ),
    "executive_viewer": RoleCapability(
        role="executive_viewer",
        db_role="bi_exec_role",
        allowed_views=("bi_views.v_bi_exec_kpis",),
        allowed_tools=("run_bi_query",),
        can_export_csv=False,
        can_manage_roles=False,
        can_trigger_ingestion=False,
        description="Pre-aggregated KPI summaries (>= 5 distinct merchants per bucket); no row exports.",
    ),
}


def get_role_capability(role: str) -> RoleCapability:
    """Return RoleCapability for a validated role name or raise ValueError."""
    if role not in ROLE_CAPABILITIES:
        raise ValueError(f"Unsupported role: {role!r}")
    return ROLE_CAPABILITIES[role]  # type: ignore[index]
