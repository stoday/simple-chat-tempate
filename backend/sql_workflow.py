"""Small, deterministic contracts for the staged database workflow.

The LLM proposes a plan or SQL candidate. These functions decide whether the
candidate is structurally safe to pass to the next stage.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Mapping


class QueryPlanValidationError(ValueError):
    """Raised when an LLM response cannot be parsed as a Query Plan."""


class SqlWorkflowError(RuntimeError):
    """Raised when the staged SQL workflow cannot produce a safe result."""


@dataclass(frozen=True)
class SqlWorkflowResult:
    plan: dict[str, Any]
    sql: str
    execution: Mapping[str, Any]
    repair_attempts: int


_REQUIRED_PLAN_FIELDS = (
    "intent",
    "metric",
    "entity_key",
    "display_fields",
    "base_table",
    "joins",
    "filters",
    "date_range",
    "group_by",
    "order_by",
    "top",
    "null_policy",
)

_SQL_IDENTIFIER = r"(?:\[[^\]]+\]|[^\W\d]\w*)"
_SCALAR_AGGREGATE = (
    rf"(?P<function>count(?:_big)?|sum|avg|min|max)\s*\(\s*"
    rf"(?P<distinct>distinct\s+)?"
    rf"(?P<column>\*|(?:{_SQL_IDENTIFIER}\s*\.\s*)?{_SQL_IDENTIFIER})\s*\)"
)

_COMPOUND_JOIN_KEYS = {
    "smdoa": {"ent", "site", "docno"},
    "smsra": {"ent", "site", "docno"},
    "wmmta": {"ent", "site", "itemno"},
    "smrta": {"ent", "site", "code"},
}

_COMPOUND_JOIN_LABELS = {
    "smdoa": "ent/site/docno",
    "smsra": "ent/site/docno",
    "wmmta": "ent/site/itemno",
    "smrta": "ent/site/code",
}

_RELATIVE_PERIOD = re.compile(
    r"(?:最近|過去|近)\s*[\d一二兩三四五六七八九十百]+\s*(?:個\s*)?(?:日|天|週|月|年)"
    r"|[\d一二兩三四五六七八九十百]+\s*(?:個\s*)?(?:日|天|週|月|年)\s*(?:以?內)"
    r"|\b(?:past|last)\s+\d+\s+(?:days?|weeks?|months?|years?)\b",
    re.IGNORECASE,
)

_DEFAULT_NULL_POLICY = (
    "Keep NULL and blank dimensions separate; label them as unclassified only "
    "for display and never merge them into an existing business category."
)


def parse_query_plan(raw: str) -> dict[str, Any]:
    """Parse a JSON Query Plan returned by a planning model."""

    text = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise QueryPlanValidationError(f"Query Plan is not valid JSON: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise QueryPlanValidationError("Query Plan must be a JSON object")
    return value


def _short_table_name(value: Any) -> str:
    text = str(value or "").strip().strip("[]")
    parts = [part.strip().strip("[]") for part in text.split(".")]
    return parts[-1].lower() if parts else ""


def _canonical_plan_identifier(value: Any) -> Any:
    if not isinstance(value, str) or "(" in value:
        return value
    text = re.sub(r"\[([^]]+)\]", r"\1", value.strip())
    return text.split(".")[-1] if "." in text else text


_NAMED_SALESPERSON = "smrta_002 <> N'其他'"


def normalise_query_plan(
    plan: Mapping[str, Any], *, question: str = "", reference_date: date | None = None
) -> dict[str, Any]:
    """Convert common LLM field aliases to the internal plan contract.

    This adapter accepts harmless naming differences, but derives compound join
    keys only from the model's explicit ON expression. Missing keys therefore
    remain invalid and are still rejected by ``validate_query_plan``.
    """

    normalised = dict(plan)

    entity_key = normalised.get("entity_key")
    if isinstance(entity_key, str):
        normalised["entity_key"] = [entity_key]
    if isinstance(normalised.get("entity_key"), list):
        normalised["entity_key"] = [
            _canonical_plan_identifier(value) for value in normalised["entity_key"]
        ]

    if isinstance(normalised.get("group_by"), list):
        normalised["group_by"] = [
            _canonical_plan_identifier(value) for value in normalised["group_by"]
        ]

    date_range = normalised.get("date_range")
    if isinstance(date_range, Mapping):
        date_range = dict(date_range)
        if "column" not in date_range and "field" in date_range:
            date_range["column"] = date_range["field"]
        if (
            reference_date
            and date_range.get("end") == reference_date.isoformat()
            and not normalised.get("comparison_periods")
            and _RELATIVE_PERIOD.search(question)
        ):
            # A reference date sets the clock. Explicit range restrictions keep
            # their own boundaries, including requests to exclude the last day.
            reference = re.escape(reference_date.isoformat())
            question_without_reference = re.sub(
                rf"查詢基準日\s*[：:]\s*{reference}", "", question
            )
            explicit_boundary = re.search(
                r"\d{4}[-/年]\d{1,2}|(?:不含|不包括|排除|未含|之前)|\b(?:exclude|excluding|before)\b",
                question_without_reference,
                flags=re.IGNORECASE,
            )
            if not explicit_boundary:
                date_range["end"] = (reference_date + timedelta(days=1)).isoformat()
        normalised["date_range"] = date_range
    else:
        normalised["date_range"] = {"column": None, "start": None, "end": None}

    if "top" not in normalised and "limit" in normalised:
        normalised["top"] = normalised["limit"]
    normalised.setdefault("top", None)

    if not normalised.get("null_policy"):
        normalised["null_policy"] = _DEFAULT_NULL_POLICY

    joins = normalised.get("joins")
    if isinstance(joins, list):
        converted_joins: list[Any] = []
        for raw_join in joins:
            if not isinstance(raw_join, Mapping):
                converted_joins.append(raw_join)
                continue
            join = dict(raw_join)
            table = _short_table_name(join.get("table") or join.get("target_table"))
            if table:
                join["table"] = table
            if "join_type" not in join and "type" in join:
                join["join_type"] = join["type"]
            if "join_type" in join:
                join["join_type"] = re.sub(
                    r"\s+join$", "", str(join["join_type"]).strip().lower()
                )
            required_keys = _COMPOUND_JOIN_KEYS.get(table, set())
            raw_keys = [str(value).strip().lower() for value in join.get("keys", [])]
            key_source = " ".join(raw_keys)
            key_source += " " + str(join.get("on", ""))
            join["keys"] = [
                key for key in ("ent", "site", "docno", "itemno", "code")
                if key in required_keys
                and (key in raw_keys or re.search(rf"_{key}\b", key_source, flags=re.IGNORECASE))
            ]
            converted_joins.append(join)
        normalised["joins"] = converted_joins
        if any(
            isinstance(join, Mapping) and join.get("table") == "smrta"
            for join in converted_joins
        ):
            for field in ("entity_key", "group_by"):
                if isinstance(normalised.get(field), list):
                    normalised[field] = [
                        "smrta_001" if value == "code" else value for value in normalised[field]
                    ]
            # Exclude the pooled account before TOP so it cannot displace a person.
            if (
                normalised.get("top")
                and isinstance(normalised.get("group_by"), list)
                and "smrta_001" in normalised["group_by"]
                and ("其他" not in question or re.search(r"(?:不含|排除|不包括)\s*[「『【“']?其他", question))
                and isinstance(normalised.get("filters"), list)
                and _NAMED_SALESPERSON not in normalised["filters"]
            ):
                normalised["filters"] = [*normalised["filters"], _NAMED_SALESPERSON]

    base_table = _short_table_name(normalised.get("base_table"))
    if base_table:
        normalised["base_table"] = base_table

    # Some model responses omit the label while explicitly describing a scalar
    # result. Incomplete plans and labelled grouped plans still require keys.
    if (
        "result_grain" not in normalised
        and all(normalised.get(field) == [] for field in ("entity_key", "display_fields", "group_by"))
        and all(normalised.get(field) is None for field in ("order_by", "top"))
        and all(normalised.get(field) in (None, []) for field in ("having", "comparison_periods"))
        and _scalar_plan_metric(normalised) is not None
    ):
        normalised["result_grain"] = "scalar"
    return normalised


def _clean_sql_candidate(sql: str) -> str:
    text = str(sql).strip()
    fenced = re.fullmatch(r"```(?:sql|tsql)?\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        return fenced.group(1).strip()
    return text


def _scalar_metric(match: re.Match[str] | None) -> tuple[str, bool, str] | None:
    if match is None:
        return None
    function = match["function"].lower()
    distinct = bool(match["distinct"])
    column = _canonical_plan_identifier(match["column"]).strip().lower()
    if column == "*" and (function not in {"count", "count_big"} or distinct):
        return None
    return function, distinct, column


def _scalar_plan_metric(plan: Mapping[str, Any]) -> tuple[str, bool, str] | None:
    return _scalar_metric(
        re.fullmatch(_SCALAR_AGGREGATE, str(plan.get("metric", "")).strip(), flags=re.IGNORECASE)
    )


def validate_query_plan(plan: Mapping[str, Any]) -> list[str]:
    """Return deterministic violations for a proposed Query Plan."""

    issues: list[str] = []
    for field in _REQUIRED_PLAN_FIELDS:
        if field not in plan:
            issues.append(f"Missing Query Plan field: {field}")

    result_grain = plan.get("result_grain", "grouped")
    if result_grain not in ("grouped", "scalar"):
        issues.append("result_grain must be grouped or scalar")

    entity_key = plan.get("entity_key")
    if result_grain == "scalar":
        if entity_key != [] or plan.get("group_by") != [] or plan.get("display_fields") != []:
            issues.append("A scalar aggregate requires empty entity_key, group_by, and display_fields")
        if plan.get("top") is not None or plan.get("order_by") is not None:
            issues.append("A scalar aggregate cannot rank or limit groups")
        if plan.get("having") not in (None, []) or plan.get("comparison_periods") not in (None, []):
            issues.append("A scalar aggregate cannot have HAVING or comparison periods")
        base_table = str(plan.get("base_table") or "")
        if not re.fullmatch(r"[a-z_]\w*", base_table, flags=re.IGNORECASE):
            issues.append("A scalar aggregate requires a base table")
        if _scalar_plan_metric(plan) is None:
            issues.append("A scalar aggregate requires one aggregate function over a column or COUNT(*)")
    elif not isinstance(entity_key, list) or not entity_key or not all(
        isinstance(value, str) and value.strip() for value in entity_key
    ):
        issues.append("A stable entity key is required")
    elif len(entity_key) == 1 and any(
        marker in entity_key[0].lower() for marker in ("name", "itemname", "display")
    ):
        issues.append("A stable entity key cannot be a display name alone")

    date_range = plan.get("date_range")
    if not isinstance(date_range, dict):
        issues.append("A date_range object is required")
    else:
        raw_start = date_range.get("start")
        raw_end = date_range.get("end")
        raw_column = date_range.get("column")
        empty_values = {None, "", "none", "null", "n/a", "na", "not applicable"}
        unbounded = all(
            value is None or str(value).strip().casefold() in empty_values
            for value in (raw_column, raw_start, raw_end)
        )
        start = "" if raw_start is None else str(raw_start)
        end = "" if raw_end is None else str(raw_end)
        if not unbounded:
            if not start or not end or not raw_column:
                issues.append("date_range requires column, start, and end")
            if any(value.upper().startswith(("GETDATE", "CURRENT_DATE", "NOW")) for value in (start, end)):
                issues.append("Explicit date ranges cannot be replaced by a dynamic date")
            if start and end and start >= end and not any(
                value.upper().startswith(("GETDATE", "CURRENT_DATE", "NOW")) for value in (start, end)
            ):
                issues.append("date_range start must be earlier than end")

    joins = plan.get("joins")
    if not isinstance(joins, list):
        issues.append("joins must be a list")
    else:
        for join in joins:
            if not isinstance(join, dict):
                issues.append("Each join must be an object")
                continue
            table = str(join.get("table", "")).lower()
            keys = {str(key).lower() for key in join.get("keys", [])}
            required_keys = _COMPOUND_JOIN_KEYS.get(table)
            if required_keys and not required_keys.issubset(keys):
                issues.append(
                    f"Join {table} must declare complete {_COMPOUND_JOIN_LABELS[table]} keys"
                )
            if table == "wmmta" and str(join.get("join_type", "")).lower() not in {
                "left",
                "descriptive",
            }:
                issues.append("Descriptive wmmta join must be LEFT JOIN")

    if not isinstance(plan.get("filters"), list):
        issues.append("filters must be a list")
    if result_grain != "scalar" and (not isinstance(plan.get("group_by"), list) or not plan.get("group_by")):
        issues.append("group_by must identify the requested entity grain")
    if not isinstance(plan.get("null_policy"), str) or not plan.get("null_policy", "").strip():
        issues.append("null_policy is required")

    return issues


def _normalise_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip().lower()


def _condition_present(sql: str, condition: str) -> bool:
    if condition == _NAMED_SALESPERSON:
        return bool(re.search(r"(?:\bsmrta_002\b|\[smrta_002\])\s*(?:<>|!=)\s*N'其他'", sql, re.I))
    match = re.fullmatch(r"([a-zA-Z_][\w]*)\s*(=|<>|>=|<=|>|<)\s*(.+)", condition.strip())
    if not match:
        return _normalise_sql(condition) in _normalise_sql(sql)
    column, operator, value = match.groups()
    pattern = rf"(?:\b[a-zA-Z_]\w*\.)?{re.escape(column)}\s*{re.escape(operator)}\s*{re.escape(value.strip())}"
    return re.search(pattern, sql, flags=re.IGNORECASE) is not None


def _join_has_keys(sql: str, left: str, right: str, keys: tuple[str, ...]) -> bool:
    return all(
        re.search(
            rf"(?:\b[a-zA-Z_]\w*\.)?\b{re.escape(left)}_{key}\b\s*=\s*"
            rf"(?:\b[a-zA-Z_]\w*\.)?\b{re.escape(right)}_{key}\b|"
            rf"(?:\b[a-zA-Z_]\w*\.)?\b{re.escape(right)}_{key}\b\s*=\s*"
            rf"(?:\b[a-zA-Z_]\w*\.)?\b{re.escape(left)}_{key}\b",
            sql,
            flags=re.IGNORECASE,
        )
        is not None
        for key in keys
    )


def validate_sql(sql: str, plan: Mapping[str, Any]) -> list[str]:
    """Return deterministic violations for SQL generated from a Query Plan."""

    issues: list[str] = []
    normalised = _normalise_sql(sql)
    if not re.match(r"^(select|with)\b", normalised):
        issues.append("SQL must be a SELECT or WITH query")
    if "<sup" in normalised or "<br" in normalised:
        issues.append("SQL must not contain HTML")
    if "getdate(" in normalised or "current_date" in normalised:
        issues.append("SQL must not replace an explicit date with a dynamic date")

    if plan.get("result_grain") == "scalar":
        table = re.escape(str(plan.get("base_table", "")))
        projection = re.match(
            rf"^select\s+{_SCALAR_AGGREGATE}(?:\s+(?:as\s+)?{_SQL_IDENTIFIER})?"
            rf"\s+from\s+\[heran\]\s*\.\s*\[dbo\]\s*\.\s*\[{table}\]",
            normalised,
        )
        expected = _scalar_plan_metric(plan)
        if expected is None or _scalar_metric(projection) != expected:
            issues.append("SQL must select the planned scalar aggregate from the planned base table")
        clauses = re.sub(r"'(?:''|[^'])*'|\[[^\]]+\]", "", normalised)
        if re.search(r"\b(group\s+by|having|order\s+by|union|intersect|except)\b|\bover\s*\(", clauses):
            issues.append("Scalar SQL must return one aggregate without grouping, ordering, or set operations")
        if len(re.findall(r"\bjoin\b", clauses)) != len(plan.get("joins", [])):
            issues.append("Scalar SQL must use only the planned joins")

    metric = str(plan.get("metric", "")).lower()
    if "count_distinct(smdob_docno)" in metric and not re.search(
        r"count\s*\(\s*distinct\s+(?:\w+\.)?smdob_docno\s*\)", sql, flags=re.IGNORECASE
    ):
        issues.append("SQL metric must count distinct smdob_docno")

    for condition in plan.get("filters", []):
        if isinstance(condition, str) and not _condition_present(sql, condition):
            issues.append(f"Missing required filter: {condition}")

    date_range = plan.get("date_range")
    if isinstance(date_range, dict):
        column = str(date_range.get("column", ""))
        start = str(date_range.get("start", ""))
        end = str(date_range.get("end", ""))
        unbounded = all(
            value.strip().casefold() in {"", "none", "null", "n/a", "na", "not applicable"}
            for value in (column, start, end)
        )
        if not unbounded and column and start and not re.search(
            rf"(?:\b\w+\.)?{re.escape(column)}\s*>=\s*['\"]?{re.escape(start)}",
            sql,
            flags=re.IGNORECASE,
        ):
            issues.append(f"Missing explicit start date for {column}: {start}")
        if not unbounded and column and end and not re.search(
            rf"(?:\b\w+\.)?{re.escape(column)}\s*<\s*['\"]?{re.escape(end)}",
            sql,
            flags=re.IGNORECASE,
        ):
            issues.append(f"Missing explicit end date for {column}: {end}")

    for entity in plan.get("group_by", []):
        if isinstance(entity, str) and not re.search(
            rf"\b{re.escape(entity.split('.')[-1])}\b", sql, flags=re.IGNORECASE
        ):
            issues.append(f"SQL does not contain planned grouping field: {entity}")

    for join in plan.get("joins", []):
        if not isinstance(join, dict):
            continue
        table = str(join.get("table", "")).lower()
        if not table:
            continue
        if not re.search(
            rf"\[heran\]\s*\.\s*\[dbo\]\s*\.\s*\[{re.escape(table)}\]",
            sql,
            flags=re.IGNORECASE,
        ):
            issues.append(f"SQL must use verified three-part table name for {table}")
        if table == "smdoa" and not _join_has_keys(sql, "smdoa", "smdob", ("ent", "site", "docno")):
            issues.append("Join smdoa/smdob must include complete ent/site/docno keys")
        if table == "wmmta":
            if not re.search(r"\bleft\s+join\s+\[heran\]\s*\.\s*\[dbo\]\s*\.\s*\[wmmta\]", sql, flags=re.IGNORECASE):
                issues.append("Descriptive wmmta join must use LEFT JOIN")
            if not _join_has_keys(sql, "wmmta", "smdob", ("ent", "site", "itemno")):
                issues.append("Join wmmta/smdob must include complete ent/site/itemno keys")

    return issues


def _execution_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {"ok": False, "message": value}
        if isinstance(parsed, Mapping):
            return parsed
    return {"ok": False, "message": "SQL executor returned an unsupported result"}


def can_repair_sql(message: str) -> bool:
    """Only rewrite known query errors. SQLSTATE 42000 also covers permissions."""
    if re.search(
        r"\b(?:08\w{3}|28000|HYT0[01]|IM00\d|timeout|permission|denied|login|connection)\b"
        r"|timed out|access denied|逾時|連線失敗|權限不足",
        message, re.I,
    ):
        return False
    return bool(re.search(
        r"\b(?:42S22|42S02|S0022|S0002|invalid column|invalid object name|"
        r"ambiguous column|incorrect syntax|syntax error|could not be bound|"
        r"not contained in either an aggregate function or the GROUP BY clause)\b"
        r"|\((?:102|156|207|208|209|4104|8120)\)|無效的資料行名稱|無效的物件名稱|語法不正確",
        message, re.I,
    ))


def _candidate_key(sql: str) -> tuple[str, ...]:
    # Ignore formatting, but preserve quoted values (including case and spaces).
    tokens = re.findall(r"""'(?:''|[^'])*'|"(?:""|[^"])*"|\[(?:\]\]|[^\]])*\]|\w+|[^\s]""",
                        sql.rstrip().rstrip(";"))
    return tuple(t if t.startswith(("'", '"', "[")) else t.lower() for t in tokens)


