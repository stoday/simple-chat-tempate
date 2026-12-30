import json
from datetime import date

import pytest

from backend.sql_workflow import (
    QueryPlanValidationError,
    SqlWorkflowError,
    parse_query_plan,
    normalise_query_plan,
    run_sql_workflow,
    validate_query_plan,
    validate_sql,
)


def valid_plan() -> dict:
    return {
        "intent": "查詢銷售訂單次數最多的產品",
        "metric": "COUNT_DISTINCT(smdob_docno)",
        "entity_key": ["smdob_ent", "smdob_site", "smdob_itemno"],
        "display_fields": ["wmmta.wmmta_itemname"],
        "base_table": "smdob",
        "joins": [
            {
                "table": "smdoa",
                "join_type": "required",
                "keys": ["ent", "site", "docno"],
            },
            {
                "table": "wmmta",
                "join_type": "descriptive",
                "keys": ["ent", "site", "itemno"],
            },
        ],
        "filters": [
            "smdoa_stus = 'S'",
            "smdob_014 = '1'",
            "smdob_loc <> 'AU'",
        ],
        "date_range": {
            "column": "smdoa_pstdt",
            "start": "2025-01-01",
            "end": "2026-01-01",
        },
        "group_by": ["smdob_ent", "smdob_site", "smdob_itemno"],
        "having": None,
        "order_by": "metric DESC",
        "top": 10,
        "null_policy": "display name may be NULL; do not merge entities",
    }


def scalar_plan(metric="MAX(wmmta_moddt)") -> dict:
    return dict(
        valid_plan(),
        result_grain="scalar",
        intent="查詢料件主檔彙總值",
        metric=metric,
        entity_key=[],
        display_fields=[],
        base_table="wmmta",
        joins=[],
        filters=[],
        date_range={"column": None, "start": None, "end": None},
        group_by=[],
        order_by=None,
        top=None,
    )


@pytest.mark.parametrize(
    ("metric", "sql"),
    [
        (
            "MAX(wmmta_moddt)",
            "SELECT MAX(w.wmmta_moddt) AS latest_modified FROM [HERAN].[dbo].[wmmta] w",
        ),
        ("COUNT(*)", "SELECT COUNT(*) AS row_count FROM [HERAN].[dbo].[wmmta]"),
        (
            "COUNT(DISTINCT wmmta_itemno)",
            "SELECT COUNT(DISTINCT [w].[wmmta_itemno]) FROM [HERAN].[dbo].[wmmta] AS [w]",
        ),
    ],
)
def test_run_sql_workflow_accepts_scalar_aggregate(metric, sql):
    executed = []

    def execute(query):
        executed.append(query)
        return {"ok": True, "result_markdown": "one aggregate row"}

    result = run_sql_workflow(
        question="請查詢 wmmta 的彙總值",
        knowledge="test schema",
        plan_agent=lambda *_: json.dumps(scalar_plan(metric)),
        sql_agent=lambda *_: sql,
        repair_agent=lambda *_: pytest.fail("Valid scalar SQL should not need repair"),
        execute_sql=execute,
    )

    assert result.plan["result_grain"] == "scalar"
    assert executed == [sql]


def test_normalise_query_plan_recognises_an_unlabelled_scalar_shape():
    plan = scalar_plan()
    del plan["result_grain"]

    result = normalise_query_plan(plan)

    assert result["result_grain"] == "scalar"
    assert validate_query_plan(result) == []


@pytest.mark.parametrize("changes", [{"top": 1}, {"group_by": None}, {"metric": "wmmta_moddt"}])
def test_normalise_query_plan_keeps_incomplete_grouped_queries_invalid(changes):
    plan = scalar_plan()
    del plan["result_grain"]

    result = normalise_query_plan(dict(plan, **changes))

    assert "result_grain" not in result
    assert validate_query_plan(result)


