from fastapi.testclient import TestClient

from .utils import auth_header, login_user, register_user


def test_admin_can_configure_embedding_model(client: TestClient):
    register_user(client, "admin@example.com", "password123", "Admin")
    token = login_user(client, "admin@example.com", "password123")
    headers = auth_header(token)

    initial = client.get("/api/admin/llm-config", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["embedding_model"] == "gemini:gemini-embedding-001"

    updated = client.patch(
        "/api/admin/llm-config",
        json={"embedding_model": "openai:text-embedding-3-small"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["embedding_model"] == "openai:text-embedding-3-small"

    persisted = client.get("/api/admin/llm-config", headers=headers)
    assert persisted.json()["embedding_model"] == "openai:text-embedding-3-small"

    updated = client.patch("/api/admin/llm-config", headers=headers,
                           json={"model_name": "ollama:gemma4:26b"})
    assert updated.json()["max_input_tokens"] == 24576
    assert updated.json()["max_output_tokens"] == 6144
    assert client.get("/api/admin/llm-config", headers=headers).json() == updated.json()


def test_ollama_profiles_and_manual_limits(client):
    from backend import tools
    register_user(client, "admin@example.com", "password123", "Admin")
    headers = auth_header(login_user(client, "admin@example.com", "password123"))
    path = "/api/admin/llm-config"
    for size, inputs, outputs in [(32768, 24576, 6144), (65536, 53248, 8192),
                                  (131072, 114688, 8192), (262144, 229376, 16384)]:
        res = client.patch(path, headers=headers, json={
            "model_name": "ollama:gemma4:26b", "context_window": size, "auto_budget": True})
        assert res.status_code == 200, res.text
        cfg = client.get(path, headers=headers).json()
        assert (cfg["context_window"], cfg["max_input_tokens"], cfg["max_output_tokens"]) == (size, inputs, outputs)
        assert cfg["auto_tool_budget"]
        assert cfg["sql_result_tokens"] == cfg["python_result_tokens"] == size // 16
        assert cfg["search_result_tokens"] == cfg["sql_markdown_tokens"] == size // 32
        assert cfg["sql_preview_rows"] == {32768: 3, 65536: 5, 131072: 10, 262144: 20}[size]
        assert cfg["sql_large_rows"] == 25 * (size // 32768)
    assert client.patch(path, headers=headers, json={"context_window": 999}).status_code == 422
    assert client.patch(path, headers=headers, json={"auto_budget": False, "tool_tokens": 229376}).status_code == 422
    assert client.patch(path, headers=headers, json={"auto_budget": False, "max_output_tokens": 16385}).status_code == 422
    assert client.get(path, headers=headers).json() == cfg
    assert cfg["summary_enabled"] and cfg["summary_threshold"] == 80
    assert client.patch(path, headers=headers, json={"summary_threshold": 101}).status_code == 422
    memory = {"summary_enabled": False, "summary_threshold": 75,
              "summary_tokens": 2048, "summary_keep_rounds": 3}
    assert client.patch(path, headers=headers, json=memory).status_code == 200
    manual = {"auto_budget": False, "max_output_tokens": 7000, "agent_rounds": 13,
              "history_rounds": 18, "history_tokens": 32000, "tool_tokens": 50000, "rag_tokens": 4000}
    assert client.patch(path, headers=headers, json=manual).status_code == 200
    saved = client.get(path, headers=headers).json()
    assert all(saved[k] == v for k, v in manual.items())
    assert all(saved[k] == v for k, v in memory.items())
    agent = tools.build_agent()
    assert (agent.model_obj.num_ctx, agent.model_obj.num_predict, agent.max_round) == (262144, 7000, 13)
    assert saved["sql_result_tokens"] == 12500 and saved["sql_output_tokens"] == 7000
    for invalid in ({"sql_preview_rows": 0}, {"sql_large_rows": 10}, {"sql_result_tokens": 300},
                    {"python_result_tokens": 50001}, {"file_output_tokens": 7001}):
        assert client.patch(path, headers=headers, json={"auto_tool_budget": False, **invalid}).status_code == 422
    custom = dict(auto_tool_budget=False, sql_preview_rows=7, sql_large_rows=30,
                  sql_result_tokens=2500, sql_markdown_tokens=1300, python_result_tokens=1200,
                  search_result_tokens=800, sql_output_tokens=2000, file_output_tokens=1000)
    assert client.patch(path, headers=headers, json=custom).status_code == 200
    assert client.patch(path, headers=headers, json={"auto_budget": True, "context_window": 131072}).is_success
    saved = client.get(path, headers=headers).json()
    assert all(saved[k] == v for k, v in custom.items())
    assert tools._build_sql_stage_agent(saved, "stage").model_obj.num_predict == 2000
    restored = client.patch(path, headers=headers, json={"auto_tool_budget": True}).json()
    assert restored["sql_result_tokens"] == 8192 and restored["sql_preview_rows"] == 10


def test_capacity_probe_reports_actual_without_saving(client, monkeypatch):
    import httpx
    import json
    register_user(client, "admin@example.com", "password123", "Admin")
    headers = auth_header(login_user(client, "admin@example.com", "password123"))
    path = "/api/admin/llm-config"
    before = client.get(path, headers=headers).json()
    payload = {"model_name": "ollama:http://localhost:11434@gemma4:26b", "context_window": 131072}
    assert client.post(path + "/test-context", json=payload).status_code in (401, 403)
    def respond(self, request):
        if request.url.path == "/api/generate":
            assert json.loads(request.content)["options"]["num_ctx"] == 131072
            return httpx.Response(200, json={"done": True, "eval_count": 20, "eval_duration": 500000000,
                                            "load_duration": 1250000000})
        assert request.url.path == "/api/ps"
        return httpx.Response(200, json={"models": [{"name": "gemma4:26b", "context_length": actual,
                                                    "size_vram": 90, "size": 100}]})
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    for actual in (32768, 131072, None):
        data = client.post(path + "/test-context", headers=headers, json=payload).json()
        assert data["actual"] == actual and data["ok"] == (actual == 131072)
        assert (data["gpu_percent"], data["tokens_per_second"], data["load_seconds"]) == (90, 40, 1.25)
    assert client.get(path, headers=headers).json() == before


def test_admin_can_test_configured_llm_model(client: TestClient, monkeypatch):
    import backend.main as main

    register_user(client, "admin@example.com", "password123", "Admin")
    token = login_user(client, "admin@example.com", "password123")
    headers = auth_header(token)

    class FakeModel:
        pass

    seen = {}

    def fake_handle_model(model_name, **kwargs):
        seen["model_name"] = model_name
        return FakeModel()

    def fake_call_model(model, prompt, **kwargs):
        seen["prompt"] = prompt
        return "測試成功"

    monkeypatch.setattr(main, "handle_model", fake_handle_model)
    monkeypatch.setattr(main, "call_model", fake_call_model)

    response = client.post(
        "/api/admin/llm-config/test",
        json={"model_name": "openai:gpt-test"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "detail": "LLM model test succeeded."}
    assert seen == {"model_name": "openai:gpt-test", "prompt": "測試"}


def test_admin_can_test_configured_embedding_model(client: TestClient, monkeypatch):
    import backend.main as main

    register_user(client, "admin@example.com", "password123", "Admin")
    token = login_user(client, "admin@example.com", "password123")
    headers = auth_header(token)

    class FakeEmbeddings:
        def embed_query(self, prompt):
            assert prompt == "測試"
            return [0.1, 0.2, 0.3]

    seen = {}

    def fake_handle_embeddings(model_name, **kwargs):
        seen["model_name"] = model_name
        return FakeEmbeddings()

    monkeypatch.setattr(main, "handle_embeddings", fake_handle_embeddings)

    response = client.post(
        "/api/admin/embedding-config/test",
        json={"embedding_model": "openai:text-embedding-test"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "detail": "Embedding model test succeeded."}
    assert seen == {"model_name": "openai:text-embedding-test"}


def test_model_test_reports_provider_failure(client: TestClient, monkeypatch):
    import backend.main as main

    register_user(client, "admin@example.com", "password123", "Admin")
    token = login_user(client, "admin@example.com", "password123")
    headers = auth_header(token)

    def fail_handle_model(*args, **kwargs):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(main, "handle_model", fail_handle_model)

    response = client.post(
        "/api/admin/llm-config/test",
        json={"model_name": "openai:gpt-test"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert "provider unavailable" in response.json()["detail"]
