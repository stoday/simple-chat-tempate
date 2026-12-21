# SimpleChat – AI 對話機器人範本

一套後端友善的多用戶 AI 聊天系統，讓只懂 Python 的開發者也能快速建立可用的對話服務。內建完整的用戶認證、對話管理、檔案上傳、RAG 知識庫等功能，並且可以輕鬆替換成自己的 LLM 模型。

---

## ✨ 主要功能

- **🔐 用戶系統**：註冊、登入、角色權限管理（User / Admin）
- **💬 多對話管理**：每位用戶可建立多個對話，支援重命名、刪除
- **📎 檔案上傳**：支援多檔案上傳，自動分類儲存
- **🧠 RAG 知識庫**：管理員可上傳共用文件作為背景知識
- **⚙️ 動態配置**：管理員可即時調整 LLM 模型、Temperature、System Prompt
- **🎨 主題自訂**：透過 `config.toml` 客製品牌、色票、角色設定
- **🔄 串流回應**：支援 AI 逐字串流輸出，提升使用者體驗
- **🤖 Agent 緩存**：代理緩存機制，提升回應速度

---

## 📋 系統需求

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

#### (3) 設定環境變數
在專案根目錄建立 `.env` 檔案：
```env
# JWT 密鑰（必須）
SECRET_KEY=<請使用 openssl rand -hex 32 產生>

# LLM Modle Provider API Key
Ex: GEMINI_API_KEY=<your_gemini_api_key_here>

# Google Custom Search（選用，啟用搜尋工具時需要）
GSEARCH_API_KEY=your_google_search_api_key
SEARCH_ENGINE_ID=your_search_engine_id

# 資料庫與檔案路徑（選用）
SIMPLECHAT_DB_PATH=backend/simplechat.db
CHAT_UPLOAD_ROOT=backend/chat_uploads
```

### Docker 部署與 SQLite、ChromaDB 持久化

**舊版首次升級請先完成 [ChromaDB 遷移](docs/CHROMADB_MIGRATION.md)**，避免重建後端時遺失舊容器內的向量索引。

`simplechat_data` 掛載於 `/app/data`，保存 SQLite、聊天附件、RAG 原始檔與向量索引。
後端映像將 Akasha 使用的 `/app/chromadb` 連結至 `/app/data/chromadb`。

```bash
# 建置並啟動 backend/frontend
sudo docker compose up -d

# 確認資料庫路徑
sudo docker compose exec backend \
  python -c "from backend.database import DB_PATH; print(DB_PATH)"
```

Compose 會在容器內使用 `/app/data/simplechat.db`。請勿使用
`docker compose down -v`，因為 `-v` 會一併刪除 SQLite volume。

Docker 前端會透過 Nginx 將同源的 `/api/*` 與 `/chat_uploads/*` 請求代理到
`backend:8000`，不需要設定任何 `VITE_*` API URL 或前端 build argument。

> 💡 **提示**：產生 SECRET_KEY 的方法：
> - Windows (PowerShell): `openssl rand -hex 32`
> - Linux / macOS: `openssl rand -hex 32`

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
> - 生產環境建議使用 Gunicorn + Uvicorn workers 以獲得更好的穩定性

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
- `config.toml`：由後端直接讀取，管理品牌、角色、主題及服務／Tunnel 設定。
- `.env`：只保存後端執行環境與機密資料，例如 `SECRET_KEY` 和 Provider API key。

這項設計避免 API 位址同時存在於 `config.toml`、`.env`、前端程式與 Docker
build arguments。若以其他靜態網站伺服器部署前端，該伺服器也必須提供相同的
`/api` 與 `/chat_uploads` reverse proxy。

---

## 📚 文檔結構

詳細文檔已整理至 `docs/` 資料夾：

| 文件 | 說明 |
|------|------|
| [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) | 完整的開發指南：後端環境設定、API 詳解、測試指令、部署建議 |
| [`docs/DB_SCHEMA.md`](docs/DB_SCHEMA.md) | 資料庫 Schema 定義與欄位說明 |
| [`docs/DOMAIN_CONFIG.md`](docs/DOMAIN_CONFIG.md) | 跨網域部署時的配置說明 |
| [`docs/MIGRATION_GUIDE.md`](docs/MIGRATION_GUIDE.md) | 從舊版本遷移的指南 |
| [`docs/implementation_plan.md`](docs/implementation_plan.md) | 系統實作規劃與架構設計 |

---

## 🔌 LLM 串接入口（核心功能）

本專案已經將「接收使用者訊息 → 呼叫 LLM → 回傳結果」的流程完整整合。如果要替換成自己的 LLM 或其他服務，請從以下兩個檔案著手：

### 修改位置

1. **`backend/main.py`**  
   - `_run_reply_worker()` 函式：處理訊息生成的主要邏輯
   - 目前使用 `akasha` agent 產生回覆