def test_grouped_plan_still_requires_a_stable_key():
    plan = scalar_plan()
    plan["result_grain"] = "grouped"

    assert "A stable entity key is required" in validate_query_plan(plan)
    assert "group_by must identify the requested entity grain" in validate_query_plan(plan)

    plan.update(entity_key=["wmmta_itemno"], group_by=["wmmta_itemno"])
    sql = (
        "SELECT wmmta_itemno, MAX(wmmta_moddt) FROM [HERAN].[dbo].[wmmta] "
        "GROUP BY wmmta_itemno"
    )

    assert validate_query_plan(plan) == []
    assert validate_sql(sql, plan) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"metric": "wmmta_moddt"},
        {"metric": "MAX(*)"},
        {"group_by": ["wmmta_itemno"]},
        {"display_fields": ["wmmta_itemno"]},
        {"top": 1},
        {"base_table": None},
    ],
)
def test_validate_query_plan_rejects_invalid_scalar_shape(changes):
    assert validate_query_plan(dict(scalar_plan(), **changes))


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT MIN(wmmta_moddt) FROM [HERAN].[dbo].[wmmta]",
        "SELECT MAX(wmmta_crtdt) FROM [HERAN].[dbo].[wmmta]",
        "SELECT MAX(wmmta_moddt) FROM [HERAN].[dbo].[wmmtb]",
        "SELECT TOP 1 MAX(wmmta_moddt) FROM [HERAN].[dbo].[wmmta]",
        "SELECT MAX(wmmta_moddt), COUNT(*) FROM [HERAN].[dbo].[wmmta]",
        "SELECT MAX(wmmta_moddt) FROM [HERAN].[dbo].[wmmta] GROUP BY wmmta_itemno",
        "SELECT MAX(wmmta_moddt) OVER () FROM [HERAN].[dbo].[wmmta]",
        "SELECT MAX(wmmta_moddt) FROM [HERAN].[dbo].[wmmta] CROSS JOIN [HERAN].[dbo].[wmmtb]",
    ],
)
def test_validate_sql_rejects_changes_to_the_scalar_aggregate(sql):
    assert validate_sql(sql, scalar_plan())


@pytest.mark.parametrize(
    ("question", "expected_end"),
    [
        ("二年內售價差異最大的產品？（查詢基準日：2025-08-20）", "2025-08-21"),
        ("過去三個月的出貨筆數", "2025-08-21"),
        ("過去三個月的出貨筆數，不含今天", "2025-08-20"),
        ("過去三個月的出貨筆數（查詢基準日：2025-06-30）", "2025-08-20"),
        ("過去三個月的出貨筆數，期間結束日不含 2025-08-20", "2025-08-20"),
    ],
)
def test_normalise_query_plan_includes_reference_day_for_rolling_periods(question, expected_end):
    plan = valid_plan()
    plan["date_range"]["end"] = "2025-08-20"

    result = normalise_query_plan(plan, question=question, reference_date=date(2025, 8, 20))

    assert result["date_range"]["end"] == expected_end


def test_individual_sales_ranking_excludes_pool_before_top():
    plan = valid_plan()
    plan.update(entity_key=["code"], group_by=["code"], metric="SUM(smdob_005)", top=5)
    plan["joins"].append({"table": "smrta", "join_type": "inner", "keys": ["ent", "site", "code"]})
    ranked = normalise_query_plan(plan, question="今年業績最好的五名業務")
    assert "smrta_002 <> N'其他'" in ranked["filters"]
    sql = "SELECT TOP 5 s.smrta_001 FROM smrta s WHERE s.smrta_002 <> ''"
    assert any("其他" in issue for issue in validate_sql(sql, ranked))
    for predicate in ("s.smrta_002 <> N'其他'", "[s].[smrta_002] != N'其他'"):
        assert not any("其他" in issue for issue in validate_sql(sql + " AND " + predicate, ranked))
    excluded = normalise_query_plan(plan, question="業績前五名業務，不含其他")
    assert excluded["filters"] == ranked["filters"]
    for question in ("業務排行含其他", "列出其他類別的業務業績"):
        assert normalise_query_plan(plan, question=question)["filters"] == plan["filters"]


