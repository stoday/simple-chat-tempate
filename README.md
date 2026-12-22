# HeranChat

> 文件更新 2026-12-22（台北時間）｜適用版本 HeranChat **v1.10.0**

HeranChat 提供多使用者對話、文件檢索、Text-to-SQL 與即時串流。

## ✨ 主要功能

- **🔐 用戶系統**：註冊、登入、角色權限管理（User / Admin）
- **💬 多對話管理**：每位用戶可建立多個對話，支援重命名、刪除
- **📎 檔案上傳**：支援多檔案上傳，自動分類儲存
- **🧠 RAG 知識庫**：管理員上傳各類共用文件並建立索引。每次提問先比對向量，相關片段交由 Akasha RAG 查證
- **⚙️ 動態配置**：管理員可即時調整 LLM 模型、Temperature、System Prompt
- **🎨 主題自訂**：透過 `config.toml` 客製品牌、色票、角色設定
- **🔄 串流回應**：支援 AI 逐字串流輸出，提升使用者體驗
- **ERP 查詢**：每則回覆建立獨立 Agent，查詢營運數據時載入 Akasha 原生 [erp-query](backend/skills/erp-query/SKILL.md)

---

## 部署與維護入口

| 工作 | 操作文件 |
|---|---|
| v1.10.0 版本與操作 | [升級與功能說明](docs/RELEASE_1.10.0.md) · [程式交接簡報](docs/HeranChat-Handover.html) · [功能教學](docs/TUTORIALS.md) |
| v1.9.2 或更舊的 Docker 主機首次升級 | **先讀 [ChromaDB 遷移](docs/CHROMADB_MIGRATION.md)，先保留舊容器，再備份、搬移、重建** |
| 新裝 Docker、Ollama、GPU 或備份 | [Linux 部署與驗收](docs/CENTOS_GPU_DOCKER_DEPLOYMENT.md) |
| 搬到另一台主機並保留帳號、聊天與索引 | [跨主機搬遷](docs/MIGRATION_GUIDE.md) |
| 變更品牌、金鑰、網域或版本 | [設定速查](CONFIG_QUICK_GUIDE.md) · [設定管理](docs/CONFIG_MANAGEMENT.md) · [網域與代理](docs/DOMAIN_CONFIG.md) |
| 查架構與程式 | [架構圖](docs/architecture/README.md) · [資料庫](docs/DB_SCHEMA.md) · [回答流程](docs/CHAT_ANSWER_FLOW.md) |
| 開發與驗證 | [開發與測試](docs/DEVELOPMENT.md) · [遠端 SQL 測試](tests/README.md) |
| 比較模型、Prompt 或工具改版 | [50 題評估系統](docs/EVALUATION.md) · [評估題庫](tests/evaluation/cases.json) |

有可查的共用索引時，一般問句也會送到所選的向量服務比對。正式站請先確認供應商與資料傳送範圍。詳見 [文件檢索設定](docs/CONFIG_MANAGEMENT.md)。

## 全新 Docker 部署

主機需要 Docker 與 Compose。準備下方的 `.env`、站點 `config.toml` 和 `backend/Knowledge/optimized_prompt_full.txt`。需要本機推論時另備 Ollama。外部 SQL Server 和 Ollama 均不在本 Compose 內。

```bash
docker compose config --quiet
docker compose up -d --build
docker compose ps
# 等候後端就緒
curl -fsS http://127.0.0.1/api/config
```

Nginx 對外提供 80，代理 API 與附件到後端 8000。第一個註冊者會成為管理員，請先在受控網路完成註冊。`simplechat_data` 保存 SQLite、聊天附件、RAG 文件及 ChromaDB。`docker compose down -v` 會刪除該卷。知識提示詞是獨立的主機掛載檔，須另外備份。

## 環境變數

在專案根目錄建立 `.env`，將 `SECRET_KEY` 替換成 `openssl rand -hex 32` 產生的隨機值。不要把範例字串當作密鑰。
```env
# JWT 密鑰（必須）
SECRET_KEY=<填入獨立隨機值>

# LLM Model Provider API Key
# GEMINI_API_KEY=<your_gemini_api_key_here>

# Google Custom Search（選用，啟用搜尋工具時需要）
# GSEARCH_API_KEY=your_google_search_api_key
# GOOGLE_CSE_ID=your_search_engine_id

# 資料庫與檔案路徑（選用）
SIMPLECHAT_DB_PATH=backend/simplechat.db
CHAT_UPLOAD_ROOT=backend/chat_uploads
RAG_UPLOAD_ROOT=backend/rag_files
```

## 本機開發需求

- **Python**: 建議 3.11（與 Docker 一致；本機驗證為 3.11.11）
- **Node.js**: 建議 22（前端需要；本機驗證為 22.17.1）
- **uv**: 以下本機 Python 環境建立與套件安裝指令使用 uv
- **作業系統**: Windows / macOS / Linux

---

## 🚀 安裝步驟

### 1️⃣ 後端安裝

#### (1) 建立虛擬環境
以下指令皆從專案根目錄執行，虛擬環境位於根目錄 `.venv`。

```powershell
uv venv --python 3.11 .venv
.\.venv\Scripts\Activate.ps1
```

