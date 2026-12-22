# HeranChat v1.10.0 升級說明

> 文件更新 2026-12-22（台北時間）｜適用版本 HeranChat **v1.10.0**

## 文件查詢

管理員可上傳自己的文件並建立索引。使用者可直接提問，也可用《文件名》指定來源。示範用的會議室規則和旅遊指南都可以替換。

後端先檢查索引狀態、向量模型及原檔。未指定檔名時，比對問題與文件片段的向量，分數落在兩個門檻之間時再核對詞項。命中後由 Akasha RAG 讀取片段，交給 Agent 整理答案。指定已知文件會限制搜尋範圍並略過分數門檻。找不到指定文件時，先核對檔名與索引狀態。

有可用文件時，一般問答和 ERP 查詢也可能多一次向量模型請求。使用遠端服務前，請確認問題內容可以傳送到該主機。詳見[問答流程](CHAT_ANSWER_FLOW.md)。

## ERP 查詢與模型設定

- 系統預設註冊 Akasha 原生 [erp-query Skill](../backend/skills/erp-query/SKILL.md)。ERP 查詢規則集中在這份檔案，已移除自製 Prompt Skill。查詢成功但沒有資料時，請先核對日期與篩選條件。
- Ollama 文字模型使用 32768 的上下文。RAG 的 3000 是檢索輸入預算。串流中斷時，可從[問答流程](CHAT_ANSWER_FLOW.md)查閱重連與事件處理方式。
- **可以沿用原有的 .env**。兩個選填參數為 `RAG_SIMILARITY_FLOOR`（預設 0.55）與 `RAG_SIMILARITY_THRESHOLD`（預設 0.80）。要調整時，請參照[設定管理](CONFIG_MANAGEMENT.md)並重建後端容器。

## 更新既有 Docker Compose 站點

1. 停止寫入，記下目前的 Git 版本、Compose 專案名稱與掛載來源。依[搬遷指南](MIGRATION_GUIDE.md)備份資料卷、站點設定、密鑰和 SQL 知識檔。
2. v1.9.2 或更早的站點若仍將 ChromaDB 放在容器內，先依[索引遷移指南](CHROMADB_MIGRATION.md)複製並驗證索引，再移除舊容器。v1.9.3 已完成持久化的站點請沿用原掛載，無須重複搬移。
3. 取得包含 v1.10.0 的已核准程式碼，核對 `config.toml`。沿用原本的 Compose 專案與設定，在專案目錄執行下列指令。建置失敗時先排除錯誤，保留舊映像和備份。

   ```bash
   docker compose build backend frontend
   docker compose up -d --no-build
   docker compose ps
   ```

4. 核對後端 `/api/config` 與 `/openapi.json` 的版號為 `1.10.0`。登入檢查歷史對話與附件。在設定頁測試兩個模型，再查一份舊文件及一筆已知 ERP 資料。索引、原檔與向量模型相容時可直接沿用。換向量模型後請重新建立索引。
5. 驗收失敗時保持停寫，還原先前映像、站點設定與相同時間點的資料備份，重新核對後再開放使用。

## 教材

參閱[操作影片與練習](TUTORIALS.md)、[程式交接簡報](HeranChat-Handover.html)及[評估方法](EVALUATION.md)。先前的 [Skill 評估紀錄](AKASHA_SKILL_EVALUATION.md)保留測試當時的版號。