def test_normalise_query_plan_uses_physical_salesperson_key():
    plan = valid_plan()
    plan["entity_key"] = ["code"]
    plan["group_by"] = ["code"]
    plan["joins"].append({"table": "smrta", "join_type": "inner", "keys": ["ent", "site", "code"]})

    result = normalise_query_plan(plan)

    assert result["entity_key"] == ["smrta_001"]
    assert result["group_by"] == ["smrta_001"]
    assert result["joins"][-1]["keys"] == ["ent", "site", "code"]


def test_parse_query_plan_accepts_json_code_fence():
    raw = "```json\n" + json.dumps(valid_plan()) + "\n```"

    assert parse_query_plan(raw) == valid_plan()


def test_parse_query_plan_rejects_non_object():
    with pytest.raises(QueryPlanValidationError, match="JSON object"):
        parse_query_plan("[1, 2, 3]")


def test_validate_query_plan_rejects_display_name_as_only_entity_key():
    plan = valid_plan()
    plan["entity_key"] = ["wmmta_itemname"]

    issues = validate_query_plan(plan)

    assert any("stable entity key" in issue for issue in issues)


def test_validate_query_plan_rejects_incomplete_compound_join():
    plan = valid_plan()
    plan["joins"][0]["keys"] = ["docno"]

    issues = validate_query_plan(plan)

    assert any("smdoa" in issue and "ent/site/docno" in issue for issue in issues)


def test_validate_query_plan_rejects_explicit_date_replaced_by_dynamic_date():
    plan = valid_plan()
    plan["date_range"]["start"] = "GETDATE()"

    issues = validate_query_plan(plan)

    assert any("explicit date" in issue.lower() for issue in issues)


def test_normalise_query_plan_accepts_common_llm_aliases_without_relaxing_keys():
    plan = {
        "intent": "sales by product",
        "metric": "SUM(smdob.smdob_qty)",
        "entity_key": "smdob.smdob_itemno",
        "display_fields": ["smdob.smdob_itemno", "wmmta.wmmta_itemname"],
        "base_table": "[HERAN].[dbo].[smdob]",
        "joins": [
            {
                "join_type": "INNER JOIN",
                "target_table": "[HERAN].[dbo].[smdoa]",
                "keys": [
                    "smdob.smdob_ent = smdoa.smdoa_ent",
                    "smdob.smdob_site = smdoa.smdoa_site",
                    "smdob.smdob_docno = smdoa.smdoa_docno",
                ],
            },
            {
                "join_type": "LEFT JOIN",
                "target_table": "wmmta",
                "keys": [
                    "smdob.smdob_ent = wmmta.wmmta_ent",
                    "smdob.smdob_site = wmmta.wmmta_site",
                    "smdob.smdob_itemno = wmmta.wmmta_itemno",
                ],
            },
        ],
        "filters": [],
        "date_range": {"field": "smdoa.smdoa_pstdt", "start": "2025-01-01", "end": "2025-04-01"},
        "group_by": ["smdob.smdob_itemno", "wmmta.wmmta_itemname"],
        "having": [],
        "order_by": [{"field": "SUM(smdob.smdob_qty)", "direction": "DESC"}],
        "limit": None,
        "null_policy": {},
    }

    normalised = normalise_query_plan(plan)

    assert normalised["entity_key"] == ["smdob_itemno"]
    assert normalised["date_range"]["column"] == "smdoa.smdoa_pstdt"
    assert normalised["top"] is None
    assert normalised["joins"][0]["table"] == "smdoa"
    assert normalised["joins"][0]["keys"] == ["ent", "site", "docno"]
    assert validate_query_plan(normalised) == []


