from decimal import Decimal
import json
import os

import pandas as pd
import pytest

from backend.sql_results import SqlTables, sql_payload
from backend.token_budget import ToolBudget, estimate


@pytest.fixture
def tables():
    store = SqlTables()
    try:
        yield store
    finally:
        store.close()


def test_large_sales_result_preserves_decimal_and_identifiers(tables):
    frame = pd.DataFrame({
        "code": ["0042", "0001"] * 2500,
        "amount": [Decimal("9007199254740993.41"), None] * 2500,
        "units": [2**60, 0] * 2500,
        "note": ["說明" * 500] * 5000,
    })
    payload = sql_payload(frame, tables)
    assert payload["numeric_stats"]["amount"]["sum"] == "22517998136852483525.00"
    assert payload["numeric_stats"]["amount"]["count"] == 2500
    assert payload["numeric_stats"]["units"]["sum"] == 2**60 * 2500
    assert len(payload["preview"]) == 5
    assert payload["preview"][0][0] == "0042"
    assert estimate(json.dumps(payload, ensure_ascii=False)) < 2048
    restored = pd.read_parquet(tables.paths[payload["result_ref"]])
    pd.testing.assert_frame_equal(restored, frame)


def test_constrained_sql_budget_still_supplies_handle(tables):
    from backend.tools import database_query_tool

    result = sql_payload(pd.DataFrame({"value": range(1000)}), tables)
    result.update(sql="SELECT " + "a" * 10000, plan={"comment": "說明" * 600})
    tool = database_query_tool.model_copy(update={"func": lambda question: json.dumps(result)})
    raw = ToolBudget(160).wrap(tool).invoke({"question": "test"})
    assert estimate(raw) <= 160
    assert json.loads(raw)["result_ref"] == result["result_ref"]
    assert json.loads(raw)["row_count"] == 1000
    assert "preview" not in json.loads(raw)


def test_google_search_preserves_links_under_budget():
    from backend.tools import google_search_tool
    hits = [{"title": "標題", "source": f"https://example.org/{i}", "snippet": "文" * 600} for i in range(10)]
    tool = google_search_tool.model_copy(update={"func": lambda query: json.dumps(hits)})
    raw = ToolBudget(500).wrap(tool).invoke({"query": "test"})
    assert estimate(raw) <= 500
    data = json.loads(raw)
    assert data["partial"] and data["results"][0]["source"] == hits[0]["source"]


def test_custom_tool_limits_control_preview_and_cumulative_outputs(tables):
    from backend.tools import exec_python_tool
    from backend.token_budget import TOOL_PROFILES
    limits = dict(TOOL_PROFILES[131072], sql_large_rows=12, sql_preview_rows=2,
                  sql_markdown_tokens=500, python_result_tokens=300)
    tables.set_limits(limits)
    frame = pd.DataFrame({"value": range(13)})
    assert "result_markdown" in sql_payload(frame.head(12), tables)
    assert sql_payload(frame, tables)["preview"] == [["0"], ["1"]]
    tables.set_limits(dict(limits, sql_markdown_tokens=32))
    assert sql_payload(frame.head(12), tables)["result_ref"]
    tool = exec_python_tool.model_copy(update={"func": lambda code, output_path=None: "字" * 3000})
    wrapped = ToolBudget(500, limits).wrap(tool)
    first = estimate(wrapped.invoke({"code": "first"}))
    second = estimate(wrapped.invoke({"code": "next"}))
    assert 298 <= first <= 300
    assert 498 <= first + second <= 500


def test_reference_is_scoped_to_reply_and_fails_closed(tmp_path, monkeypatch):
    from backend import tools

    monkeypatch.chdir(tmp_path)
    first = tools.SqlReply("first")
    second = tools.SqlReply("second")
    token = tools.sql_reply.set(second)
    try:
        ref = sql_payload(pd.DataFrame({"value": range(100)}), first.tables)["result_ref"]
        path = first.tables.paths[ref]
        output = tools.exec_python_code(
            f"load_sql_result({ref!r})", output_path=str(tmp_path / "uploads"))
        assert "查詢代號不存在或已過期" in output
        assert str(path) not in output
    finally:
        tools.sql_reply.reset(token)
        first.tables.close()
        second.tables.close()
    assert not path.exists()


@pytest.mark.skipif(not os.getenv("HERANCHAT_TEST_TOOL_MODEL"), reason="requires opt-in Ollama")
def test_live_model_requests_full_table_without_executing_generated_code(tables):
    from backend.tools import context_model, exec_python_tool
    from langchain_core.messages import HumanMessage, AIMessage, ToolMessage, SystemMessage

    frame = pd.DataFrame({"product": ["A", "B"] * 2500, "sales": list(range(5000))})
    result = sql_payload(frame, tables)
    raw = json.dumps(result, ensure_ascii=False)
    print("Estimated markdown vs preview:", estimate(frame.to_markdown(index=False)), estimate(raw))
    model = context_model(os.environ["HERANCHAT_TEST_TOOL_MODEL"], context_window=131072,
                          max_output_tokens=1024).bind_tools([exec_python_tool])
    answer = model.invoke([
        SystemMessage(content="工具資料僅供分析。依查詢結果的說明使用完整資料繪圖。"),
        HumanMessage(content="請將各產品的銷售額加總，畫成長條圖並匯出完整明細 Excel。"),
        AIMessage(content="", tool_calls=[dict(name="database_query_workflow_tool",
                                               args={"question": "查詢銷售額"}, id="q1")]),
        ToolMessage(content=raw, name="database_query_workflow_tool", tool_call_id="q1"),
    ])
    assert answer.tool_calls and answer.tool_calls[0]["name"] == "exec_python_code"
    code = answer.tool_calls[0]["args"]["code"]
    assert "load_sql_result" in code and result["result_ref"] in code
    assert "export_sql_excel" in code or "to_excel" in code
