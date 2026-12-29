# HeranChat 遠端 GPU 主機環境安裝指南

> 文件更新 2026-12-22（台北時間）｜適用版本 HeranChat **v1.10.0**

本次核對專案程式與容器配置。外部套件及舊系統相容性資料沿用 2026-09-10 研究，部署前須依目標機驗證。

**既有站點**請先判斷是否需[首次搬移向量索引](CHROMADB_MIGRATION.md)。新主機要保留舊資料時，使用[搬遷與還原流程](MIGRATION_GUIDE.md)，不要先初始化空白站點。
- 目標：在 RHEL/CentOS 系 Linux 主機，以 Docker、NVIDIA GPU 與 Ollama 部署 HeranChat

## 1. 安裝目標與完成條件

完成本文件後，主機應具備：

1. 可開機自動啟動的 Docker Engine 與 Docker Compose plugin。
2. 可在 host 與 container 內辨識的 NVIDIA GPU。
3. 使用 GPU、具持久 model volume 的 Ollama container。
4. 已下載並實際推論成功的 `gemma4:26b`。
5. 固定 Git tag/commit、由 Compose 管理的 HeranChat frontend/backend。
6. 持久化 SQLite、chat uploads、RAG files、ChromaDB 與可寫入的 Knowledge prompt mount。
7. 可選的 Cloudflare Tunnel、備份、還原與 rollback 流程。

部署完成不能只以 container 顯示 `Up` 判定。至少要通過 host GPU、container GPU、Ollama API、frontend HTTP、backend API、ODBC、資料持久化與重開機後恢復等驗收。

> **建議作業系統是 CentOS Stream 9、RHEL 9 或其他仍受支援且在 NVIDIA 驗證矩陣內的發行版。** CentOS Linux 7 已於 2024-06-30 EOL。若既定主機只能安裝 CentOS 7.9，請使用第 12 節的 frozen legacy 路徑，不要混用第 5 節的 Stream 9 套件指令。

## 2. 安裝前準備

### 2.1 必要權限與資料

準備以下項目後再開始：

- 一個可使用 `sudo` 的 Linux 管理帳號。
- `x86_64` 主機與受 Ollama 支援的 NVIDIA GPU。
- 可解析 DNS，並能透過 HTTPS 存取 OS、Docker、NVIDIA、GitHub 與 container registry。
- HeranChat repo URL，以及要部署的已驗證 tag 或 commit。
- 至少一組 LLM/embedding provider 設定；若 chat 使用 Ollama，仍要另行確認 RAG embedding provider。
- 若使用 MSSQL：DB host、port、database、帳號、驗證模式與網路 ACL。
- 若使用 Cloudflare Tunnel：已建立的 tunnel、domain 與由管理者保管的 token。
- 足夠的系統磁碟、Docker data-root、RAM 與 GPU VRAM。`gemma4:26b` model 本身約需 19 GB，還要另計 Ollama image、app images、build cache、SQLite、uploads、RAG 與備份空間。

不要預先把 secrets 寫進 shell script、README、ticket 或 command-line argument。正式值只放在權限受控的 `.env`、secret manager 或互動式輸入中。

### 2.2 Host 不需要安裝的開發環境

HeranChat backend 與 frontend 都在 Docker image 內建置，因此 host 不需要另外安裝 Python、Node.js、CMake 或完整 CUDA Toolkit。`gcc`、`gcc-c++`、`make`、`kernel-devel` 等套件只在需要編譯 NVIDIA kernel module 時安裝。

開發機的專案 venv 只供本機 source-level 測試，不應複製到遠端主機。

### 2.3 選擇唯一安裝路徑

| 主機 OS | 使用章節 | 支援性 |
|---|---|---|
| CentOS Stream 9／相容的受支援 EL9 | 第 3–11 節 | 建議路徑 |
| CentOS Linux 7.9.2009 | 先執行第 12 節，再回到指定的共用步驟 | Best-effort legacy，無 CentOS 安全更新 |

不要在同一台主機混用 Stream 9 的 `dnf` repo、CentOS 7 Vault packages、不同 NVIDIA driver 安裝方式或多組 NVIDIA Container Toolkit。

## 3. 目標架構與資料邊界

```text
Internet（可選 Cloudflare Tunnel）
  -> host TCP 80
  -> simplechat-frontend（Nginx）
       /api/*          -> simplechat-backend:8000
       /chat_uploads/* -> simplechat-backend:8000
  -> simplechat-backend
       -> host.docker.internal:11434 -> ollama container -> NVIDIA GPU
       -> 外部 MSSQL

持久資料：
  simplechat_data -> /app/data/simplechat.db
                  -> /app/data/chat_uploads
                  -> /app/data/rag_files
                  -> /app/data/chromadb <- /app/chromadb (symlink)
  ollama          -> /root/.ollama

可即時編輯的 prompt：
  ./backend/Knowledge/optimized_prompt_full.txt
  -> /app/backend/Knowledge/optimized_prompt_full.txt:rw
```

目前 `docker-compose.yml` 只管理 frontend/backend；Ollama 是獨立 container。backend 透過 Linux Docker 的 `host-gateway` 存取 host-published 11434。不要在 backend 設定 `127.0.0.1:11434`，那會指向 backend container 自己。

## 4. Secrets 與網路安全準備

部署前先建立這台主機專用的新 secrets，並遵守以下原則：