def run_sql_workflow(
    question: str,
    *,
    knowledge: str,
    plan_agent: Any,
    sql_agent: Any,
    repair_agent: Any,
    execute_sql: Any,
    max_repair_attempts: int = 2,
    on_stage: Any = None,
    reference_date: date | None = None,
) -> SqlWorkflowResult:
    """Run the deterministic Plan -> SQL -> validate -> repair -> execute flow."""

    def emit_stage(stage: str, status: str, **details: Any) -> None:
        if on_stage is None:
            return
        event = {"stage": stage, "status": status}
        event.update(details)
        on_stage(event)

    emit_stage("planning", "started")
    plan = normalise_query_plan(
        parse_query_plan(plan_agent(question, knowledge)),
        question=question,
        reference_date=reference_date,
    )
    plan_issues = validate_query_plan(plan)
    if plan_issues:
        emit_stage("planning", "failed", issue_count=len(plan_issues))
        raise QueryPlanValidationError("; ".join(plan_issues))
    emit_stage("planning", "completed")

    emit_stage("sql_generation", "started")
    sql = _clean_sql_candidate(sql_agent(question, plan, knowledge))
    emit_stage("sql_generation", "completed")
    repair_attempts = 0
    seen_sql = {_candidate_key(sql)}
    failures: set[frozenset[str]] = set()

    while True:
        issues = validate_sql(sql, plan)
        if issues:
            emit_stage("validation", "failed", issue_count=len(issues))
            reason = "SQL validation failed: " + "; ".join(issues)
        else:
            emit_stage("validation", "passed")
            emit_stage("execution", "started")
            execution = _execution_mapping(execute_sql(sql))
            if execution.get("ok") is True:
                emit_stage("execution", "completed")
                emit_stage("result_validation", "completed")
                return SqlWorkflowResult(plan, sql, execution, repair_attempts)

            emit_stage("execution", "failed")
            message = str(execution.get("message") or execution.get("error") or "Unknown error")
            reason = "SQL execution failed: " + message
            if execution.get("retryable") is False or not can_repair_sql(message):
                raise SqlWorkflowError(reason)
            issues = [reason]

        signature = frozenset(issues)
        if repair_attempts >= max_repair_attempts or signature in failures:
            raise SqlWorkflowError(reason)
        failures.add(signature)
        repair_attempts += 1
        emit_stage("repair", "started", attempt=repair_attempts)
        try:
            sql = _clean_sql_candidate(repair_agent(sql, plan, issues, knowledge))
            key = _candidate_key(sql)
            if not key or key in seen_sql:
                raise SqlWorkflowError("Repair produced no new SQL. " + reason)
        except Exception:
            emit_stage("repair", "failed", attempt=repair_attempts)
            raise
        seen_sql.add(key)
        emit_stage("repair", "completed", attempt=repair_attempts)
