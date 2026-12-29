# 從 GitLab 升級已有的 HeranChat

適用於另一台已用 Linux、Docker Compose v2 部署的主機，保留該機原有帳號、對話、文件與設定。以下在**舊站主機**操作，假設原目錄為 `/opt/heranchat`、服務為 backend / frontend、使用預設 Compose 專案名稱，且目前檢出的程式與運行版本一致。若原本有 `-p`、`-f` 或特殊環境變數，所有指令都須沿用，含遷移腳本內的 Compose 呼叫。CentOS 7 請另遵循[離線鎖版限制](CENTOS_GPU_DOCKER_DEPLOYMENT.md)。

## 1. 確認來源與目標版本

在同一個 Bash 工作階段逐段執行，任何錯誤都先停下來。先確認有 GitLab 讀取權限。不要把密碼或 token 寫進網址。

```bash
cd /opt/heranchat
git remote -v
git status --short
git log -1 --oneline
sudo docker compose ps -a
sudo docker compose exec -T backend ls -ld /app/chromadb /app/data
df -h .
```

若 origin 已指向正確 GitLab 專案，使用下方的 origin。若指向 GitHub 或其他站台，從 GitLab 的 Clone 複製 SSH 網址，執行一次 `git remote add gitlab <GitLab-SSH-URL>`，並將下方 remote 改為 gitlab。範例採 main，正式環境請換成實際發布分支。

```bash
remote=origin
branch=main
old=$(git rev-parse HEAD)
git fetch "$remote" "refs/heads/$branch" &&
target=$(git rev-parse --verify 'FETCH_HEAD^{commit}') &&
git log -1 --oneline "$target" &&
git diff --stat "$old" "$target"
git ls-tree -r --name-only "$target" -- backend/token_budget.py backend/conversation_history.py backend/sql_results.py src/components/ContextBudget.vue
```

若要部署架構圖中的 v1.10.1，最後一行應列出四個檔案，還要確認相關程式與依賴都已提交並推到 GitLab。版本字串可能相同，以 SHA 為準。若 SHA 相同且運行映像已是該版本，可跳過更新。若 `git merge-base --is-ancestor "$old" "$target"` 失敗，先核對分支或本機專屬提交。

## 2. 停寫並備份

先暫停外部入口、自動部署和排程，等進行中的回覆與索引完成。若步驟 1 顯示 `/app/chromadb` 不存在，須確認原本就沒有索引。若一般目錄內有索引，記下需要執行步驟 3 的舊版遷移。**重建容器前不可執行 down，任何時候都不要用 down -v。**

```bash
umask 077
backup=$(mktemp -d "$HOME/heranchat-backup.XXXXXXXX")
echo "$backup"
prompt=backend/Knowledge/optimized_prompt_full.txt
id=$(sudo docker compose ps -q backend)
volume=$(sudo docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app/data"}}{{.Name}}{{end}}{{end}}' "$id")
image=$(sudo docker inspect -f '{{.Image}}' "$id")
printf '%s\n' "$old" "$target" "$volume" "$image" > "$backup/versions.txt"
sudo docker compose images >> "$backup/versions.txt"
test -n "$volume" && test -f "$prompt" &&
sudo cp -p .env config.toml "$prompt" "$backup/" &&
sudo docker compose stop frontend backend &&
sudo docker run --rm --network none -v "$volume:/data:ro" --entrypoint sh "$image" \
  -ec 'cd /data && test -s simplechat.db && tar -czf - .' > "$backup/data.tgz" &&
(cd "$backup" && tar -tzf data.tgz >/dev/null && sha256sum data.tgz > SHA256SUMS && sha256sum -c SHA256SUMS)
```

確認看到 `data.tgz: OK`。備份目錄必須在 repo 外，妥善保管並保留舊映像。若備份失敗且尚未換版，使用 `sudo docker compose start backend frontend` 恢復原站。若有其他掛載、覆寫檔或憑證，另行備份。

## 3. 切換程式與建置

用 `git status --short` 檢查現場修改。若只有提示詞被修改，先執行 `git stash push -m "pre-upgrade prompt" -- "$prompt"`。其他修改請先逐一保存並確認如何合併，工作樹乾淨後再繼續。勿使用 hard reset 或 clean。

```bash
test -z "$(git status --porcelain)" &&
git checkout --detach "$target" &&
git rev-parse HEAD
sudo cmp "$backup/optimized_prompt_full.txt" "$prompt"
```

若提示詞不同，先比對新版需求與現場內容。若確定沿用現場版，執行 `sudo cp -p "$backup/optimized_prompt_full.txt" "$prompt"`。保留原 `.env` 與 JWT 金鑰，核對 config.toml 和 Compose 掛載。確保新版仍使用同一個 `simplechat_data` 卷。以下會重建前後端，讓 Python 依賴和 Nginx 設定一起更新。

```bash
sudo docker compose config --quiet &&
sudo docker compose build backend frontend
```

- 原本已是 `/app/chromadb -> /app/data/chromadb` 的站台可直接進入步驟 4。
- 若舊版是一般目錄（尤其 v1.9.2 及更早），先確認新版 Dockerfile 已採用上述連結。保持外部停寫，執行 `sudo docker compose start backend` 啟動原容器，再執行 `sudo bash scripts/migrate_chromadb.sh`。記下獨立備份路徑，看到 `Verified /app/data/chromadb` 才繼續。若來源不存在且已確認沒有索引，可略過。任何路徑衝突請保留原容器並查閱[遷移指南](CHROMADB_MIGRATION.md)。

## 4. 啟動與驗收

```bash
sudo docker compose up -d --no-build --force-recreate backend frontend
sudo docker compose ps
sudo docker compose logs --tail 80 backend frontend
newid=$(sudo docker compose ps -q backend)
test "$volume" = "$(sudo docker inspect -f '{{range .Mounts}}{{if eq .Destination "/app/data"}}{{.Name}}{{end}}{{end}}' "$newid")" && echo 'Volume OK'
sudo docker compose exec -T backend sh -ec 'test /app/chromadb -ef /app/data/chromadb && du -sh /app/data/chromadb'
curl -fsSI http://127.0.0.1/
curl -fsS http://127.0.0.1/api/config
```

等服務就緒後確認 Volume OK、首頁與 API 正常、無資料庫錯誤。用舊帳號檢查歷史對話、附件、串流回覆、已索引文件及 ERP 唯讀查詢。若包含 v1.10.1，另核對 LLM 預算、摘要與大表匯出。後端啟動時會執行 `init_db()`，不需手動清空 SQLite。全部通過再開放流量，記錄目標 SHA。下次更新重做步驟 1，detached HEAD 可直接再次切換指定 SHA。

## 5. 失敗時回退

若尚未重建容器，切回原程式與設定後用 `sudo docker compose start backend frontend`。若新版已啟動，先停寫並另存現況，確認沒有需要保留的新資料。從 `versions.txt` 第一行取得原 SHA，保存提示詞修改後執行 `git checkout --detach "$old"`，還原備份的 .env、config.toml 與提示詞。

若資料格式相容，可在原目錄用原版建置並重建兩個服務。若不確定相容性，先停止新版，依[空卷還原步驟](MIGRATION_GUIDE.md)在隔離環境用舊版還原 data.tgz，驗收後切回。不要將備份直接覆蓋到現用卷。使用容器內索引的舊版還要[另行還原 chromadb.tar](CHROMADB_MIGRATION.md)。回復備份會失去備份以後的寫入。
