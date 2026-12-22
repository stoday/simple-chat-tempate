import queue
import sqlite3
from unittest.mock import Mock

import pytest

from backend import rag_router as router


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.delenv("RAG_SIMILARITY_THRESHOLD", raising=False)
    monkeypatch.delenv("RAG_SIMILARITY_FLOOR", raising=False)
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE rag_file(file_path, file_name, index_status, indexed_embedding_model, created_at)")
    for path, name, status, model in [
        ("a.txt", "霧島旅行指南.txt", "indexed", "active"),
        ("b.txt", "程式設計.txt", "indexed", "active"),
        ("c.txt", "舊索引.txt", "indexed", "old"),
        ("d.txt", "待處理.txt", "pending", "active"),
        ("missing.txt", "已刪除.txt", "indexed", "active"),
    ]:
        db.execute("INSERT INTO rag_file VALUES (?,?,?,?,1)", (path, name, status, model))
        if path != "missing.txt":
            (tmp_path / path).touch()
    yield db, tmp_path, "active"
    db.close()


def test_chroma_cosine_filters_ineligible_sources_and_embeds_once(library, monkeypatch):
    import chromadb
    from chromadb.config import Settings
    _, root, _ = library
    directory = str(root / "index")
    client = chromadb.PersistentClient(path=directory, settings=Settings(anonymized_telemetry=False))
    collection = client.create_collection("langchain", embedding_function=None)
    collection.add(ids=["1", "2", "3"], documents=["山頂交通", "資料型別", "不應出現"],
                   embeddings=[[1., 0.], [0., 1.], [1., 0.]],
                   metadatas=[{"source": str(root / f"{p}.txt")} for p in "abc"])
    embed = Mock()
    embed.embed_query.return_value = [2., 0.]
    monkeypatch.setattr(router, "_embedding", lambda model: (embed, "ollama:test"))
    monkeypatch.setattr(router, "get_storage_directory", lambda *args: directory)
    selected = router.select_documents(*library, "怎麼上山？")
    assert selected.chunks.docs == ["山頂交通"]
    assert selected.chunks.metadatas == [{"source": "霧島旅行指南.txt"}]
    assert selected.score == pytest.approx(1)
    embed.embed_query.assert_called_once_with("怎麼上山？")


@pytest.mark.parametrize("question,score,reason", [
    ("到晨霧觀景台的第一班接駁車幾點開？", .61, "similarity"),
    ("到晨霧觀景台的第一班接駁車幾點開？", .2, "miss"),
    ("幫我寫開會提醒", .72, "miss"),
    ("早安", .2, "miss"),
    ("請概述《霧島旅行指南》", .1, "filename"),
    ("請概述《其他文件》", .99, "unknown_title"),
])
def test_threshold_and_title(library, monkeypatch, question, score, reason):
    _, root, _ = library
    nearest = Mock(return_value=[("k", "晨霧觀景台的接駁車", {"source": str(root / "a.txt")}, [1.], score)])
    monkeypatch.setattr(router, "_nearest", nearest)
    result = router.select_documents(*library, question)
    assert result.reason == reason
    if reason == "unknown_title":
        nearest.assert_not_called()
    else:
        expected = ["a.txt"] if reason == "filename" else ["a.txt", "b.txt"]
        assert sorted(p.name for p in nearest.call_args.args[2]) == expected


def test_no_index_empty_input_and_embedding_failure(library, monkeypatch):
    db, root, model = library
    nearest = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(router, "_nearest", nearest)
    assert router.select_documents(db, root, "new", "topic").reason == "empty"
    assert router.select_documents(*library, " ").reason == "empty"
    nearest.assert_not_called()
    assert router.select_documents(*library, "topic").reason == "unavailable"


def test_reply_runs_rag_only_on_selected_chunks(client, library, monkeypatch):
    from backend import main
    db, root, model = library
    monkeypatch.setattr(main, "RAG_UPLOAD_ROOT", root)
    cfg = {"embedding_model": model}
    events = queue.Queue()
    rag = Mock(return_value="六點二十分")
    monkeypatch.setattr(main, "documents_rag_function", rag)
    monkeypatch.setattr(router, "_nearest", lambda *args: [
        ("1", "晨霧觀景台的接駁車", {"source": str(root / "a.txt")}, [1.], .65)])
    main._document_context(db, cfg, "晚餐吃什麼", events)
    rag.assert_not_called()
    assert events.empty()
    answer = main._document_context(db, cfg, "晨霧觀景台的交通", events)
    assert "六點二十分" in answer and "霧島旅行指南.txt" in answer
    rag.assert_called_once()
    assert [events.get_nowait()[1][0] for _ in range(2)] == ["tool_call", "tool_result"]
