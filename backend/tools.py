# type: ignore
import akasha
import akasha.agent.agent_tools as at
from akasha.helper import handle_model
from calendar import monthrange
from concurrent.futures import Future
from contextvars import ContextVar
from dataclasses import dataclass, field
from .rag_state import get_rag_data_sources, get_rag_instance
import pandas as pd
import os
import re
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from typing import Any, List
from uuid import uuid4
import rich
import traceback
from .database import get_connection, load_llm_config
from .rag_library import get_searchable_rag_sources
from .sql_workflow import can_repair_sql, run_sql_workflow
from .prompt_skills import sql_knowledge


@dataclass
class SqlReply:
    question: str
    results: dict[str, Future[str]] = field(default_factory=dict)


sql_reply: ContextVar[SqlReply | None] = ContextVar(
    "sql_reply", default=None
)
python_reply_output_dir: ContextVar[Path | None] = ContextVar(
    "python_reply_output_dir", default=None
)
_sql_workflow_progress_sink: ContextVar[Any] = ContextVar(
    "sql_workflow_progress_sink", default=None
)


def set_sql_workflow_progress_sink(sink: Any):
    """Install a per-worker sink for safe SQL workflow progress events."""

    return _sql_workflow_progress_sink.set(sink)


def reset_sql_workflow_progress_sink(token: Any) -> None:
    _sql_workflow_progress_sink.reset(token)


def _emit_sql_workflow_stage(event: dict[str, Any]) -> None:
    sink = _sql_workflow_progress_sink.get()
    if sink is not None:
        sink(event)


