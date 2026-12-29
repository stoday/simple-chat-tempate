"""Select evidence from the persisted Akasha 1.8.4 index before generation."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import logging
import os
from pathlib import Path
import re
import time

import numpy as np
import httpx
from .token_budget import AGENT_TIMEOUT_SECONDS
from akasha.helper import separate_name
from akasha.helper.handle_objects import handle_embeddings_and_name
from akasha.utils.base import DEFAULT_CHUNK_SIZE
from akasha.utils.db.db_structure import dbs, get_storage_directory

from .rag_library import get_searchable_rag_files


logger = logging.getLogger(__name__)


@dataclass
class Selection:
    chunks: dbs | None = None
    reason: str = "empty"
    score: float | None = None


def _terms(text: str) -> set[str]:
    text = text.casefold()
    terms = set(re.findall(r"[a-z][a-z0-9_-]{2,}", text))
    for word in re.findall(r"[\u3400-\u9fff]+", text):
        terms.update(word[i:i+2] for i in range(len(word) - 1))
    return terms


@lru_cache(maxsize=4)
def _embedding(model: str):
    adapter, name = handle_embeddings_and_name(model)
    if name.startswith("ollama:"):
        # Keep an unavailable embedding service from blocking normal chat.
        adapter = type(adapter)(model=adapter.model, base_url=adapter.base_url,
                                client_kwargs={"timeout": httpx.Timeout(AGENT_TIMEOUT_SECONDS, connect=8)})
    return adapter, name


def _nearest(question: str, model: str, paths: list[Path]):
    import chromadb
    from chromadb.config import Settings

    adapter, name = _embedding(model)
    directory = get_storage_directory(paths[0].parent, DEFAULT_CHUNK_SIZE, *separate_name(name))
    if not (Path(directory) / "chroma.sqlite3").is_file():
        raise FileNotFoundError("Missing Akasha index")
    client = chromadb.PersistentClient(path=directory, settings=Settings(anonymized_telemetry=False))
    collection = client.get_collection("langchain", embedding_function=None)
    query = np.asarray(adapter.embed_query(question), dtype=float)
    sources = sorted({s for path in paths for s in (str(path), path.as_posix())})
    result = collection.query(
        query_embeddings=[query.tolist()], n_results=8,
        where={"source": {"$in": sources}},
        include=["documents", "metadatas", "embeddings"],
    )
    for key, text, meta, vector in zip(*(result[k][0] for k in
                                        ("ids", "documents", "metadatas", "embeddings"))):
        norm = np.linalg.norm(query) * np.linalg.norm(vector)
        if norm > 0 and text:
            score = float(np.dot(query, vector) / norm)
            if np.isfinite(score):
                yield key, text, meta, vector, score


def select_documents(db, root: Path, model: str, question: str) -> Selection:
    if not question.strip():
        return Selection()
    started = time.monotonic()
    try:
        names = get_searchable_rag_files(db, root, model)
        if not names:
            return Selection()
        titles = re.findall(r"《([^》]+)》", question.casefold())
        specified = []
        for path in names:
            name = names[path].casefold()
            stem = Path(name).stem
            if (name in question.casefold() or stem in titles or
                    (len(stem) >= 4 and stem in question.casefold())):
                specified.append(path)
        if titles and not specified:
            return Selection(reason="unknown_title")
        candidates = specified or list(names)
        allowed = {str(p): names[p] for p in candidates}
        terms = _terms(question)
        threshold = float(os.getenv("RAG_SIMILARITY_THRESHOLD", "0.80"))
        floor = float(os.getenv("RAG_SIMILARITY_FLOOR", "0.55"))
        if not 0 <= floor <= threshold <= 1:
            raise ValueError("Invalid similarity thresholds")
        matches = []
        best = None
        for key, text, meta, vector, score in _nearest(question, model, candidates):
            name = allowed.get(str(Path(meta["source"])))
            if not name:
                continue
            best = score if best is None else max(score, best)
            if not specified and score < threshold:
                if score < floor:
                    continue
                common = terms & _terms(name + " " + text)
                if len(common) < 2 and not any(len(t) >= 4 for t in common):
                    continue
            matches.append((score, key, text, dict(meta, source=name), vector))
        if not matches:
            return Selection(reason="miss" if best is not None else "missing_index", score=best)
        selected = dbs()
        for _, key, text, meta, vector in sorted(matches, key=lambda m: -m[0])[:5]:
            selected.ids.append(key)
            selected.docs.append(text)
            selected.metadatas.append(meta)
            selected.embeds.append(list(vector))
        selected.vis.update(selected.ids)
        return Selection(selected, "filename" if specified else "similarity", best)
    except Exception as exc:
        logger.warning("Vector lookup unavailable (%s)", type(exc).__name__)
        return Selection(reason="unavailable")
    finally:
        logger.info("Vector lookup duration %.3fs", time.monotonic() - started)
