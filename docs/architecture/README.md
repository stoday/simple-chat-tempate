# HeranChat 架構與資料流

> 2026-12-29｜HeranChat **v1.10.1**

已有舊站請看[從 GitLab 原機升級](../GITLAB_UPGRADE.md)。更換主機並搬移資料請看[搬遷指南](../MIGRATION_GUIDE.md)。

圖中的 Agent Worker 包含回覆前的向量比對與命中後的 RAG 查證。文件不使用 Skill，ERP 取數時才載入 erp-query。舊版圖表截圖僅作歷史參考。

本目錄保存 HeranChat 的可編輯 Archify JSON 規格、可直接以瀏覽器開啟的互動式 HTML，以及自動瀏覽器檢查產生的收據與 light/dark 截圖。

## 圖表

| 主題 | 互動圖 | 可編輯規格 |
| --- | --- | --- |
| 系統元件與部署邊界 | [HeranChat 系統架構](./heranchat-system-architecture.html) | [JSON](./heranchat-system-architecture.json) |
| 聊天、Agent 工具與 SSE 回傳 | [HeranChat 聊天與 Agent 串流資料流](./heranchat-chat-dataflow.html) | [JSON](./heranchat-chat-dataflow.json) |

HTML 內建 light/dark theme、搜尋、節點 focus、路徑追蹤、guided views 與匯出功能。圖中文字以繁體中文為主；Archify Viewer 目前沒有 `zh-TW` 固定介面語系，因此 Viewer 自帶按鈕會使用英文。

## 系統架構怎麼讀

正式 Docker 部署由 Nginx 對外開放 port 80。Nginx 提供 Vue SPA，並將 `/api` 與 `/chat_uploads` 同源代理到 FastAPI port 8000。前端的 Axios 與 SSE 請求都附帶相同 JWT。

FastAPI 是授權、對話、訊息、RAG 管理及設定 API 的入口。背景 ThreadPool 執行 Akasha Agent；Agent 的模型與 embedding provider 由 SQLite 中的管理設定選擇，因此圖中刻意不綁定單一供應商。

`simplechat_data` 掛載於 `/app/data`，保存三類資料。

- SQLite 保存使用者、對話、訊息、附件 metadata、`message_event`、RAG 索引狀態，以及 LLM/MSSQL 設定。
  v1.10.1 啟動時由 `init_db()` 建立 `conversation_summary`，並補齊 `llm_config` 的上下文、摘要及工具預算欄位。升級前須備份資料卷。
- Docker named volume 下的 `chat_uploads` 與 `rag_files` 保存實際檔案。
- Akasha 透過 `/app/chromadb` 連結至 `/app/data/chromadb` 保存向量索引。

主機另行掛載可寫的 SQL 提示詞。移機請同時保存提示詞及[整個資料卷](../MIGRATION_GUIDE.md)。

Agent 有兩條主要企業資料工具分支：`documents_rag_tool` 只讀取已索引且 embedding model 相符的文件；`database_query_workflow_tool` 依序執行 Plan、SQL 產生、規則驗證、必要時修復，通過後才以 ODBC Driver 18 查詢 HERAN SQL Server。

## 模型能讀到哪些資料

| 資料 | 送入模型的內容 | 保存位置與期限 |
| --- | --- | --- |
| 對話歷史 | Ollama 啟用記憶時，歷史用量預設達 80% 或超過輪數限制會整理較早訊息，優先保留最近 4 輪。摘要失敗時沿用上次摘要與近期原文 | SQLite 以對話為單位保存摘要與處理進度，原訊息仍保留 |
| 文件 | 先篩選索引與 embedding 模型，再比對向量。命中後在 RAG 預算內查證 | 文件及 ChromaDB 在資料卷內 |
| ERP 結果 | 小表送 Markdown。大表送欄位、列數、有限預覽、部分統計與 `result_ref` | 完整大表暫存為 Parquet，Python 用 `load_sql_result(ref)` 讀取。回覆結束時清理，重播事件無法復原暫存表 |