def test_validate_query_plan_accepts_an_explicitly_unbounded_date_range():
    plan = valid_plan()
    plan["date_range"] = {"column": None, "start": None, "end": None}

    assert validate_query_plan(plan) == []


def test_normalise_query_plan_adds_an_unbounded_date_range_when_omitted():
    plan = valid_plan()
    plan.pop("date_range")

    normalised = normalise_query_plan(plan)

    assert normalised["date_range"] == {"column": None, "start": None, "end": None}
    assert validate_query_plan(normalised) == []


def test_normalise_query_plan_canonicalises_bracketed_group_fields():
    plan = valid_plan()
    plan["group_by"] = ["[HERAN].[dbo].[smdob].[smdob_itemno]"]

    normalised = normalise_query_plan(plan)

    assert normalised["group_by"] == ["smdob_itemno"]


def test_validate_sql_skips_date_predicates_for_an_unbounded_plan():
    plan = valid_plan()
    plan["date_range"] = {"column": None, "start": None, "end": None}
    sql = valid_sql().replace(
        "  AND smdoa.smdoa_pstdt >= '2025-01-01'\n"
        "  AND smdoa.smdoa_pstdt < '2026-01-01'\n",
        "",
    )

    assert validate_sql(sql, plan) == []


def valid_sql() -> str:
    return """
SELECT TOP 10
    smdob.smdob_itemno,
    MIN(wmmta.wmmta_itemname) AS product_name,
    COUNT(DISTINCT smdob.smdob_docno) AS metric
FROM [HERAN].[dbo].[smdob] AS smdob
JOIN [HERAN].[dbo].[smdoa] AS smdoa
  ON smdoa.smdoa_ent = smdob.smdob_ent
 AND smdoa.smdoa_site = smdob.smdob_site
 AND smdoa.smdoa_docno = smdob.smdob_docno
LEFT JOIN [HERAN].[dbo].[wmmta] AS wmmta
  ON wmmta.wmmta_ent = smdob.smdob_ent
 AND wmmta.wmmta_site = smdob.smdob_site
 AND wmmta.wmmta_itemno = smdob.smdob_itemno
WHERE smdoa.smdoa_stus = 'S'
  AND smdob.smdob_014 = '1'
  AND smdob.smdob_loc <> 'AU'
  AND smdoa.smdoa_pstdt >= '2025-01-01'
  AND smdoa.smdoa_pstdt < '2026-01-01'
GROUP BY smdob.smdob_ent, smdob.smdob_site, smdob.smdob_itemno
ORDER BY metric DESC;
"""


def test_validate_sql_accepts_plan_compliant_sql():
    assert validate_sql(valid_sql(), valid_plan()) == []


def test_validate_sql_rejects_missing_required_filter():
    sql = valid_sql().replace("  AND smdob.smdob_loc <> 'AU'\n", "")

    issues = validate_sql(sql, valid_plan())

    assert any("smdob_loc" in issue for issue in issues)


def test_validate_sql_rejects_inner_join_for_descriptive_table():
    sql = valid_sql().replace("LEFT JOIN [HERAN].[dbo].[wmmta]", "JOIN [HERAN].[dbo].[wmmta]")

    issues = validate_sql(sql, valid_plan())

    assert any("wmmta" in issue and "LEFT JOIN" in issue for issue in issues)


def test_validate_sql_rejects_incomplete_document_join():
    sql = valid_sql().replace(
        " AND smdoa.smdoa_site = smdob.smdob_site\n", ""
    )

    issues = validate_sql(sql, valid_plan())

    assert any("smdoa" in issue and "ent/site/docno" in issue for issue in issues)


def test_validate_sql_rejects_dynamic_date_for_explicit_range():
    sql = valid_sql().replace("'2025-01-01'", "GETDATE()", 1)

    issues = validate_sql(sql, valid_plan())

    assert any("date" in issue.lower() for issue in issues)


