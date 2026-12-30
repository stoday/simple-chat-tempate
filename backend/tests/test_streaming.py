import json
import threading
import time
import pytest

from fastapi.testclient import TestClient

from .test_messages import create_conversation
from .utils import (
    auth_header,
    bootstrap_admin_and_user,
    login_user,
    register_user,
)


def _parse_sse(body: str) -> list[dict]:
    events = []
    for frame in body.replace("\r\n", "\n").split("\n\n"):
        if not frame.strip() or frame.startswith(":"):
            continue
        fields = {}
        for line in frame.splitlines():
            name, _, value = line.partition(":")
            fields[name] = value.lstrip()
        events.append({"id": int(fields["id"]), "data": json.loads(fields["data"])})
    return events


def _wait_for_public_status(
    client: TestClient,
    token: str,
    conversation_id: int,
    message_id: int,
    expected: str,
    timeout: float = 3,
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(
            "/api/messages",
            params={"conversation_id": conversation_id, "include_assistant": True},
            headers=auth_header(token),
        )
        messages = response.json()["messages"]
        message = next(item for item in messages if item["id"] == message_id)
        if message["status"] == expected:
            return message
        time.sleep(0.02)
    raise AssertionError(f"message {message_id} did not reach public status {expected}")


def test_chart_retries_code_only_answer_and_attaches_all_outputs(client, monkeypatch, tmp_path):
    import backend.main as main
    import backend.tools as tools

    monkeypatch.chdir(tmp_path)
    calls = []

    def agent(*, question, include_thinking):
        calls.append(question)
        if len(calls) == 1:
            yield {"type": "answer", "data": "```python\nplt.pie([30, 70])\n```"}
            return
        output = tools.exec_python_tool.invoke({"code": """
from matplotlib import pyplot as plt
from PIL import Image
plt.pie([30, 70])
plt.show()
plt.close()
fig, ax = plt.subplots()
ax.plot([2, 4])
fig.savefig('line.svg')
fig.savefig('line.pdf')
plt.show()
fig.show()
plt.figure()
plt.bar(['A', 'B'], [3, 7])
Image.new('RGB', (20, 20)).save('other.webp')
with open('interactive.html', 'w') as page:
    page.write('<svg></svg>')
"""})
        assert "Traceback" not in output, output
        yield {"type": "tool", "data": {"name": "exec_python_code", "id": "plot", "content": output}}
        yield {"type": "answer", "data": "圖表已附上"}

    monkeypatch.setattr(main, "get_agent", lambda **_: agent)
    _, _, _, token = bootstrap_admin_and_user(client)
    conversation = create_conversation(client, token, "產品佔比")
    headers = auth_header(token)
    created = client.post("/api/messages", headers=headers, data={
        "content": "請繪製一個 30% 產品A佔比，70% 產品B佔比的圓餅圖",
        "conversation_id": str(conversation),
    })
    message_id = created.json()["reply"]["id"]
    stream = client.get(f"/api/messages/{message_id}/stream", headers=headers)
    terminal = _parse_sse(stream.text)[-1]["data"]
    assert terminal["type"] == "done"
    files = terminal["payload"].get("files", [])
    assert len(calls) == 2
    assert sorted(f["mime_type"] for f in files) == [
        "application/pdf", "image/png", "image/png", "image/svg+xml", "image/webp", "text/html",
    ]
    final = _wait_for_public_status(client, token, conversation, message_id, "completed")
    assert final["files"] == files
    assert "plt.pie" not in final["content"]
    for file in files:
        response = client.get("/chat_uploads/" + file["file_path"])
        assert response.is_success and response.content
        if file["mime_type"] == "image/png":
            assert response.content.startswith(b"\x89PNG")
        if file["mime_type"] in {"image/svg+xml", "text/html"}:
            assert response.headers["content-disposition"].startswith("attachment")


def test_akasha_publishes_partial_text_before_model_finishes(client, monkeypatch):
    import backend.main as main
    from langchain_ollama import ChatOllama
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk

    release = threading.Event()

    def generate(self, messages, **kwargs):
        yield ChatGenerationChunk(message=AIMessageChunk(content="第一段"))
        yield ChatGenerationChunk(message=AIMessageChunk(content="，"))
        assert release.wait(10)
        yield ChatGenerationChunk(message=AIMessageChunk(content="第二段"))

    monkeypatch.setattr(ChatOllama, "_stream", generate)
    agent = main.akasha.agents(model=ChatOllama(model="gemma4:26b"), stream=True)
    monkeypatch.setattr(main, "get_agent", lambda stream: agent)
    _, _, _, token = bootstrap_admin_and_user(client)
    cid = create_conversation(client, token, "逐段顯示")
    headers = auth_header(token)
    reply = client.post("/api/messages", data={"content": "測試", "conversation_id": cid}, headers=headers)
    mid = reply.json()["reply"]["id"]
    try:
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            pending = _wait_for_public_status(client, token, cid, mid, "pending")
            if pending["content"].startswith("第一段"):
                break
            time.sleep(0.05)
        else:
            pytest.fail("No visible text while Akasha was still generating")
    finally:
        release.set()
    done = _wait_for_public_status(client, token, cid, mid, "completed")
    assert done["content"] == "第一段，第二段"
    replay = _parse_sse(client.get(f"/api/messages/{mid}/stream", headers=headers).text)
    parts = [e["data"]["payload"]["delta"] for e in replay if e["data"]["type"] == "answer_delta"]
    assert len(parts) >= 2
    assert "".join(parts) == done["content"]


def test_tool_turn_discards_preamble_and_ignores_nested_tokens():
    from backend.live_answer import LiveAnswer
    from langchain_core.messages import AIMessageChunk, ToolMessage

    updates = [
        (AIMessageChunk(content="查詢中"), {"langgraph_node": "model"}),
        (AIMessageChunk(content="", tool_calls=[dict(name="sql", args={}, id="x")]), {"langgraph_node": "model"}),
        (AIMessageChunk(content="private SQL"), {"langgraph_node": "tools"}),
        (ToolMessage(content="result", tool_call_id="x"), {"langgraph_node": "tools"}),
        (AIMessageChunk(content="答案"), {"langgraph_node": "model"}),
    ]
    class Graph:
        def stream(self):
            yield from updates

    sent = []
    live = LiveAnswer(Graph(), sent.append)
    assert list(live.stream()) == updates
    live.finish("答案")
    assert sent == [{"delta": "查詢中"}, {"delta": "", "replace": True}, {"delta": "答案"}]


def test_agent_events_stream_with_one_versioned_contract(client: TestClient, monkeypatch):
    import backend.main as main

    class FakeAgent:
        def __call__(self, *, question: str, include_thinking: bool):
            assert question
            assert include_thinking is True
            yield {"type": "thinking", "data": "Checking records"}
            yield {
                "type": "tool",
                "data": {
                    "name": "lookup_customer",
                    "tool_call_id": "call-1",
                    "content": json.dumps(
                        {
                            "count": 2,
                            "api_key": "must-not-leak",
                            "details": "x" * 20_000,
                        }
                    ),
                },
            }
            yield {"type": "answer", "data": "Hello "}
            yield {"type": "answer", "data": "world"}

    monkeypatch.setattr(main, "get_agent", lambda stream=True: FakeAgent())
    monkeypatch.setattr(main, "_generate_conversation_title", lambda content: "Generated title")
    monkeypatch.setattr(main, "SIMULATED_REPLY_DELAY", 0)

    _, _, _, token = bootstrap_admin_and_user(client)
    conversation_id = create_conversation(client, token, "New Chat")
    created = client.post(
        "/api/messages",
        data={"content": "Stream this", "conversation_id": str(conversation_id)},
        headers=auth_header(token),
    )
    assert created.status_code == 200, created.text
    message_id = created.json()["reply"]["id"]

    streamed = client.get(
        f"/api/messages/{message_id}/stream",
        headers=auth_header(token),
    )

    assert streamed.status_code == 200
    assert streamed.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(streamed.text)
    assert [event["id"] for event in events] == [1, 2, 3, 4, 5, 6, 7]
    assert [event["data"]["type"] for event in events] == [
        "conversation_title",
        "thinking",
        "tool_call",
        "tool_result",
        "answer_delta",
        "answer_delta",
        "done",
    ]
    assert all(event["data"]["version"] == 1 for event in events)
    assert all(event["data"]["message_id"] == message_id for event in events)
    assert events[0]["data"]["payload"] == {"conversation_title": "Generated title"}
    assert events[1]["data"]["payload"] == {
        "kind": "summary",
        "text": "Checking records",
    }
    assert events[2]["data"]["payload"]["call_id"] == "call-1"
    assert events[3]["data"]["payload"]["call_id"] == "call-1"
    assert "must-not-leak" not in streamed.text
    assert "[REDACTED]" in streamed.text
    result_preview = events[2]["data"]["payload"]["result"]
    assert result_preview["truncated"] is True
    assert result_preview["original_size"] > 16_000
    assert result_preview["content_type"] == "application/json"
    assert events[4]["data"]["payload"] == {"delta": "Hello "}
    assert events[5]["data"]["payload"] == {"delta": "world"}
    assert events[6]["data"]["payload"] == {"conversation_title": "Generated title"}

    history = client.get(
        "/api/messages",
        params={"conversation_id": conversation_id, "include_assistant": True},
        headers=auth_header(token),
    )
    assistant = next(
        item for item in history.json()["messages"] if item["id"] == message_id
    )
    assert [event["type"] for event in assistant["events"]] == [
        "conversation_title",
        "thinking",
        "tool_call",
        "tool_result",
        "answer_delta",
        "answer_delta",
        "done",
    ]

    replayed = client.get(
        f"/api/messages/{message_id}/stream",
        params={"after_sequence": 4},
        headers=auth_header(token),
    )
    replay_events = _parse_sse(replayed.text)
    assert [event["id"] for event in replay_events] == [5, 6, 7]
    assert [event["data"]["type"] for event in replay_events] == [
        "answer_delta", "answer_delta", "done"
    ]


def test_stop_is_idempotent_and_replays_one_terminal_event(client: TestClient, monkeypatch):
    import backend.main as main

    monkeypatch.setattr(main, "SIMULATED_REPLY_DELAY", 30)
    _, _, _, token = bootstrap_admin_and_user(client)
    conversation_id = create_conversation(client, token, "Stop")
    created = client.post(
        "/api/messages",
        data={"content": "Stop this", "conversation_id": str(conversation_id)},
        headers=auth_header(token),
    )
    message_id = created.json()["reply"]["id"]

    first = client.post(f"/api/messages/{message_id}/stop", headers=auth_header(token))
    second = client.post(f"/api/messages/{message_id}/stop", headers=auth_header(token))

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["status"] == "stopped"
    assert second.json()["status"] == "stopped"
    assert second.json()["stopped_at"] == first.json()["stopped_at"]

    replayed = client.get(
        f"/api/messages/{message_id}/stream",
        headers=auth_header(token),
    )
    events = _parse_sse(replayed.text)
    assert [event["data"]["type"] for event in events] == ["stopped"]


def test_stop_preserves_partial_answer_and_discards_late_worker_output(
    client: TestClient, monkeypatch
):
    import backend.main as main

    release_worker = threading.Event()

    class SlowAgent:
        def __call__(self, *, question: str, include_thinking: bool):
            yield {"type": "answer", "data": "Useful partial"}
            release_worker.wait(timeout=2)
            yield {"type": "answer", "data": " must be discarded"}

    monkeypatch.setattr(main, "get_agent", lambda stream=True: SlowAgent())
    monkeypatch.setattr(main, "SIMULATED_REPLY_DELAY", 0)
    _, _, _, token = bootstrap_admin_and_user(client)
    conversation_id = create_conversation(client, token, "Late output")
    created = client.post(
        "/api/messages",
        data={"content": "Stop after partial", "conversation_id": str(conversation_id)},
        headers=auth_header(token),
    )
    message_id = created.json()["reply"]["id"]

    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        response = client.get(
            "/api/messages",
            params={"conversation_id": conversation_id, "include_assistant": True},
            headers=auth_header(token),
        )
        assistant = next(
            item for item in response.json()["messages"] if item["id"] == message_id
        )
        if assistant["content"] == "Useful partial":
            break
        time.sleep(0.02)
    else:
        raise AssertionError("partial answer was not persisted before timeout")

    stopped = client.post(
        f"/api/messages/{message_id}/stop", headers=auth_header(token)
    )
    release_worker.set()
    time.sleep(0.1)

    assert stopped.json()["status"] == "stopped"
    assert stopped.json()["content"] == "Useful partial"
    replayed = client.get(
        f"/api/messages/{message_id}/stream", headers=auth_header(token)
    )
    events = _parse_sse(replayed.text)
    assert [event["data"]["type"] for event in events] == [
        "answer_delta",
        "stopped",
    ]
    assert "must be discarded" not in replayed.text


def test_agent_failure_preserves_partial_answer_without_leaking_exception(
    client: TestClient, monkeypatch
):
    import backend.main as main

    class FailingAgent:
        def __call__(self, *, question: str, include_thinking: bool):
            yield {"type": "answer", "data": "Useful partial answer"}
            raise RuntimeError("provider traceback contains super-secret-value")

    monkeypatch.setattr(main, "get_agent", lambda stream=True: FailingAgent())
    monkeypatch.setattr(main, "_generate_conversation_title", lambda content: "Generated title")
    monkeypatch.setattr(main, "SIMULATED_REPLY_DELAY", 0)
    _, _, _, token = bootstrap_admin_and_user(client)
    conversation_id = create_conversation(client, token, "New Chat")
    created = client.post(
        "/api/messages",
        data={"content": "Fail safely", "conversation_id": str(conversation_id)},
        headers=auth_header(token),
    )
    message_id = created.json()["reply"]["id"]

    failed_message = _wait_for_public_status(
        client, token, conversation_id, message_id, "error"
    )
    assert failed_message["content"] == "Useful partial answer"

    replayed = client.get(
        f"/api/messages/{message_id}/stream",
        headers=auth_header(token),
    )
    events = _parse_sse(replayed.text)
    assert [event["data"]["type"] for event in events] == [
        "conversation_title",
        "answer_delta",
        "error",
    ]
    error_payload = events[-1]["data"]["payload"]
    assert error_payload == {
        "code": "assistant_generation_failed",
        "message": "Response generation failed.",
        "retryable": True,
        "stage": "generation",
    }
    assert "super-secret-value" not in replayed.text
    assert "Traceback" not in replayed.text


def test_stream_replay_requires_message_owner_and_events_follow_conversation_retention(
    client: TestClient, monkeypatch
):
    import backend.main as main

    monkeypatch.setattr(main, "SIMULATED_REPLY_DELAY", 30)
    _, _, _, owner_token = bootstrap_admin_and_user(client)
    register_user(client, "other@example.com", "password123", "Other")
    other_token = login_user(client, "other@example.com", "password123")
    conversation_id = create_conversation(client, owner_token, "Private stream")
    created = client.post(
        "/api/messages",
        data={"content": "Private", "conversation_id": str(conversation_id)},
        headers=auth_header(owner_token),
    )
    message_id = created.json()["reply"]["id"]
    client.post(f"/api/messages/{message_id}/stop", headers=auth_header(owner_token))

    missing_auth = client.get(f"/api/messages/{message_id}/stream")
    wrong_owner = client.get(
        f"/api/messages/{message_id}/stream", headers=auth_header(other_token)
    )
    assert missing_auth.status_code == 401
    assert wrong_owner.status_code == 403

    deleted = client.delete(
        f"/api/conversations/{conversation_id}", headers=auth_header(owner_token)
    )
    assert deleted.status_code == 200
    with main.get_connection() as connection:
        remaining = connection.execute(
            "SELECT COUNT(*) FROM message_event WHERE message_id = ?", (message_id,)
        ).fetchone()[0]
    assert remaining == 0


def test_sql_workflow_stage_events_are_streamed_through_existing_sse_contract(
    client, monkeypatch
):
    import backend.main as main
    import backend.tools as tools

    def fake_build_reply(*args, **kwargs):
        result_queue = args[-1]
        tools._emit_sql_workflow_stage(
            {"stage": "planning", "status": "started"}
        )
        tools._emit_sql_workflow_stage(
            {"stage": "planning", "status": "completed"}
        )
        result_queue.put(("event", ("answer_delta", {"delta": "Workflow answer"})))
        return "Workflow answer"

    monkeypatch.setattr(main, "build_reply", fake_build_reply)
    monkeypatch.setattr(main, "_generate_conversation_title", lambda content: "SQL workflow")
    monkeypatch.setattr(main, "SIMULATED_REPLY_DELAY", 0)

    _, _, _, token = bootstrap_admin_and_user(client)
    conversation_id = create_conversation(client, token, "New Chat")
    created = client.post(
        "/api/messages",
        data={"content": "查詢產品", "conversation_id": str(conversation_id)},
        headers=auth_header(token),
    )
    assert created.status_code == 200, created.text
    message_id = created.json()["reply"]["id"]

    streamed = client.get(
        f"/api/messages/{message_id}/stream",
        headers=auth_header(token),
    )

    assert streamed.status_code == 200
    events = _parse_sse(streamed.text)
    assert [event["data"]["type"] for event in events] == [
        "conversation_title",
        "workflow_stage",
        "workflow_stage",
        "answer_delta",
        "done",
    ]
    assert events[1]["data"]["payload"] == {
        "stage": "planning",
        "status": "started",
    }


def test_idle_heartbeat_is_not_an_event_or_a_second_generation(client, monkeypatch):
    from backend import main

    calls = []

    def slow_agent(**kwargs):
        calls.append(1)
        time.sleep(0.25)
        yield {"type": "answer", "data": "完成"}

    monkeypatch.setattr(main, "SSE_HEARTBEAT_SECONDS", 0.02)
    monkeypatch.setattr(main, "get_agent", lambda **kwargs: slow_agent)
    _, _, _, token = bootstrap_admin_and_user(client)
    cid = create_conversation(client, token, "Idle")
    reply = client.post("/api/messages", headers=auth_header(token),
                        data={"conversation_id": str(cid), "content": "測試"}).json()["reply"]
    url = f"/api/messages/{reply['id']}/stream"
    body = client.get(url, headers=auth_header(token)).text
    assert ": keep-alive\n\n" in body
    events = _parse_sse(body)
    assert [e["id"] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]["data"]["type"] == "done"
    replay = client.get(url + "?after_sequence=1", headers=auth_header(token))
    assert _parse_sse(replay.text) == events[1:]
    assert not client.get(url + f"?after_sequence={len(events)}", headers=auth_header(token)).text
    assert calls == [1]
    assert reply["id"] not in main.active_streams


def test_duplicate_sql_tool_calls_are_isolated_per_reply(client, monkeypatch):
    from backend import main, tools

    question = "哪個銷路最好？從 2025 年 11 月份來看"
    executions, results = [], []

    def execute(sql):
        executions.append(sql)
        if len(executions) == 1:
            return {"ok": False, "retryable": False, "message": "login failed"}
        return {"ok": True, "result_markdown": "recovered"}

    class ChatAgent:
        def __call__(self, **kwargs):
            for text in [question, question + "  "]:
                results.append(json.loads(tools.database_query_function(text)))
            yield {"type": "answer", "data": "Done"}

    monkeypatch.setattr(main, "get_agent", lambda **_: ChatAgent())
    monkeypatch.setattr(tools, "execute_sql_query", execute)
    _, _, _, token = bootstrap_admin_and_user(client)
    conversation_id = create_conversation(client, token, "Repeated SQL")
    for _ in range(2):
        response = client.post(
            "/api/messages", headers=auth_header(token),
            data={"content": question, "conversation_id": str(conversation_id)},
        )
        mid = response.json()["reply"]["id"]
        stream = client.get(f"/api/messages/{mid}/stream", headers=auth_header(token))
        stages = [e["data"]["payload"] for e in _parse_sse(stream.text)
                  if e["data"]["type"] == "workflow_stage"]
        assert sum(s["stage"] == "planning" and s["status"] == "started" for s in stages) == 1
    assert len(executions) == 2
    assert [r["ok"] for r in results] == [False, False, True, True]
    assert results[0]["retryable"] is False
    assert results[3]["result_markdown"] == "recovered"


def test_monthly_product_sales_uses_original_chat_question(client, monkeypatch):
    import backend.main as main
    import backend.tools as tools
    from .test_sql_workflow import valid_plan, valid_sql

    original = "哪個銷路最好？從 2025 年 11 月份來看"
    rewritten = "查詢 2025 年 11 月銷售額最高的銷售通路"
    invalid_plan = valid_plan()
    invalid_plan["filters"].append("smdoa_ud008 = smpta_001")
    tool_results = []
    executed_sql = []

    def stage_agent(_cfg, prompt):
        if "Query Plan stage" in prompt:
            return lambda **_: json.dumps(invalid_plan)
        return lambda **_: valid_sql()

    def execute_sql(sql):
        executed_sql.append(sql)
        return {"ok": True, "result_markdown": "Test product and sales totals"}

    class ChatAgent:
        def __call__(self, *, question, include_thinking):
            assert original in question
            tool_results.append(json.loads(tools.database_query_function(rewritten)))
            yield {"type": "answer", "data": "Done"}

    monkeypatch.setattr(main, "get_agent", lambda **_: ChatAgent())
    monkeypatch.setattr(tools, "_build_sql_stage_agent", stage_agent)
    monkeypatch.setattr(tools, "execute_sql_query", execute_sql)

    _, _, _, token = bootstrap_admin_and_user(client)
    conversation_id = create_conversation(client, token, "Monthly product sales")
    created = client.post(
        "/api/messages",
        data={"content": original, "conversation_id": str(conversation_id)},
        headers=auth_header(token),
    )
    assert created.status_code == 200
    message_id = created.json()["reply"]["id"]
    streamed = client.get(f"/api/messages/{message_id}/stream", headers=auth_header(token))

    assert streamed.status_code == 200
    assert len(tool_results) == 1
    assert tool_results[0]["ok"], tool_results[0]
    assert tool_results[0]["plan"]["group_by"] == ["smdob_itemno"]
    assert tool_results[0]["plan"]["date_range"] == {
        "column": "smdoa_pstdt", "start": "2025-11-01", "end": "2025-12-01"
    }
    assert len(executed_sql) == 1
    assert "SUM(d.smdob_005)" in executed_sql[0]
    assert "smpta" not in executed_sql[0].lower()


@pytest.mark.parametrize("large", [False, True])
def test_sql_chart_is_attached_to_the_live_reply_and_history(client, monkeypatch, tmp_path, large):
    import io
    import zipfile
    import pyodbc
    from unittest.mock import Mock
    from backend import main, tools
    from .test_sql_workflow import valid_plan, valid_sql

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "matplotlib"))
    result_table = "| product | sales |\n| --- | ---: |\n| A | 20 |\n| B | 10 |"
    queries = []
    cached_paths = []

    def stage_agent(_cfg, prompt):
        return lambda **_: json.dumps(valid_plan()) if "Query Plan stage" in prompt else valid_sql()

    def execute_sql(sql):
        queries.append(sql)
        return {"ok": True, "result_markdown": result_table}

    class ChartAgent:
        def __call__(self, *, question, include_thinking):
            assert "畫成長條圖" in question
            budget = tools.ToolBudget(4096)
            query = budget.wrap(tools.database_query_tool)
            raw = query.invoke({"question": "查產品銷售排行"})
            result = json.loads(raw)
            if large:
                assert result["ok"] and result["row_count"] == 5000
                assert result["numeric_stats"]["sales"]["sum"] == 75000
                assert "result_markdown" not in result and "last-record" not in raw
                assert len(result["preview"]) == 10 and len(raw.encode()) < 8192
                ref = result["result_ref"]
                cached_paths.extend(tools.sql_reply.get().tables.paths.values())
                assert cached_paths and all(p.exists() for p in cached_paths)
                assert all(not p.is_relative_to(main.UPLOAD_ROOT) for p in cached_paths)
                prep = (
                    f"df = load_sql_result({ref!r})\n"
                    "assert len(df) == 5000 and df.iloc[-1]['note'] == 'last-record'\n"
                    "assert df.iloc[0]['code'] == '00000'\n"
                    "series = df.groupby('product')['sales'].sum()\n"
                    "assert series.to_dict() == {'A':50000, 'B':25000}\n"
                    f"export_sql_excel({ref!r}, '銷售明細.xlsx')\n"
                    "print('x'*50000)\nprint('verified 75000')\n"
                    "plt.bar(series.index, series.values)\n"
                )
            else:
                assert result["result_markdown"] == result_table
                rows = [row.split("|")[1:3] for row in result["result_markdown"].splitlines()[2:]]
                prep = f"plt.bar({[r[0].strip() for r in rows]!r}, {[int(r[1]) for r in rows]!r})\n"
            output = budget.wrap(tools.exec_python_tool).invoke({
                "code": (
                    "import os\n"
                    "from matplotlib import pyplot as plt, font_manager as fm\n"
                    "font = os.environ['HERANCHAT_CHART_FONT']\n"
                    "assert font.endswith('TaipeiSansTCBeta-Regular.ttf')\n"
                    "fm.fontManager.addfont(font)\n"
                    "plt.rcParams['font.family'] = fm.FontProperties(fname=font).get_name()\n"
                    + prep +
                    "plt.title('產品銷售')\n"
                    "plt.ylabel('銷售金額')\n"
                    "plt.savefig('./backend/chat_uploads/產品 銷售.png')\n"
                ),
            })
            assert "Traceback" not in output, output
            if large:
                assert "verified 75000" in output and "銷售明細.xlsx" in output and "省略" in output
            assert "Glyph" not in output, output
            yield {"type": "tool", "data": {"name": "exec_python_code", "id": "plot", "content": output}}
            yield {"type": "answer", "data": "產品 A 的銷售額最高。"}

    monkeypatch.setattr(main, "get_agent", lambda **_: ChartAgent())
    monkeypatch.setattr(tools, "_build_sql_stage_agent", stage_agent)
    if large:
        def read_sql(sql, conn, **kwargs):
            queries.append(sql)
            return tools.pd.DataFrame({
                "product": ["A", "B"] * 2500, "sales": [20, 10] * 2500,
                "code": [f"{i:05}" for i in range(5000)],
                "note": ["=2+2"] * 4999 + ["last-record"],
            })
        monkeypatch.setattr(pyodbc, "connect", Mock())
        monkeypatch.setattr(tools.pd, "read_sql_query", read_sql)
    else:
        monkeypatch.setattr(tools, "execute_sql_query", execute_sql)

    _, _, admin, token = bootstrap_admin_and_user(client)
    if large:
        configured = client.patch("/api/admin/llm-config", headers=auth_header(admin), json={
            "model_name": "ollama:gemma4:26b", "context_window": 131072,
        })
        assert configured.json()["sql_preview_rows"] == 10
    conversation_id = create_conversation(client, token, "產品銷售")
    headers = auth_header(token)
    created = client.post(
        "/api/messages",
        data={"content": "查產品銷售排行並畫成長條圖" + ("，匯出 Excel" if large else ""),
              "conversation_id": str(conversation_id)},
        headers=headers,
    )
    assert created.status_code == 200, created.text
    message_id = created.json()["reply"]["id"]
    streamed = client.get(f"/api/messages/{message_id}/stream", headers=headers)
    assert streamed.status_code == 200, streamed.text
    terminal = _parse_sse(streamed.text)[-1]["data"]
    assert terminal["type"] == "done", terminal
    assert len(queries) == 1
    assert list(main.UPLOAD_ROOT.rglob("*.png"))
    files = terminal["payload"].get("files", [])
    assert len(files) == (2 if large else 1)
    if large:
        assert not any(p.exists() for p in cached_paths)
        book = next(f for f in files if f["file_name"] == "銷售明細.xlsx")
        data = client.get(f"/chat_uploads/{book['file_path']}").content
        with zipfile.ZipFile(io.BytesIO(data)) as workbook:
            sheet = workbook.read("xl/worksheets/sheet1.xml")
            assert sheet.count(b"<row ") == 5001 and b"<f>" not in sheet
    chart = next(f for f in files if f["file_name"].endswith(".png"))
    assert chart["file_name"] == "產品 銷售.png"
    assert chart["mime_type"] == "image/png"

    final = _wait_for_public_status(client, token, conversation_id, message_id, "completed")
    assert final["files"] == files
    assert "產品 A 的銷售額最高。" in final["content"]
    image = client.get(f"/chat_uploads/{chart['file_path']}")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.content.startswith(b"\x89PNG\r\n\x1a\n")
