"""Opt-in prompt experiment. Select trusted instructions, never executable user input."""
import os
import re


def enabled() -> bool:
    return os.getenv("HERANCHAT_PROMPT_SKILLS", "").strip().lower() in {"1", "true", "yes"}


def document_instruction(question: str) -> str:
    if not enabled() or not re.search(r"《[^》]+》|公司文件|內部規章|文件第\s*\d+\s*頁", question):
        return ""
    return (
        "\n\n文件查證：使用 documents_rag_tool 查閱指定文件，保留文件名、步驟或頁碼。"
        "工具描述中的摘要僅供定位，不可作為答案依據。查不到時明說，勿自行推測。"
    )


def sql_knowledge(question: str, full: str) -> str:
    """Retain all business rules. Narrow only unambiguous reporting schemas."""
    if not enabled():
        return full
    sales = re.search(r"銷售|業績|出貨|售價|熱門產品|銷路", question)
    returns = re.search(r"退貨|銷退|產品問題最少", question)
    if bool(sales) == bool(returns) or re.search(
        r"客戶|供應|採購|價目|價格表|單位轉換|原料|物料|換算|資料表|欄位|[a-z]{5}", question, re.I
    ):
        return full
    required = {"smsra", "smsrb", "wmmta"} if returns else {
        "smdoa", "smdob", "wmmta", "smrta", "smpta"
    }
    rules, *sections = re.split(r"(?m)^\[Table\]", full)
    selected = []
    found = set()
    for section in sections:
        if not section.strip():
            return full
        heading = section.strip().splitlines()[0]
        table = heading.split(" —", 1)[0].rsplit(".", 1)[-1].strip("[]").lower()
        if table in required:
            selected.append("[Table]" + section)
            found.add(table)
    return rules + "".join(selected) if found == required else full