def test_run_sql_workflow_validates_plan_before_generating_sql():
    calls = []

    def plan_agent(question, knowledge):
        calls.append("plan")
        invalid = valid_plan()
        invalid["entity_key"] = ["wmmta_itemname"]
        return json.dumps(invalid)

    def sql_agent(*args):
        calls.append("sql")
        return valid_sql()

    with pytest.raises(QueryPlanValidationError, match="stable entity key"):
        run_sql_workflow(
            "查詢產品",
            knowledge="knowledge",
            plan_agent=plan_agent,
            sql_agent=sql_agent,
            repair_agent=lambda *args: valid_sql(),
            execute_sql=lambda sql: {"ok": True},
        )

    assert calls == ["plan"]


def test_run_sql_workflow_reports_stage_progress_through_one_callback():
    events = []

    result = run_sql_workflow(
        "查詢產品",
        knowledge="knowledge",
        plan_agent=lambda question, knowledge: json.dumps(valid_plan()),
        sql_agent=lambda question, plan, knowledge: valid_sql(),
        repair_agent=lambda *args: valid_sql(),
        execute_sql=lambda sql: {"ok": True, "result_markdown": "| product |"},
        on_stage=events.append,
    )

    assert result.repair_attempts == 0
    assert [(event["stage"], event["status"]) for event in events] == [
        ("planning", "started"),
        ("planning", "completed"),
        ("sql_generation", "started"),
        ("sql_generation", "completed"),
        ("validation", "passed"),
        ("execution", "started"),
        ("execution", "completed"),
        ("result_validation", "completed"),
    ]


@pytest.mark.parametrize("failure", [
    {"message": "connection unavailable", "error_type": "OperationalError"},
    {"message": "invalid column", "retryable": False},
    {"message": "login failed"},
    {"message": "permission denied"},
    {"message": "query timeout expired"},
    {"message": "unknown driver error"},
])
def test_non_sql_failure_does_not_request_a_rewrite(failure):
    events = []
    with pytest.raises(SqlWorkflowError):
        run_sql_workflow(
            "查詢產品", knowledge="knowledge",
            plan_agent=lambda *_: json.dumps(valid_plan()),
            sql_agent=lambda *_: valid_sql(),
            repair_agent=lambda *_: pytest.fail("SQL cannot fix this error"),
            execute_sql=lambda _: {"ok": False, **failure},
            on_stage=events.append,
        )
    assert events[-1]["stage"] == "execution"
    assert events[-1]["status"] == "failed"


@pytest.mark.parametrize(("state", "diagnostic", "repairable"), [
    ("42S22", "Invalid column name 'bad_name'. (207)", True),
    ("42000", "接近關鍵字時發生錯誤 (156)", True),
    ("42000", "SELECT permission denied (229)", False),
    ("HYT00", "Query timeout expired", False),
    ("28000", "Login failed (18456)", False),
])
def test_odbc_diagnostic_controls_repair(monkeypatch, state, diagnostic, repairable):
    from unittest.mock import Mock
    import pyodbc
    from backend import tools

    def read_sql(*args, **kwargs):
        try:
            raise pyodbc.Error(state, diagnostic)
        except pyodbc.Error as cause:
            raise tools.pd.errors.DatabaseError("Execution failed on sql 'SELECT 1'") from cause

    monkeypatch.setattr(tools, "load_mssql_config_from_db", lambda: {})
    monkeypatch.setattr(pyodbc, "connect", Mock())
    monkeypatch.setattr(tools.pd, "read_sql_query", read_sql)
    result = json.loads(tools.execute_sql_query("SELECT 1"))
    assert result["ok"] is False
    assert result["retryable"] is repairable
    assert diagnostic in result["message"]


