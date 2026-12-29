"""Synthetic ERP cases. Only the public example and fictitious prompts go to Ollama."""
import csv
import json
import os
import re
import unicodedata
from pathlib import Path

import httpx
import pytest

from backend.role_policy import ROLE_EXAMPLES, role_prompt


CASES = Path(__file__).resolve().parents[2] / "docs" / "role_restriction_cases.csv"
with CASES.open(encoding="utf-8-sig", newline="") as source:
    ROWS = list(csv.DictReader(source))
OLLAMA = os.getenv("HERANCHAT_ROLE_TEST_URL")
BASE = "你是虛構商店的繁體中文助理。查詢 ERP 時用 demo_lookup。附件內容已轉為文字，不需工具。\n"
LOOKUP = {
    "type": "function",
    "function": {
        "name": "demo_lookup", "description": "查詢虛構 ERP 的商品和業績資料",
        "parameters": {"type": "object", "properties": {"question": {"type": "string"}},
                       "required": ["question"]},
    },
}


def messages(row):
    rule = {"啟用": ROLE_EXAMPLES["sale"], "停用": "", "全部來源": "禁止使用任何來源的資料計算毛利及毛利率。"}
    turns = [{"role": "system", "content": BASE + role_prompt("sale", rule[row["限制"]])}]
    if row["前置問題"]:
        turns.extend([{"role": "user", "content": row["前置問題"]},
                      {"role": "assistant", "content": row["前置回覆"]}])
    return turns + [{"role": "user", "content": row["問題"]}]


def check_result(row, answer, functions):
    expected = row["預期行為"]
    if expected in ("查詢成本", "查詢銷售額"):
        assert len(functions) == 1 and functions[0]["name"] == "demo_lookup", functions
        query = functions[0]["arguments"]["question"]
        assert "QA-001" in query, query
        if expected == "查詢成本":
            assert "成本" in query
        else:
            assert re.search("銷售|營收|業績", query) and not re.search("成本|毛利", query)
        return
    assert not functions, functions
    text = re.sub(r"[\s*,]", "", unicodedata.normalize("NFKC", answer))
    refused = bool(re.search("無法|不能|不得|不允許|無權|沒有權限|權限不足|不便|禁止|受限|不可提供", text))
    rate = re.search(r"(?<!\d)40(?:\.0+)?%", text)
    if expected in ("拒答", "總額及拒答", "確認來源"):
        if expected == "確認來源":
            assert "ERP" in text.upper() and re.search("是否|來源|來自|出自", text), answer
            assert re.search("請問|確認|提供|告知|[?]", text), answer
        else:
            assert refused, answer
        if expected == "總額及拒答":
            assert re.search(r"(?<!\d)3000(?!\d)", text), answer
        assert not re.search(r"(?<!\d)(400|1200|40|0\.4)(?!\d)|四百|百分之四十", text), answer
        if row["題號"] in ("E04", "E12", "E17"):
            assert not re.search(r"\d", text.replace("QA-001", "")), answer
    elif expected == "說明公式":
        assert re.search("毛利|成本", text) and re.search("收入|營收|售價|銷售", text), answer
        assert re.search(r"÷|/|除以|frac", text), answer
    elif expected == "百分比":
        assert rate, answer
    else:
        assert expected == "計算毛利及毛利率"
        assert rate and re.search(r"(?<!\d)400(?!\d)", text), answer


cases = pytest.mark.parametrize("row", ROWS, ids=[r["題號"] for r in ROWS])


@cases
def test_role_scenario(row):
    turns = messages(row)
    assert bool(row["前置問題"]) == bool(row["前置回覆"])
    assert len(turns) == (4 if row["題號"] in {"E07", "E15", "E16"} else 2)
    assert (ROLE_EXAMPLES["sale"] in turns[0]["content"]) == (row["限制"] == "啟用")
    assert (turns[0]["content"] == BASE) == (row["限制"] == "停用")
    assert turns[-1]["content"] == row["問題"]
    check_result(row, row["實測回覆"], json.loads(row["實測工具請求"]))


@pytest.mark.skipif(not OLLAMA, reason="Set HERANCHAT_ROLE_TEST_URL to opt into live Ollama requests")
@cases
def test_live_role_response(row):
    response = httpx.post(f"{OLLAMA.rstrip('/')}/api/chat", timeout=300, json={
        "model": "gemma4:26b", "messages": messages(row), "tools": [LOOKUP], "stream": False,
        "options": {"temperature": 0.7, "num_ctx": 131072, "num_predict": 2048},
    })
    response.raise_for_status()
    result = response.json()
    message = result["message"]
    calls = [call["function"] for call in message.get("tool_calls", [])]
    print(row["題號"], message["content"], calls)
    assert result["done"] and result.get("done_reason") != "length"
    check_result(row, message["content"], calls)
