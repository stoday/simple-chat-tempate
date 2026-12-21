# 從使用者提問到串流回答

> 文件更新 2026-12-21 14:15（台北時間）｜適用版本 HeranChat **v1.9.3**（`3f5998b`）

[互動資料流圖](architecture/heranchat-chat-dataflow.html) · [資料表](DB_SCHEMA.md) · [串流契約](AGENT_STREAMING_SPEC.md)

## 一則訊息如何完成

1. [Pinia chat store](../src/stores/chat.js) 送出 `POST /api/messages`，包含 `conversation_id`、`content` 與可選附件。後端 [create_message](../backend/main.py) 驗證權限，寫入使用者訊息、附件資訊和狀態為 `pending` 的 assistant 訊息。回應的 `reply.id` 是後續訂閱與停止生成的識別碼。
2. `schedule_assistant_reply` 與 `run_assistant_reply` 管理背景工作。`_run_reply_worker` 和 `build_reply` 處理輸入、模型呼叫與輸出。標題生成走獨立的 `_generate_conversation_title`，不等同於主回覆。
3. `build_reply` 將歷史對話、時間、使用者身分、上傳檔案、管理員提示與提問組合後，呼叫 `get_agent(stream=True)`。實際模型來自資料庫設定，請用管理介面核對，不要只根據 prompt 內的模型自述判定。
4. [tools.py](../backend/tools.py) 的 `build_agent` 組合系統提示與 `_CHAT_ROUTING_PROMPT`，註冊時間、SQL、資料表說明、Python、搜尋、附件問答與 JSON 工具。有相容的已索引文件時才加入 `documents_rag_tool`。模型可直接回答或呼叫工具。
5. [streaming_events.py](../backend/streaming_events.py) 將模型輸出轉為事件。`answer_delta` 承載回答文字，`thinking`、`tool_call`、`tool_result`、`workflow_stage` 提供過程資訊。事件按訊息遞增編號，寫入 `message_event` 並通知訂閱者。最終回答保存在 `message`。
6. 前端以 JWT 訂閱 `GET /api/messages/{message_id}/stream?after_sequence=0`。重連時帶入最後收到的序號。後端 `stream_message` 從 SQLite 重播並接收新事件。[前端事件處理](../src/services/agentStream.js) 處理重複或缺號。`POST /api/messages/{message_id}/stop` 可停止待處理回覆。

## 模型與工具除錯

| 症狀 | 檢查位置 |
|---|---|
| 回答不符合指示 | 比對 `llm_config.system_prompt`、`build_reply` 的附件提示與 `build_agent` 的工具路由 |
| 上傳檔案與知識庫結果不同 | 聊天附件由 `upload_file_qa_tool` 處理。知識庫走 `_build_rag_data_sources` 和 `documents_rag_function` |
| 顯示已索引但查不到 | 核對 `rag_file`、實體原文、`indexed_embedding_model` 與 ChromaDB。建立索引時另有測試提問及摘要步驟，見[遷移指南](CHROMADB_MIGRATION.md) |
| SQL 不符合問題 | 從 `database_query_workflow_tool` 追到 [run_sql_workflow](../backend/sql_workflow.py)，依序檢查計畫、SQL 產生、驗證與修正，再比對實際查詢 |
| 回覆不連續 | 對照訊息狀態、事件序號、連線的 `after_sequence` 與 Nginx 串流緩衝設定 |

串流封包的 `version: 1` 是協定版本，獨立於 HeranChat 發行版號。