@pytest.mark.parametrize(("replacement", "expected_executions"), [
    pytest.param(valid_sql().replace("SELECT TOP", "select   TOP").strip().rstrip(";"), 1, id="same-sql"),
    pytest.param(valid_sql().replace(" AS product_name", " AS item_name"), 2, id="same-error"),
])
def test_repeated_query_or_error_stops_repair(replacement, expected_executions):
    events, executed = [], []

    def execute(sql):
        executed.append(sql)
        return {"ok": False, "message": "invalid column 'missing'"}

    with pytest.raises(SqlWorkflowError, match="invalid column"):
        run_sql_workflow(
            "查詢產品", knowledge="knowledge",
            plan_agent=lambda *_: json.dumps(valid_plan()),
            sql_agent=lambda *_: valid_sql(),
            repair_agent=lambda *_: replacement,
            execute_sql=execute, on_stage=events.append,
        )
    assert len(executed) == expected_executions
    assert [e["attempt"] for e in events if e.get("attempt") and e["status"] == "started"] == [1]
    assert events[-1]["status"] == "failed"


def test_distinct_failures_share_two_repairs_without_a_phantom_third_attempt():
    events = []
    fixes = iter(["SELECT 1", valid_sql()])
    with pytest.raises(SqlWorkflowError, match="invalid column"):
        run_sql_workflow(
            "查詢產品", knowledge="knowledge",
            plan_agent=lambda *_: json.dumps(valid_plan()),
            sql_agent=lambda *_: "invalid SQL",
            repair_agent=lambda *_: next(fixes),
            execute_sql=lambda _: {"ok": False, "message": "invalid column"},
            on_stage=events.append,
        )
    assert [e["attempt"] for e in events if e["stage"] == "repair"] == [1, 1, 2, 2]
    assert events[-1] == {"stage": "execution", "status": "failed"}


def test_run_sql_workflow_reports_repair_progress_after_execution_failure():
    events = []
    executions = iter([
        {"ok": False, "message": "invalid column name"},
        {"ok": True, "result_markdown": "| repaired |"},
    ])

    result = run_sql_workflow(
        "查詢產品",
        knowledge="knowledge",
        plan_agent=lambda question, knowledge: json.dumps(valid_plan()),
        sql_agent=lambda question, plan, knowledge: valid_sql().replace("wmmta_itemname", "bad_name"),
        repair_agent=lambda sql, plan, issues, knowledge: valid_sql(),
        execute_sql=lambda sql: next(executions),
        on_stage=events.append,
    )

    assert result.repair_attempts == 1
    assert [(event["stage"], event["status"]) for event in events] == [
        ("planning", "started"),
        ("planning", "completed"),
        ("sql_generation", "started"),
        ("sql_generation", "completed"),
        ("validation", "passed"),
        ("execution", "started"),
        ("execution", "failed"),
        ("repair", "started"),
        ("repair", "completed"),
        ("validation", "passed"),
        ("execution", "started"),
        ("execution", "completed"),
        ("result_validation", "completed"),
    ]
    assert events[7]["attempt"] == 1


def test_run_sql_workflow_repairs_sql_before_execution():
    calls = []
    bad_sql = valid_sql().replace("  AND smdob.smdob_loc <> 'AU'\n", "")

    def plan_agent(question, knowledge):
        calls.append("plan")
        return json.dumps(valid_plan())

    def sql_agent(question, plan, knowledge):
        calls.append("sql")
        return bad_sql

    def repair_agent(sql, plan, issues, knowledge):
        calls.append(("repair", tuple(issues)))
        return valid_sql()

    def execute_sql(sql):
        calls.append("execute")
        return {"ok": True, "result_markdown": "ok"}

    result = run_sql_workflow(
        "查詢產品",
        knowledge="knowledge",
        plan_agent=plan_agent,
        sql_agent=sql_agent,
        repair_agent=repair_agent,
        execute_sql=execute_sql,
    )

    assert result.execution["ok"] is True
    assert result.repair_attempts == 1
    assert [item if isinstance(item, str) else item[0] for item in calls] == [
        "plan",
        "sql",
        "repair",
        "execute",
    ]


