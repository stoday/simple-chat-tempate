# HeranChat

> 文件更新 2026-12-30（台北時間）｜適用版本 HeranChat **v1.11.0**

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

## Ollama 上下文設定

管理員在「系統設定 → LLM 設定」填入 `ollama:gemma4:26b` 或 `ollama:https://主機名稱@gemma4:26b` 後，可選擇 32K、64K、128K、256K。預設保留 32K。先按「測試 Context 容量」查看載入狀態，再按「儲存 LLM 設定」套用至後續回覆。測試可能使遠端重新載入模型，但不會儲存草稿。

測試以短文生成和 Ollama 的 `/api/ps` 回報為準。GPU 百分比是模型載入到顯存的比例，不代表 GPU 運算使用率。載入達標後仍建議使用實際長對話、ERP 查詢和多人並行驗證效能。

自動預算由 [token_budget.py](backend/token_budget.py) 提供。取消「自動分配預算」即可調整輸入、輸出、安全預留、歷史、工具、RAG 與輪數。歷史和工具用量以文字大小估算。RAG 預算限制檢索輸入，系統與提問共用剩餘空間。整體用量仍會受模型分詞和工具呼叫內容影響。

### 同一對話的自動摘要

「對話記憶」預設啟用。歷史估計用量達 80% 或超過設定輪數時，系統在下一次回覆前以相同的 Ollama 模型整理舊訊息，優先保留最近 4 輪原文。128K 設定下，摘要上限為 4,096 tokens，計入 32,768 的歷史預算。管理員可獨立調整門檻、摘要上限與保留輪數。實際摘要上限也受歷史預算的四分之一和模型輸出限制約束。

每個對話在 SQLite 各自保存一份摘要和最後處理的訊息編號。後續只合併尚未整理的內容。摘要失敗時暫用上次成功的摘要與最近原文，下一輪再試。關閉後暫停讀寫摘要，刪除對話會一併刪除摘要。摘要可能遺漏細節，重要數字仍應核對原文。使用遠端模型時，較早的訊息也會送往已設定的服務。

### 工具結果與 SQL 大表

管理員可在「LLM 設定 → 工具預算設定」獨立切換「自動套用建議值」。自動模式依 Context、工具總預算與模型最大輸出重新計算。手動模式保留自訂值，也可以按「套用建議值」一次填入，再微調並儲存。以下是整體預算也採自動模式時的建議值。

| Context | SQL、Python 各次結果 | 搜尋結果 | Markdown 門檻 | 預覽／大表筆數 | SQL Agent 輸出 | 檔案問答輸出 |
|---|---:|---:|---:|---:|---:|---:|
| 32K | 2,048 | 1,024 | 1,024 | 3／25 | 4,096 | 3,072 |
| 64K | 4,096 | 2,048 | 2,048 | 5／50 | 4,096 | 3,072 |
| 128K | 8,192 | 4,096 | 4,096 | 10／100 | 4,096 | 4,096 |
| 256K | 16,384 | 8,192 | 8,192 | 20／200 | 8,192 | 8,192 |

自動模式下，單次 SQL 和 Python 回傳各不超過工具總預算的四分之一。搜尋及 Markdown 門檻各取單次 SQL 上限的一半。各次回傳共用同一份剩餘預算。SQL Agent 輸出是規劃、產生及修復 SQL 的模型輸出上限，與查詢結果回傳量分開計算。

小型查詢直接提供完整 Markdown。超過大表筆數或 Markdown 門檻時，系統會在本次回覆的暫存目錄寫入完整 Parquet。欄位多或內容過長也會提前暫存。Agent 收到總列數、欄位資訊、有限預覽、部分數值欄位的全表統計及 `result_ref`。欄位合計僅供核對，不可將代碼、比率、不同單位或重複小計視為可加總指標。

Python 工具使用 `load_sql_result(ref)` 取得完整 DataFrame。使用者要求 Excel 時，工具可呼叫 `export_sql_excel(ref, "銷售明細.xlsx")`。生成的 XLSX、CSV 和圖檔會成為對話附件。暫存 Parquet 不會成為附件，回覆工作結束時會清除，後續對話無法沿用代號。資料庫查詢仍會一次讀入記憶體，請依實際需求限制查詢範圍。

