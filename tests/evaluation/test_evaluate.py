import json
import sys
from collections import Counter

import httpx
import pytest

import evaluate as ev
from backend.tests.conftest import client
from backend.tests.utils import login_user, register_user


def test_heartbeat_does_not_extend_evaluation_deadline(monkeypatch):
    monkeypatch.setattr(ev.time, "monotonic", lambda: 10)
    with pytest.raises(TimeoutError):
        list(ev.frames([": keep-alive", ""], deadline=10))
    assert list(ev.frames([": keep-alive", "", "data: {}", ""], deadline=11)) == [{}]


def test_real_api_with_isolated_agent(client):
    register_user(client, "evaluation@example.com", "fixture-only", "Evaluation")
    token = login_user(client, "evaluation@example.com", "fixture-only")
    client.headers["Authorization"] = "Bearer " + token
    c = case("G01")
    result = ev.score(c, ev.live_case(client, c, 30))
    assert result["complete"] and result["route_ok"] and not result["flags"]
    assert 0 <= result["first_s"] <= result["total_s"]
    assert "answer" not in result


def case(cid):
    return ev.select(ev.dataset(), [cid], [])[0]


def event(n, kind, **payload):
    return dict(version=1, type=kind, message_id=42, sequence=n, payload=payload)


def test_skill_loading_does_not_replace_data_tools():
    load = event(1, "tool_call", name="load_skill")
    query = event(2, "tool_call", name="database_query_workflow_tool")
    trace = {"events": [load, query, event(3, "answer_delta", delta="ok"), event(4, "done")]}
    result = ev.score(case("S01"), trace)
    assert result["route_ok"] and result["calls"] == ["load_skill", "sql"]
    assert not ev.score(case("S01"), {"events": [load]})["route_ok"]
    trace["events"][1] = event(2, "tool_call", name="documents_rag_tool")
    assert not ev.score(case("R01"), trace)["route_ok"]
    assert not ev.score(case("G01"), {"events": [load]})["route_ok"]


def test_dataset():
    rows = ev.dataset()
    assert Counter(x["group"] for x in rows) == {
        "sql": 10, "variant": 10, "general": 10, "rag": 10, "web": 5, "mixed": 5}
    assert case("S01")["question"] == case("S10")["question"]
    assert len(case("S07")["reference_sql"]) == 2
    for ids, groups in [(["S00"], []), ([], ["bad"]), (["R01"], ["web"])]:
        with pytest.raises(ValueError):
            ev.select(rows, ids, groups)


def test_replay_distinguishes_schema_lookup_execution_and_correctness():
    rows = ev.select(ev.dataset(), [], ["sql"])
    data = ev.replay(ev.HERE.parent / "text_to_sql_20260822T053815Z.json", rows)
    results = [ev.score(c, data[c["id"]]) for c in rows]
    assert results[0]["route_ok"] and results[0]["calls"].count("sql") == 5
    assert not results[7]["route_ok"] and not results[7]["complete"]
    assert results[0]["repairs"] is None
    assert results[0]["first_s"] is None
    assert all("answer" not in r and "correct" not in r for r in results)
    assert ev.summary(results)["人工正確"] == "—"


def test_repair_failure_and_no_leakage():
    trace = {"events": [
        event(1, "workflow_stage", stage="repair", status="started", attempt=1),
        event(2, "workflow_stage", stage="repair", status="failed", attempt=1),
        event(3, "tool_call", name="database_query_workflow_tool", arguments={"question": "PRIVATE"}),
        event(4, "tool_result", name="database_query_workflow_tool", result={"ok": False}),
        event(5, "answer_delta", delta="PRIVATE"),
        event(6, "done"),
    ]}
    r = ev.score(case("S01"), trace)
    assert r["complete"] and r["route_ok"] and r["repairs"] == 1
    assert not r["sql_ok"] and "sql_failure" in r["flags"]
    assert "PRIVATE" not in json.dumps(r)
    assert ev.score(case("G01"), trace)["extra_calls"] == 1


