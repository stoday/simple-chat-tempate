"""Ollama context profiles shared by the settings API and inference paths."""

from functools import wraps
import json
from threading import Lock

OLLAMA_CONTEXT = 32_768
AGENT_TIMEOUT_SECONDS = 300
TOOL_PROFILES = {}
for size, single, search, preview, rows, sql_output, file_output in [
    (32_768, 2048, 1024, 3, 25, 4096, 3072),
    (65_536, 4096, 2048, 5, 50, 4096, 3072),
    (131_072, 8192, 4096, 10, 100, 4096, 4096),
    (262_144, 16384, 8192, 20, 200, 8192, 8192),
]:
    TOOL_PROFILES[size] = dict(
        sql_result_tokens=single, python_result_tokens=single, search_result_tokens=search,
        sql_markdown_tokens=single // 2, sql_preview_rows=preview, sql_large_rows=rows,
        sql_output_tokens=sql_output, file_output_tokens=file_output,
    )

PROFILES = {}
for size, output, history, tools, rag in [
    (32_768, 6144, 6144, 8192, 3000),
    (65_536, 8192, 12288, 24576, 8192),
    (131_072, 8192, 32768, 49152, 16384),
    (262_144, 16384, 65536, 98304, 32768),
]:
    PROFILES[size] = dict(
        max_input_tokens=size - output - size // 16, max_output_tokens=output,
        reserve_tokens=size // 16, history_tokens=history, tool_tokens=tools,
        rag_tokens=rag, history_rounds=10, agent_rounds=10,
    )


def is_ollama(model: str) -> bool:
    return model.lower().startswith("ollama:")


def is_gemma26(model: str) -> bool:
    provider, _, target = model.lower().partition(":")
    return provider == "ollama" and target.rsplit("@", 1)[-1] == "gemma4:26b"