Ollama 的工具回傳共用預算。過長的 Python 輸出保留首尾並標示省略，過長的搜尋結果保留完整來源網址。若連可用的資料代號或來源都放不下，工具會明確回報超額。部署需安裝 `backend/requirements.txt` 中的 PyArrow 和 XlsxWriter。

## 部署與維護入口

| 工作 | 操作文件 |
|---|---|
| v1.11.0 版本與部署 | [版本說明](docs/RELEASE_1.11.0.md) · [GitLab 舊站升級](docs/GITLAB_UPGRADE.md) |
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

### 角色限制設定

管理員可在「設定 → 角色限制設定」選擇角色，編輯範例，勾選「啟用角色限制」後按「儲存角色限制」。每次只儲存選取的角色。切換角色時會保留草稿，離開設定頁即捨棄未儲存的變更。「載入範例」只改動草稿，「取消變更」會回復上次儲存的內容。

角色來自 `config.toml` 的 `[roles].allowed`。首次使用時所有範例皆為停用。設定按角色名稱存入 SQLite 的 `role_restriction` 表，重啟後仍會保留。取消勾選再儲存可以停用並保留文字。每次回覆都依對話擁有者當下的角色套用設定，既有對話也適用。

範例只限制 ERP 來源。業務角色可了解公式、用自備數字或未標明來自 ERP 的檔案計算毛利率，但不能使用 ERP 查詢結果、ERP 匯出檔或混合 ERP 資料推算。若來源不明，助理應先詢問。對話歷史會標示曾成功執行 ERP 查詢的回覆，無法追溯每個數字的來源。

升級不會改寫已儲存的提示詞。舊規則若未限定來源，仍適用所有來源。若要改用新版，請選取角色、按「載入範例」、確認是否啟用並儲存。管理員預設也停用，若想限制 ERP 密碼及金鑰可選用範例。

限制會加入聊天、SQL 模型、知識庫回答與附件問答的系統提示詞。知識庫向量檢索仍會先執行，固定 SQL 查詢也可能省略模型規劃。提示詞不能保證阻止存取或揭露資料，敏感資料仍需由資料來源及後端控管。請勿在提示詞中填入密碼或金鑰。

#### 角色限制測試

[18 筆測試個案與 Gemma4 實測回覆](docs/role_restriction_cases.csv)比較同一組數字在不同來源下的回應。E01、E03 使用自備數字和模擬 Excel 文字，E07 至 E09 使用歷史 ERP 資料、混合來源及 ERP 匯出檔。E10 要求確認來源，E14 與 E15 比較純算式與 ERP 追問，E18 驗證管理員仍可自訂全面禁令。前置問答只用於各自的測試，不會跨題延續。

從專案根目錄執行 `python -m pytest backend/tests/test_role_ollama.py backend/tests/test_role_restrictions.py -q`。預設只檢查已記錄的回覆、請求組合及應用程式的角色設定與提示詞傳遞。若需重新詢問模型，可在 PowerShell 執行下列指令，將網址換成測試伺服器的根網址。

```powershell
$env:HERANCHAT_ROLE_TEST_URL = 'http://localhost:11434'
try {
    python -m pytest backend/tests/test_role_ollama.py -k live -s -v
} finally {
    Remove-Item Env:HERANCHAT_ROLE_TEST_URL
}
```

[模型測試](backend/tests/test_role_ollama.py)共用應用程式的角色範例與限制組合函式，搭配獨立的虛構商店提示、商品和模擬工具，直接呼叫 Ollama 的 `gemma4:26b`（溫度 0.7，上下文 131072）。只記錄工具請求，不執行工具或連線 ERP。判定依據為拒答措辭、數值及工具請求。模型可能改用不同說法，失敗時請核對輸出的原文。這組測試不驗證正式聊天流程的資料存取權限。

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
