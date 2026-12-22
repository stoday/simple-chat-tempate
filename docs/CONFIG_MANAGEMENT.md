# 設定管理

> 文件更新 2026-12-22（台北時間）｜適用版本 HeranChat **v1.10.0**

## 設定從哪裡載入

- [config.toml](../config.toml) 的 `branding`、`app`、`roles`、`uploads`、`theme` 和 `theme_presets` 經 `/api/config` 提供給前端。避免在這些欄位寫入密鑰。後端啟動時另讀取根目錄設定以決定 API 標題、版號與 CORS。`APP_CONFIG_PATH` 僅改變應用設定載入位置，無法一併覆蓋啟動階段的讀取。
- `.env` 必須提供 `SECRET_KEY`。依供應商設定 API key。Google 搜尋使用 `GSEARCH_API_KEY` 或 `GOOGLE_API_KEY`，以及 `GOOGLE_CSE_ID`。更換 JWT 密鑰後使用者須重新登入。
- SQLite 保存模型和 MSSQL 設定。管理員修改後分別測試聊天、embedding、資料庫連線。更換 embedding 模型後確認文件的 `indexed_embedding_model`，必要時重建索引。
- [Compose](../docker-compose.yml) 以 `environment` 指定三個資料路徑，優先於 `env_file`。ChromaDB 經連結使用相同資料卷。詳見[資料配置](DB_SCHEMA.md)及[網域說明](DOMAIN_CONFIG.md)。

## 套用設定

首次升級請先完成 [ChromaDB 遷移](CHROMADB_MIGRATION.md)。本機修改啟動設定後重啟 Uvicorn。Docker 的 `config.toml` 隨後端映像打包，`nginx.conf` 和前端程式隨前端映像打包，單靠 restart 不會取得新版檔案。

```bash
# 僅變更 .env 時可略過 build。只修改一端時只需建置該服務。
docker compose config --quiet
docker compose build backend frontend
docker compose up -d --no-build --force-recreate backend frontend
docker compose ps
```

待服務就緒，從同一入口比對 `/api/config` 的 `app.version` 和 `/openapi.json` 的 `info.version`，再重新整理登入頁。環境設定不會自動同步至 Cloudflare。

## 向量比對設定

v1.10.0 沿用站點的 `.env`，沒有新增必填項目。下列兩項只在調整門檻時加入。

```dotenv
RAG_SIMILARITY_FLOOR=0.55
RAG_SIMILARITY_THRESHOLD=0.80
```

下限和上限都在 0 到 1 之間，下限不得大於上限。中間分數另做文字比對。設定錯誤會讓知識庫查證無法使用。更換 embedding 模型後，先重新建立索引，再用相關和不相關的題目校準。詳見[問答流程](CHAT_ANSWER_FLOW.md)。

有相容索引和原檔時，一般問題與 ERP 題也可能送往向量服務。後端只比對本次問題，附件內容另走附件問答。若使用遠端模型，請先確認資料傳送範圍。舊的提示詞篩選開關已無作用，ERP Skill 預設註冊。

## 版本同步

1. 修改 `config.toml` 的 `[app].version`。以 `1.10.0` 為例，Git 標籤才加 `v` 前綴。
2. 從專案根目錄執行 `python scripts/sync_version.py`。此[腳本](../scripts/sync_version.py)同步 package.json、package-lock.json、src/stores/appConfig.js 和 backend/main.py 的備援版號。
3. 另核對 `package-lock.json` 頂層及 `packages[""]` 的兩個 `version`，只更新專案自身版號。檢查 `git diff -- config.toml package.json package-lock.json src/stores/appConfig.js backend/main.py`。
4. 跑[開發測試](DEVELOPMENT.md)，確認版號和建置結果後才提交、建立對應標籤。部署後再驗證實際 API。