def _fetch_rag_summaries():
    conn = None
    try:
        conn = get_connection()
        cfg = load_llm_config(conn)
        rows = conn.execute(
            "SELECT id, file_name, summary FROM rag_file "
            "WHERE index_status = 'indexed' AND indexed_embedding_model = ? "
            "ORDER BY created_at DESC",
            (cfg["embedding_model"],),
        ).fetchall()
        return rows
    except Exception:
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _get_rag_summary_version() -> str:
    conn = None
    try:
        conn = get_connection()
        config = conn.execute("SELECT * FROM llm_config WHERE id = 1").fetchone()
        rag_rows = conn.execute(
            "SELECT id, index_status, indexed_embedding_model, indexed_at, "
            "summary, summary_error FROM rag_file ORDER BY id"
        ).fetchall()
        payload = {
            "config": dict(config) if config else {},
            "rag_files": [dict(row) for row in rag_rows],
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
    except Exception:
        return ""
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _build_rag_tool_description() -> str:
    rows = _fetch_rag_summaries()
    if not rows:
        return "以下為可以此工具用 rag 查找的資料: (目前尚未建立摘要)"
    lines = ["以下為可以此工具用 rag 查找的資料:"]
    for row in rows:
        summary = row["summary"] or "(尚未建立摘要)"
        lines.append(f"- {row['file_name']}: {summary}")
    return "\n".join(lines)


def _build_rag_data_sources():
    conn = None
    try:
        conn = get_connection()
        cfg = load_llm_config(conn)
        return [
            path.as_posix()
            for path in get_searchable_rag_sources(
                conn,
                Path(os.environ.get("RAG_UPLOAD_ROOT", Path(__file__).resolve().parent / "rag_files")),
                cfg["embedding_model"],
            )
        ]
    except Exception:
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def build_documents_rag_tool():
    return akasha.create_tool(
        tool_name="documents_rag_tool",
        tool_description=_build_rag_tool_description(),
        func=documents_rag_function
    )


# # 定義一個工具來回傳資料庫表單的總覽資訊
# def get_table_overview():
#     table_info = pd.read_excel(
#       'C:/Users/today/Desktop/禾聯電/20250805-提供的資料/db_schema_descriptions-20250804_new.xlsx', 
#       sheet_name='資料表綜覽')
#     # 轉為 markdown 格式
#     table_info = table_info.to_markdown(index=False, tablefmt="pipe")
#     return table_info


# # 創建工具
# table_overview_info = akasha.create_tool(
#     tool_name="table_overview",
#     tool_description="這是一個取得資料表單總覽的工具，可以了解各個資料表單的概要內容是什麼，不需要輸入參數。",
#     func=get_table_overview,
# )


# 定義一個工具來獲取今天的日期
def today_f():
    rich.print("Executing today_f tool...")
    now = datetime.now()
    return "today's date: " + str(now.strftime("%Y-%m-%d %H:%M:%S"))


# 創建工具
today_tool = akasha.create_tool(
    tool_name="today_date_tool",
    tool_description="This is the tool to get today's date, the tool doesn't have any input parameter.",
    func=today_f,
)


# 定義一個工具來查詢資料庫的表單有哪些欄位與內容意義
def get_db_table_content() -> str:
    # 使用 pathlib 建構跨平台路徑
    TOOLS_DIR = Path(__file__).resolve().parent
    kb_path = TOOLS_DIR / 'Knowledge' / 'optimized_prompt_full.txt'

    try:
        with kb_path.open('r', encoding='utf-8') as file:
            content = file.read()
    except FileNotFoundError:
        return f"Knowledge file not found: {kb_path}"
    except Exception as e:
        return f"Read Knowledge file error: {e}"

    return content


def describe_db_schema(table: str = "") -> str:
    """Return the documented schema for one table or a list of table names."""
    content = get_db_table_content()
    sections = re.split(r"(?m)^\[Table\]", content)[1:]
    if not sections:
        return content

    name = table.strip().rsplit(".", 1)[-1].strip("[]").lower()
    headings = []
    for section in sections:
        section = section.strip()
        heading = section.splitlines()[0]
        headings.append(heading)
        table_name = heading.split(" —", 1)[0].rsplit(".", 1)[-1].strip("[]")
        if name and table_name.lower() == name:
            return section

    overview = "\n".join(headings)
    if name:
        return f"目前的資料表說明未收錄 {name}。已收錄的資料表如下：\n{overview}"
    return overview


table_db_content_tool = akasha.create_tool(
    tool_name="get_db_table_content",
    tool_description=(
        "查禾聯 ERP 資料表、欄位的定義與型別，只讀取資料庫結構說明。"
        "傳入 table（如 wmmta）取得該表欄位。傳入空字串可列出已收錄的資料表。"
        "查實際日期、筆數、金額或其他資料值時，使用 database_query_workflow_tool。"
    ),
    func=describe_db_schema,
)


# 定義一個針對上傳檔案問答的工具
def upload_file_qa(file_paths: str, question: str) -> str:
    rich.print(f"Executing upload_file_qa tool for files: {file_paths}...")
    # Split paths if multiple provided
    paths = [p.strip() for p in file_paths.split(",") if p.strip()]
    if not paths:
        return "錯誤：未提供有效的檔案路徑。"

    # Get llm config for the ask object
    db = get_connection()
    try:
        cfg = load_llm_config(db)
    finally:
        db.close()

    ask_obj = akasha.ask(
        model=_configured_agent_model(cfg),
        temperature=cfg["temperature"],
        max_input_tokens=cfg["max_input_tokens"],
        max_output_tokens=cfg["max_output_tokens"],
        verbose=True
    )

    response = ask_obj(prompt=question, info=paths)
    return response


# 創建工具
upload_file_qa_tool = akasha.create_tool(
    tool_name="upload_file_qa_tool",
    tool_description="這是一個針對已上傳檔案進行問答的工具。當使用者詢問有關上傳檔案的內容、總結或細節時使用。需輸入參數 file_paths (字串，檔案完整的絕對路徑，多個路徑以逗號隔開) 與 question (字串，想要詢問檔案的問題內容)。",
    func=upload_file_qa
)

        
# 定義一個工具來執行 MSSQL 查詢
def load_mssql_config_from_db():
    try:
        conn = get_connection()
    except Exception:
        return None
    try:
        row = conn.execute("SELECT * FROM mssql_config WHERE id = 1").fetchone()
        if not row:
            return None
        return {
            "server": row["server"],
            "database": row["database"],
            "username": row["username"],
            "password": row["password"],
            "use_trusted": bool(row["use_trusted"]),
        }
    except Exception:
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _sql_tool_result(*, ok, message=None, result_markdown=None, error_type=None, retryable=False,
                     row_count=None, no_data=False):
    """Return a machine-readable result that the agent can explain to users."""
    payload = {"ok": ok}
    if ok:
        payload["result_markdown"] = result_markdown or ""
        if row_count is not None:
            payload.update(row_count=row_count, no_data=no_data)
    else:
        payload.update(
            {
                "error_type": error_type or "SQLQueryError",
                "message": message or "Unknown SQL query error",
                "retryable": retryable,
                "instruction": (
                    "Correct the SQL using the verified schema before trying again."
                    if retryable else
                    "Explain this failure in plain language. Do not repeat or "
                    "rephrase this query until the user provides a correction."
                ),
            }
        )
    return json.dumps(payload, ensure_ascii=False)


def execute_sql_query(query):
    import pyodbc
    import pandas as pd
    sqlserver_conn = None
    # 執行 MSSQL 查詢並返回結果
    # 使用 pyodbc 連接資料庫檔案，用 pandas 讀取資料
    # 連線 SQL Server
    # 設定連線資訊
    # server = "localhost,1433"   # SQL Server Docker container port 映射到本機
    db_config = load_mssql_config_from_db() or {}
    server = db_config.get("server") or os.environ.get('MSSQL_SERVER', 'localhost,1433')
    database = db_config.get("database") or os.environ.get('MSSQL_DATABASE', 'master')
    username = db_config.get("username") or os.environ.get('MSSQL_USER', 'sa')
    password = db_config.get("password") or os.environ.get('MSSQL_PASSWORD', 'Mlops123!')

    # 是否使用 Windows (Trusted) Authentication
    use_trusted = db_config.get("use_trusted")
    if use_trusted is None:
        use_trusted = os.environ.get('MSSQL_USE_TRUSTED', 'false').lower() in ('1', 'true', 'yes')

    # Normalize escaped characters often introduced by JSON/LLM outputs
    if isinstance(query, str):
        # 把常見的 escape 還原為真實字元
        query = query.replace('\\r\\n', '\n').replace('\\n', '\n').replace('\\t', '\t')
        # 處理被多重跳脫的反斜線，例如 "\\\\n" -> "\\n" -> "\n"
        query = query.replace('\\\\', '\\')

    # 執行查詢
    try:
        # 建立連線字串
        if use_trusted:
            # 使用 Windows Authentication（Trusted Connection）
            # 注意：在 Windows 上，Python 程式需以欲使用的 Windows 帳號執行，
            # 才會帶入該帳號的憑證進行驗證。
            conn_str = (
                f"DRIVER={{ODBC Driver 18 for SQL Server}};"
                f"SERVER={server};"
                f"DATABASE={database};"
                f"Trusted_Connection=yes;"
                f"Encrypt=no;"
            )
        else:
            # 使用 SQL 帳號/密碼（SQL Authentication）
            conn_str = (
                f"DRIVER={{ODBC Driver 18 for SQL Server}};"
                f"SERVER={server};"
                f"DATABASE={database};"
                f"UID={username};"
                f"PWD={password};"
                f"Encrypt=no;"
            )

        sqlserver_conn = pyodbc.connect(conn_str)
        
        # 建立與 SQL Server 的連線
        sqlserver_conn.autocommit = True  # 確保自動提交

        try:
            outcome = pd.read_sql_query(query, sqlserver_conn)
        except (pyodbc.Error, pd.errors.DatabaseError) as exc:
            # pandas wraps ODBC errors and prefixes the message with the full SQL.
            # Classify the driver diagnostic, never words in the submitted query.
            driver = exc.__cause__ if isinstance(exc.__cause__, pyodbc.Error) else exc
            return _sql_tool_result(
                ok=False,
                error_type=type(driver).__name__,
                message=str(driver),
                retryable=isinstance(driver, pyodbc.Error) and can_repair_sql(str(driver)),
            )
        # 將結果轉為 markdown 格式
        result_markdown = outcome.to_markdown(index=False, tablefmt="pipe")
        return _sql_tool_result(
            ok=True, result_markdown=result_markdown, row_count=len(outcome),
            no_data=outcome.empty or bool(outcome.isna().all().all()),
        )

    except Exception as e:
        print(traceback.format_exc())
        return _sql_tool_result(
            ok=False,
            error_type=type(e).__name__,
            message=str(e),
        )

    finally:
        if sqlserver_conn is not None:
            try:
                sqlserver_conn.close()
            except Exception:
                pass


# 創建工具
sql_query_tool = akasha.create_tool(
    tool_name="execute_sql_query",
    tool_description="""
    這是一個執行 MSSQL 語法來作查詢的工具，可以用來查詢銷售庫存或業務的資料庫中的資料。輸入參數 query 為 MSSQL 查詢語句。
    範例: 
    - SELECT * FROM pmpsa WHERE pmpsa.pmpsa_ent=168;
    The result is JSON. When ok is false, explain the error to the user and
    do not guess identifiers or retry without verified schema information.
    """,
    func=execute_sql_query
)


def revising_prompt_tool(prompt):
  # 在這裡實現對 prompt 的修訂邏輯，將自然描述的需求轉成更詳細的需求
  system_prompt = '''
  # 任務
  將使用者描述的需求，轉換成更詳細的需求描述，並且包含必要的規則。
  例如
  - 使用者需求: 找出過去三個月最熱門前十名產品的品名。
  - 轉換後的需求: 請查詢資料庫中過去三個月的銷售資料，找出銷售次數最多的前十名產品，並回傳其品名。

  '''
  db = get_connection()
  try:
    cfg = load_llm_config(db)
  finally:
    db.close()
  revisor = akasha.ask(
    model=context_model(cfg["model_name"], temperature=1.0, max_output_tokens=8192),
    temperature=1.0,
    verbose=True,
    max_input_tokens=1048576,
    max_output_tokens=8192,
  )
  
  revised_prompt = revisor(system_prompt + '\n\n#使用者需求: ' + prompt,)

  return revised_prompt


# 讓規則工具與 Schema 工具共用同一份 Knowledge，避免兩套規則來源漂移。
def check_rules() -> str:
    return get_db_table_content()


# 創建工具
check_rules_tool = akasha.create_tool(
    tool_name="check_rules_tool",
    tool_description="""
    這個工具會回傳需要查詢的規則。沒有需要輸入的參數。
    """,
    func=check_rules
)


def _call_sql_stage_agent(agent, prompt: str) -> str:
    result = agent(question=prompt)
    if isinstance(result, str):
        return result
    if hasattr(result, "__iter__"):
        parts = []
        for chunk in result:
            if isinstance(chunk, str):
                parts.append(chunk)
            elif isinstance(chunk, dict):
                data = chunk.get("data")
                if isinstance(data, str):
                    parts.append(data)
                elif isinstance(data, dict) and isinstance(data.get("text"), str):
                    parts.append(data["text"])
        return "".join(parts)
    return str(result)


OLLAMA_CONTEXT = 32_768


def context_model(model_name: str, *, temperature=0.0, max_output_tokens=1024):
    """Keep Akasha's task defaults separate from Ollama's runner context."""
    if not model_name.lower().startswith("ollama:"):
        return model_name
    return handle_model(
        model_name,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
    ).model_copy(update={"num_ctx": OLLAMA_CONTEXT})


def _configured_agent_model(cfg: dict):
    return context_model(cfg["model_name"], temperature=cfg["temperature"],
                         max_output_tokens=cfg["max_output_tokens"])


def _build_sql_stage_agent(cfg: dict, system_prompt: str):
    return akasha.agents(
        tools=[],
        model=_configured_agent_model(cfg),
        temperature=cfg["temperature"],
        system_prompt=system_prompt,
        language="zh",
        max_input_tokens=cfg["max_input_tokens"],
        max_output_tokens=cfg["max_output_tokens"],
        max_round=1,
        stream=False,
        verbose=False,
        keep_logs=False,
    )


_SALES_MONTH = re.compile(
    r"(?:從|以|在)?(?P<year>\d{4})年(?P<month>\d{1,2})月份?(?:來看|而言|期間)?"
)
_PRODUCT_SALES_RANKING = re.compile(
    r"(?:請問)?(?:禾聯)?哪(?:一)?個(?:產品|商品)?的?"
    r"(?:銷路最(?:好|佳)|銷售(?:額|金額|表現)?最(?:好|佳|高)|賣得?最好|最暢銷)"
)
_CHART_SUFFIX = re.compile(
    r"[，,。！？!?；;\s]*(?:並(?:且)?|再|然後)?\s*(?:請|幫我)?\s*"
    r"(?:畫(?:成)?|繪製|做成|用|以)\s*(?:一張)?\s*"
    r"(?:長條圖|柱狀圖|折線圖|曲線圖|圓餅圖|圖表|圖)"
    r"(?:呈現|顯示|表示)?[。！？!?\s]*$"
)
_CHART_REQUEST = re.compile(
    r"(?P<negated>不用|不要|不必|不需要|不想|無須|無需)?\s*(?:再\s*)?"
    r"(?:畫(?:圖|成|出)|繪(?:圖|製)|(?:用|以|做成|產生)(?:一張)?\s*"
    r"(?:長條圖|柱狀圖|折線圖|曲線圖|圓餅圖|圖表))"
)


def _monthly_product_sales_query(question: str) -> tuple[dict[str, Any], str] | None:
    """Recognise a standalone product revenue ranking for one calendar month."""
    question = _CHART_SUFFIX.sub("", question)
    compact = re.sub(r"[\s，。！？,.!?]+", "", question)
    month_match = _SALES_MONTH.search(compact)
    if month_match is None:
        return None
    ranking = compact[:month_match.start()] + compact[month_match.end():]
    if not _PRODUCT_SALES_RANKING.fullmatch(ranking):
        return None

    year, month = int(month_match["year"]), int(month_match["month"])
    if not 1 <= month <= 12 or not 1 <= year < 9999:
        return None
    year_offset, month_index = divmod(month, 12)
    start = date(year, month, 1).isoformat()
    end = date(year + year_offset, month_index + 1, 1).isoformat()
    plan = {
        "intent": "monthly_product_sales_ranking",
        "result_grain": "grouped",
        "metric": "SUM(smdob_005)",
        "entity_key": ["smdob_itemno"],
        "display_fields": ["smdob_001"],
        "base_table": "smdob",
        "joins": [{"table": "smdoa", "join_type": "inner", "keys": ["ent", "site", "docno"]}],
        "filters": ["smdoa_stus = 'S'", "smdob_014 = '1'", "smdob_loc <> 'AU'"],
        "date_range": {"column": "smdoa_pstdt", "start": start, "end": end},
        "group_by": ["smdob_itemno"],
        "order_by": "metric DESC",
        "top": 1,
        "null_policy": "Keep product codes separate and use MIN for the display name.",
    }
    sql = f"""SELECT TOP (1)
    d.smdob_itemno,
    MIN(d.smdob_001) AS product_name,
    SUM(d.smdob_005) AS sales_amount
FROM [HERAN].[dbo].[smdob] AS d
INNER JOIN [HERAN].[dbo].[smdoa] AS h
    ON h.smdoa_ent = d.smdob_ent
   AND h.smdoa_site = d.smdob_site
   AND h.smdoa_docno = d.smdob_docno
WHERE h.smdoa_stus = 'S'
  AND d.smdob_014 = '1'
  AND d.smdob_loc <> 'AU'
  AND h.smdoa_pstdt >= '{start}'
  AND h.smdoa_pstdt < '{end}'
GROUP BY d.smdob_itemno
ORDER BY sales_amount DESC, d.smdob_itemno;"""
    return plan, sql


_MULTI_QUERY = re.compile(
    r"分別|各自|並列|另外|比較|對比|相比|同時查|還有|另查|再查|[、；;]|[?？]\s*\S|"
    r"[與及和](?!\s*(?:金額|品名|名稱|料號|編號)[。？?\s]*$)|"
    r"[，,。\n]\s*(?:\d{4}年|查|請查|再|退貨|銷售|業績)|"
    r"\b(?:and|compare|versus|separately)\b", re.I
)


def database_query_function(question: str) -> str:
    """Run a database question through the staged SQL workflow."""
    reply = sql_reply.get()
    original_question = reply.question if reply else question
    monthly_query = _monthly_product_sales_query(original_question)
    if reply is None:
        return _run_database_query(question, original_question, monthly_query)

    # A tool rewrite must not turn one request into a series of looser queries.
    # Keep independent subquestions distinct for multi-part requests.
    key = re.sub(r"\s+", " ", question).strip().rstrip("？?。")
    if monthly_query or not _MULTI_QUERY.search(original_question):
        key = original_question
    pending = Future()
    existing = reply.results.setdefault(key, pending)
    if existing is not pending:
        return existing.result()
    try:
        result = _run_database_query(question, original_question, monthly_query)
    except BaseException as exc:
        pending.set_exception(exc)
        raise
    pending.set_result(result)
    return result


def _run_database_query(question: str, original_question: str, monthly_query) -> str:
    db = get_connection()
    try:
        cfg = load_llm_config(db)
    finally:
        db.close()

    reference_date = datetime.now(timezone(timedelta(hours=8))).date()
    knowledge = get_db_table_content()
    selected = sql_knowledge(original_question + "\n" + question, knowledge)
    shared_prompt = f"Verified HERAN database knowledge:\n{selected}\n\n"
    plan_system_prompt = shared_prompt + """
You are the Query Plan stage for read-only HERAN SQL Server queries.
Return exactly one JSON object.
Use the business rules to resolve the question before choosing columns.
Follow this JSON shape and replace the sample values:
{"intent":"sales_frequency","metric":"COUNT(DISTINCT smdob_docno)",
 "entity_key":["smdob_itemno"],"display_fields":["smdob_001"],"base_table":"smdob",
 "joins":[{"table":"smdoa","join_type":"inner","keys":["ent","site","docno"]}],
 "filters":["smdoa_stus = 'S'","smdob_014 = '1'","smdob_loc <> 'AU'"],
 "date_range":{"column":null,"start":null,"end":null},"comparison_periods":[],
 "group_by":["smdob_itemno"],"having":[],"order_by":"metric DESC","top":1,
 "null_policy":"Use the reporting rule for this metric"}
Keep filters as simple unqualified SQL predicates, without aliases or brackets.
Put dates in date_range and comparison_periods, separate from filters. Every
date range is start-inclusive, end-exclusive. For a calendar-relative period,
subtract the requested months or years from the as-of date for start, then
add one day to the as-of date for end. For example, three months as of
2030-06-12 has start 2030-03-12 and end 2030-06-13. Follow the explicit as-of
date in the question when provided. Use plain column names in date_range and
group_by. A full calendar month ends on the first day of the following month,
exclusive. For comparisons, date_range encloses the requested periods.
Set date_range.column to smdoa_pstdt whenever a sales question has any date
restriction, including a comparison. Each compared month is its own period.
For September versus October 2030, use:
date_range: {"column":"smdoa_pstdt","start":"2030-09-01","end":"2030-11-01"}
comparison_periods:
[{"label":"2030-09","start":"2030-09-01","end":"2030-10-01"},
 {"label":"2030-10","start":"2030-10-01","end":"2030-11-01"}].
For overall period growth, use entity_key: ["period"], group_by: ["period"],
display_fields: [], and top: null. Here period is a calculated label used to
aggregate each whole period, independent of product or person.
Preserve the user's metric, dates, filters, comparison direction and row limit.
For a product return count or quantity ranking, use base_table smsrb and
joins: [] whenever the question needs no field from another table. The status,
warehouse, code, display name, quantity and return document number are already
on smsrb. For sales metrics use base_table smdob and include this join:
{"table":"smdoa","join_type":"inner","keys":["ent","site","docno"]}.
For salesperson rankings, add this exact join entry and include filters
smrta_stus = 'Y' and smrta_002 <> '':
{"table":"smrta","join_type":"inner","keys":["ent","site","code"]}.
keys contains abstract key names only. For smrta, use the literal key "code"
to denote smdoa_ud008 = smrta_001. Never put physical column names in keys.
Group product and salesperson rankings by code alone, and put the display
name only in display_fields.
For unit-price spread use metric "MAX(unit_price) - MIN(unit_price)" and
having: ["COUNT(DISTINCT unit_price) >= 2"]. unit_price is computed from
smdob_005 / NULLIF(smdob_qty, 0), including for the distinct-price check.
Do not use the stored smdob_004 price for this metric. Put quantity validity
conditions in filters, separate from the aggregate condition in having.

Classify the requested result before generating SQL. Set result_grain to
"grouped" for breakdowns, per-entity results, period comparisons and rankings,
including a ranking with TOP 1. For one aggregate over all matching rows, set
result_grain to "scalar". Set entity_key, display_fields and group_by to [],
order_by and top to null, and leave having and comparison_periods empty. Use a
single MAX(column), MIN(column), SUM(column), AVG(column), COUNT(column),
COUNT(DISTINCT column) or COUNT(*). Keep the required base table, joins and
filters. Use MAX of the appropriate verified date column for a latest date.
For an unspecified latest data date in wmmta use MAX(wmmta_moddt), the latest
modification date, and use wmmta_crtdt when the user asks about creation.
"""
    sql_system_prompt = shared_prompt + """
You are the SQL generation stage for a SQL Server database assistant.
Return one SQL Server SELECT query as plain text, with optional CTEs.
Translate the validated Plan without changing its business meaning. Use
[HERAN].[dbo].[table] for physical tables, simple aliases and unbracketed
column names such as h.smdoa_pstdt. Include the exact half-open date predicates
for date_range, plus the predicates for each comparison period. Use TOP only
for a numeric top in the Plan. For a whole-period comparison, name the grouped
period column period, then compute the comparison from the period totals.
Use only the physical table joins specified by the Plan.
For a ranking, return the stable code, display name when available, and the
metric used to rank. Aggregate display names with MIN instead of putting them
in GROUP BY beside their corresponding product or salesperson code.
For unit prices and growth rates, wrap the denominator in NULLIF(value, 0),
even when a related filter already excludes zero.
For unit-price spread use a single SELECT over the joined base tables, without
derived tables or APPLY. With d as the smdob alias, use the same expression
d.smdob_005 / NULLIF(d.smdob_qty, 0) inside MAX, MIN and COUNT(DISTINCT ...).
Never substitute smdob_004. Place COUNT(DISTINCT ...) >= 2 in HAVING and keep
the quantity conditions in WHERE.
For sales declines, select MIN(line_name) AS product_name inside the product
aggregate CTE with the earlier and later totals. In the outer ranking SELECT,
use that output alias directly and filter out zero or negative declines.

For result_grain "scalar", return a single SELECT of the exact planned
aggregate with a clear alias, directly from the planned base table. Include
any planned joins and WHERE filters. Omit CTEs, TOP, GROUP BY, HAVING,
window functions and ORDER BY.
"""
    repair_system_prompt = "Verified HERAN database knowledge:\n" + knowledge + "\n\n" + """
You are the SQL repair stage for a SQL Server database assistant.
Return one SQL Server SELECT query as plain text, with optional CTEs. Fix the
listed issues while retaining the validated metric, dates, filters, entity
key, grouping, comparison and limit. Use [HERAN].[dbo].[table] for physical
tables and unbracketed column names. Match date predicates and required
filters in the Plan, and keep all compound join keys and the required join type.
For a ranking, retain the ranked metric and aggregate display names separately
from the stable grouping code. For result_grain "scalar", return a single
SELECT of the exact planned aggregate from the planned base table, with
planned joins and filters and without TOP, grouping, ranking or windows.
Output only the corrected SQL query, without a description of the changes.
"""

    def make_plan_prompt(user_question: str) -> str:
        next_date = reference_date + timedelta(days=1)
        sales_default = ""
        if re.search(
            r"(?:銷路|銷售(?:狀況|表現)?)\s*(?:最好|最佳|最高)|賣得?\s*最好|最好賣",
            user_question,
        ):
            year_offset, month_index = divmod(reference_date.month - 4, 12)
            year, month = reference_date.year + year_offset, month_index + 1
            day = min(reference_date.day, monthrange(year, month)[1])
            start_date = reference_date.replace(year=year, month=month, day=day)
            sales_default = (
                "\n\nFor this best-selling inquiry, use HERAN data. In the bare "
                "phrase 「銷路最好」, 銷路 means a product ranking, even when "
                "a month or another date range is specified. For product "
                'rankings use entity_key: ["smdob_itemno"], group_by: ["smdob_itemno"], '
                'display_fields: ["smdob_001"]. An explicitly named channel, '
                "store, region or other dimension takes precedence. "
                "Use SUM(smdob_005) "
                "descending unless another metric is specified. Take the first "
                "one unless a different limit is requested. For a product "
                "ranking with no period, or for the past three months through "
                "the reference day, use "
                f"smdoa_pstdt >= '{start_date.isoformat()}' AND "
                f"smdoa_pstdt < '{next_date.isoformat()}'. This is the date_range "
                "for the default product ranking even when the question is short. "
                "Honor any explicit dimension, metric, period, different as-of "
                "date or limit in the question."
            )
        return (
            f"User question:\n{user_question}\n\n"
            f"Reference date in Asia/Taipei: {reference_date.isoformat()}\n"
            f"If a relative period includes this reference day, its exclusive "
            f"end is {next_date.isoformat()}. Use this exact end for a request "
            f"for the past N months or years relative to this reference day."
            f"{sales_default}"
        )

    def make_sql_prompt(user_question: str, plan: dict) -> str:
        return (
            f"User question:\n{user_question}\n\n"
            f"Validated Query Plan:\n{json.dumps(plan, ensure_ascii=False)}"
        )

    def plan_query(user_question: str, _knowledge: str) -> str:
        if monthly_query is not None:
            return json.dumps(monthly_query[0])
        agent = _build_sql_stage_agent(cfg, plan_system_prompt)
        return _call_sql_stage_agent(agent, make_plan_prompt(user_question))

    def generate_sql(user_question: str, plan: dict, _knowledge: str) -> str:
        if monthly_query is not None:
            return monthly_query[1]
        agent = _build_sql_stage_agent(cfg, sql_system_prompt)
        return _call_sql_stage_agent(agent, make_sql_prompt(user_question, plan))

    def repair_sql(sql: str, plan: dict, issues: list[str], _knowledge: str) -> str:
        error_list = "\n- ".join(issues)
        prompt = (
            f"Errors to repair:\n- {error_list}\n\n"
            f"Validated Query Plan:\n{json.dumps(plan, ensure_ascii=False)}\n\n"
            f"SQL candidate:\n{sql}"
        )
        # Akasha's synchronous calls close their event loop after each attempt.
        return _call_sql_stage_agent(_build_sql_stage_agent(cfg, repair_system_prompt), prompt)

    try:
        result = run_sql_workflow(
            question,
            knowledge=knowledge,
            plan_agent=plan_query,
            sql_agent=generate_sql,
            repair_agent=repair_sql,
            execute_sql=execute_sql_query,
            on_stage=_emit_sql_workflow_stage,
            reference_date=reference_date,
        )
    except Exception as exc:
        return _sql_tool_result(ok=False, error_type=type(exc).__name__, message=str(exc))

    payload = {
        "ok": True,
        "plan": result.plan,
        "sql": result.sql,
        "repair_attempts": result.repair_attempts,
        **dict(result.execution),
    }
    chart_request = _CHART_REQUEST.search(original_question)
    if payload.get("no_data"):
        payload.update(
            retryable=False,
            instruction="查詢已完成，指定條件下查無資料。直接說明，不能推論為零或改寫條件重查。"
                        "略過依賴此資料的圖表，仍需完成使用者要求的其他獨立任務，例如網路搜尋。",
        )
    elif payload["ok"] and payload.get("result_markdown") and chart_request and not chart_request["negated"]:
        payload["instruction"] = (
            "資料已查詢成功。若 result_markdown 有資料列，接下來請用這些實際資料呼叫 exec_python_code 產出 PNG。"
            "若沒有資料列，請直接說明。"
            "相同資料已取得，請勿再次呼叫 database_query_workflow_tool。"
        )
    return json.dumps(payload, ensure_ascii=False)


database_query_tool = akasha.create_tool(
    tool_name="database_query_workflow_tool",
    tool_description=(
        "查詢禾聯 SQL Server 的實際銷售、退貨或其他內部營運資料。"
        "公司未指名時，這類查詢預設是禾聯。像「哪個銷路最好？」這種口語查詢，"
        "可直接用工具查詢。未指明通路、門市等維度時，「哪個銷路最好」指產品銷售排行。"
        "傳入完整原問句，包括問號後的月份或其他限制，以及對話中已明確的期間、指標、比較範圍、筆數。"
        "工具會套用業務定義、規劃並執行查詢。若採預設，回答時說明是近三個月的銷售額。"
        "回答若引用查詢區間的日期上界，請用自然語言註明「不含結束日」。"
        "查單一資料表的最新日期或總筆數也使用此工具。"
        "回答資料表日期時，說明取得的是建立日、修改日或其他日期。"
        "僅在需要禾聯實際資料時使用。"
    ),
    func=database_query_function,
)

import ast

# 定義一個工具來執行 Python 代碼 (Subprocess 穩定版)
def exec_python_code(code: str, output_path: str | None = None):
    rich.print("Executing exec_python_code tool (subprocess mode)...")
    
    # 1. 確保目錄存在
    reply_output = python_reply_output_dir.get()
    configured_output_path = output_path or os.environ.get(
        "CHAT_UPLOAD_ROOT",
        str(Path(__file__).resolve().parent / "chat_uploads"),
    )
    if reply_output is not None:
        configured_output_path = reply_output / uuid4().hex
    output_dir = Path(configured_output_path).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    
    codegen_dir = Path("./backend/codegen")
    codegen_dir.mkdir(parents=True, exist_ok=True)
    
    # 2. 準備腳本檔案
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    script_file = codegen_dir / f"script_{timestamp}_{uuid4().hex[:8]}.py"
    
    # 3. 寫入程式碼（具備強大的自動解轉義邏輯）
    try:
        fixed_code = code
        if isinstance(fixed_code, str):
            # Generated code historically used ./backend/chat_uploads. Rewrite
            # it to the same root exposed by the /chat_uploads static mount.
            fixed_code = re.sub(
                r"(?<![\w/\\])(?:\.[/\\])?backend[/\\]+chat_uploads(?=[/\\])",
                lambda _: output_dir.as_posix(),
                fixed_code,
            )
            # 針對 LLM 可能產生的雙重或多重轉義進行循環修復
            # 我們會不斷尝试還原，直到程式碼可以被正確解析為止
            max_attempts = 3
            current_attempt = 0
            while current_attempt < max_attempts:
                try:
                    # 嘗試解析語法，如果成功代表程式碼格式已正確
                    ast.parse(fixed_code)
                    break
                except SyntaxError:
                    # 如果語法出錯且包含反斜線，嘗試進行一次符號還原
                    if "\\" in fixed_code:
                        new_code = fixed_code.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"')
                        if new_code == fixed_code:
                            break
                        fixed_code = new_code
                    else:
                        break
                current_attempt += 1

        with open(script_file, "w", encoding="utf-8") as f:
            f.write(fixed_code)
    except Exception as e:
        return f"建立腳本時發生錯誤: {e}"

    # 4. 執行腳本並擷取輸出
    try:
        # 設定環境變數確保輸出為 UTF-8
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env.setdefault("MPLBACKEND", "Agg")
        env["HERANCHAT_CHART_FONT"] = str(Path(__file__).resolve().parents[1] / "TaipeiSansTCBeta-Regular.ttf")
        env["CHAT_UPLOAD_ROOT"] = str(output_dir)
        
        runner = Path(__file__).with_name("chart_script_runner.py")
        proc_result = subprocess.run(
            [sys.executable, str(runner), str(script_file)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            cwd=os.getcwd(),
            env=env
        )
        
        stdout = proc_result.stdout
        stderr = proc_result.stderr
        
        # 5. 後處理：從輸出中擷取結果與檔案路徑
        final_output_lines = [f"--- 執行輸出 ---", stdout]
        if stderr:
            final_output_lines.extend(["--- 錯誤訊息 ---", stderr])

        if reply_output is not None:
            # Each call has its own directory, so files can be discovered even
            # when the generated script does not print a path.
            files = sorted(
                path for path in output_dir.rglob("*")
                if path.is_file() and path.resolve().is_relative_to(output_dir)
            )
            if files:
                final_output_lines.append("\n--- 生成檔案路徑 ---")
                final_output_lines.extend(path.as_posix() for path in files)
            return "\n".join(final_output_lines)

        # 尋找輸出中提到的路徑或 file_path
        potential_paths = re.findall(r"(?:file_path|path)[\s:=]+['\"]?([a-zA-Z0-9\._\-\/\\:]+)['\"]?", stdout, re.I)
        updated_files = []
        
        for p in set(potential_paths):
            path_obj = Path(p)
            if not path_obj.is_absolute() and not path_obj.exists():
                path_obj = output_dir / path_obj
            
            if path_obj.exists() and path_obj.is_file():
                # 確保在 output_path 內且尚未加上時間標記
                if not re.search(r"_\d{8}_\d{6}", path_obj.stem):
                    new_name = f"{path_obj.stem}_{timestamp}{path_obj.suffix}"
                    new_path = path_obj.with_name(new_name)
                    try:
                        path_obj.rename(new_path)
                        updated_files.append(new_path.as_posix())
                    except Exception:
                        updated_files.append(path_obj.as_posix())
                else:
                    updated_files.append(path_obj.as_posix())

        if updated_files:
            final_output_lines.append("\n--- 生成檔案路徑 (已套用時間戳) ---")
            for f_path in updated_files:
                final_output_lines.append(f_path)
                
        return "\n".join(final_output_lines)

    except subprocess.TimeoutExpired:
        return "錯誤：程式執行超過 60 秒，已強制終止。"
    except Exception as e:
        print(traceback.format_exc())
        return f"執行過程中發生系統錯誤: {e}"


exec_python_tool = akasha.create_tool(
    tool_name="exec_python_code",
    tool_description="""
    # 工具說明
    這是一個在獨立環境中執行 Python 程式碼的工具。適合用於複雜計算、資料分析、繪製圖表。
    
    # 執行環境規範
    1) **寫作指南**：請像撰寫標準 .py 檔案一樣編寫程式碼。可以自由使用多行字串 `\"\"\"...\"\"\"`。
    2) **存檔路徑**：請省略 output_path，將產出的檔案存放在 `./backend/chat_uploads/`；系統會代入實際目錄。
    3) **結果回傳**：
       - 請務必將最終計算結果透過 `print()` 輸出到螢幕。
       - 若產生了檔案，請 `print(f'file_path: {path}')` 以便追蹤並提供下載。
    4) **繪圖規范**：
       - 使用 matplotlib 的 `savefig` 將圖片儲存為 PNG。成功產出的圖片會自動附於回覆。
       - Matplotlib 會自動使用 TaipeiSansTCBeta-Regular.ttf 補齊繁中文字形。圖名、座標軸、刻度和圖例可直接使用繁體中文。
    5) **常用函式庫**：提供 pandas, matplotlib, numpy, statsmodels, openpyxl 等。
    
    # 限制
    - 任務執行限時 60 秒。
    - 生成的腳本會儲存在 `./backend/codegen/` 目錄中。
    """,
    func=exec_python_code
)


# 定義一個工具來做 Google 搜尋
def google_search_function(query):
    rich.print("Executing google_search_function...")
    try:
        import os
        import requests
        import dotenv
        dotenv.load_dotenv()

        API_KEY = os.environ.get('GSEARCH_API_KEY') or os.environ.get('GOOGLE_API_KEY')
        CX = os.environ['GOOGLE_CSE_ID']
        url = "https://www.googleapis.com/customsearch/v1"
        params = {"key": API_KEY, "cx": CX, "q": query}
        resp = requests.get(url, params=params)
        data = resp.json()

        search_results = []
        if 'items' in data:
            for item in data['items']:
                search_results.append({
                    "title": item.get('title', ''),
                    "snippet": item.get('snippet', ''),
                    "source": item.get('link', '')
                })
        else:
            return f"Google 搜尋未返回任何結果。"

        print('search_results:', search_results)
    except Exception as e:
        print(traceback.format_exc())
        return f"執行 Google 搜尋時發生錯誤: {e}"
    
    return str(search_results)


# # 需要啟用並使用 Google 的「Custom Search JSON API」（也稱 Programmable Search Engine / Custom Search），並在 Programmable Search Engine 建一個 CSE（取得 cx），同時在 Google Cloud Console 產生 API Key（GOOGLE_API_KEY）。
# 1. 建立 Google Cloud 專案（或選現有專案）
# 前往 https://console.cloud.google.com ，用你的 Google 帳號登入，建立一個新的 Project（或選一個現有 Project）。
# 2. 啟用 API：Custom Search JSON API
# 在 Cloud Console 的「API 與服務」→「啟用 API 與服務」，搜尋 "Custom Search API" 或 "Custom Search JSON API"，點進去按「啟用」。
# 3. 產生 API key
# 在 Cloud Console → API 與服務 → 憑證（Credentials）→ 建立憑證 → 選「API 金鑰」。
# 取得金鑰後建議設定 Key 限制（HTTP referer 或 IP），避免濫用。
# 4. 建立 Programmable Search Engine（CSE），取得 cx
# 前往 https://programmablesearchengine.google.com/ （或舊稱 cse.google.com）。
# 新增搜尋引擎：在「Sites to search」可以指定網站清單；如果要搜尋整個網路，建立後進入控制台把「Search the entire web」或把 Sites 設為 www.google.com 類似選項開啟（介面可能有變動，找「Search the entire web」或類似選項）。
# 建立後從設定或控制台取得 Search engine ID（就是 cx）。
# 5.（選擇）若要搜尋圖片：在 CSE 設定中開啟 Image Search。
# 把金鑰與 cx 設到你的應用環境
# 在 .env 或環境變數中加入：
# 你的前端/後端程式呼叫時用這兩個值。

# ```
# GOOGLE_API_KEY=你的_API_KEY
# GOOGLE_CSE_ID=你的_CX_ID
# ```

# 創建工具
google_search_tool = akasha.create_tool(
    tool_name="google_search_tool",
    tool_description="""
    這是一個使用 Google 搜尋的工具，可以用來查找相關資訊。輸入參數 `query` 為搜尋關鍵字。
    範例:
    - query = "最新的 SQL 查詢最佳實踐"
    """,
    func=google_search_function
)


# 定義一個使用文件檢索增強生成（RAG）技術的工具
def documents_rag_function(query: str) -> str:
    rich.print("Executing documents_rag_tool...")
    db = get_connection()
    try:
        cfg = load_llm_config(db)
    finally:
        db.close()
    ak = get_rag_instance(
        model=cfg["model_name"], embedding_model=cfg["embedding_model"]
    )
    if ak is None:
        ak = akasha.RAG(
            embeddings=cfg["embedding_model"],
            model=context_model(cfg["model_name"]),
            max_input_tokens=3000,
            keep_logs=True,
            verbose=True,
        )
    data_sources = _build_rag_data_sources()
    if not data_sources:
        return "目前沒有已建立索引的 RAG 文件。"
    response = ak(data_source=data_sources, prompt=query)

    return response


# 定義一個工具來進行多步驟思考
def chain_of_thought(query: str) -> str:
    rich.print("Executing chain_of_thought tool...")
    db = get_connection()
    try:
        cfg = load_llm_config(db)
    finally:
        db.close()
        
    ak = akasha.ask(
        model=_configured_agent_model(cfg),
        temperature=cfg["temperature"],
        max_input_tokens=cfg["max_input_tokens"],
        max_output_tokens=cfg["max_output_tokens"],
        verbose=True,
    )
    
    response = ak('將下列使用者提問的需求，拆解成多步驟的思考過程，並且一步步地給出解決方案，最後再給出完整的回答。\n\n使用者提問: ' + query)

    return response


# 創建工具
chain_of_thought_tool = akasha.create_tool(
    tool_name="chain_of_thought_tool",
    tool_description="""
    這是一個進行多步驟思考的工具，可以幫助拆解複雜問題並逐步解決。輸入參數 query 為使用者的提問。
    範例:
    - query = "請說明如何提升銷售業績？"
    """,
    func=chain_of_thought
)


_CHAT_ROUTING_PROMPT = (
    "先根據使用者需要的資訊選擇工具。查禾聯 ERP 的實際數據、彙總或報表時，"
    "直接使用 database_query_workflow_tool。這個工具已內建資料表與欄位定義，"
    "使用完整原問句。同一批資料只查一次。若 ok=false 且 retryable=false，說明失敗原因，不要改寫問題重查。"
    "no_data=true 是查詢完成，請明確回覆查無資料，不得重查或補造數字。其他獨立任務仍須完成。"
    "內部銷售問題未寫公司名時，預設指禾聯。"
    "get_db_table_content 專用於資料表用途、欄位名稱及型別這類結構問題。"
    "問公司文件、規章或作業流程時，使用可用的公司文件工具。"
    "可以直接回答的一般知識、說明或寫作問題直接回答。"
    "後三類無須呼叫資料庫查詢工具。"
    "使用者明確要求畫圖、繪圖或以圖表呈現時，按以下順序執行："
    "需要禾聯資料時先查詢一次，保留原有期間、指標和範圍。收到 ok=true 與 result_markdown 後，"
    "下一個工具必須是 exec_python_code，傳入 Python 程式碼字串 code，使用 result_markdown 的實際資料產出 PNG。"
    "若已有使用者指定的數據，可直接從繪圖開始。圖檔由系統附上，繪圖成功後直接回覆。"
    "若查詢失敗或資料為空，請如實說明。"
)


def build_agent(stream: bool = False):
    db = get_connection()
    try:
        cfg = load_llm_config(db)
    finally:
        db.close()
        
    documents_rag_tool = build_documents_rag_tool()
    tool_list = [
        today_tool,
        database_query_tool,
        table_db_content_tool,
        exec_python_tool,
        google_search_tool,
        upload_file_qa_tool,
        at.saveJSON_tool(),
    ]
    if _build_rag_data_sources():
        tool_list.insert(-1, documents_rag_tool)
    system_prompt = cfg.get("system_prompt") or ""
    return akasha.agents(
        tools=tool_list,
        model=_configured_agent_model(cfg),
        temperature=cfg["temperature"],
        system_prompt="\n\n".join(filter(None, (system_prompt, _CHAT_ROUTING_PROMPT))),
        language='zh',
        verbose=True,
        keep_logs=True,
        max_input_tokens=cfg["max_input_tokens"],
        max_output_tokens=cfg["max_output_tokens"],
        max_round=10,
        stream=stream,
    )


# Global agent instance with stronger singleton pattern
# Global agent instance with Thread-Local storage for safety in ThreadPool
import threading

class AgentThreadLocal(threading.local):
    """
    Thread-local storage for Agent.
    Each thread in the ThreadPool will have its own independent instance of the Agent.
    This prevents race conditions if the Agent object itself holds state during execution.
    """
    def __init__(self):
        super().__init__()
        self._agent = None
        self._stream = None
        self._version = None

    def get_agent(self, stream: bool = False):
        import sys
        
        # Check if this thread already has a cached agent
        version = _get_rag_summary_version()
        if self._agent is not None and self._stream == stream and self._version == version:
            tid = threading.get_ident()
            msg = f"[AGENT CACHE] Using cached agent in Thread {tid} (stream={stream})"
            print(msg, flush=True)
            sys.stdout.flush()
            return self._agent
        
        # Build new agent for this thread
        tid = threading.get_ident()
        msg = f"[AGENT CACHE] Building new agent for Thread {tid} (stream={stream})"
        print(msg, flush=True)
        sys.stdout.flush()
        
        agent = build_agent(stream=stream)
        self._agent = agent
        self._stream = stream
        self._version = version
        return agent

    def clear_cache(self):
        self._agent = None
        self._stream = None
        self._version = None


_thread_local_storage = AgentThreadLocal()


def get_agent(stream: bool = False):
    """Get or create agent instance for the current thread."""
    return _thread_local_storage.get_agent(stream)


def clear_agent_cache():
    """Clear agent cache for the current thread."""
    _thread_local_storage.clear_cache()