def tool_limits(cfg: dict) -> dict:
    profile = TOOL_PROFILES[cfg["context_window"]]
    total = cfg["tool_tokens"]
    output = cfg["max_output_tokens"]
    if cfg.get("auto_tool_budget", True):
        single = min(profile["sql_result_tokens"], max(1, total // 4))
        return {
            **profile, "sql_result_tokens": single, "python_result_tokens": single,
            "search_result_tokens": max(1, single // 2), "sql_markdown_tokens": max(1, single // 2),
            "sql_output_tokens": min(profile["sql_output_tokens"], output),
            "file_output_tokens": min(profile["file_output_tokens"], output, total),
        }
    limits = {key: cfg.get(key, value) for key, value in profile.items()}
    if max(limits[k] for k in ("sql_result_tokens", "python_result_tokens", "search_result_tokens",
                               "file_output_tokens")) > total:
        raise ValueError("單次工具上限不可超過工具結果總預算。")
    if limits["sql_markdown_tokens"] > limits["sql_result_tokens"]:
        raise ValueError("Markdown 壓縮門檻不可超過單次 SQL 結果上限。")
    if limits["sql_preview_rows"] > limits["sql_large_rows"]:
        raise ValueError("SQL 預覽筆數不可超過大表判斷筆數。")
    if max(limits["sql_output_tokens"], limits["file_output_tokens"]) > output:
        raise ValueError("SQL Agent 與檔案問答輸出不可超過模型最大輸出。")
    return limits


def budgeted(cfg: dict, *, output_limit: int | None = None) -> dict:
    if not is_ollama(cfg["model_name"]):
        return cfg
    context = cfg.get("context_window", OLLAMA_CONTEXT)
    profile = PROFILES[context]
    result = {**profile, **cfg, "context_window": context}
    if cfg.get("auto_budget", True):
        result.update(profile)
    else:
        if result["max_input_tokens"] + result["max_output_tokens"] + result["reserve_tokens"] > context:
            raise ValueError("輸入、輸出與安全預留總和超過 Context。")
        if sum(result[k] for k in ("history_tokens", "tool_tokens", "rag_tokens")) >= result["max_input_tokens"]:
            raise ValueError("輸入預算需保留空間給系統提示、技能與使用者提問。")
    result.update(tool_limits(result))
    if output_limit is not None:
        result["max_output_tokens"] = min(result["max_output_tokens"], output_limit,
                                          cfg.get("max_output_tokens", output_limit))
    return result


def estimate(text: str) -> int:
    """Approximate mixed Chinese and code locally, without a tokenizer download."""
    return (len(text.encode("utf-8")) + 1) // 2


def recent_history(lines: list[str], limit: int) -> str:
    kept = []
    for line in reversed(lines):
        cost = estimate(line) + 1
        if cost > limit:
            # Preserve the topic and conclusion of an oversized recent reply.
            if limit >= 128:
                raw = line.encode("utf-8")
                size = limit - 48
                kept.append(raw[:size].decode("utf-8", "ignore") + "\n[中段已省略]\n"
                            + raw[-size:].decode("utf-8", "ignore"))
            break
        kept.append(line)
        limit -= cost
    return "\n".join(reversed(kept))


def _fit_tool_result(name, text, limit):
    """Preserve complete structured fields and label any lossy previews."""
    if estimate(text) <= limit:
        return text
    if limit < 64:
        return None
    if name == "database_query_workflow_tool":
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if not isinstance(data, dict) or not data.get("ok") or not data.get("result_ref"):
            return None
        data["compressed"] = True
        for field in ("preview", "preview_columns", "plan", "sql", "numeric_stats", "columns"):
            data.pop(field, None)
            compact = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            if estimate(compact) <= limit:
                return compact
        return json.dumps({"ok": True, "result_ref": data["result_ref"], "row_count": data["row_count"],
                           "instruction": "請用 exec_python_code 的 load_sql_result(代號) 讀取完整資料。"},
                          ensure_ascii=False)
    if name == "google_search_tool":
        try:
            hits = json.loads(text)
        except ValueError:
            return None
        if not isinstance(hits, list):
            return None
        kept = []
        for hit in hits:
            if not isinstance(hit, dict) or not hit.get("source"):
                continue
            snippet = str(hit.get("snippet", ""))
            entry = {"title": str(hit.get("title", ""))[:100], "source": hit["source"],
                     "snippet": snippet[:180] + ("…" if len(snippet) > 180 else "")}
            if estimate(json.dumps(kept + [entry], ensure_ascii=False)) + 32 <= limit:
                kept.append(entry)
        if kept:
            return json.dumps({"partial": True, "results": kept}, ensure_ascii=False)
    if name in {"exec_python_code", "upload_file_qa_tool", "get_db_table_content"}:
        raw = text.encode("utf-8")
        marker = "\n【中段已省略，以下為結尾。不可依片段推算完整資料】\n"
        available = 2 * limit - len(marker.encode("utf-8"))
        head = available // 3
        return raw[:head].decode("utf-8", "ignore") + marker + raw[-(available-head):].decode("utf-8", "ignore")
    return None


class ToolBudget:
    """Share a result allowance across parallel tool calls in one reply."""

    def __init__(self, limit: int, cfg=None):
        self.remaining = limit
        limits = cfg or TOOL_PROFILES[65536]
        self.per_call = {
            "database_query_workflow_tool": limits["sql_result_tokens"],
            "exec_python_code": limits["python_result_tokens"],
            "google_search_tool": limits["search_result_tokens"],
            "upload_file_qa_tool": limits["file_output_tokens"],
        }
        self.lock = Lock()

    def wrap(self, tool):
        @wraps(tool.func)
        def run(*args, **kwargs):
            result = tool.func(*args, **kwargs)
            with self.lock:
                # Leave room for subsequent tools even on very verbose calls.
                limit = min(self.remaining, self.per_call.get(tool.name, self.remaining))
                compact = _fit_tool_result(tool.name, str(result), limit)
                if compact is not None and estimate(compact) <= limit:
                    self.remaining -= estimate(compact)
                    return result if compact == str(result) else compact
            # Partial tables or JSON can lead to incorrect totals and charts.
            return json.dumps({
                "ok": False, "retryable": False, "error_type": "ToolResultTooLarge",
                "message": "工具已執行，但結果超出本輪預算。請使用者縮小範圍，勿推算或繪圖。",
            }, ensure_ascii=False)

        return tool.model_copy(update={"func": run})
