# HeranChat 跨主機搬遷

> 文件更新 2026-12-21 14:15（台北時間）｜適用版本 HeranChat **v1.9.3**（`3f5998b`）

先在來源機確認版本與資料位置。以下指令適用 Linux Docker Compose，假設在原專案目錄執行、Docker 使用本機引擎，且具有 Docker 操作權限。

| 目前情況 | 從哪裡開始 |
|---|---|
| 新主機不帶舊資料 | [部署指南](CENTOS_GPU_DOCKER_DEPLOYMENT.md)，無須還原 |
| 舊後端尚未掛載 ChromaDB | 先在原機完成 [一次性遷移](CHROMADB_MIGRATION.md)，再做整卷備份 |
| 已使用 v1.9.3 持久化 | 照以下步驟搬遷 |
| 直接用 Python 啟動 | 見文末的本機資料路徑 |

## 1 確認來源

```bash
git rev-parse HEAD
docker compose ps
docker compose exec backend sh -ec 'test /app/chromadb -ef /app/data/chromadb && du -sh /app/data/*'
docker inspect simplechat-backend --format '{{range .Mounts}}{{println .Name .Destination}}{{end}}'
```

確認連結測試成功，且 `/app/data` 是具名資料卷。若失敗，先釐清索引位置。**不要先執行 `docker compose down` 或自動更新。**

## 2 停寫與備份

暫停入口和排程，讓執行中的工作結束。利用已停止的 backend 容器找到實際卷名，避免猜測專案前綴。以下每段都須成功才繼續。主機需有 `alpine` 映像或能下載它。

```bash
umask 077
backup=$(mktemp -d "$HOME/heranchat-backup.XXXXXXXX")
test -n "$backup" || exit 1
echo "$backup"
docker compose stop -t 60 backend &&
volume=$(docker inspect simplechat-backend --format '{{range .Mounts}}{{if eq .Destination "/app/data"}}{{.Name}}{{end}}{{end}}') &&
test -n "$volume" &&
docker run --rm -v "$volume:/data:ro" alpine tar -C /data -czf - . > "$backup/data.tgz" &&
(cd "$backup" && tar -tzf data.tgz >/dev/null && sha256sum data.tgz > SHA256SUMS)
```

另存 `backend/Knowledge/optimized_prompt_full.txt`、站點的 `config.toml`、部署版本與模型清單。經受控管道移交 `.env`，核對新主機網域、金鑰、MSSQL 與模型端點。外部 MSSQL、Ollama 模型卷與 Tunnel 設定不在壓縮檔內。備份含文件、帳戶和可能的資料庫密碼，勿存入 Git 或 Docker 建置目錄。

## 3 在新主機還原到空卷

將 `data.tgz` 與 `SHA256SUMS` 安全傳到新主機。準備同版程式、設定及 prompt，確認 TCP 80 可用。以下僅適用**尚未有服務的新專案**。若已有 backend 或資料卷非空，先確認要還原的專案，避免混入既有資料。

```bash
cd /opt/heranchat
backup=/path/to/transferred-backup
(cd "$backup" && sha256sum -c SHA256SUMS) &&
docker compose config --quiet &&
docker compose build &&
docker compose create backend
```

`create` 只建立容器，尚未啟動應用程式。映像可能已在新卷建立空的上傳目錄，允許空目錄但拒絕已有檔案或連結的卷。

```bash
volume=$(docker inspect simplechat-backend --format '{{range .Mounts}}{{if eq .Destination "/app/data"}}{{.Name}}{{end}}{{end}}') &&
test -n "$volume" &&
docker run --rm -i -v "$volume:/data" alpine sh -ec '
  cd /data
  test -z "$(find . ! -type d -print)"
  tar -xzf -
  test -s simplechat.db
  test -d chromadb
' < "$backup/data.tgz" &&
docker compose up -d --no-build
```

## 4 驗收與切換

等待服務就緒，驗證 `curl -fsS http://127.0.0.1/api/config`、原帳號登入、歷史對話、附件下載與既有 RAG 文件查詢。重做第 1 步的路徑檢查，另測 LLM、embedding 和 MSSQL。確認後才切換入口，避免兩台同時寫入。失敗時先停新站，若尚無新寫入可在來源機用 `docker compose start backend` 恢復，再切回原入口。已有新寫入時先保存並核對差異。

## 非容器環境

先停止後端。預設檔案為 `backend/simplechat.db`、`backend/chat_uploads/`、`backend/rag_files/` 及啟動工作目錄的 `chromadb/`。前三項以實際環境變數為準。變更路徑、作業系統或 embedding 模型後，Akasha 可能使用不同的索引子目錄，須以實際問答驗收，必要時重建索引。
