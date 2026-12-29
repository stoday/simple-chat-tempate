import sqlite3

import pytest

from backend.conversation_history import prepare_history
from backend.database import CONVERSATION_SUMMARY_SQL, MESSAGE_EVENT_TABLE_SQL, MESSAGE_TABLE_SQL
from backend.token_budget import PROFILES, estimate


@pytest.fixture
def db():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.executescript(MESSAGE_TABLE_SQL + CONVERSATION_SUMMARY_SQL + MESSAGE_EVENT_TABLE_SQL)
    yield connection
    connection.close()


def add(db, question, answer="確認", conversation=1, status="completed"):
    with db:
        db.executemany(
            "INSERT INTO message(conversation_id, user_id, sender_type, content, status) VALUES (?,1,?,?,?)",
            [(conversation, "user", question, "completed"), (conversation, "assistant", answer, status)],
        )


def history(db, summarize, *, conversation=1, current=None, report=None, **options):
    cfg = dict(PROFILES[32768], model_name="ollama:gemma4:26b", context_window=32768,
               summary_enabled=True, summary_threshold=80, summary_tokens=1024, summary_keep_rounds=4)
    cfg.update(options)
    result = prepare_history(db, conversation, current, cfg, summarize, report or (lambda _: None))
    assert estimate(result) <= cfg["history_tokens"]
    return result


def test_history_marks_only_completed_erp_queries(db):
    add(db, "產品售價", "1000 元")
    add(db, "另一筆", "查詢失敗")
    db.executemany(
        """INSERT INTO message_event(message_id, sequence, event_type, payload_json, created_at)
           VALUES (?, 1, 'workflow_stage', ?, datetime('now'))""",
        [(2, '{"stage":"execution","status":"completed"}'), (4, '{"stage":"execution","status":"failed"}')],
    )
    text = history(db, None)
    assert "AI（本輪曾查詢 ERP，請區分各數值來源）: 1000 元" in text
    assert "AI: 查詢失敗" in text


def test_incremental_by_rounds_then_reuse_and_isolation(db):
    calls = []

    def summarize(prompt, cap):
        calls.append(prompt)
        return f"累計摘要版本{len(calls)}"

    for i in range(10):
        add(db, f"項目{i:02d}", "同意")
    assert "項目00" in history(db, summarize)
    assert not calls
    add(db, "項目10")
    result = history(db, summarize)
    assert "項目06" in calls[0] and "項目07" not in calls[0]
    assert "項目07" in result and "項目06" not in result
    assert history(db, summarize) == result
    assert len(calls) == 1
    add(db, "另一個對話", conversation=2)
    assert "累計摘要" not in history(db, summarize, conversation=2)
    assert "累計摘要" not in history(db, summarize, summary_enabled=False)
    for i in range(11, 18):
        add(db, f"項目{i:02d}")
    assert "累計摘要版本2" in history(db, summarize)
    assert "累計摘要版本1" in calls[1] and "項目07" in calls[1] and "項目00" not in calls[1]
    assert len(calls) == 2


def test_threshold_below_hard_limit_and_exclude_future(db):
    add(db, "原始需求" + "甲" * 3250)
    add(db, "最近的提問", "最近的答案")
    add(db, "本次提問", "待處理", status="pending")
    add(db, "之後的提問")
    prompts = []
    def summarize(prompt, cap):
        prompts.append(prompt)
        return "舊紀錄"
    assert "原始需求" in history(db, summarize, current=5, summary_threshold=95)
    assert not prompts
    result = history(db, summarize, current=5, summary_threshold=75)
    assert "最近的答案" in result and "舊紀錄" in result
    assert "本次提問" not in result + prompts[0] and "之後的提問" not in result + prompts[0]


@pytest.mark.parametrize("failure", ["empty", "exception", "oversize"])
def test_failed_second_chunk_preserves_checkpoint_and_retries(db, failure):
    add(db, "第一批" * 1400)
    history(db, lambda prompt, cap: "舊摘要")
    old = tuple(db.execute("SELECT * FROM conversation_summary").fetchone())
    add(db, "開頭" + "大型資料🚀" * 5100 + "尾端")
    add(db, "近期更正")
    events, prompts = [], []

    def broken(prompt, cap):
        assert estimate(prompt) <= 24576
        prompts.append(prompt)
        if len(prompts) == 1:
            return "未完成摘要"
        if failure == "exception":
            raise TimeoutError
        return "" if failure == "empty" else "長" * cap

    result = history(db, broken, report=events.append)
    assert "舊摘要" in result and "近期更正" in result and "未完成摘要" not in result
    assert len(prompts) == 2 and "未完成摘要" in prompts[1]
    assert "未完成" in events[-1]
    assert tuple(db.execute("SELECT * FROM conversation_summary").fetchone()) == old
    retried = []
    result = history(db, lambda p, n: retried.append(p) or "重試成功")
    assert "重試成功" in result and "近期更正" in result
    assert "開頭" in retried[0] and "尾端" in retried[-1]
    assert sum(p.count("🚀") for p in retried) == 5100


def test_pending_reply_does_not_get_skipped_forever(db):
    add(db, "等待完成", "未完成資料", status="pending")
    add(db, "後續" * 3000)
    history(db, lambda p, n: "部分摘要")
    db.execute("UPDATE message SET status='completed' WHERE status='pending'")
    seen = []
    history(db, lambda p, n: seen.append(p) or "完整摘要")
    assert any("未完成資料" in prompt for prompt in seen)
