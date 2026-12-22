# HeranChat 設定速查

> 文件更新 2026-12-22（台北時間）｜適用版本 HeranChat **v1.10.0**

| 想調整的項目 | 修改位置 | 套用方式 |
|---|---|---|
| 名稱、主題、角色、上傳格式 | [config.toml](config.toml) | Docker 重建後端映像並重建容器，重新整理頁面 |
| JWT 密鑰、供應商金鑰 | 主機專案目錄的 `.env` | 重建後端容器 |
| 聊天模型、embedding、MSSQL | 管理員設定頁 | 儲存並測試，確認舊索引仍可用 |
| 向量篩選門檻 | 後端 .env 選填 RAG_SIMILARITY_FLOOR（0.55）與 RAG_SIMILARITY_THRESHOLD（0.80） | 本機重啟後端，Compose 重建 backend 容器 |
| SQL 知識 | [提示詞](backend/Knowledge/optimized_prompt_full.txt) | 核對主機與容器的可寫掛載內容 |
| 網域、代理、埠 | [網域設定](docs/DOMAIN_CONFIG.md) | 按開發或 Docker 環境套用 |
| 版本 | [版本同步](docs/CONFIG_MANAGEMENT.md#版本同步) | 逐項核對四個檔案及實際 API |

**首次從舊版升級先做 [ChromaDB 遷移](docs/CHROMADB_MIGRATION.md)。** 例行設定變更與驗證請看[設定管理](docs/CONFIG_MANAGEMENT.md)。