1. MSSQL 密碼、Cloudflare Tunnel token、provider API keys 與 `SECRET_KEY` 不得沿用範例值或其他環境的值。
2. `.env` 只能留在部署主機，權限設為 `600`，不得加入 Git、image、artifact 或備份散播鏈。
3. 不要把密碼放在 `sqlcmd -P ...`、CLI argument、README、issue 或 shell history；使用互動輸入或受控 secret manager。
4. 若任何 secret 曾出現在可分享的 terminal transcript、文件或版本庫，先 rotate 再部署。rotate `SECRET_KEY` 會讓既有 JWT 失效，使用者需重新登入。
5. 對外只開放必要入口。Ollama 的 `11434` 應限制為 host/container 私有連線；若使用 Cloudflare Tunnel，origin 的 `80` 也不應直接暴露到公網。

## 5. 新主機安裝流程

以下命令都在遠端 Linux host 的 Bash 執行。先以一般管理帳號登入，只有必要操作使用 `sudo`。

### 5.1 Preflight

```bash
cat /etc/os-release
uname -r
uname -m
lspci | grep -i nvidia || true
df -h /
free -h
ip route
getent hosts download.docker.com
getent hosts nvidia.github.io
getent hosts registry-1.docker.io
```

驗收條件：

- 新部署是 CentOS Stream 9；若輸出是 CentOS Linux 7，先遷移 OS。
- 架構需與所用 image/driver 相符，以下以 `x86_64` 為例。
- `gemma4:26b` 目前下載大小約 19 GB；除了 image、build cache、app data 外需預留足夠空間。
- GPU 型號、compute capability、driver 需求應先對照 Ollama GPU 支援頁；目前 Ollama 對 NVIDIA 的基線是 compute capability 5.0+、driver 550+，其中 compute capability 5.0–6.2 需要 driver 570+。

### 5.2 安裝 Docker Engine 與 Compose plugin

```bash
sudo dnf remove -y \
  docker docker-client docker-client-latest docker-common \
  docker-latest docker-latest-logrotate docker-logrotate docker-engine || true

sudo dnf -y install dnf-plugins-core
sudo dnf config-manager --add-repo \
  https://download.docker.com/linux/centos/docker-ce.repo

sudo dnf install -y \
  docker-ce docker-ce-cli containerd.io \
  docker-buildx-plugin docker-compose-plugin

sudo systemctl enable --now docker
sudo docker run --rm hello-world
sudo docker version
sudo docker compose version
```

不要為了省略 `sudo` 就任意把一般使用者加入 `docker` group；該 group 等同可取得 host root 權限。若確實要加入，需納入權限管理與稽核。

### 5.3 安裝／確認 NVIDIA host driver

先檢查既有 driver：

```bash
nvidia-smi
```

若成功顯示 GPU 與 driver，保留既有可用 driver，不要重裝，也不需要為 HeranChat 額外安裝 C/C++ compiler。以下工具只在需要安裝或重建 DKMS driver 時使用。

#### 5.3.1 CentOS Stream 9 的 DKMS/C++ build prerequisites

採 DKMS driver 時，先安裝基本的 C/C++ 與 kernel module build 工具：

```bash
sudo yum install -y gcc gcc-c++ make dkms elfutils-libelf-devel
```

各套件用途如下：

| 套件 | 用途 | HeranChat host 是否必需 |
|---|---|---|
| `gcc`、`gcc-c++`、`make` | 編譯 NVIDIA kernel module；C++ compiler 是 `gcc-c++` | 僅 DKMS driver 安裝／重建需要 |
| `dkms` | kernel 更新後自動重建 NVIDIA module | 採 DKMS driver 時需要 |
| `kernel-devel`、`kernel-headers` | 提供與 running kernel 配對的 build files/API headers | 採 DKMS driver 時需要，而且版本必須匹配 |
| `elfutils-libelf-devel` | 建置 kernel module 所需的 ELF development library | 通常由 DKMS driver build 使用 |
| `pciutils` | 提供 `lspci`，用來辨識 GPU | 建議安裝，非 runtime dependency |
| `curl`、`dnf-plugins-core` | 新增／下載 Docker、NVIDIA repositories | 安裝階段需要 |
| `git`、`openssl` | clone repo、產生 `SECRET_KEY` | 專案部署需要 |

先更新 CentOS Stream 9 並重開機，確保後續安裝的是 running kernel 對應套件：

```bash
sudo dnf update -y
sudo reboot
```

重新登入後：

```bash
uname -r

sudo dnf install -y \
  gcc gcc-c++ make \
  kernel-devel-"$(uname -r)" kernel-headers \
  elfutils-libelf-devel pciutils
```

若選擇的 NVIDIA package 明確使用 DKMS，再安裝 `dkms`。CentOS Stream 9 找不到該 package 時，先啟用 CRB 與 EPEL/EPEL Next：

```bash
sudo dnf config-manager --set-enabled crb
sudo dnf install -y epel-release epel-next-release
sudo dnf install -y dkms
```

安裝 driver 前做一致性驗證：

```bash
test -d "/usr/src/kernels/$(uname -r)"
rpm -q gcc gcc-c++ make kernel-devel kernel-headers elfutils-libelf-devel
rpm -q dkms
gcc --version
```

如果 `test` 失敗，通常是目前執行的 kernel 與 repo 中的 `kernel-devel` 不一致。先完成 `dnf update`、重開機，再重新安裝 matching package；不要用 `--no-kernel-module-check` 繞過。

若改用 NVIDIA 的 precompiled kernel module stream，則可能不需要 GCC、DKMS、`kernel-devel`。應先決定 driver 安裝模式，再裝相應的最小套件集合，不必直接安裝整組 `Development Tools`。

另外：

