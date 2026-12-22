# 從使用者提問到串流回答

> 文件更新 2026-12-22（台北時間）｜適用版本 HeranChat **v1.10.0**

[互動資料流圖](architecture/heranchat-chat-dataflow.html) · [資料表](DB_SCHEMA.md) · [串流契約](AGENT_STREAMING_SPEC.md)

## 一則訊息如何完成

1. [Pinia chat store](../src/stores/chat.js) 送出 `POST /api/messages`，包含 `conversation_id`、`content` 與可選附件。後端 [create_message](../backend/main.py) 驗證權限，寫入使用者訊息、附件資訊和狀態為 `pending` 的 assistant 訊息。回應的 `reply.id` 是後續訂閱與停止生成的識別碼。
2. `schedule_assistant_reply` 與 `run_assistant_reply` 管理背景工作。`_run_reply_worker` 和 `build_reply` 處理輸入、模型呼叫與輸出。標題生成走獨立的 `_generate_conversation_title`，不等同於主回覆。
3. `build_reply` 將歷史對話、時間、使用者身分、上傳檔案、管理員提示與提問組合後，呼叫 `get_agent(stream=True)`。實際模型來自資料庫設定，請用管理介面核對，不要只根據 prompt 內的模型自述判定。
4. [rag_router.py](../backend/rag_router.py) 在外層 Agent 執行前比對問題與知識庫。命中時由後端執行文件問答，把查證結果交給 Agent。[tools.py](../backend/tools.py) 的 `build_agent` 註冊時間、資料表說明、Python、搜尋、附件問答與 JSON 工具。SQL 工具隨 ERP Skill 載入。
5. [streaming_events.py](../backend/streaming_events.py) 將模型輸出轉為事件。`answer_delta` 承載回答文字，`thinking`、`tool_call`、`tool_result`、`workflow_stage` 提供過程資訊。事件按訊息遞增編號，寫入 `message_event` 並通知訂閱者。最終回答保存在 `message`。
6. 前端以 JWT 訂閱 `GET /api/messages/{message_id}/stream?after_sequence=0`。重連時帶入最後收到的序號。後端 `stream_message` 從 SQLite 重播並接收新事件。[前端事件處理](../src/services/agentStream.js) 處理重複或缺號。`POST /api/messages/{message_id}/stop` 可停止待處理回覆。

## Ollama 文字模型與串流

所有以 `ollama:` 設定的文字模型透過 [context_model](../backend/tools.py) 使用 `num_ctx=32768`。涵蓋外層 Agent、SQL 規劃與修復、RAG 索引測試與查詢、文件摘要、標題、附件問答、提示詞改寫、任務拆解與管理頁連線測試。模型名稱仍用於辨識索引，無須因上下文設定改變重建向量庫。上游模型或硬體仍可能限制可用長度。

Akasha 的輸入預算、單次輸出長度及 embedding 模型的限制各自獨立。例如文件檢索的輸入預算仍為 3000，摘要為 8000。這兩個數字不會改變 Ollama 載入文字模型的上下文。可在查詢過程用 `ollama ps` 核對 CONTEXT。

SSE 在 15 秒沒有事件時送出 `: keep-alive` 註解，不寫入事件表、不占序號。瀏覽器建立連線或讀取資料等待 45 秒仍無回應時，關閉該連線並用最後完整事件的序號續接。連續失敗最多重試 6 次，收到新序號後重設計數。驗證失敗、無權限、訊息不存在或使用者主動停止時不自動重試。串流恢復只使用 GET，不再送出提問。

## SQL 重試與停止條件

以下為 v1.10.0 的查詢行為。ERP Skill 控制查詢工具的載入，SQL 規劃與驗證仍由後端執行。

