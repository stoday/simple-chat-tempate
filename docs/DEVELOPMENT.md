# 開發與測試

> 文件更新 2026-12-29（台北時間）｜適用版本 HeranChat **v1.10.1**

本機環境、安裝和啟動指令見 [README](../README.md)。從專案根目錄執行。開發用 Vite 代理兩組相對路徑，FastAPI 的 Swagger UI 預設在 `http://localhost:8000/docs`。Docker 使用 `http://主機/docs`。

## 修改功能時從哪裡看

| 功能 | 實作 | 驗證重點 |
|---|---|---|
| 身分與授權 | [main.py](../backend/main.py) 的 `get_current_user`、`/api/auth`、`/api/users` | 首位管理員、非管理員權限、登出後重新登入 |
| 對話與附件 | `/api/conversations`、`/api/messages`、[chat.js](../src/stores/chat.js) | 隔離不同使用者、附件與停止回覆 |
| 串流 | [事件後端](../backend/streaming_events.py)、[前端處理](../src/services/agentStream.js) | 斷線續傳、序號與終止事件，見[流程](CHAT_ANSWER_FLOW.md) |
| 文件檢索 | `/api/admin/rag-files`、[索引篩選](../backend/rag_library.py)、[向量路由](../backend/rag_router.py)、[文件問答](../backend/tools.py) | 索引建立、摘要、模型相容性、容器重建後問答 |
| 模型與資料庫 | `/api/admin/llm-config`、`/api/admin/mssql-config`、[SQL 流程](../backend/sql_workflow.py) | 分別測試 LLM、embedding、ODBC 與 SQL 語意 |
| 銷售預測 | [整合測試](../backend/tests/test_sales_forecast.py)、[預測腳本](../backend/tests/fixtures/sales_forecast.py) | 模擬 SQL 查詢與 Agent，實際執行 Parquet 讀取、scikit-learn、繁體中文繪圖及 Excel 附件下載 |

## 測試

Windows PowerShell，先按 README 安裝依賴。pytest 會清理指定的暫存目錄，因此每次提供新的空路徑。

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests tests/evaluation -q --basetemp=".test-tmp/run-$([guid]::NewGuid())"
npm test
npm run build
```

只驗證預測流程可執行 `python -m pytest backend/tests/test_sales_forecast.py -q`。案例使用 150 家門市共 36 個月的合成資料，保留最後 6 個月計算 MAE、RMSE 與 R²，之後重新訓練並預測未來半年。已知的季節週期與線性趨勢方便核對預測值，測試分數無法代表真實銷售預測的表現。

在 Bash 和 GNU tar 環境另跑 `bash tests/test_migrate_chromadb.sh`。這個測試模擬 Docker 指令，用真實檔案測試無索引、還原比對、損毀與拒絕覆寫。實機升級仍須依[升級驗收](CHROMADB_MIGRATION.md)執行。

後端測試使用暫存 SQLite、獨立上傳目錄與模擬 Agent。前端測試使用 Vitest。兩者都無法驗證遠端模型、GPU、實際 MSSQL 或代理配置。需要端到端測試時，使用[測試指南](../tests/README.md)的專用帳號。

## 常見問題

- 啟動提示 `SECRET_KEY` 缺失時，確認專案根目錄 `.env` 與 Compose 環境已重新載入，勿將密鑰寫入日誌。
- 前端正常但登入失敗時，從相同入口查看 `/api/config` 是否為 JSON。核對[代理及網域](DOMAIN_CONFIG.md)。
- 每則回覆都會建立獨立 Agent，避免沿用前一題載入的 ERP 工具。比較效能時固定啟動方式、模型與測試輸入。
- 追查問題時用 conversation ID 和 message ID 對照事件，對外分享前移除完整 prompt、個資、文件內容、SQL 結果與憑證。