- Dockerized Ollama 不要求 host 安裝完整 CUDA Toolkit 或 `nvcc`；host 需要可用的 NVIDIA driver 與 NVIDIA Container Toolkit。
- 採本文件的 `ollama/ollama` container 路徑，不需要另外在 host 安裝 native Ollama 或為其安裝 `zstd`。
- 舊 Docker/CentOS 7 教學常見的 `device-mapper-persistent-data`、`lvm2`，不是目前 Docker 官方 CentOS Stream 9 安裝流程的固定前置需求。

#### 5.3.2 Driver 安裝原則

若 `nvidia-smi` 失敗：

1. 依 GPU 型號、Secure Boot、kernel 與 OS 選擇 NVIDIA 官方發行版套件。
2. 優先使用 package manager 安裝；不要和 `.run` installer 混用。
3. 更新 kernel 後先安裝完全相符的 kernel headers/devel，再安裝 DKMS driver。
4. 重開機後一定重新執行 `nvidia-smi`。

> NVIDIA 目前的 driver 驗證清單明列 RHEL、Rocky、Alma 等版本，沒有明列 CentOS Stream。若 production 要求 vendor-supported 組合，請用 NVIDIA 明列的 RHEL/Rocky 9，而不是自行推定 CentOS Stream 完全等價。

不要預設 driver 或 kernel 固定為某個版本；必須依目標主機的 GPU 世代、running kernel 與 NVIDIA 支援矩陣選擇。

### 5.4 安裝 NVIDIA Container Toolkit

這是讓 Docker container 使用 GPU 的必要層，不能省略。

```bash
sudo dnf install -y curl

curl -s -L \
  https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo \
  | sudo tee /etc/yum.repos.d/nvidia-container-toolkit.repo >/dev/null

sudo dnf install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker

sudo docker info | grep -i -A3 runtime
sudo docker run --rm --gpus all ubuntu nvidia-smi
```

最後一行必須成功。若獨立 GPU smoke test 失敗，不要繼續把問題歸因到 Ollama 或 HeranChat。

### 5.5 啟動 Ollama GPU container

先建立持久 volume，再啟動唯一一個 Ollama container：

```bash
sudo docker volume create ollama

sudo docker run -d \
  --name ollama \
  --restart unless-stopped \
  --gpus all \
  -v ollama:/root/.ollama \
  -p 11434:11434 \
  ollama/ollama:latest

sudo docker ps --filter name=ollama
sudo docker logs --tail 100 ollama
```

`--gpus all` 已足夠時不需要再加舊式 `--runtime=nvidia`。目前 repo 的 backend 需要透過 host gateway 存取 11434，因此這個 port 必須在 host bridge 位址可達；同時要在雲端 security group、上游 firewall 或可信網段 ACL 阻擋外部直接連入 TCP 11434。Cloudflare Tunnel 只需指向 Web 的 TCP 80，不要發布 Ollama API。

下載並驗證模型：

```bash
sudo docker exec ollama ollama pull gemma4:26b
sudo docker exec ollama ollama list

curl -fsS http://127.0.0.1:11434/api/tags
curl -fsS http://127.0.0.1:11434/api/generate \
  -H 'Content-Type: application/json' \
  -d '{"model":"gemma4:26b","prompt":"Reply with exactly OK","stream":false}'

sudo docker exec ollama ollama ps
nvidia-smi
```

驗收條件：

- `ollama list` 明確列出 `gemma4:26b`。
- `/api/generate` 回傳非空 answer，不能只證明 TCP 11434 有開。
- 在推論期間 `ollama ps`／`nvidia-smi` 顯示模型使用 GPU；若只走 CPU，先查 `docker logs ollama` 與 NVIDIA runtime。

若要 production 可重現，驗證後應把 `ollama/ollama:latest` 改成經測試的固定版本或 digest，並記錄模型 digest。

### 5.6 下載並固定 HeranChat repo

```bash
sudo dnf install -y git openssl curl
sudo install -d -o "$USER" -g "$USER" /opt/heranchat

git clone https://github.com/stoday/simple-chat-tempate.git /opt/heranchat
cd /opt/heranchat

git fetch --tags origin
git status --short
git log -1 --oneline
```

正式環境應 checkout 已驗證的 tag 或 commit：

```bash
git checkout <VERIFIED_TAG_OR_COMMIT>
git rev-parse HEAD
```

不要在 production 無條件 `git reset --hard`；先確認本機沒有要保留的設定、prompt 或未提交修改。

### 5.7 建立 `.env`

backend import 時就要求 `SECRET_KEY`；沒有它 container 會直接退出。

```bash
cd /opt/heranchat
umask 077
if [ -e .env ]; then
  echo '.env already exists; stop to avoid overwriting it.' >&2
  exit 1
fi
install -m 600 /dev/null .env
SECRET_KEY_VALUE="$(openssl rand -hex 32)"
printf 'SECRET_KEY=%s\n' "$SECRET_KEY_VALUE" > .env
unset SECRET_KEY_VALUE
```

再以受控方式編輯 `.env`，依實際功能加入：

```dotenv
# 必填
SECRET_KEY=<64-hex-characters>

# 若預設 LLM/embedding 仍使用 Gemini，或 RAG embedding 使用 Gemini
GEMINI_API_KEY=<secret>

# 若啟用 Google Custom Search 工具
GSEARCH_API_KEY=<secret>
GOOGLE_CSE_ID=<search-engine-id>

# 可選：先從環境給 MSSQL 初始值；也可登入後由 Admin UI 設定
MSSQL_SERVER=tcp:<db-host>,1433
MSSQL_DATABASE=<database>
MSSQL_USER=<username>
MSSQL_PASSWORD=<secret>
MSSQL_USE_TRUSTED=false
```