#### (2) 安裝依賴套件
```powershell
uv pip install --python .venv/Scripts/python.exe -r backend/requirements.txt -r tests/requirements.txt
```

後端固定使用 `akasha-terminal[light]==1.8.4` 與 `uvicorn[standard]==0.31.1`；
Uvicorn 版本需符合 Akasha 的 MCP 依賴。Docker 也會讀取相同的
`backend/requirements.txt`，升級後須重新建置 backend image。

可用以下指令確認安裝版本及依賴完整性：

```powershell
.\.venv\Scripts\python.exe -c "from importlib.metadata import version; print(version('akasha-terminal'))"
uv pip check --python .venv/Scripts/python.exe
```

### 2️⃣ 前端安裝（可選）

如果需要使用內建的 Web UI：

```bash
# 安裝依賴
npm install
```

前端不需要 API URL 環境變數。所有 API 與上傳檔案都使用同源相對路徑；
開發時由 Vite proxy 轉送到 `http://localhost:8000`，Docker 部署時則由 Nginx 轉送。

---

## ▶️ 啟動方式

### 啟動後端

本專案提供兩種啟動模式：

#### **開發模式（Development）**

支援熱重載（程式碼修改後自動重啟），適合開發時使用：

```powershell
# 方式 1：使用啟動腳本（推薦）
.\.venv\Scripts\Activate.ps1
.\start_dev.bat

# 方式 2：手動啟動
.\.venv\Scripts\Activate.ps1
uvicorn backend.main:app --reload --reload-exclude "*.db" --reload-exclude "chat_uploads/*" --reload-exclude "rag_files/*" --host 0.0.0.0 --port 8000
```

#### **生產模式（Production）**

不使用熱重載，確保 Agent Cache 正常運作，適合測試和部署：

```powershell
# 方式 1：使用啟動腳本（推薦）
.\.venv\Scripts\Activate.ps1
.\start_prod.bat

# 方式 2：手動啟動
.\.venv\Scripts\Activate.ps1
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

> ⚠️ **重要提示**：
> - 開發模式使用 `--reload` 參數時，檔案變更會觸發 worker 重啟，導致 Agent Cache 失效
> - 如果發現每次對話都重新載入 Agent，請改用生產模式或使用 `--reload-exclude` 排除特定檔案
> - 目前 Compose 以單一 Uvicorn 程序執行。擴充程序數前須驗證串流通知與停止生成的跨程序行為。

**啟動成功後：**
- API 文檔（Swagger UI）：`http://localhost:8000/docs`
- 首次啟動會自動建立 SQLite 資料庫與檔案儲存目錄
- 第一位註冊的使用者會自動成為 `admin`

### 管理員新增與刪除使用者

管理員登入後，進入「設定 → 使用者管理 → 新增使用者」，填寫 Email、
顯示名稱、初始密碼與角色，再按「建立帳號」。角色選項來自 `config.toml`
的 `[roles].allowed`；新增後管理員仍維持原帳號登入，請另行提供初始密碼給新使用者。

使用者列表也可編輯或刪除帳號；刪除前會要求確認，且不能刪除目前登入的管理員。
帳號刪除後，該帳號無法再登入，原有登入 Token 也無法繼續存取 API。

### 啟動前端（可選）

```bash
npm run dev
```

**啟動成功後：**
- 前端介面：`http://localhost:5173/`
- 前端 API 請求：`/api/*`（由 Vite proxy 轉送至 `http://localhost:8000`）
- 上傳檔案請求：`/chat_uploads/*`（由 Vite proxy 轉送至 `http://localhost:8000`）

### API 路由與設定原則

前端不讀取 `VITE_API_BASE_URL`、`VITE_UPLOAD_BASE_URL` 或
`window.__API_BASE__`。瀏覽器一律使用以下同源相對路徑：

```text
/api/*
/chat_uploads/*
```

- 本機開發：`vite.config.js` 將相對路徑代理到 FastAPI `localhost:8000`。
- Docker：`nginx.conf` 將相對路徑代理到 Compose 服務 `backend:8000`。
- `config.toml`：由後端直接讀取，管理品牌、角色、主題及CORS 來源。Tunnel 在部署端另行設定。
- `.env`：只保存後端執行環境與機密資料，例如 `SECRET_KEY` 和 Provider API key。

這項設計避免 API 位址同時存在於 `config.toml`、`.env`、前端程式與 Docker
build arguments。若以其他靜態網站伺服器部署前端，該伺服器也必須提供相同的
`/api` 與 `/chat_uploads` reverse proxy。

---

## 專案目錄

| 位置 | 用途 |
|---|---|
| `src/` | Vue、Pinia 與串流處理 |
| `backend/` | FastAPI、SQLite、Akasha 工具、SQL 工作流程及測試 |
| `scripts/` | 版號同步、一次性索引搬移、遠端測試 |
| `tests/` | Text-to-SQL 測試容器及歷史報告 |
| `docs/` | 操作指南、架構、規格與歷史規劃 |

歷史規劃與舊測試報告保留當時條件，請以本頁列出的操作指南為準。

## 📄 授權

此專案可自由修改與使用。