2. **`backend/tools.py`**  
   - `get_agent()` 函式：配置 Agent 與工具
   - 可在此調整模型、工具、提示詞等設定

### 流程概述

```
使用者發送訊息
    ↓
POST /api/messages（建立 user 訊息 + assistant pending 訊息）
    ↓
_run_reply_worker（背景執行）
    ↓
呼叫 LLM（akasha agent）產生回覆
    ↓
更新 assistant 訊息內容與狀態
    ↓
前端輪詢或串流顯示結果
```

### 支援功能

- ✅ **串流輸出**：支援逐字輸出，提升使用者體驗
- ✅ **停止生成**：使用者可隨時中止 AI 回覆（`POST /api/messages/{id}/stop`）
- ✅ **自動命名**：根據對話內容自動產生對話標題
- ✅ **工具調用**：內建搜尋、檔案讀取、MSSQL 查詢等工具

---

## 🎨 主題與品牌自訂

透過專案根目錄的 `config.toml` 可以客製化：

```toml
[branding]
app_name = "SimpleChat"
brand_icon = "🤖"
empty_state_icon = "💬"
subtitle = "與 AI 對話從這裡開始"

[theme]
preset = "tech"              # 預設主題：tech / warm / minimal

[theme.colors]
primary = "#3B82F6"          # 主要色
accent = "#8B5CF6"           # 強調色
background = "#0F172A"       # 背景色

[roles]
default_role = "user"        # 新註冊使用者的預設角色
available_roles = ["user", "admin", "analyst"]
```

修改後記得重啟後端與前端。

---

## 📂 專案結構速覽

```
P2025_SIMPLECHAT/
├── backend/                    # 後端（FastAPI）
│   ├── main.py                 # API 主程式、LLM 串接入口
│   ├── database.py             # SQLite 初始化與連線
│   ├── tools.py                # Agent 工具與設定
│   ├── rag_state.py            # RAG 狀態管理
│   ├── requirements.txt        # Backend Python 依賴
│   ├── chat_uploads/           # 使用者上傳檔案
│   ├── rag_files/              # 管理員上傳的 RAG 檔案
│   ├── Knowledge/              # RAG 知識庫索引
│   └── tests/                  # pytest 測試檔
│
├── src/                        # 前端（Vue.js）
│   ├── components/             # Vue 元件
│   ├── stores/                 # Pinia 狀態管理
│   ├── views/                  # 頁面
│   └── router/                 # 路由設定
│
├── docs/                       # 詳細文檔
│   ├── DEVELOPMENT.md          # 開發指南
│   ├── DB_SCHEMA.md            # 資料庫 Schema
│   ├── DOMAIN_CONFIG.md        # 網域配置
│   └── MIGRATION_GUIDE.md      # 遷移指南
│
├── config.toml                 # 系統配置檔
├── .env                        # 環境變數（需自行建立）
└── README.md                   # 本檔案
```

---

## 🧪 測試

執行後端測試：

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -v -p no:cacheprovider --basetemp=.test-tmp/pytest
```

測試涵蓋：
- ✅ 使用者註冊、登入、權限
- ✅ 對話 CRUD 與權限隔離
- ✅ 訊息發送與附件上傳
- ✅ Admin 專屬功能

> 本機測試使用臨時 SQLite、上傳目錄與假 Agent，不需要刪除既有資料庫；通過不代表已驗證真實 LLM 或 MSSQL 連線。

---

## 🔧 延伸建議

- **串流回覆**：可改用 Server-Sent Events (SSE) 或 WebSocket 提升即時性
- **雲端儲存**：將 `chat_uploads/` 改存至 S3 / GCS
- **資料庫升級**：Production 環境建議改用 PostgreSQL / MySQL
- **CI/CD**：使用 GitHub Actions 自動執行 `pytest` 與前端 build
- **監控與日誌**：整合 Sentry 或 ELK Stack

---

## 📞 常見問題

詳見 [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) 的「常見問題」章節。

---

## 📄 授權

此專案可自由修改與使用。


## 測試

登入遠端主機，目錄位置

```
/root/Projects/HeranChat/simple-chat-tempate
```

在 git pull origin main 之後

```
docker compose build 
docker compose up -d
```

輸入指令進行測試

```
docker run --rm --network simple-chat-tempate_default -e BASE_URL=http://heranchat.demo-today.org -e TEST_EMAIL=admin@demo.heran -e TEST_PASSWORD=password123 -e RESULTS_DIR=/results -v "$(pwd)/artifacts/text_to_sql:/results" heranchat-text-to-sql-e2e
```

或

```
docker build -f tests/Dockerfile -t heranchat-text-to-sql-test .
docker run --rm \
  --network simple-chat-tempate_default \
  -v "$PWD/tests:/app/tests" \
  heranchat-text-to-sql-test
```