```bash
chmod 600 .env
git check-ignore -v .env
```

注意：

- Docker Compose 已在 container 內固定 `SIMPLECHAT_DB_PATH`、`CHAT_UPLOAD_ROOT`、`RAG_UPLOAD_ROOT`，一般不需寫入 `.env`。
- `config.toml` 是非機密的品牌、role、domain/CORS 設定；不是 provider secret 檔。
- SQL Authentication 的密碼可由 Admin UI 寫入 SQLite；該 SQLite volume 因此也屬於敏感資料。
- Linux container 的 `Trusted_Connection=yes` 需要真正的 Kerberos/DNS/keytab/ticket 設定。只有帳號密碼並不等於 Trusted Connection；一般部署先用 `MSSQL_USE_TRUSTED=false`。

### 5.8 檢查專案設定並建置

以下用於全新部署。舊主機請先看第 8 節。

```bash
cd /opt/heranchat

test -f Dockerfile
test -f Dockerfile.frontend
test -f docker-compose.yml
test -f backend/Knowledge/optimized_prompt_full.txt

sudo docker compose config --quiet
sudo docker compose build --pull
sudo docker compose up -d --force-recreate

sudo docker compose ps
sudo docker compose logs --tail 100 backend frontend
```

目前 image 內容：

- backend：Python 3.11 slim、FastAPI/Uvicorn、unixODBC、Microsoft ODBC Driver 18、`libgssapi-krb5-2`。
- frontend：Node 20 build stage，Nginx 1.27 runtime。
- frontend 對 host 開 TCP 80；backend 只在 Compose network expose 8000。
- `simplechat_data` named volume 保存 SQLite、chat uploads、RAG files 與 ChromaDB 向量索引。
- `optimized_prompt_full.txt` 是 writable bind mount；host 上修改後，新 request 會讀到新內容。

### 5.9 驗證 app、Ollama 與 ODBC

Web 與 backend：

```bash
curl -fsSI http://127.0.0.1/
curl -fsS http://127.0.0.1/api/config
curl -fsS -o /dev/null -w 'docs=%{http_code}\n' http://127.0.0.1/docs

sudo docker compose exec backend \
  python -c "from backend.database import DB_PATH; print(DB_PATH)"

sudo docker compose exec backend \
  python -c "import pyodbc; print(pyodbc.version); print(pyodbc.drivers())"

sudo docker compose exec backend sh -lc \
  'ldd /opt/microsoft/msodbcsql18/lib64/libmsodbcsql-*.so* | grep "not found" && exit 1 || true'
```

從 backend container 驗證 Ollama，而不是只在 host 測試：

```bash
sudo docker compose exec backend python -c \
  "import urllib.request; print(urllib.request.urlopen('http://host.docker.internal:11434/api/tags', timeout=5).read().decode())"
```

驗收條件：

- frontend 與 `/api/config` 都回應 2xx。
- backend log 沒有 `SECRET_KEY`、SQLite table、ODBC shared library 或 provider startup error。
- `pyodbc.drivers()` 包含 `ODBC Driver 18 for SQL Server`，且 `ldd` 沒有 `not found`。
- backend container 可以呼叫 Ollama `/api/tags`。

首次開啟 Web 後，第一個註冊帳號會自動成為 admin。請在受控網路中先建立管理帳號，再開放服務。登入 Admin 設定：

```text
LLM model: ollama:http://host.docker.internal:11434@gemma4:26b
```

在管理頁分別測試 LLM、Embedding 與 MSSQL。已在測試站驗證 Ollama 的 gemma4:26b 和 bge-large 組合。請使用部署主機實際安裝的模型名稱。建立共用索引後，一般問句也可能傳至向量服務。v1.10.0 沒有新增必填環境變數，門檻詳見[設定管理](CONFIG_MANAGEMENT.md)。

### 5.10 驗證資料持久化與 prompt mount

先驗證向量目錄連結。新站尚未索引時可為空。

```bash
sudo docker compose exec backend sh -ec 'test /app/chromadb -ef /app/data/chromadb && du -sh /app/data/chromadb'
```

```bash
sudo docker inspect simplechat-backend \
  --format '{{range .Mounts}}{{println .Type .Name .Source "->" .Destination "rw=" .RW}}{{end}}'

sudo docker compose exec backend \
  test -f /app/backend/Knowledge/optimized_prompt_full.txt

sha256sum backend/Knowledge/optimized_prompt_full.txt
sudo docker compose exec backend \
  sha256sum /app/backend/Knowledge/optimized_prompt_full.txt
```

兩個 prompt checksum 應一致，mount 應顯示 `rw=true`。不要使用：

```bash
docker compose down -v
```

`-v` 會刪除保存 SQLite、uploads、RAG files 與 ChromaDB 的 named volume。

## 6. Cloudflare Tunnel（選用）

若只在內網使用，可以略過。正式外網存取建議使用 named/remote-managed tunnel，不要使用僅供測試的 Quick Tunnel。

### 6.1 安裝

```bash
curl -fsSL https://pkg.cloudflare.com/cloudflared.repo \
  | sudo tee /etc/yum.repos.d/cloudflared.repo >/dev/null
sudo dnf install -y cloudflared
cloudflared --version
```

在 Cloudflare dashboard 建立 tunnel，將 public hostname 的 origin 設成：

```text
http://localhost:80
```

