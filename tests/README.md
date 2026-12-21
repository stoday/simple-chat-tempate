# 遠端 Text-to-SQL 驗證

> 文件更新 2026-12-21 17:18（台北時間）｜基準版本 HeranChat **v1.9.3**（`3f5998b`）

若要比較一般問答、SQL、RAG、搜尋與混合工具的速度及品質，請使用[新版評估工具](../docs/EVALUATION.md)。下方保留原有 SQL 專用 runner 的操作方式。

**舊版首次升級先完成 [ChromaDB 遷移](../docs/CHROMADB_MIGRATION.md)。** [PowerShell 腳本](../scripts/remote_text_to_sql.ps1) 預設會更新並重建遠端容器，不會替你搬移舊索引。只測現有站點時用 `-SkipDeploy`，且須已建好測試映像。

## 準備

[runner](run_text_to_sql.py) 透過 Nginx 使用實際註冊、登入、建立對話、送出訊息與 SSE 端點。它會嘗試註冊後登入。先建立正式管理員，避免首位測試使用者取得管理權限。測試會留下對話與事件，也可能查詢真實資料庫，請用受控站點與專用帳號。

在 Linux 遠端主機的專案根目錄確認服務及網路。若列出多個網路，選擇能解析 `simplechat-frontend` 的那一個。

```bash
docker compose ps
docker inspect simplechat-frontend --format '{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}'
docker build -f tests/Dockerfile -t heranchat-text-to-sql-e2e .
mkdir -p artifacts/text_to_sql
```

在專案外建立僅擁有者可讀寫的檔案 `$HOME/.heranchat-e2e.env`，寫入 `TEST_EMAIL`、`TEST_PASSWORD`，可另設 `TEST_DISPLAY_NAME`。每行一組 `名稱=值`，不要提交。更新 [SQL 案例](../docs/text_to_sql_qa_test_cases.md) 或 runner 後須重建測試映像。

## 先驗證單一案例

將 `network` 換成剛才查到的名稱。

```bash
network=your_project_default
docker run --rm --network "$network" \
  --env-file "$HOME/.heranchat-e2e.env" \
  -e BASE_URL=http://simplechat-frontend -e RESULTS_DIR=/results \
  -v "$PWD/artifacts/text_to_sql:/results" \
  heranchat-text-to-sql-e2e --case 01
```

重複 `--case` 可選多題，省略則執行全部。`--timeout` 預設 300 秒，用於讀取串流。案例 ID 取自 Markdown 的「測試個案」標題，保留前導零。檢查 `selected_cases`，若為空即未執行任何題目，即使程序退出碼為 0 也不能視為通過。

## 從 Windows 執行

```powershell
.\scripts\remote_text_to_sql.ps1 -RemoteHost user@host -RemoteProjectPath /opt/heranchat -RemoteNetwork your_project_default -RemoteEnvFile /home/user/.heranchat-e2e.env -SkipDeploy -CaseId 01
```

- 需要本機 Git、SSH、SCP。遠端帳號須可操作 Docker。`RemoteEnvFile` 預設為遠端專案中的 `.env.text-to-sql-e2e`，建議如上明確指定外部檔案。
- 省略 `-SkipDeploy` 時，腳本執行 `git pull --ff-only`、Compose 建置、`up -d --remove-orphans` 和測試映像建置。先確認遠端分支有上游且非 detached HEAD。`-NoCache` 僅作用於測試映像。`-SkipTest` 略過測試。
- `-Push` 另會在本機暫存指定檔案、嘗試提交及推送。先檢查已暫存內容。單純執行測試不需要這個選項。
- 預設用 SCP 取回遠端最新的 JSON 至 `artifacts/text_to_sql`。核對 run ID 與時間，避免將更早的報告誤認為本次結果。

## 如何讀結果

JSON 內的 `run_error` 與 `elapsed_seconds` 屬整次執行。每題含問題、對話及訊息 ID、事件內容、序號、預期與實際 SQL、比對結果或錯誤。runner 優先從 `execute_sql_query` 工具事件取得查詢，找不到時從回答的 SQL 程式碼區塊擷取。

執行錯誤、終止事件不是 `done` 或 SQL 數量不符會使程序失敗。`exact_sql_match` 為 false 本身不會導致退出碼非零。仍須核對資料表、JOIN、日期邊界、篩選條件、分組、排序與數值。未擷取到 SQL 時先檢查 `events` 中的工具名稱和回答格式。不要把含內部資料的完整報告提交或傳給外部服務。

連不到服務時檢查容器網路與 `BASE_URL`。後端連向主機上的 Ollama 使用 `host.docker.internal:11434`。GPU、ODBC 和模型檢查見[部署指南](../docs/CENTOS_GPU_DOCKER_DEPLOYMENT.md)。
