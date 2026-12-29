"""Short-lived, reply-local SQL data for subsequent Python tool calls."""

from decimal import Decimal, localcontext
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

import pandas as pd

from .token_budget import TOOL_PROFILES, estimate


def _numeric_stats(series):
    values = series.dropna()
    if values.empty or pd.api.types.is_bool_dtype(series.dtype):
        return None
    if pd.api.types.is_integer_dtype(series.dtype):
        total = sum(map(int, values))
    elif pd.api.types.is_float_dtype(series.dtype):
        try:
            total = math.fsum(values)
        except (ValueError, OverflowError):
            return None
        if not math.isfinite(total):
            return None
    elif isinstance(values.iloc[0], Decimal) and all(isinstance(v, Decimal) for v in values):
        with localcontext() as ctx:
            ctx.prec = 50
            total = str(sum(values))
    else:
        return None
    return {"count": len(values), "sum": total, "min": str(values.min()), "max": str(values.max())}


class SqlTables:
    """A handle is valid only in the reply that owns its manifest."""

    def __init__(self):
        self.paths = {}
        self._directory = None
        self._lock = Lock()
        self.set_limits(TOOL_PROFILES[65536])

    def set_limits(self, cfg):
        self.preview_rows = cfg["sql_preview_rows"]
        self.large_rows = cfg["sql_large_rows"]
        self.markdown_tokens = cfg["sql_markdown_tokens"]

    def close(self):
        with self._lock:
            self.paths.clear()
            if self._directory is not None:
                self._directory.cleanup()
                self._directory = None

    def manifest(self):
        with self._lock:
            return json.dumps({ref: str(path) for ref, path in self.paths.items()})

    def describe(self, frame):
        if not frame.columns.is_unique:
            raise ValueError("查詢欄位名稱重複，請使用不同的欄位別名。")
        ref = "sql_" + uuid4().hex[:16]
        with self._lock:
            if self._directory is None:
                self._directory = TemporaryDirectory(prefix="heranchat-sql-")
            path = Path(self._directory.name).resolve() / (ref + ".parquet")
            frame.to_parquet(path, engine="pyarrow", index=False)
            self.paths[ref] = path

        # Bound the preview by columns, rows and cell length before serialization.
        sample = frame.iloc[:self.preview_rows, :12]
        preview = [[None if pd.isna(v) else str(v)[:96] + ("…" if len(str(v)) > 96 else "")
                    for v in row] for row in sample.itertuples(index=False, name=None)]
        stats = {}
        for name in frame.columns[:24]:
            summary = _numeric_stats(frame[name])
            if summary is not None:
                stats[name] = summary
        return {
            "ok": True, "no_data": False, "result_ref": ref, "row_count": len(frame),
            "column_count": len(frame.columns), "columns": frame.columns[:32].tolist(),
            "preview_columns": sample.columns.tolist(), "preview": preview,
            "numeric_stats": stats,
            "instruction": (
                f"僅為局部預覽。numeric_stats 依完整查詢結果逐欄計算，不代表各欄均可加總。"
                f"分析、繪圖請在 exec_python_code 使用 df = load_sql_result('{ref}')。"
                f"若要求匯出 Excel，使用 export_sql_excel('{ref}', '報表.xlsx')。"
                "不要用預覽推算或重查。代號只在本次回覆有效。"
            ),
        }


def sql_payload(frame, tables):
    empty = frame.empty or bool(frame.isna().all().all())
    # Don't construct a potentially huge padded Markdown table to measure it.
    if tables is not None and not empty:
        if (len(frame) > tables.large_rows or frame.size > tables.large_rows * 10
                or frame.memory_usage(deep=True).sum() > tables.markdown_tokens * 16):
            return tables.describe(frame)
    markdown = "" if empty else frame.to_markdown(index=False, tablefmt="pipe", disable_numparse=True)
    if tables is not None and estimate(markdown) > tables.markdown_tokens:
        return tables.describe(frame)
    return {"ok": True, "row_count": len(frame), "no_data": empty, "result_markdown": markdown}
