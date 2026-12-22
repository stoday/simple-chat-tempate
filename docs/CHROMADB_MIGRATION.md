# HeranChat v1.10.0 ChromaDB 持久化升級指南

> 文件更新 2026-12-22（台北時間）｜適用版本 HeranChat **v1.10.0**

適用於 Linux 上以本專案 Docker Compose 佈建的主機。從 v1.9.2 或更舊版本升級時，**在移除或重建舊後端之前，先備份並遷移索引**。全新部署或已完成遷移的主機可直接跳到第 3 步。跨主機搬遷請在來源機完成驗收後，依[搬遷指南](MIGRATION_GUIDE.md)備份整卷。

## 儲存方式

Akasha 從工作目錄讀寫 `chromadb/`。舊版將向量索引放在後端容器的可寫層，SQLite 中的「已建立索引」狀態無法保證向量檔案仍存在。

自 v1.9.3 起，[Dockerfile](../Dockerfile) 建立 `/app/chromadb → /app/data/chromadb` 符號連結，並在 Uvicorn 啟動前建立目的目錄。Compose 繼續將原有的 `simplechat_data` 掛載到 `/app/data`。因此備份整個資料卷會同時保存索引、SQLite、聊天附件及 RAG 原始文件。[.dockerignore](../.dockerignore) 排除開發機的索引和備份目錄。

## 1. 確認舊容器並建置新版

以下指令在主機執行，無須進入容器。沿用原部署目錄、Compose 專案名稱與環境設定，依實際位置替換 `/opt/heranchat`。升級期間暫停自動部署及使用者寫入。若原容器只是停止，使用 `sudo docker compose start backend` 啟動它。若已被刪除，請見下方故障處理。

```bash
cd /opt/heranchat
sudo docker compose ps -a
sudo docker compose exec backend ls -ld /app/chromadb
sudo docker compose exec backend du -sh /app/chromadb
sudo docker inspect simplechat-backend --format '{{range .Mounts}}{{println .Name .Destination}}{{end}}'
git rev-parse HEAD
```

記錄原版本、資料卷名稱及索引大小。主機備份目錄和資料卷各需至少一份索引的可用空間，另預留完整資料卷備份空間。依[搬遷指南第 2 步](MIGRATION_GUIDE.md#2-停寫與備份)備份原資料卷後，以 `sudo docker compose start backend` 重新啟動同一個舊容器，繼續暫停外部寫入。舊版資料卷備份不包含容器內的索引，第 2 步會另行匯出。

以下示範部署指定版本。每一步成功後再繼續。建置映像不會取代正在執行的容器。

```bash
git fetch origin
# 將已驗證的 v1.10.0 commit 或已發布標籤設為 RELEASE_REF
git checkout --detach "${RELEASE_REF:?請先設定已驗證的版本}"
sudo docker compose config --quiet
sudo docker compose build backend frontend
```

若原本使用 main 分支自動更新，可在確認目標版本後改用 `git pull --ff-only` 取得程式，避免切到 detached HEAD。

## 2. 一次性備份及遷移

此時不要執行 `docker compose down`、`up` 或 `remote_text_to_sql.ps1`。

```bash
sudo bash scripts/migrate_chromadb.sh
```

[腳本](../scripts/migrate_chromadb.sh) 確認原資料卷與目標目錄後停止後端，使用 `docker cp` 從停止的容器匯出整個索引目錄，將 `chromadb.tar` 和 `SHA256SUMS` 存到主機。記下輸出的 `Backup directory`，備份可能包含文件原文，請限制存取。

腳本使用原映像將索引解壓到原資料卷的暫存目錄，透過 GNU tar 逐檔比對，成功後才移到正式位置。

| 執行結果 | 下一步 |
| --- | --- |
| `Verified /app/data/chromadb` | 可以重建容器。 |
| `No /app/chromadb directory` | 確認原本就沒有索引後再繼續。若預期有索引，先核對主機和容器。 |
| 目的地已存在、比對失敗或其他錯誤 | 停止升級，保留原容器、資料卷與備份。不要覆寫既有目錄。 |

## 3. 啟動與驗收

以下假設已按第 1 步建置新版映像。全新部署須先準備好 `.env` 並執行 `sudo docker compose build backend frontend`。重建前後端可讓 Nginx 重新解析後端位址。

```bash
sudo docker compose up -d --no-build --force-recreate backend frontend
sudo docker compose ps
sudo docker compose logs --tail 50 backend
sudo docker compose exec backend sh -ec '
  test /app/chromadb -ef /app/data/chromadb
  du -sh /app/data/chromadb
  find /app/data/chromadb -name chroma.sqlite3
'
```

待後端就緒後執行 `curl -fsS http://127.0.0.1/api/config`，確認 `app.version` 為 `1.10.0`。比對原索引大小和檔案，登入後使用原有文件測試 RAG 問答。全新部署首次建立索引前目錄可以是空的。

## 故障處理與後續備份

- **遷移中斷且舊容器仍在**：先確認磁碟空間和腳本輸出。需要恢復服務時執行 `sudo docker compose start backend`。若舊版又產生寫入，重試前要核對兩份索引，避免使用過期資料。
- **舊容器已移除**：優先在隔離環境驗證備份。可在備份目錄執行 `sha256sum -c SHA256SUMS`，將通過驗證的 tar 解壓到空白資料卷根目錄，確認含 `chromadb/` 後再規劃還原。若無索引備份，使用仍保留的 RAG 文件重建索引，可能產生 embedding 費用。
- **回退舊版**：舊映像不會使用新連結，須另外還原索引到其 `/app/chromadb`。保留原始備份至完成驗收。
- **日常維護**：沿用同一資料卷即可，不必重跑遷移。停寫並停止後端後備份整個資料卷。只備份 SQLite 會漏掉向量索引。不要執行 `docker compose down -v`，該操作會刪除資料卷。
