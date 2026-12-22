import json
from unittest.mock import Mock

import pytest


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
    monkeypatch.setattr(tools, "load_llm_config", lambda db: {
        "model_name": "ollama:gemma4:26b", "embedding_model": "ollama:bge-large"})
    monkeypatch.setattr(tools, "get_rag_instance", lambda **kw: None)
    monkeypatch.setattr(tools, "_build_rag_data_sources", lambda: ["example.pdf"])
    rag = Mock()
    monkeypatch.setattr(tools.akasha, "RAG", rag)
    tools.documents_rag_function("文件")
    kw = rag.call_args.kwargs
    assert kw["model"] is load.return_value.model_copy.return_value
    assert kw["max_input_tokens"] == 3000
    assert kw["embeddings"] == "ollama:bge-large"


def test_skill_selects_only_verified_tables_and_preserves_rules(monkeypatch):
    from backend import prompt_skills, tools

    full = tools.get_db_table_content()
    monkeypatch.delenv("HERANCHAT_PROMPT_SKILLS", raising=False)
    assert prompt_skills.sql_knowledge("退貨單數", full) == full
    assert not prompt_skills.document_instruction("依《公司政策》回答")
    monkeypatch.setenv("HERANCHAT_PROMPT_SKILLS", "1")
    for text, keep, omit in [("退貨單數", "smsrb", "smdob"), ("銷售額", "smdob", "smsrb")]:
        prompt = prompt_skills.sql_knowledge(text, full)
        assert prompt.startswith(full.split("[Table]")[0])
        assert tools.describe_db_schema(keep) in prompt
        assert tools.describe_db_schema(omit) not in prompt
    for text in ["退貨和銷售額", "請查客戶銷售額", "wmmta 最新日期", "一般問題"]:
        assert prompt_skills.sql_knowledge(text, full) == full
    assert prompt_skills.sql_knowledge("退貨", "incomplete") == "incomplete"
    assert "documents_rag_tool" in prompt_skills.document_instruction("依《公司政策》回答")
    assert not prompt_skills.document_instruction("解釋 LEFT JOIN")


@pytest.mark.parametrize("values, empty", [([], True), ([None], True), ([0], False)])
def test_no_data_handling_uses_rows_not_markdown(client, monkeypatch, values, empty):
    import pyodbc
    from backend import tools

    monkeypatch.setattr(pyodbc, "connect", Mock())
    monkeypatch.setattr(tools.pd, "read_sql_query", lambda *_: tools.pd.DataFrame({"amount": values}))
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