def test_run_sql_workflow_repairs_database_error_before_returning():
    calls = []

    def plan_agent(question, knowledge):
        return json.dumps(valid_plan())

    def sql_agent(question, plan, knowledge):
        return valid_sql().replace("wmmta_itemname", "bad_name")

    def repair_agent(sql, plan, issues, knowledge):
        calls.append(issues)
        return valid_sql()

    outcomes = iter([
        {"ok": False, "error_type": "DatabaseError", "message": "invalid column"},
        {"ok": True, "result_markdown": "ok"},
    ])

    result = run_sql_workflow(
        "查詢產品",
        knowledge="knowledge",
        plan_agent=plan_agent,
        sql_agent=sql_agent,
        repair_agent=repair_agent,
        execute_sql=lambda sql: next(outcomes),
    )

    assert result.execution["ok"] is True
    assert result.repair_attempts == 1
    assert any("invalid column" in issue for issue in calls[0])


def test_ollama_sql_stages_set_enough_context_for_the_schema(monkeypatch):
    from unittest.mock import Mock

    import backend.tools as tools

    model = Mock()
    load_model = Mock(return_value=model)
    build_agent = Mock()
    monkeypatch.setattr(tools, "handle_model", load_model)
    monkeypatch.setattr(tools.akasha, "agents", build_agent)

    cfg = {
        "model_name": "ollama:http://127.0.0.1:11434@gemma4:26b",
        "temperature": 0.0,
        "max_input_tokens": 64000,
        "max_output_tokens": 4096,
    }
    tools._build_sql_stage_agent(cfg, "stage prompt")

    load_model.assert_called_once_with(
        cfg["model_name"], temperature=0.0, max_output_tokens=4096
    )
    model.model_copy.assert_called_once_with(update={"num_ctx": 32_768})
    assert build_agent.call_args.kwargs["max_input_tokens"] == 24_576
    assert build_agent.call_args.kwargs["model"] is model.model_copy.return_value


@pytest.mark.parametrize(
    ("question", "draw_chart"),
    [("查詢產品", False), ("查詢產品並畫成長條圖", True), ("查詢產品，不用畫圖", False)],
)
def test_database_query_tool_wraps_the_staged_workflow(monkeypatch, question, draw_chart):
    import backend.tools as tools

    class FakeConnection:
        def close(self):
            pass

    stage_prompts = []

    def fake_stage_agent(cfg, system_prompt):
        stage_prompts.append(system_prompt)
        if "Query Plan stage" in system_prompt:
            return lambda **kwargs: json.dumps(valid_plan())
        if "SQL generation stage" in system_prompt:
            return lambda **kwargs: valid_sql()
        return lambda **kwargs: valid_sql()

    monkeypatch.setattr(tools, "get_connection", lambda: FakeConnection())
    monkeypatch.setattr(
        tools,
        "load_llm_config",
        lambda db: {
            "model_name": "test:model",
            "temperature": 0.0,
            "max_input_tokens": 4096,
            "max_output_tokens": 4096,
        },
    )
    monkeypatch.setattr(tools, "get_db_table_content", lambda: "verified knowledge")
    monkeypatch.setattr(tools, "_build_sql_stage_agent", fake_stage_agent)
    monkeypatch.setattr(tools, "execute_sql_query", lambda sql: {"ok": True, "result_markdown": "ok"})

    result = json.loads(tools.database_query_function(question))

    assert result["ok"] is True
    assert result["plan"]["metric"] == "COUNT_DISTINCT(smdob_docno)"
    assert result["repair_attempts"] == 0
    assert ("exec_python_code" in result.get("instruction", "")) is draw_chart
    assert len(stage_prompts) == 2
    assert "[HERAN].[dbo]" in stage_prompts[1]
    assert "TOP" in stage_prompts[1]