- 查詢計畫不通過時，直接停止。SQL 驗證失敗，或 ODBC 指出可修正的語法、欄位等問題時，整次工作流程合計最多修正兩次。每次改寫都要重新驗證才能執行。
- 連線、權限、登入、逾時、未辨識錯誤或明確標記 `retryable=false` 時，不請模型改寫 SQL。暫時性中斷也不會自動重連。
- 修復交回空白或重複的 SQL 時，不再送到資料庫。不同 SQL 若再次遇到同一組錯誤，也會停止修復。以 `workflow_stage` 中 `repair` 的 `started` 計算實際修復次數。
- 同一則回覆內，單一需求以原問句為快取鍵。即使 Agent 改寫提問也沿用第一次查詢的結果，包含失敗與空結果。若原句有「分別」、「比較」等多項需求線索，保留不同子查詢。這是文字規則，可能誤判複合問題。快取不跨訊息或使用者。
- SQL 成功回傳 `row_count` 與 `no_data`。零列或全為 NULL 時，提示模型如實說明、不放寬條件重查、不畫空圖，並繼續獨立搜尋。數值 0 仍是有效結果。工具呼叫次數可能高於實際執行次數，請核對 `workflow_stage`。

## 向量比對與文件問答

1. 查詢 SQLite，只使用已索引、向量模型一致且原檔存在的文件。空問題與沒有可查文件時跳過。問題明確包含檔名時縮小檢索範圍。指定的《文件名》不存在時不改查其他檔案。
2. 用目前設定的 embedding 服務向量化本次問題，查詢 Akasha 的 ChromaDB 索引。查詢條件限定可用來源，取最多 8 個鄰近片段，再以餘弦相似度評分。若使用外部模型，所有進入此步驟的問題都會傳至該服務，包含非文件題。
3. 預設 0.80 以上直接採用。0.55 至 0.80 之間需另有兩個相同詞項，或一個至少四字元的英數詞項。中文使用連續兩字比對。明確指定檔名時仍用向量檢索排序，但不受門檻限制。依模型和語料調整後端環境變數 `RAG_SIMILARITY_FLOOR` 和 `RAG_SIMILARITY_THRESHOLD`，需符合 0 ≤ 下限 ≤ 上限 ≤ 1。
4. 命中時將最多 5 個片段交給 `akasha.RAG`，用 BM25 重排，避免再次把問題送去向量化。後端記錄 `documents_rag_tool` 事件，外層 Agent 不再接收整份文件摘要清單。未命中時沿用一般問答、附件或 ERP 流程。服務異常或缺少索引時，提示模型無法查證，並保留其他功能。

## Akasha 原生 ERP Skill

每次回覆建立獨立的 Agent。Akasha 1.8.4 的 middleware 會保留已載入的工具，分開建立可避免下一題沿用。後端用 Akasha 的 `load_skill_directory` 讀取 [erp-query](../backend/skills/erp-query/SKILL.md)，把 SQL 工具綁到 Skill 物件，再傳給 `akasha.agents(skills=...)`。不需另設開關。

- 查 ERP 數據時，模型先呼叫 `load_skill(reference="erp-query")`，取得操作指令與 `database_query_workflow_tool`。內層 SQL 計畫、產生與修正沿用完整知識檔。這個載入步驟會增加一次工具呼叫。
- 文件問答不載入 Skill。驗收時核對文件工具紀錄、文件名稱與原文。
- 一般問答直接回答。查資料表結構用 `get_db_table_content`。對話附件用 `upload_file_qa_tool`。

## 模型與工具除錯

| 症狀 | 檢查位置 |
|---|---|
| 回答不符合指示 | 比對 `llm_config.system_prompt`、`build_reply` 的附件提示與 `build_agent` 的工具路由 |
| 上傳檔案與知識庫結果不同 | 聊天附件由 `upload_file_qa_tool` 處理。知識庫走 `select_documents` 和 `documents_rag_function` |
| 顯示已索引但查不到 | 核對 `rag_file`、實體原文、`indexed_embedding_model` 與 ChromaDB。建立索引時另有測試提問及摘要步驟，見[遷移指南](CHROMADB_MIGRATION.md) |
| SQL 不符合問題 | 從 `database_query_workflow_tool` 追到 [run_sql_workflow](../backend/sql_workflow.py)，依序檢查計畫、SQL 產生、驗證與修正，再比對實際查詢 |
| 回覆不連續 | 對照訊息狀態、事件序號、連線的 `after_sequence` 與 Nginx 串流緩衝設定 |

串流封包的 `version: 1` 是協定版本，獨立於 HeranChat 發行版號。