不要把 token 直接貼進可保存的命令歷史。可互動讀入：

```bash
read -rsp 'Cloudflare tunnel token: ' TUNNEL_TOKEN
echo
sudo cloudflared service install "$TUNNEL_TOKEN"
unset TUNNEL_TOKEN

sudo systemctl enable --now cloudflared
sudo systemctl status cloudflared --no-pager
```

### 6.2 驗證

```bash
sudo journalctl -u cloudflared -n 100 --no-pager
curl -fsSI https://<HERANCHAT_DOMAIN>/
curl -fsS https://<HERANCHAT_DOMAIN>/api/config
```

`nginx.conf` 已對 `/api/` 設定 `proxy_buffering off`，有利 SSE streaming。不要同時維護 token-managed service 與另一套手寫 credentials JSON/config YAML，除非清楚知道 systemd 實際使用哪一套；可用以下命令檢查，但分享輸出前必須遮蔽 token：

```bash
sudo systemctl cat cloudflared
```

## 7. 備份與還原演練

### 7.1 SQLite 線上備份

```bash
cd /opt/heranchat
mkdir -p backups
BACKUP_STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

sudo docker compose exec -T backend python -c \
  "import sqlite3; src=sqlite3.connect('/app/data/simplechat.db'); dst=sqlite3.connect('/app/data/simplechat.backup.db'); src.backup(dst); dst.close(); src.close()"

sudo docker compose cp \
  backend:/app/data/simplechat.backup.db \
  "backups/simplechat-${BACKUP_STAMP}.db"

sha256sum "backups/simplechat-${BACKUP_STAMP}.db"
unset BACKUP_STAMP
```

### 7.2 整個 app data volume

