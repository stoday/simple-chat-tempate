import os
import sqlite3
from pathlib import Path
from typing import Generator
from .token_budget import OLLAMA_CONTEXT, PROFILES, TOOL_PROFILES, budgeted, tool_limits

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / "simplechat.db"
DB_PATH = Path(os.environ.get("SIMPLECHAT_DB_PATH", DEFAULT_DB))

USER_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS user (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    display_name TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_login_at TEXT
);
"""

CONVERSATION_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS conversation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT 'New Chat',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(user_id) REFERENCES user(id) ON DELETE CASCADE
);
"""

MESSAGE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS message (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    sender_type TEXT NOT NULL CHECK(sender_type IN ('user','assistant')),
    content TEXT NOT NULL,
    conversation_id INTEGER,
    status TEXT NOT NULL DEFAULT 'completed',
    parent_message_id INTEGER,
    stopped_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(user_id) REFERENCES user(id) ON DELETE CASCADE
);
"""

CONVERSATION_SUMMARY_SQL = """
CREATE TABLE IF NOT EXISTS conversation_summary (
    conversation_id INTEGER PRIMARY KEY REFERENCES conversation(id) ON DELETE CASCADE,
    through_message_id INTEGER NOT NULL,
    summary TEXT NOT NULL,
    before_estimate INTEGER NOT NULL,
    after_estimate INTEGER NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

MESSAGE_FILE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS message_file (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL,
    file_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    mime_type TEXT,
    size_bytes INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(message_id) REFERENCES message(id) ON DELETE CASCADE
);
"""

MESSAGE_EVENT_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS message_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(message_id, sequence),
    FOREIGN KEY(message_id) REFERENCES message(id) ON DELETE CASCADE
);
"""

RAG_FILE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS rag_file (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    mime_type TEXT,
    size_bytes INTEGER,
    summary TEXT,
    summary_updated_at TEXT,
    summary_error TEXT,
    index_status TEXT NOT NULL DEFAULT 'pending',
    indexed_at TEXT,
    indexed_embedding_model TEXT,
    index_error TEXT,
    uploaded_by INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY(uploaded_by) REFERENCES user(id) ON DELETE SET NULL
);
"""

MSSQL_CONFIG_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS mssql_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    server TEXT,
    database TEXT,
    username TEXT,
    password TEXT,
    use_trusted INTEGER DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

LLM_CONFIG_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS llm_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    model_name TEXT NOT NULL DEFAULT 'gemini:gemini-2.5-flash',
    embedding_model TEXT NOT NULL DEFAULT 'gemini:gemini-embedding-001',
    temperature REAL NOT NULL DEFAULT 0.7,
    max_input_tokens INTEGER NOT NULL DEFAULT 1048576,
    max_output_tokens INTEGER NOT NULL DEFAULT 8192,
    system_prompt TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def init_db() -> None:
    """Create the SQLite database file and ensure required tables exist."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(USER_TABLE_SQL)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS role_restriction (
                role TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0,
                prompt TEXT NOT NULL
            )
        """)
        conn.execute(CONVERSATION_TABLE_SQL)
        conn.execute(CONVERSATION_SUMMARY_SQL)
        conn.execute(MESSAGE_TABLE_SQL)
        conn.execute(MESSAGE_FILE_TABLE_SQL)
        conn.execute(MESSAGE_EVENT_TABLE_SQL)
        conn.execute(RAG_FILE_TABLE_SQL)
        conn.execute(MSSQL_CONFIG_TABLE_SQL)
        conn.execute(LLM_CONFIG_TABLE_SQL)
        
        # Insert default LLM config if not exists
        conn.execute("""
            INSERT OR IGNORE INTO llm_config (id, model_name, temperature, max_input_tokens, max_output_tokens)
            VALUES (1, 'gemini:gemini-2.5-flash', 0.7, 1048576, 8192)
        """)
        
        ensure_message_columns(conn)
        ensure_rag_file_columns(conn)
        ensure_llm_config_columns(conn)
        conn.commit()


def ensure_message_columns(conn: sqlite3.Connection) -> None:
    info = conn.execute("PRAGMA table_info(message)").fetchall()
    columns = {row[1] for row in info}
    if "conversation_id" not in columns:
        conn.execute("ALTER TABLE message ADD COLUMN conversation_id INTEGER")
    if "status" not in columns:
        conn.execute("ALTER TABLE message ADD COLUMN status TEXT NOT NULL DEFAULT 'completed'")
    if "parent_message_id" not in columns:
        conn.execute("ALTER TABLE message ADD COLUMN parent_message_id INTEGER")
    if "stopped_at" not in columns:
        conn.execute("ALTER TABLE message ADD COLUMN stopped_at TEXT")


def ensure_rag_file_columns(conn: sqlite3.Connection) -> None:
    info = conn.execute("PRAGMA table_info(rag_file)").fetchall()
    columns = {row[1] for row in info}
    if "summary" not in columns:
        conn.execute("ALTER TABLE rag_file ADD COLUMN summary TEXT")
    if "summary_updated_at" not in columns:
        conn.execute("ALTER TABLE rag_file ADD COLUMN summary_updated_at TEXT")
    if "summary_error" not in columns:
        conn.execute("ALTER TABLE rag_file ADD COLUMN summary_error TEXT")
    if "index_status" not in columns:
        conn.execute(
            "ALTER TABLE rag_file ADD COLUMN index_status TEXT NOT NULL DEFAULT 'pending'"
        )
    if "indexed_at" not in columns:
        conn.execute("ALTER TABLE rag_file ADD COLUMN indexed_at TEXT")
    if "indexed_embedding_model" not in columns:
        conn.execute("ALTER TABLE rag_file ADD COLUMN indexed_embedding_model TEXT")
    if "index_error" not in columns:
        conn.execute("ALTER TABLE rag_file ADD COLUMN index_error TEXT")


def ensure_llm_config_columns(conn: sqlite3.Connection) -> None:
    info = conn.execute("PRAGMA table_info(llm_config)").fetchall()
    columns = {row[1] for row in info}
    defaults = {"context_window": OLLAMA_CONTEXT, "auto_budget": 1, **PROFILES[OLLAMA_CONTEXT],
                "auto_tool_budget": 1, **TOOL_PROFILES[OLLAMA_CONTEXT],
                "summary_enabled": 1, "summary_threshold": 80, "summary_tokens": 4096,
                "summary_keep_rounds": 4}
    for name, value in defaults.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE llm_config ADD COLUMN {name} INTEGER NOT NULL DEFAULT {value}")
    if "auto_budget" not in columns:
        # Keep existing custom limits if they fit the original runner context.
        conn.execute("""
            UPDATE llm_config SET auto_budget = 0,
              history_tokens = max_input_tokens / 4, tool_tokens = max_input_tokens / 3,
              rag_tokens = min(3000, max_input_tokens / 4)
            WHERE lower(model_name) LIKE 'ollama:%' AND max_input_tokens >= 4
            AND max_output_tokens > 0 AND max_input_tokens + max_output_tokens <= 30720
            AND (max_input_tokens != 24576 OR max_output_tokens != 6144)
        """)
    if "auto_tool_budget" not in columns:
        row = conn.execute("SELECT context_window, tool_tokens, max_output_tokens FROM llm_config WHERE id=1").fetchone()
        if row:
            limits = tool_limits(dict(context_window=row[0], tool_tokens=row[1], max_output_tokens=row[2]))
            assignments = ", ".join(f"{key} = ?" for key in limits)
            conn.execute(f"UPDATE llm_config SET {assignments} WHERE id=1", list(limits.values()))
    if "embedding_model" not in columns:
        conn.execute(
            "ALTER TABLE llm_config ADD COLUMN embedding_model TEXT NOT NULL "
            "DEFAULT 'gemini:gemini-embedding-001'"
        )


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def get_db() -> Generator[sqlite3.Connection, None, None]:
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def load_llm_config(db: sqlite3.Connection) -> dict:
    row = db.execute("SELECT * FROM llm_config WHERE id = 1").fetchone()
    if row:
        return budgeted(dict(row))
    return {
        "model_name": "gemini:gemini-2.5-flash",
        "embedding_model": "gemini:gemini-embedding-001",
        "temperature": 0.7,
        "max_input_tokens": 1048576,
        "max_output_tokens": 8192,
        "system_prompt": None
    }
