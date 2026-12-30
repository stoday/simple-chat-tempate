import json
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize("end,expected", [
    ("2024-03-01", "2024-02-01 至 2024-02-29（含首尾兩日）"),
    ("2024-02-01", None),
    (None, None),
])
def test_erp_display_period_preserves_exclusive_sql_boundary(client, monkeypatch, end, expected):
    from backend import tools

    plan = {"date_range": {"column": "smdoa_pstdt", "start": "2024-02-01", "end": end}}
    result = Mock(plan=plan, sql="SELECT 1", repair_attempts=0, execution={"ok": True})
    monkeypatch.setattr(tools, "run_sql_workflow", Mock(return_value=result))
    data = json.loads(tools.database_query_function("二月銷售額"))
    assert data["plan"] == plan
    assert data.get("display_period") == expected


def test_empty_category_ranking_explains_evidence_limit(client, monkeypatch):
    from backend import tools

    result = Mock(plan={"group_by": ["wmmta_ud012"]}, sql="SELECT 1", repair_attempts=0,
                  execution={"ok": True, "no_data": True})
    run = Mock(return_value=result)
    monkeypatch.setattr(tools, "run_sql_workflow", run)
    data = json.loads(tools.database_query_function("主要收入來自哪個產品類別？"))
    assert "無法判斷" in data["instruction"] and "產品別" in data["instruction"]
    assert not data["retryable"]
    run.assert_called_once()


@pytest.mark.parametrize("model", ["ollama:gemma4:26b", "ollama:http://localhost:11434@qwen3:8b",
                                   "ollama:gemma2:27b"])
def test_all_ollama_models_share_context(monkeypatch, model):
    from backend import tools

    load = Mock()
    monkeypatch.setattr(tools, "handle_model", load)
    assert tools.context_model("openai:gpt-test") == "openai:gpt-test"
    load.assert_not_called()
    assert tools.context_model(model) is load.return_value.model_copy.return_value
    load.assert_called_once_with(model, temperature=0.0, max_output_tokens=1024)
    load.return_value.model_copy.assert_called_once_with(update={"num_ctx": 32768})


def test_document_query_after_restart_uses_context_and_keeps_input_budget(client, monkeypatch):
    from backend import tools

    load = Mock()
    monkeypatch.setattr(tools, "handle_model", load)
    config = {"model_name": "ollama:gemma4:26b", "embedding_model": "ollama:bge-large"}
    rag = Mock()
    monkeypatch.setattr(tools.akasha, "RAG", rag)
    tools.documents_rag_function("查文件", config, object())
    kw = rag.call_args.kwargs
    assert kw["model"] is load.return_value.model_copy.return_value
    assert kw["search_type"] == "bm25"
    assert kw["max_input_tokens"] == 3000
    assert kw["embeddings"] == "ollama:bge-large"


def test_native_skill_instructions_are_scoped_to_one_request(client, monkeypatch):
    from akasha.agent.skills import DynamicSkillMiddleware
    from langchain.agents import create_agent
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from backend import tools

    monkeypatch.setattr(tools.akasha, "agents", lambda **kwargs: kwargs)
    config = tools.build_agent(stream=True)
    skills = config["skills"]
    assert [s.name for s in skills] == ["erp-query"]
    assert "documents_rag_tool" not in {tool.name for tool in config["tools"]}
    seen = []

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            expected = ["load_skill"]
            if len(seen) == 1:
                expected.append("database_query_workflow_tool")
            assert [t.name for t in tools] == expected
            return self

        def _generate(self, messages, **kwargs):
            seen.append(messages[0].content)
            return super()._generate(messages, **kwargs)

    model = Model(responses=[
        AIMessage(content="", tool_calls=[dict(name="load_skill", id="a",
                                              args={"reference": "erp-query"})]),
        AIMessage(content="ok"), AIMessage(content="hello"),
    ])
    agent = create_agent(model, middleware=[DynamicSkillMiddleware(skills)])
    agent.invoke({"messages": [("user", "查銷售額")]})
    fresh = tools.get_agent(stream=True)
    assert fresh is not config
    other = create_agent(model, middleware=[DynamicSkillMiddleware(fresh["skills"])])
    other.invoke({"messages": [("user", "你好")]})
    assert [skills[0].instructions.strip() in prompt for prompt in seen] == [False, True, False]


@pytest.mark.parametrize("values, empty", [([], True), ([None], True), ([0], False)])
def test_no_data_handling_uses_rows_not_markdown(client, monkeypatch, values, empty):
    import pyodbc
    from backend import tools

    monkeypatch.setattr(pyodbc, "connect", Mock())
    monkeypatch.setattr(tools.pd, "read_sql_query", lambda *_, **kw: tools.pd.DataFrame({"amount": values}))
    actual = json.loads(tools.execute_sql_query("SELECT 1"))
    assert actual["ok"] and actual["no_data"] is empty
    assert actual["row_count"] == len(values)


@pytest.mark.parametrize("original", [
    "查銷售額最高的產品類別，繪圖，並獨立上網搜尋市場趨勢",
    "請查禾聯 2025 年 11 月銷售額最高的產品及金額。",
])
def test_no_data_prevents_rephrased_sql_but_allows_search(client, monkeypatch, original):
    from types import SimpleNamespace
    from backend import tools

    run = Mock(return_value=SimpleNamespace(
        plan={}, sql="SELECT 1", repair_attempts=0,
        execution={"ok": True, "no_data": True, "result_markdown": "| amount |\n|---|"}))
    monkeypatch.setattr(tools, "run_sql_workflow", run)
    token = tools.sql_reply.set(tools.SqlReply(original))
    try:
        result = tools.database_query_function(original)
        assert tools.database_query_function("請重新查詢 " + original) == result
        data = json.loads(result)
        assert data["ok"] and not data["retryable"]
        assert "網路搜尋" in data["instruction"] and "exec_python_code" not in data["instruction"]
        run.assert_called_once()
    finally:
        tools.sql_reply.reset(token)
