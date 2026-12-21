# 設定管理

> 文件更新 2026-12-21 14:15（台北時間）｜適用版本 HeranChat **v1.9.3**（`3f5998b`）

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

## 版本同步

1. 修改 `config.toml` 的 `[app].version`。以 `1.9.3` 為例，Git 標籤才加 `v` 前綴。
2. 從專案根目錄執行 `python scripts/sync_version.py`。此[腳本](../scripts/sync_version.py)更新 `package.json` 與 `src/stores/appConfig.js` 的預設值。
3. 另核對 `package-lock.json` 頂層及 `packages[""]` 的兩個 `version`，只更新專案自身版號。檢查 `git diff -- config.toml package.json package-lock.json src/stores/appConfig.js`。
4. 跑[開發測試](DEVELOPMENT.md)，確認版號和建置結果後才提交、建立對應標籤。部署後再驗證實際 API。
