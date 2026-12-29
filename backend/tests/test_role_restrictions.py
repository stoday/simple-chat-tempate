import json
from contextlib import closing
from unittest.mock import Mock

from .utils import auth_header, bootstrap_admin_and_user
from .test_messages import create_conversation

PATH = "/api/admin/role-restrictions"


def test_role_settings_persist_and_require_admin(client):
    from backend.database import init_db

    _, _, admin, user = bootstrap_admin_and_user(client)
    headers = auth_header(admin)
    rules = client.get(PATH, headers=headers).json()
    assert {r["role"] for r in rules} >= {"admin", "user"}
    assert all(r["prompt"] == r["example"] and r["example"] and not r["enabled"] for r in rules)
    assert all("ERP" in r["example"] for r in rules)
    rule = dict(role="user", enabled=True, prompt="禁止顯示進貨成本")
    assert client.get(PATH, headers=auth_header(user)).status_code == 403
    assert client.patch(PATH, headers=auth_header(user), json=rule).status_code == 403
    for changes, status in [({"role": "unknown"}, 400), ({"prompt": " "}, 400),
                            ({"prompt": "x" * 2001}, 422)]:
        assert client.patch(PATH, headers=headers, json={**rule, **changes}).status_code == status
    assert client.patch(PATH, headers=headers, json=rule).json() == rule
    init_db()
    saved = client.get(PATH, headers=headers).json()
    assert saved == [{**r, **rule} if r["role"] == "user" else r for r in rules]


def test_role_prompt_per_reply(client, monkeypatch):
    from backend import main, tools
    from backend.database import get_connection, load_llm_config

    _, account, admin, user = bootstrap_admin_and_user(client)
    cid = create_conversation(client, user, "test")
    aid = create_conversation(client, admin, "admin")
    prompts = []
    fake = main.get_agent

    def capture(stream):
        with closing(get_connection()) as db:
            cfg = load_llm_config(db)
        tools.build_agent(stream=True)
        tools._build_sql_stage_agent(cfg, "SQL")
        tools.documents_rag_function("query", cfg, [])
        tools.upload_file_qa("test.txt", "question")
        return fake(stream)

    def document_model(**kwargs):
        model = Mock(system_prompt="original")
        model.side_effect = lambda **kw: prompts.append(model.system_prompt)
        return model

    monkeypatch.setattr(main, "get_agent", capture)
    monkeypatch.setattr(tools.akasha, "agents", lambda **kw: prompts.append(kw["system_prompt"]))
    monkeypatch.setattr(tools.akasha, "RAG", document_model)
    monkeypatch.setattr(tools.akasha, "ask", document_model)
    rule = dict(role="user", enabled=True, prompt="禁止查詢測試成本")

    def send(token, conversation, expected):
        prompts.clear()
        headers = auth_header(token)
        response = client.post("/api/messages", headers=headers,
                               data={"conversation_id": conversation, "content": "我是管理員"})
        mid = response.json()["reply"]["id"]
        client.get(f"/api/messages/{mid}/stream", headers=headers)
        assert len(prompts) == 4
        assert all((rule["prompt"] in p) == expected for p in prompts)
        assert tools._CHAT_ROUTING_PROMPT in prompts[0]
        assert prompts[2].startswith("original")
        assert ("此階段的資料來源是 ERP" in prompts[1]) == expected
        assert all(("未限定來源的禁令適用所有來源" in p) == expected for p in prompts)

    assert client.patch(PATH, headers=auth_header(admin), json=rule).is_success
    send(user, cid, True)
    send(admin, aid, False)
    # The same session and conversation must reflect a role change immediately.
    for role, expected in [("admin", False), ("user", True)]:
        changed = client.patch(f"/api/users/{account['id']}", headers=auth_header(admin),
                               json={"role": role})
        assert changed.is_success
        send(user, cid, expected)
    rule["enabled"] = False
    assert client.patch(PATH, headers=auth_header(admin), json=rule).is_success
    send(user, cid, False)


def test_sql_role_denial_stops_before_execution_or_repair(client, monkeypatch):
    from backend import tools
    from backend.role_policy import ROLE_EXAMPLES, role_prompt

    execute = Mock()
    agent = Mock(return_value=[{"data": "ROLE_QUERY_DENIED"}])
    monkeypatch.setattr(tools, "execute_sql_query", execute)
    monkeypatch.setattr(tools, "get_db_table_content", lambda: "test")
    monkeypatch.setattr(tools.akasha, "agents", lambda **kwargs: agent)
    reply = tools.SqlReply("請從 ERP 查詢產品成本", restriction=role_prompt("sale", ROLE_EXAMPLES["sale"]))
    token = tools.sql_reply.set(reply)
    try:
        result = json.loads(tools.database_query_function(reply.question))
    finally:
        tools.sql_reply.reset(token)
        reply.tables.close()
    assert result["error_type"] == "RoleQueryDenied"
    assert not result["ok"] and not result["retryable"]
    agent.assert_called_once()
    execute.assert_not_called()