使用[跨主機搬遷第 2 步](MIGRATION_GUIDE.md#2-停寫與備份)的同一組指令，取得主機上的 `data.tgz` 與 `SHA256SUMS`。在需要 sudo 的主機請為每個 Docker 指令加上 sudo。事前暫停寫入並確認資料卷來源。自 v1.9.3 完成持久化後的整卷備份包含 ChromaDB。舊版仍須[另行遷移容器內索引](CHROMADB_MIGRATION.md)。第 7.1 節的 SQLite 單檔備份不含索引或檔案。

只做例行備份或準備在原機升級時，確認壓縮檔可讀後，以 `sudo docker compose start backend` 恢復原容器。跨機切換期間保持來源站停寫。還原步驟見[搬遷指南第 3、4 步](MIGRATION_GUIDE.md#3-在新主機還原到空卷)。

另行備份 `ollama` volume 或至少保存模型名稱與 digest；大型模型可以選擇重拉，但要把下載時間與 registry 可用性納入復原時間目標。

備份不等於可還原。應定期在隔離環境建立新 volume，實際還原、啟動 container、登入並讀取一筆 conversation／upload。

## 8. 日常更新與 rollback

若來源為 GitLab，請直接使用[既有主機升級流程](GITLAB_UPGRADE.md)，其中包含版本核對、備份、索引遷移與回退。兩套流程擇一執行。

**從 v1.9.2 或更舊的版本首次升級，請先依 [ChromaDB 持久化升級指南](CHROMADB_MIGRATION.md) 搬移索引。完成前不要執行下方更新指令。**

### 更新

先完成第 7 節備份並記錄原版本和映像 ID。下列 `--pull` 適用一般連網新系統，CentOS 7 請遵循第 12 節的鎖版流程。

可在更新前後各執行一次，留存版本差異。

```bash
git rev-parse HEAD
sudo docker inspect simplechat-backend --format '{{.Config.Image}} {{.Image}} {{.Created}}'
sudo docker inspect simplechat-frontend --format '{{.Config.Image}} {{.Image}} {{.Created}}'
```

```bash
cd /opt/heranchat
git fetch --tags origin
git checkout --detach "${NEW_VERIFIED_TAG_OR_COMMIT:?請先設定已驗證的目標版本}"
sudo docker compose config --quiet
sudo docker compose build --pull
sudo docker compose up -d --force-recreate
sudo docker compose ps
sudo docker compose logs --tail 100 backend frontend
```

### Rollback

回退至 v1.9.2 或更早的映像時，舊版會讀取容器自己的 `/app/chromadb`。請先查看[索引回退說明](CHROMADB_MIGRATION.md)，不要直接套用以下步驟。

```bash
cd /opt/heranchat
git checkout --detach "${PREVIOUS_VERIFIED_TAG_OR_COMMIT:?請先設定回退版本}"
sudo docker compose build
sudo docker compose up -d --force-recreate
```

若新版已改變 SQLite schema，程式 rollback 前要依該版本的 migration 相容性判斷是否同時還原資料；不要盲目覆蓋 production DB。

## 9. Production 上線前補強

正式上線前至少完成以下項目：

- 將 Docker base images、Ollama image 與 Python/npm dependencies固定版本或 digest。
- 移除 `backend/tools.py` 目前的 hard-coded MSSQL fallback password，缺少 credential 時應 fail closed。
- 在 Compose 加 frontend/backend healthcheck、CPU/memory limits 與 log rotation。
- 將 80 與 11434 的網路暴露縮到需要的範圍；若只走 Tunnel，不要讓 origin 對公網裸露。
- 將 secret 移到合適的 secret manager；至少確保 `.env` mode 600、volume 與 backup 加密及存取受控。
- 建立監控：磁碟、GPU/VRAM、container restart count、HTTP error rate、Ollama latency、DB connectivity。
- 定期執行 OS、Docker、driver、toolkit 與 image 安全更新，並先在測試主機驗證。
- 將 SQLite 單機限制納入容量與可用性評估；若需要多副本或高可用，需另行設計資料庫與共享檔案儲存。
- 保存不含 secrets 的部署證據與版本 manifest；終端輸出若可能含敏感資訊，先遮蔽再歸檔。

## 10. 最終驗收清單

每一項都應保存「命令、輸出、exit code、日期、host、版本」，不能只保存輸入過的命令。

- [ ] OS 是受維護版本，不是 CentOS Linux 7。
- [ ] `systemctl is-enabled docker` 與 `systemctl is-active docker` 都成功。
- [ ] `docker run --rm hello-world` 成功。
- [ ] `docker compose version` 已記錄。
- [ ] 若採 DKMS driver，`/usr/src/kernels/$(uname -r)` 存在且 compiler/build prerequisites 已記錄。
- [ ] host `nvidia-smi` 成功並記錄 GPU/driver。
- [ ] 獨立 `docker run --rm --gpus all ubuntu nvidia-smi` 成功。
- [ ] Ollama `/api/generate` 回答成功，推論時確認 GPU 使用。
- [ ] `ollama list` 有 `gemma4:26b`，並記錄 model digest。
- [ ] backend container 可以連到 `host.docker.internal:11434`。
- [ ] `.env` 權限與 ignore 狀態已驗證，沒有 secret 出現在 Git 或 shell history。
- [ ] `docker compose config --quiet`、build、up 都成功。
- [ ] frontend、`/api/config`、`/docs` 都回 2xx。
- [ ] backend 的 ODBC Driver 18 與 shared libraries 完整。
- [ ] 從 Admin UI 做 LLM 與 MSSQL `SELECT 1` 測試成功。
- [ ] `simplechat_data`、ChromaDB 連結與 prompt bind mount 已檢查。以已索引文件驗證重建後的問答。
- [ ] 已建立第一個 admin，且不是在公開未受控狀態下搶先註冊。
- [ ] Cloudflare service 與公開 HTTPS endpoint 成功（若使用）。
- [ ] 所有 secrets 都是這個部署環境專用的新值；曾外流的舊值已撤銷或 rotate。
- [ ] 完成 app data backup，且在隔離環境做過 restore test。
- [ ] 保存部署使用的 Git commit、image IDs、Docker/Ollama/driver/toolkit 版本。

## 11. 官方參考資料

- [Docker Engine on CentOS](https://docs.docker.com/engine/install/centos/)
- [CentOS Linux lifecycle](https://www.centos.org/centos-linux/)
- [NVIDIA Driver Installation Guide](https://docs.nvidia.com/datacenter/tesla/driver-installation-guide/latest/)
- [NVIDIA driver pre-installation actions](https://docs.nvidia.com/datacenter/tesla/driver-installation-guide/latest/pre-installation-actions.html)
- [NVIDIA Container Toolkit installation](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
- [Ollama Docker deployment](https://docs.ollama.com/docker)
- [Ollama GPU support](https://docs.ollama.com/gpu)
- [Ollama troubleshooting](https://docs.ollama.com/troubleshooting)
- [Ollama `gemma4:26b`](https://ollama.com/library/gemma4:26b)
- [Cloudflare Tunnel downloads](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/)
- [Cloudflare Tunnel as a Linux service](https://developers.cloudflare.com/tunnel/advanced/local-management/as-a-service/linux/)

## 12. 被迫使用全新 CentOS 7.9 時的 legacy 路徑

完整證據、相容性分析與 Go/No-Go 表另見 [`CENTOS7_LEGACY_DEPLOYMENT_RESEARCH.md`](CENTOS7_LEGACY_DEPLOYMENT_RESEARCH.md)。本節只保留實際操作順序。

### 12.1 先接受限制，不要把「可跑」當成「受支援」

CentOS 7 在 2026 年只能當 frozen legacy appliance：

- CentOS 7 已 EOL，Vault 不再提供安全更新。
- Docker 現行文件不支援 CentOS 7；Docker 官方 EL7 目錄最後停在 Engine `26.1.4`。
- NVIDIA Container Toolkit 現行測試矩陣不含 CentOS 7；`1.14.6` 是最後仍明列 CentOS 7 的官方矩陣。
- NVIDIA driver `550.90.12` 的 release notes 曾明列 CentOS 7.9，但仍須先確認實際 GPU 型號。compute capability 5.0–6.2 的 GPU 依目前 Ollama 文件需要 570+，沒有可宣稱受支援的 CentOS 7 組合。

因此，只要需求包含持續 OS 安全修補、現行 vendor support、公網直接暴露或無法做 staging E2E，判定就是 **NO-GO，先換 OS**。

### 12.2 從目前可用主機先封存，不要從 `latest` 重新猜

若手上已有一台正在工作的舊主機，先保存不含 secrets 的基線：

```bash
mkdir -p "$HOME/heranchat-legacy-evidence"

{
  date -u
  cat /etc/centos-release
  uname -r
  uname -m
  rpm -qa | grep -E '^(docker|containerd|nvidia|libnvidia)' | sort
  docker version
  docker compose version
  docker info | grep -E 'Storage Driver|Backing Filesystem|Supports d_type|Runtimes'
  nvidia-smi --query-gpu=name,uuid,driver_version,memory.total --format=csv
  git -C /opt/heranchat rev-parse HEAD
  docker images --digests
  docker exec ollama ollama --version
  docker exec ollama ollama list
} > "$HOME/heranchat-legacy-evidence/manifest.txt"
```

不要把 `.env`、`docker compose config` 完整輸出、DB 密碼或 tunnel token 寫入 manifest。接著封存已成功運作的 app/Ollama images、`simplechat_data`、`ollama` volume、安裝 RPM、driver installer 與 SHA-256。第 7 節的 volume backup 也要實際做一次 restore test。

目前 repo 的 `python:3.11-slim`、`node:20-alpine`、`nginx:1.27-alpine`、`ollama/ollama:latest` 都會漂移。Akasha 已固定為 `akasha-terminal[light]==1.8.4`，Uvicorn 固定為 `0.31.1`；`httpx>=0.28.1,<1.0`、`pyodbc` 與其他間接依賴仍未完全 pin。最可靠路徑是在受支援的現代 Linux builder 建好 app images，再以 digest、`docker save` tar 與 checksum 搬到 CentOS 7；不要把 CentOS 7 同時當 Internet-dependent builder。

### 12.3 建立可稽核的 CentOS Vault repo

先確認目標是 7.9、x86_64，而且系統時間正確：

```bash
cat /etc/centos-release
uname -r
uname -m
timedatectl status
test -f /etc/pki/rpm-gpg/RPM-GPG-KEY-CentOS-7
```

新增專用且預設停用的 Vault repo；不必破壞原 repo 檔：

```bash
sudo tee /etc/yum.repos.d/heranchat-centos7-vault.repo >/dev/null <<'REPO'
[heranchat-centos7-base]
name=CentOS-7.9.2009 - Base - HeranChat legacy
baseurl=https://vault.centos.org/7.9.2009/os/$basearch/
enabled=0
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-CentOS-7

[heranchat-centos7-updates]
name=CentOS-7.9.2009 - Updates - HeranChat legacy
baseurl=https://vault.centos.org/7.9.2009/updates/$basearch/
enabled=0
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-CentOS-7

[heranchat-centos7-extras]
name=CentOS-7.9.2009 - Extras - HeranChat legacy
baseurl=https://vault.centos.org/7.9.2009/extras/$basearch/
enabled=0
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-CentOS-7
REPO

sudo yum clean all
sudo yum --disablerepo='*' --enablerepo='heranchat-centos7-*' makecache
sudo yum --disablerepo='*' --enablerepo='heranchat-centos7-*' update -y
sudo reboot
```

如果只能用 `sslverify=0`、`gpgcheck=0` 或來源不明 mirror 才能繼續，立即停止。

### 12.4 Kernel、filesystem 與主機工具 gate

重開機後執行：

```bash
uname -r
sudo mkdir -p /var/lib/docker
findmnt -T /var/lib/docker -o TARGET,SOURCE,FSTYPE,OPTIONS

sudo yum --disablerepo='*' --enablerepo='heranchat-centos7-*' install -y \
  ca-certificates curl git openssl yum-utils pciutils tar gzip \
  policycoreutils-python
```

Docker 26 已移除 `devicemapper`，必須使用 `overlay2`。Kernel 至少要 `3.10.0-514`；若 `/var/lib/docker` 位於 XFS，必須先確認 `ftype=1`：

```bash
sudo xfs_info "$(findmnt -T /var/lib/docker -n -o TARGET)" | grep 'ftype=1'
```

這條只在 filesystem 是 XFS 時執行。若是 XFS `ftype=0`，不要往下安裝；改用 ext4 或重建 XFS `ftype=1` 的 Docker data filesystem。

### 12.5 固定 CentOS 7 最後一組 Docker packages

```bash
curl -fsSLo /tmp/docker-ce.repo \
  https://download.docker.com/linux/centos/docker-ce.repo
sudo install -m 0644 /tmp/docker-ce.repo /etc/yum.repos.d/docker-ce.repo
rm -f /tmp/docker-ce.repo

sudo yum --disablerepo='*' \
  --enablerepo='heranchat-centos7-*' \
  --enablerepo='docker-ce-stable' install -y \
  docker-ce-3:26.1.4-1.el7 \
  docker-ce-cli-1:26.1.4-1.el7 \
  containerd.io-1.6.33-3.1.el7 \
  docker-buildx-plugin-0.14.1-1.el7 \
  docker-compose-plugin-2.27.1-1.el7

sudo systemctl enable --now docker
sudo docker run --rm hello-world
sudo docker version
sudo docker compose version
sudo docker info | grep -E 'Storage Driver|Backing Filesystem|Supports d_type|Runtimes'
```

驗收必須是 `overlay2`；XFS 必須顯示 `Supports d_type: true`。不要改裝已被移除的 `devicemapper`，也不要使用 `get.docker.com` convenience script。驗證後把這組 RPM 與相依套件下載到離線 bundle 並鎖版。

### 12.6 安裝 NVIDIA driver 所需的 C/C++ 工具

`gcc-c++` 不是 HeranChat runtime 依賴；它和下列套件只為 NVIDIA kernel module build 使用：

```bash
sudo yum --disablerepo='*' --enablerepo='heranchat-centos7-*' install -y \
  gcc gcc-c++ make binutils perl elfutils-libelf-devel \
  "kernel-devel-$(uname -r)" "kernel-headers-$(uname -r)"

rpm -q gcc gcc-c++ make binutils perl elfutils-libelf-devel \
  "kernel-devel-$(uname -r)" "kernel-headers-$(uname -r)"
test -d "/usr/src/kernels/$(uname -r)"
readlink -f "/lib/modules/$(uname -r)/build"
```

接著只選一種 NVIDIA driver 安裝方式：package-manager/DKMS 或官方 `.run`，不能混用。任何固定 driver 版本都不是所有 GPU 的通用答案；先依 NVIDIA 支援矩陣核對 GPU 世代、Secure Boot、Nouveau 狀態與 installer checksum。安裝後重開機，直到 host `nvidia-smi` 正常才繼續：

```bash
nvidia-smi --query-gpu=name,uuid,driver_version,memory.total --format=csv
```

若 `kernel-devel-$(uname -r)` 不存在、module 無法載入或 GPU 需要與 CentOS 7 不相容的新版 driver，判定為 NO-GO。不要用忽略 kernel/compiler 檢查的參數硬闖。

### 12.7 固定 NVIDIA Container Toolkit legacy 版本

若既有正常主機已保存一組完成 GPU/Ollama E2E 的 toolkit RPM，優先複製那一組精確版本。若沒有，`1.14.6-1` 可作為最後仍有官方 CentOS 7 支援矩陣的候選基線；它與 Docker 26 的組合仍須由下列 smoke test 證明，不能只靠兩份各自的版本表推定相容。

```bash
curl -fsSLo /tmp/nvidia-container-toolkit.repo \
  https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo
sudo install -m 0644 /tmp/nvidia-container-toolkit.repo \
  /etc/yum.repos.d/nvidia-container-toolkit.repo
rm -f /tmp/nvidia-container-toolkit.repo

NVIDIA_CONTAINER_TOOLKIT_VERSION=1.14.6-1
sudo yum --disablerepo='*' \
  --enablerepo='heranchat-centos7-*' \
  --enablerepo='nvidia-container-toolkit' install -y \
  "libnvidia-container1-${NVIDIA_CONTAINER_TOOLKIT_VERSION}" \
  "libnvidia-container-tools-${NVIDIA_CONTAINER_TOOLKIT_VERSION}" \
  "nvidia-container-toolkit-base-${NVIDIA_CONTAINER_TOOLKIT_VERSION}" \
  "nvidia-container-toolkit-${NVIDIA_CONTAINER_TOOLKIT_VERSION}"
unset NVIDIA_CONTAINER_TOOLKIT_VERSION

sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
sudo docker run --rm --gpus all ubuntu nvidia-smi
```

四個 toolkit packages 必須是同一版，並立即保存 RPM/checksum。最後一行正式執行時應改用已封存的 GPU smoke-test image digest。container GPU test 失敗就停止，不要先裝 Ollama 再猜。

### 12.8 先測 Dockerfile 所需 userspace，再部署 app

Container 共用 CentOS 7 的舊 kernel；image 能 pull 不代表內部程式一定能跑。若不是載入已驗證的離線 app images，至少先測目前 Dockerfile 的三個 base images：

```bash
sudo docker run --rm python:3.11-slim python --version
sudo docker run --rm node:20-alpine node --version
sudo docker run --rm nginx:1.27-alpine nginx -v
```

然後依第 5.5–5.10 節啟動 Ollama、clone 固定 commit、建立 `.env`、build/up 與逐項 smoke test。但 legacy 路徑有三項調整：

1. 不要使用 `docker compose build --pull`；使用已驗證的 digest/離線 image。若不得不現場 build，先把 Dockerfile base images、Python dependencies、Microsoft ODBC 套件全部鎖定。
2. CentOS 7 若為 SELinux `Enforcing`，prompt bind mount 要在 legacy Compose override 使用 private relabel `:rw,Z`，並保持 SELinux 開啟後實測讀寫；不要用永久停用 SELinux 解決。
3. `-p 11434:11434` 會發布 Ollama API；以 private Docker network 或實際驗證過的 host/upstream firewall 限制來源，不可直接對公網開放。

SELinux 問題可從 AVC 記錄確認：

```bash
getenforce
ls -Z backend/Knowledge/optimized_prompt_full.txt
sudo ausearch -m avc -ts recent | tail -n 50
```

### 12.9 CentOS 7 最終硬性驗收

下列各項全部成功才算該台主機部署完成：

- [ ] Vault、Docker、NVIDIA RPM 均有來源、版本、GPG/checksum 與離線副本。
- [ ] Docker `26.1.4`、Compose `2.27.1`、`overlay2` 正常；XFS 是 `ftype=1`。
- [ ] running kernel 與 `kernel-devel` 完全相符；host `nvidia-smi` 正常。
- [ ] NVIDIA toolkit 四個 packages 都是 `1.14.6-1`；container `nvidia-smi` 正常。
- [ ] 固定的 Ollama image 與 `gemma4:26b` 完成真實 API 推論，推論期間確認使用 GPU 而非 CPU fallback。
- [ ] backend 從 container 內可達 `host.docker.internal:11434`。
- [ ] frontend `/`、`/api/config`、backend docs、ODBC 18 與實際 MSSQL `SELECT 1` 均成功。
- [ ] SELinux `Enforcing` 下 prompt mount 可讀寫，AVC 沒有 denial。
- [ ] 建立 conversation/upload/RAG 測試資料後，recreate containers 資料仍存在。
- [ ] 整台主機 reboot 後 Docker、Ollama、app 自動恢復，並再次完成一次 GPU 推論。
- [ ] restore test 成功，且部署 manifest 沒有 secrets。

只有目標 CentOS 7 主機親自完成上述 gates，才能判定該主機部署成功。文件中的版本組合是可重現的 legacy 基線，不代表所有 GPU、韌體、kernel 與硬體組合都必然相容；任一必要 gate 失敗都應停止部署並記錄為 NO-GO。
