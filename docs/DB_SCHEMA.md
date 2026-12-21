# SQLite 與實體資料配置

> 文件更新 2026-12-21 14:15（台北時間）｜適用版本 HeranChat **v1.9.3**（`3f5998b`）

[database.py](../backend/database.py) 的 `init_db` 建立八張表並啟用 WAL，另為舊有的 message、rag_file 和 llm_config 補欄位。`get_connection` 啟用 SQLite 外鍵。預設模型資料只在尚未建立時插入。

| 用途 | 本機預設 | Docker | 設定 |
|---|---|---|---|
| SQLite | `backend/simplechat.db` | `/app/data/simplechat.db` | `SIMPLECHAT_DB_PATH` |
| 聊天附件 | `backend/chat_uploads/` | `/app/data/chat_uploads/` | `CHAT_UPLOAD_ROOT` |
| RAG 原文 | `backend/rag_files/` | `/app/data/rag_files/` | `RAG_UPLOAD_ROOT` |
| 向量索引 | 工作目錄的 `chromadb/` | `/app/data/chromadb/` | Dockerfile 建立符號連結 |

## 資料表及欄位

以下按新建 SQLite 的欄位順序列出。每張表的 `id` 為整數主鍵。升級過的資料庫欄位順序可能不同。

### `user`

登入帳號、bcrypt 密碼雜湊、角色與最後登入時間。email 唯一。

`id`、`email`、`password_hash`、`role`、`display_name`、`created_at`、`last_login_at`

### `conversation`

一位使用者的對話標題及建立與更新時間。

`id`、`user_id`、`title`、`created_at`、`updated_at`

### `message`

使用者訊息與助理回答。sender_type 限 user、assistant。conversation_id 和 parent_message_id 由應用程式維護，沒有宣告外鍵。

`id`、`user_id`、`sender_type`、`content`、`conversation_id`、`status`、`parent_message_id`、`stopped_at`、`created_at`

### `message_file`

附件名稱、相對路徑、格式與大小。實體檔案另存。

`id`、`message_id`、`file_name`、`file_path`、`mime_type`、`size_bytes`、`created_at`

### `message_event`

每則訊息的事件序號、類型與 JSON。message_id 與 sequence 合併唯一，供 SSE 續傳。

`id`、`message_id`、`sequence`、`event_type`、`payload_json`、`created_at`

### `rag_file`

共用文件、摘要、索引狀態、建立模型和錯誤。索引預設 pending。

`id`、`file_name`、`file_path`、`mime_type`、`size_bytes`、`summary`、`summary_updated_at`、`summary_error`、`index_status`、`indexed_at`、`indexed_embedding_model`、`index_error`、`uploaded_by`、`created_at`

### `mssql_config`

單筆連線設定，id 固定為 1。可能含密碼，請限制備份存取。

`id`、`server`、`database`、`username`、`password`、`use_trusted`、`updated_at`

### `llm_config`

單筆聊天與嵌入模型、溫度、token 上限及系統提示，id 固定為 1。

`id`、`model_name`、`embedding_model`、`temperature`、`max_input_tokens`、`max_output_tokens`、`system_prompt`、`updated_at`

## 刪除與備份

刪除 user 會依外鍵級聯刪除其 conversation 和 message，rag_file 的 uploaded_by 改為 NULL。刪除 message 時相關 message_file 和 message_event 一併刪除。實體檔案由應用程式管理，SQL 外鍵不會清理磁碟檔案。

`rag_file.index_status` 為 `indexed` 只記錄建索引狀態。需同時核對原始文件、模型與向量目錄。運行中的 SQLite 請用備份 API 取得一致快照。搬機需要[整卷備份](MIGRATION_GUIDE.md)與外部設定，不能只複製主資料庫。
