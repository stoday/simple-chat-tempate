from __future__ import annotations

from typing import Optional, Dict

_rag_indexing: bool = False
_rag_started_at: Optional[str] = None
_rag_indexed_files: Dict[int, str] = {}


def set_index_status(indexing: bool, started_at: Optional[str] = None) -> None:
    global _rag_indexing, _rag_started_at
    _rag_indexing = indexing
    if started_at is not None:
        _rag_started_at = started_at


def get_index_status() -> Dict[str, Optional[str] | bool]:
    return {"indexing": _rag_indexing, "started_at": _rag_started_at}


def set_indexed_files(file_ids: List[int], indexed_at: str) -> None:
    for file_id in file_ids:
        _rag_indexed_files[int(file_id)] = indexed_at


def get_indexed_files() -> Dict[int, str]:
    return dict(_rag_indexed_files)