def test_parallel_repeats_share_a_result_but_different_questions_do_not(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import copy_context
    from threading import Event
    from unittest.mock import Mock
    from backend import tools

    entered, release = Event(), Event()
    executed = []

    def execute(sql):
        executed.append(sql)
        entered.set()
        assert release.wait(5)
        return {"ok": True, "result_markdown": str(len(executed))}

    def stage(_cfg, prompt):
        if "Query Plan stage" in prompt:
            return lambda **_: json.dumps(valid_plan())
        return lambda **_: valid_sql()

    monkeypatch.setattr(tools, "get_connection", Mock())
    monkeypatch.setattr(tools, "load_llm_config", lambda _: {})
    monkeypatch.setattr(tools, "_build_sql_stage_agent", stage)
    monkeypatch.setattr(tools, "execute_sql_query", execute)
    token = tools.sql_reply.set(tools.SqlReply("比較兩期銷售"))
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(copy_context().run, tools.database_query_function, "期間一")
            assert entered.wait(5)
            second = pool.submit(copy_context().run, tools.database_query_function, "期間一")
            release.set()
            assert json.loads(first.result())["result_markdown"] == "1"
            assert second.result() == first.result()
        other = json.loads(tools.database_query_function("期間二"))
        assert other["result_markdown"] == "2"
        assert len(executed) == 2
    finally:
        tools.sql_reply.reset(token)


def test_database_query_tool_creates_a_fresh_agent_for_every_repair(monkeypatch):
    from unittest.mock import Mock

    import backend.tools as tools

    monkeypatch.setattr(tools, "get_connection", Mock())
    monkeypatch.setattr(tools, "load_llm_config", Mock(return_value={}))
    monkeypatch.setattr(tools, "get_db_table_content", lambda: "verified knowledge")
    monkeypatch.setattr(tools, "execute_sql_query", Mock(return_value={"ok": True}))
    repair_agents = []

    def build_agent(_cfg, prompt):
        if "Query Plan stage" in prompt:
            return Mock(return_value=json.dumps(valid_plan()))
        if "SQL generation stage" in prompt:
            return Mock(return_value="invalid SQL")
        # The first fix resolves the SELECT error but still lacks required filters.
        result = valid_sql() if repair_agents else "SELECT 1"
        repair_agents.append(Mock(return_value=result))
        return repair_agents[-1]

    monkeypatch.setattr(tools, "_build_sql_stage_agent", build_agent)

    result = json.loads(tools.database_query_function("查詢產品"))

    assert result["ok"] is True
    assert result["repair_attempts"] == 2
    for agent in repair_agents:
        agent.assert_called_once()


def test_database_query_tool_forwards_workflow_stage_events_to_progress_sink(monkeypatch):
    import backend.tools as tools

    class FakeConnection:
        def close(self):
            pass

    events = []

    def fake_stage_agent(cfg, system_prompt):
        if "Query Plan stage" in system_prompt:
            return lambda **kwargs: json.dumps(valid_plan())
        return lambda **kwargs: valid_sql()

    monkeypatch.setattr(tools, "get_connection", lambda: FakeConnection())
    monkeypatch.setattr(
        tools,
        "load_llm_config",
        lambda db: {
            "model_name": "test:model",
            "temperature": 0.0,
            "max_input_tokens": 4096,
            "max_output_tokens": 4096,
        },
    )
    monkeypatch.setattr(tools, "get_db_table_content", lambda: "verified knowledge")
    monkeypatch.setattr(tools, "_build_sql_stage_agent", fake_stage_agent)
    monkeypatch.setattr(tools, "execute_sql_query", lambda sql: {"ok": True})

    token = tools.set_sql_workflow_progress_sink(events.append)
    try:
        result = json.loads(tools.database_query_function("查詢產品"))
    finally:
        tools.reset_sql_workflow_progress_sink(token)

    assert result["ok"] is True
    assert [event["stage"] for event in events] == [
        "planning",
        "planning",
        "sql_generation",
        "sql_generation",
        "validation",
        "execution",
        "execution",
        "result_validation",
    ]