def test_png_and_sources_are_separate_checks():
    events = [event(1, "tool_call", name="documents_rag_tool"),
              event(2, "tool_call", name="exec_python_code"),
              event(3, "answer_delta", delta="ok"), event(4, "done")]
    assert "missing_png" in ev.score(case("M04"), {"events": events})["flags"]
    events[-1]["payload"]["files"] = [{"file_name": "chart.png"}]
    assert ev.score(case("M04"), {"events": events})["flags"] == []
    assert "nist.gov" in ev.score(case("M03"), {"events": events})["missing_terms"]


def test_live_resume_without_reposting(monkeypatch):
    requests = []
    clock = [1]
    monkeypatch.setattr(ev, "time", type("Clock", (), {
        "monotonic": lambda: clock[0], "sleep": lambda seconds: None,
    }))

    def handle(request):
        requests.append(request.url.path)
        if request.url.path == "/api/conversations":
            return httpx.Response(200, json={"id": 1})
        if request.url.path == "/api/messages":
            return httpx.Response(200, json={"reply": {"id": 42}})
        assert request.url.path == "/api/messages/42/stream"
        clock[0] += 1
        first = event(1, "thinking", text="ignore")
        part = [first] if request.url.params["after_sequence"] == "0" else [
            first, event(2, "answer_delta", delta="72"), event(3, "done")]
        return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in part))

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="https://test.invalid") as client:
        row = ev.score(case("G08"), ev.live_case(client, case("G08"), 60), True)
    assert requests.count("/api/messages") == 1
    assert row["first_s"] == 2 and row["answer"] == "72" and not row["flags"]


def test_review_and_comparison(tmp_path, monkeypatch, capsys):
    source = ev.HERE.parent / "text_to_sql_20260822T053815Z.json"
    monkeypatch.setattr(sys, "argv", ["evaluate", "--replay", str(source), "--case", "S02",
                                      "--output", str(tmp_path)])
    assert ev.main() == 0
    folder, = tmp_path.iterdir()
    review = ev.read(folder / "review.json")
    review["cases"]["S02"]["correct"] = True
    ev.write(folder / "review.json", review)
    monkeypatch.setattr(sys, "argv", ["evaluate", "--review", str(folder)])
    assert ev.main() == 0 and "1/1" in (folder / "report.md").read_text(encoding="utf8")
    ev.compare(folder, folder)
    assert "人工正確" in capsys.readouterr().out
    run = ev.read(folder / "run.json")
    other = tmp_path / "other"
    other.mkdir()
    ev.write(other / "run.json", dict(run, mode="live"))
    ev.write(other / "review.json", review)
    with pytest.raises(ValueError):
        ev.compare(folder, other)


def test_cli_live_no_registration_and_private_reports(tmp_path, monkeypatch):
    def handle(request):
        path = request.url.path
        if path == "/api/config":
            return httpx.Response(200, json={"app": {"version": "test"}})
        if path == "/api/auth/login":
            return httpx.Response(200, json={"access_token": "private-token"})
        assert request.headers["authorization"] == "Bearer private-token"
        if path == "/api/conversations":
            return httpx.Response(201, json={"id": 2})
        if path == "/api/messages":
            return httpx.Response(200, json={"reply": {"id": 42}})
        assert path == "/api/messages/42/stream"
        events = [event(1, "answer_delta", delta="private-answer"), event(2, "done")]
        return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))

    original = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **opts: original(transport=httpx.MockTransport(handle), **opts))
    monkeypatch.setenv("TEST_EMAIL", "test@example.com")
    monkeypatch.setenv("TEST_PASSWORD", "private-password")
    monkeypatch.setattr(sys, "argv", ["evaluate", "--live", "--base-url", "https://test.invalid",
                                      "--case", "G01", "--output", str(tmp_path)])
    assert ev.main() == 0
    folder, = tmp_path.iterdir()
    assert ev.read(folder / "run.json")["version"] == "test"
    for path in folder.iterdir():
        assert "private-" not in path.read_text(encoding="utf8")


def test_incomplete_or_out_of_order_trace_cannot_pass():
    for frames in [[event(1, "answer_delta", delta="72")],
                   [event(1, "answer_delta", delta="72"), event(3, "done")]]:
        r = ev.score(case("G08"), {"events": frames})
        assert not r["complete"] and r["flags"]
