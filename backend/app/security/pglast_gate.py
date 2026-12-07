"""Level-1 Deterministic PostgreSQL 18 AST & EXPLAIN Firewall (`pglast 8.9`)."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

import pglast
import psycopg
from pglast import ast, enums
from pglast.stream import RawStream
from pglast.visitors import Visitor

from app.auth.rbac import AppRole, get_role_capability
from app.db.connection import BI_SEARCH_PATH, set_search_path, set_tenant_context

_ALLOWED_DB_ROLES = frozenset({"bi_readonly_role", "bi_exec_role", "bi_admin_role", "bi_finance_role", "bi_compliance_role"})

_ALLOWED_TIME_SVFOPS = frozenset(
    {
        enums.SQLValueFunctionOp.SVFOP_CURRENT_DATE,
        enums.SQLValueFunctionOp.SVFOP_CURRENT_TIME,
        enums.SQLValueFunctionOp.SVFOP_CURRENT_TIME_N,
        enums.SQLValueFunctionOp.SVFOP_CURRENT_TIMESTAMP,
        enums.SQLValueFunctionOp.SVFOP_CURRENT_TIMESTAMP_N,
        enums.SQLValueFunctionOp.SVFOP_LOCALTIME,
        enums.SQLValueFunctionOp.SVFOP_LOCALTIME_N,
        enums.SQLValueFunctionOp.SVFOP_LOCALTIMESTAMP,
        enums.SQLValueFunctionOp.SVFOP_LOCALTIMESTAMP_N,
    }
)

_BLOCKED_AST_TYPES = (
    ast.InsertStmt,
    ast.UpdateStmt,
    ast.DeleteStmt,
    ast.MergeStmt,
    ast.TransactionStmt,
    ast.VariableSetStmt,
    ast.CopyStmt,
    ast.ExplainStmt,
    ast.CreateStmt,
    ast.DropStmt,
    ast.AlterTableStmt,
    ast.GrantStmt,
    ast.DoStmt,
    ast.CallStmt,
    ast.LockStmt,
    ast.TruncateStmt,
    ast.ViewStmt,
    ast.CreateFunctionStmt,
    ast.IndexStmt,
    ast.VacuumStmt,
)

_BLOCKED_FUNCTIONS = frozenset(
    {
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "lo_import",
        "lo_export",
        "lo_get",
        "lo_put",
        "set_config",
        "current_setting",
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "dblink_disconnect",
        "query_to_xml",
        "query_to_xml_and_xmlschema",
        "query_to_xmlschema",
        "table_to_xml",
        "cursor_to_xml",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_reload_conf",
        "pg_rotate_logfile",
        "inet_client_addr",
        "inet_server_addr",
        "version",
        "current_database",
        "current_schema",
        "current_schemas",
        "current_user",
        "session_user",
        "pg_typeof",
        "txid_current",
        "pg_current_xact_id",
        "pg_backend_pid",
    }
)

_BLOCKED_SCHEMAS_IN_FUNCS = frozenset({"pg_catalog", "information_schema", "duckdb"})
_BLOCKED_REGEX_OPS = frozenset({"~", "~*", "!~", "!~*"})
_BLOCKED_COLUMNS = frozenset(
    {
        "pan_token_ref",
        "pan_encrypted",
        "pan_hash",
        "cardholder_name",
        "email",
        "phone",
        "xmin",
        "xmax",
        "ctid",
        "cmin",
        "cmax",
        "tableoid",
    }
)
_RESERVED_CTE_NAMES = frozenset(
    {
        "ledger_entries",
        "ledger_postings",
        "transactions",
        "merchants",
        "disputes",
        "settlement_batches",
        "risk_signals",
        "cardholder_pii",
        "users",
        "bi_query_audit_log",
        "hitl_approvals",
        "chat_threads",
        "chat_messages",
        "golden_sql_examples",
    }
)
_DATE_FILTER_COLUMNS = frozenset(
    {
        "posted_at",
        "authorized_at",
        "captured_at",
        "settled_at",
        "effective_date",
        "settlement_date",
        "paid_at",
        "opened_at",
        "resolved_at",
        "kpi_date",
        "created_at",
    }
)


@dataclass(frozen=True)
class AstValidationResult:
    """Result of deterministic Level-1 AST inspection and LIMIT normalization."""

    allowed: bool
    normalized_sql: str
    sha256_hash: str
    referenced_views: tuple[str, ...]
    limit_applied: int
    block_reason: str | None = None
    code: str = "OK"


@dataclass(frozen=True)
class ExplainResult:
    """Result of a rolled-back PostgreSQL 18 EXPLAIN (FORMAT JSON) cost check."""

    safe_to_execute: bool
    requires_hitl: bool
    total_cost: float
    plan_rows: int
    plan_nodes: tuple[str, ...]
    trigger_reason: str | None = None
    error: str | None = None


class _GateViolation(Exception):
    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


class _CteCollector(Visitor):
    """First-pass collector so forward/nested CTE names are validated cleanly."""

    def __init__(self) -> None:
        self.cte_names: set[str] = set()

    def visit_CommonTableExpr(self, ancestors: Any, node: ast.CommonTableExpr) -> None:
        name = (node.ctename or "").lower()
        if not name:
            return
        if name.startswith("v_bi_") or name in _RESERVED_CTE_NAMES:
            raise _GateViolation(
                "BLOCKED_CTE_SHADOWING",
                f"CTE name '{node.ctename}' is reserved to prevent relation shadowing.",
            )
        self.cte_names.add(name)


def _node_has_date_predicate(node: Any) -> bool:
    """Inspect a WHERE subtree for a real comparison/range filter on an allowed date column."""
    if node is None:
        return False

    date_cols_seen: list[str] = []
    non_col_operands: list[bool] = []

    class _WhereInspector(Visitor):
        def visit_ColumnRef(self, ancestors: Any, col: ast.ColumnRef) -> None:
            if not col.fields:
                return
            last = col.fields[-1]
            if isinstance(last, ast.String) and last.sval.lower() in _DATE_FILTER_COLUMNS:
                date_cols_seen.append(last.sval.lower())

        def visit_A_Const(self, ancestors: Any, const: ast.A_Const) -> None:
            non_col_operands.append(True)

        def visit_FuncCall(self, ancestors: Any, fn: ast.FuncCall) -> None:
            non_col_operands.append(True)

        def visit_SQLValueFunction(self, ancestors: Any, svf: ast.SQLValueFunction) -> None:
            if svf.op in _ALLOWED_TIME_SVFOPS:
                non_col_operands.append(True)

    _WhereInspector()(node)
    # Require a date column AND at least one constant/function/current_date operand
    # (prevents `WHERE posted_at = posted_at` tautologies; NULL checks excluded unless real filter).
    return bool(date_cols_seen and non_col_operands)


class _AstSecurityVisitor(Visitor):
    """Single-query Level-1 security & RBAC view-allowlist AST validator."""

    def __init__(self, *, allowed_views: frozenset[str], cte_names: set[str], max_rows: int) -> None:
        self.allowed_views = allowed_views
        self.cte_names = cte_names
        self.max_rows = max_rows
        self.referenced_views: list[str] = []
        self.selects_requiring_date: list[ast.SelectStmt] = []

    def visit(self, ancestors: Any, node: Any) -> None:
        if isinstance(node, _BLOCKED_AST_TYPES):
            raise _GateViolation(
                "BLOCKED_MUTATION",
                f"Forbidden SQL statement/clause '{type(node).__name__}' is blocked.",
            )

    def visit_RangeFunction(self, ancestors: Any, node: ast.RangeFunction) -> None:
        raise _GateViolation("BLOCKED_TABLE_FUNCTION", "Set-returning FROM functions are blocked.")

    def visit_RangeTblFunction(self, ancestors: Any, node: ast.RangeTblFunction) -> None:
        raise _GateViolation("BLOCKED_TABLE_FUNCTION", "Range table functions are blocked.")

    def visit_XmlExpr(self, ancestors: Any, node: ast.XmlExpr) -> None:
        raise _GateViolation("BLOCKED_XML_EXPR", "XML evaluation expressions are blocked.")

    def visit_SQLValueFunction(self, ancestors: Any, node: ast.SQLValueFunction) -> None:
        if node.op not in _ALLOWED_TIME_SVFOPS:
            raise _GateViolation(
                "BLOCKED_SYSTEM_VALUE_FUNCTION",
                "Session/user inspection SQL value functions are blocked.",
            )

    def visit_A_Expr(self, ancestors: Any, node: ast.A_Expr) -> None:
        if node.name:
            for item in node.name:
                if isinstance(item, ast.String) and item.sval in _BLOCKED_REGEX_OPS:
                    raise _GateViolation(
                        "BLOCKED_REGEX_OPERATOR",
                        f"Regex operator '{item.sval}' is blocked to prevent ReDoS.",
                    )

    def visit_FuncCall(self, ancestors: Any, node: ast.FuncCall) -> None:
        parts = [p.sval.lower() for p in (node.funcname or ()) if isinstance(p, ast.String)]
        if not parts:
            return
        bare_name = parts[-1]
        if len(parts) > 1 and parts[0] in _BLOCKED_SCHEMAS_IN_FUNCS:
            raise _GateViolation(
                "BLOCKED_FUNCTION",
                f"Schema-qualified system function '{'.'.join(parts)}' is blocked.",
            )
        if bare_name in _BLOCKED_FUNCTIONS:
            raise _GateViolation(
                "BLOCKED_FUNCTION",
                f"Function '{bare_name}()' is blocked by the Level-1 security gate.",
            )

    def visit_ColumnRef(self, ancestors: Any, node: ast.ColumnRef) -> None:
        for part in node.fields or ():
            if isinstance(part, ast.String) and part.sval.lower() in _BLOCKED_COLUMNS:
                raise _GateViolation(
                    "BLOCKED_SENSITIVE_COLUMN",
                    f"Column '{part.sval}' is restricted and cannot be queried.",
                )

    def visit_RangeVar(self, ancestors: Any, node: ast.RangeVar) -> None:
        relname = (node.relname or "").lower()
        schemaname = node.schemaname.lower() if node.schemaname else None

        if schemaname is None:
            if relname in self.cte_names:
                return
            raise _GateViolation(
                "BLOCKED_UNQUALIFIED_RELATION",
                f"Unqualified table '{node.relname}' is not allowed; query an explicit bi_views.* view.",
            )

        if schemaname != "bi_views":
            raise _GateViolation(
                "DISALLOWED_SCHEMA",
                f"Schema '{node.schemaname}' is forbidden; only curated 'bi_views' views are readable.",
            )

        full_name = f"bi_views.{relname}"
        if full_name not in self.allowed_views:
            raise _GateViolation(
                "ROLE_VIEW_FORBIDDEN",
                f"Your role is not authorized to query '{full_name}'.",
            )
        if full_name not in self.referenced_views:
            self.referenced_views.append(full_name)

    def visit_SelectStmt(self, ancestors: Any, node: ast.SelectStmt) -> None:
        if node.intoClause is not None:
            raise _GateViolation("BLOCKED_SELECT_INTO", "SELECT ... INTO is forbidden.")
        if node.lockingClause:
            raise _GateViolation("BLOCKED_LOCKING_CLAUSE", "Row-locking clauses (FOR UPDATE/SHARE) are forbidden.")
        if node.limitOption == enums.LimitOption.LIMIT_OPTION_WITH_TIES:
            raise _GateViolation("BLOCKED_WITH_TIES", "FETCH ... WITH TIES is forbidden.")

        if node.limitCount is not None:
            if not isinstance(node.limitCount, ast.A_Const):
                raise _GateViolation(
                    "BLOCKED_DYNAMIC_LIMIT",
                    "Dynamic or subquery LIMIT expressions are blocked; specify an integer literal.",
                )
            if node.limitCount.isnull:
                raise _GateViolation("BLOCKED_LIMIT_ALL", "LIMIT ALL is blocked; specify a bounded integer limit.")
            if not isinstance(node.limitCount.val, ast.Integer):
                raise _GateViolation("BLOCKED_DYNAMIC_LIMIT", "LIMIT must be a positive integer constant.")
            if node.limitCount.val.ival <= 0:
                raise _GateViolation("BLOCKED_INVALID_LIMIT", "LIMIT must be >= 1.")
            if node.limitCount.val.ival > self.max_rows:
                node.limitCount.val.ival = self.max_rows

        # Track leaf SELECT blocks that scan fromClause items directly against views/tables
        if node.fromClause:
            has_direct_bi_view = any(
                isinstance(item, ast.RangeVar) and (item.schemaname or "").lower() == "bi_views"
                for item in node.fromClause
            )
            if has_direct_bi_view:
                self.selects_requiring_date.append(node)


def validate_and_normalize_sql(
    sql: str,
    *,
    role: AppRole,
    max_rows: int = 500,
    require_date_filter: bool = True,
) -> AstValidationResult:
    """Validate SQL strictly via PG 18 AST and return normalized read-only SQL."""
    raw = (sql or "").strip()
    if not raw:
        return AstValidationResult(
            allowed=False,
            normalized_sql="",
            sha256_hash="",
            referenced_views=(),
            limit_applied=0,
            block_reason="Generated SQL query was empty.",
            code="EMPTY_SQL",
        )

    try:
        parsed = pglast.parse_sql(raw)
    except pglast.parser.ParseError as exc:
        return AstValidationResult(
            allowed=False,
            normalized_sql="",
            sha256_hash="",
            referenced_views=(),
            limit_applied=0,
            block_reason=f"SQL syntax error: {exc}",
            code="SYNTAX_ERROR",
        )

    if len(parsed) != 1:
        return AstValidationResult(
            allowed=False,
            normalized_sql="",
            sha256_hash="",
            referenced_views=(),
            limit_applied=0,
            block_reason="Only a single read-only SELECT statement is permitted.",
            code="MULTI_STATEMENT_BLOCKED",
        )

    root = parsed[0].stmt
    if not isinstance(root, ast.SelectStmt):
        return AstValidationResult(
            allowed=False,
            normalized_sql="",
            sha256_hash="",
            referenced_views=(),
            limit_applied=0,
            block_reason=f"Only SELECT queries are allowed (got {type(root).__name__}).",
            code="NON_SELECT_BLOCKED",
        )

    capability = get_role_capability(role)
    allowed_views = frozenset(capability.allowed_views)

    try:
        cte_collector = _CteCollector()
        cte_collector(root)

        visitor = _AstSecurityVisitor(
            allowed_views=allowed_views,
            cte_names=cte_collector.cte_names,
            max_rows=max_rows,
        )
        visitor(root)

        if not visitor.referenced_views:
            raise _GateViolation(
                "NO_BI_VIEW_REFERENCED",
                "Query must read from at least one authorized bi_views.* view.",
            )

        if require_date_filter:
            missing_date = [
                sel
                for sel in visitor.selects_requiring_date
                if not _node_has_date_predicate(sel.whereClause)
            ]
            # Allow a CTE-filtered query ONLY if an enclosing SELECT applies a date filter;
            # otherwise block unbounded view scans.
            if missing_date and not _node_has_date_predicate(root.whereClause):
                raise _GateViolation(
                    "MISSING_DATE_FILTER",
                    "Every analytics query must include a bounded date/time WHERE filter "
                    "(e.g., posted_at >= CURRENT_DATE - INTERVAL '30 days').",
                )
    except _GateViolation as exc:
        return AstValidationResult(
            allowed=False,
            normalized_sql="",
            sha256_hash="",
            referenced_views=(),
            limit_applied=0,
            block_reason=exc.reason,
            code=exc.code,
        )

    if root.limitCount is None:
        root.limitCount = ast.A_Const(isnull=False, val=ast.Integer(ival=max_rows))
        root.limitOption = enums.LimitOption.LIMIT_OPTION_COUNT
    applied_limit = int(root.limitCount.val.ival)

    normalized_sql = RawStream()(root)
    sql_hash = hashlib.sha256(normalized_sql.encode("utf-8")).hexdigest()
    return AstValidationResult(
        allowed=True,
        normalized_sql=normalized_sql,
        sha256_hash=sql_hash,
        referenced_views=tuple(visitor.referenced_views),
        limit_applied=applied_limit,
        block_reason=None,
        code="OK",
    )


def _collect_plan_nodes(plan: dict[str, Any], acc: list[str]) -> None:
    node_type = plan.get("Node Type")
    if isinstance(node_type, str):
        acc.append(node_type)
    for child in plan.get("Plans") or ():
        if isinstance(child, dict):
            _collect_plan_nodes(child, acc)


def run_explain_guard(
    conn: Any,
    *,
    normalized_sql: str,
    db_role: str,
    tenant_id: uuid.UUID,
    max_explain_cost: float = 50000.0,
    max_plan_rows: int = 25000,
    statement_timeout_ms: int = 8000,
) -> ExplainResult:
    """Execute EXPLAIN (FORMAT JSON) under the target BI role & tenant inside a rolled-back tx."""
    if db_role not in _ALLOWED_DB_ROLES:
        raise ValueError(f"Unsupported BI DB role: {db_role}")

    plan_json: list[dict[str, Any]] | None = None
    try:
        with conn.transaction() as tx:
            conn.execute(f"SET LOCAL ROLE {db_role}")
            set_tenant_context(conn, tenant_id)
            set_search_path(conn, BI_SEARCH_PATH, local=True)
            conn.execute(f"SET LOCAL statement_timeout = '{int(statement_timeout_ms)}ms'")
            row = conn.execute(f"EXPLAIN (FORMAT JSON) {normalized_sql}").fetchone()
            plan_json = row[0] if row else None
            if isinstance(tx, psycopg.Transaction):
                raise psycopg.Rollback(tx)
    except Exception as exc:  # noqa: BLE001 - capture PG planning error cleanly for repair loop
        return ExplainResult(
            safe_to_execute=False,
            requires_hitl=False,
            total_cost=0.0,
            plan_rows=0,
            plan_nodes=(),
            error=str(exc),
        )

    if not plan_json or not isinstance(plan_json, list) or "Plan" not in plan_json[0]:
        return ExplainResult(
            safe_to_execute=False,
            requires_hitl=False,
            total_cost=0.0,
            plan_rows=0,
            plan_nodes=(),
            error="PostgreSQL EXPLAIN returned no query plan.",
        )

    root_plan = plan_json[0]["Plan"]
    total_cost = float(root_plan.get("Total Cost", 0.0))
    plan_rows = int(root_plan.get("Plan Rows", 0))
    nodes: list[str] = []
    _collect_plan_nodes(root_plan, nodes)

    reasons: list[str] = []
    if total_cost > max_explain_cost:
        reasons.append(f"Estimated planner cost {total_cost:,.1f} exceeds threshold {max_explain_cost:,.1f}")
    if plan_rows > max_plan_rows:
        reasons.append(f"Estimated scanned rows {plan_rows:,} exceeds threshold {max_plan_rows:,}")

    return ExplainResult(
        safe_to_execute=True,
        requires_hitl=bool(reasons),
        total_cost=total_cost,
        plan_rows=plan_rows,
        plan_nodes=tuple(nodes),
        trigger_reason="; ".join(reasons) if reasons else None,
        error=None,
    )