管理員可在 LLM 設定測試 Ollama 容量，再儲存 32K 至 256K 的上下文設定。歷史與工具用量為估算，同一回覆的工具共用剩餘預算。使用遠端模型時，摘要也會將舊訊息送往該服務。詳見[設定與建議值](../../README.md#ollama-上下文設定)。

## 聊天資料流怎麼讀

1. Vue/Pinia 將文字、附件與 `conversation_id` 送到 `POST /api/messages`。
2. FastAPI 驗證 JWT，先寫入使用者訊息與 pending assistant 訊息；附件內容寫入 file store，metadata 寫入 SQLite。
3. 後端先比對本次問題與可用文件的向量，命中才執行 Akasha RAG。外層 Agent 收到查證結果、對話歷史、系統提示與附件資訊，需要 ERP 數據時載入 erp-query。
4. Agent 產生的 `thinking`、`tool_call`、`tool_result`、`workflow_stage`、`answer_delta` 與 terminal event 都包成 version 1 envelope。
5. 每個事件取得遞增 `sequence` 後寫入 SQLite `message_event`，同時通知目前的 in-memory subscriber queue。
6. 前端使用回覆訊息 ID 訂閱 `GET /api/messages/{id}/stream`；重新連線時帶 `after_sequence`，後端先從 SQLite replay 再接續 live queue。
7. `agentStream` reducer 依 `sequence` 套用事件，忽略重複事件、偵測缺號，並將回答文字與工具執行軌跡更新到 Pinia/UI。

## 原始碼證據

| 邊界 | 實作 |
|---|---|
| 入口與儲存 | [Nginx](../../nginx.conf)、[Compose](../../docker-compose.yml)、[Dockerfile](../../Dockerfile) |
| 訊息與資料庫 | [main.py](../../backend/main.py) 的 `create_message`、`stream_message` 與 [database.py](../../backend/database.py) 的 `init_db` |
| Agent 與檢索 | [向量比對](../../backend/rag_router.py)、[tools.py](../../backend/tools.py) 的 `build_agent`、[SQL 工作流程](../../backend/sql_workflow.py) |
| 上下文與結果 | [預算分配](../../backend/token_budget.py)、[歷史摘要](../../backend/conversation_history.py)、[大表暫存](../../backend/sql_results.py)、[設定介面](../../src/components/ContextBudget.vue) |
| 串流重播 | [事件保存](../../backend/streaming_events.py)、[前端訂閱](../../src/stores/chat.js)、[事件處理](../../src/services/agentStream.js) |

## 重新產生與檢查

在專案根目錄執行：

```powershell
node .\.codex\skills\archify\bin\archify.mjs doctor

node .\.codex\skills\archify\bin\archify.mjs validate architecture .\docs\architecture\heranchat-system-architecture.json --quality showcase --json
node .\.codex\skills\archify\bin\archify.mjs deliver architecture .\docs\architecture\heranchat-system-architecture.json .\docs\architecture\heranchat-system-architecture.html --quality showcase --json
node .\.codex\skills\archify\bin\archify.mjs visual-check .\docs\architecture\heranchat-system-architecture.html --json

node .\.codex\skills\archify\bin\archify.mjs validate dataflow .\docs\architecture\heranchat-chat-dataflow.json --quality showcase --json
node .\.codex\skills\archify\bin\archify.mjs deliver dataflow .\docs\architecture\heranchat-chat-dataflow.json .\docs\architecture\heranchat-chat-dataflow.html --quality showcase --json
node .\.codex\skills\archify\bin\archify.mjs visual-check .\docs\architecture\heranchat-chat-dataflow.html --json
```

`deliver` 證明 deterministic artifact checks 與檔案雜湊；`visual-check` 證明指定桌面尺寸中的瀏覽器 containment、readability 與 light/dark capture。兩者都不取代人眼的視覺判讀。
