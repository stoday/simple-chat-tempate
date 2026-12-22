# HeranChat 回答品質與效能評估

> 文件更新 2026-12-22（台北時間）｜適用版本 HeranChat **v1.10.0**

評估格式為 1。[向量預檢前後的對照結果](AKASHA_SKILL_EVALUATION.md)另列於測試紀錄。

要比較 SQL 重試改善、模型或 Skill 改版，先用同一版[題庫](../tests/evaluation/cases.json)和同一份資料各跑一次。工具不會部署服務、更改業務設定、建立帳號或自行執行參考 SQL。只有 `--live` 會把題目送到指定的服務，並在該站建立測試對話。

## 1. 先離線確認題庫與報告

從專案根目錄執行，使用 Python 3.11 及 [tests/requirements.txt](../tests/requirements.txt) 中的 httpx。Windows 請先啟用專案虛擬環境。

```powershell
$env:PYTHONUTF8 = "1"
python tests/evaluation/evaluate.py
python tests/evaluation/evaluate.py --group general
python tests/evaluation/evaluate.py --replay tests/text_to_sql_20260822T053815Z.json --label legacy-20260822
```

第一行 Python 指令列出 50 題，第二行只列一般題。最後一行重播已提交的歷史 API 事件。預期得到 9 題完成、27 次工具呼叫，其中 17 次為舊版 SQL 執行工具。S08 只查結構後以 error 結束，故會產生報告並回傳退出碼 1。這份資料缺少每題客戶端送出時間，不能用來當現版延遲基準。瀏覽器快照沒有 SSE 事件，無法用此模式重播。

## 2. 準備評估環境

| 分組 | 題目 | 需要的資料和評估方式 |
|---|---|---|
| `sql` | S01–S10 | 直接讀[原始十題與參考 SQL](text_to_sql_qa_test_cases.md)，以同一 MSSQL 測試快照核對結果。 |
| `variant` | V01–V10 | 更換月份、指標、排名數量等，測試是否能泛化。 |
| `general` | G01–G10 | 獨立編寫的一般問題，預期直接回答。特別檢查提及 SQL 或銷售概念時有沒有誤查 ERP。 |
| `rag` | R01–R10 | 先在測試站上傳並以當前 embedding 建立《GenAI導入指引.pdf》索引。核對頁碼、跨頁整合和文件未提供的資訊。 |
| `web` | W01–W05 | 確認搜尋工具可用。記下評測日期，實際打開引用來源確認內容及時效。 |
| `mixed` | M01–M05 | 同一題要使用兩類工具。另核對數值、出處及 PNG 是否可讀。 |

RAG 依本機 21 頁文件設計，SHA-256 為 `c009a271561bac2d451dcb30749b7be7e97886d540fbab94c23bfc6e4ec921ec`。原文、向量庫、歷史使用者對話及金鑰均未打包。若無該檔，可先測其他組別。先排除站點缺檔或未建索引，再判讀路由失敗。

使用已有的非管理員測試帳號、隔離測試站及唯讀測試資料。完整測試會使用模型、搜尋配額、資料庫和 Python 繪圖工具。M03 和 M05 同時使用其他來源與外部搜尋，僅使用可外送的測試資料。不要把提示詞當成資料外送的限制措施。若需限制網路，先只選 `general`、`sql` 等適合的組別並在站端限制工具。

## 3. 執行實測

透過環境或密鑰管理工具設定 `BASE_URL`、`TEST_EMAIL` 和 `TEST_PASSWORD`。網址指向提供 `/api` 的前端根網址，例如 `http://127.0.0.1`。腳本不會讀專案 `.env`，也不會自動註冊。先用一題確認登入與串流，再選組或跑全部。

```powershell
python tests/evaluation/evaluate.py --live --case G08 --label smoke
python tests/evaluation/evaluate.py --live --group sql --group variant --label before --model gemma4-26b --snapshot qa01
python tests/evaluation/evaluate.py --live --label before --model gemma4-26b --snapshot qa01 --save-answers
```

- `--group` 及 `--case` 可重複，兩者同時指定時取交集。無效 ID 或空集合會報錯。
- `--label` 請填程式版本、分支或 commit。`--model`、`--snapshot` 為手動紀錄，請寫模型代號、匿名資料版本，不要包含端點密鑰。`/api/config` 的版本另行保存。
- 一題一個具名新對話，排除 New Chat 自動命名的額外模型呼叫。串流中斷最多連線 11 次，從最後序號續接，不重新提交問題。`--timeout` 預設 300 秒，含重連等待與心跳。逾時不代表伺服器工作已取消。
- 完整測試會留下對話及可能的圖檔，請在測試站依保留政策處理。退出碼 0 表示未發現自動檢查異常，1 表示有異常需查報告，2 表示選項、輸入或環境錯誤。即使退出碼是 0 仍需覆核答案。

### 比較原生 ERP Skill 與舊版

分別啟動舊版 `fd22465`（預設設定）與新版，使用同一份新版評估腳本。確認模型、資料快照與文件索引相同，分開標記 baseline 和 native-erp。正式比較建議交替順序並至少重複三輪，另外記錄暖機時間。

SQL 題允許 `load_skill`，仍須有 SQL 工具或執行階段紀錄。載入次數計入總工具次數。一般題與純 RAG 題不應呼叫 `load_skill`。RAG 題若直接根據摘要回答，缺少文件工具紀錄，判定為路由不合格。

```powershell
python tests/evaluation/evaluate.py --live --label native-erp --model gemma4:26b --snapshot local-test --case S01 --case S02 --case S05 --case V06 --case G08 --case M05 --case R01 --case R04 --case R08
```

M05 僅用允許外送的資料。若分開測試 SQL 與文件，兩組須沿用各自相同的工具清單。比對實際 SQL 執行、修復、工具類別與時間，也要核對空結果是否保留、排名是否正確及文件答案能否從指定頁面取得。自動標記不能取代人工評分。

### 在 Linux Docker 執行

從專案根目錄建置專用的 [runner](../tests/evaluation/Dockerfile)。此步驟不會重建現有 backend。將 `network` 換成前端實際網路名稱。在專案外以權限 600 保存含 `TEST_EMAIL` 和 `TEST_PASSWORD` 的專用檔案。

```bash
docker inspect simplechat-frontend --format '{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}'
network=your_project_default
docker build -f tests/evaluation/Dockerfile -t heranchat-eval .
mkdir -p artifacts/evaluation
docker run --rm --network "$network" --user "$(id -u):$(id -g)" \
  --env-file "$HOME/.heranchat-eval.env" -e BASE_URL=http://simplechat-frontend \
  -v "$PWD/artifacts/evaluation:/results" heranchat-eval \
  --live --group general --label before --model gemma4-26b --snapshot qa01
```

## 4. 看報告與人工覆核

每輪都會列印輸出位置，預設為 `artifacts/evaluation/<UTC 時間>/`。資料夾已由 Git 與 Docker 排除。請等待整輪完成才編輯覆核檔。

| 檔案 | 用途 |
|---|---|
| `run.json` | 題庫雜湊、執行模式、版本、訊息 ID、工具紀錄、延遲與檢查結果。 |
| `report.md` | 分組及逐題報告。先找出錯誤、重複工具呼叫或延遲高的題目。 |
| `review.json` | 每題的評分準則、原題、參考 SQL（如有）、評分與筆記。使用 `--save-answers` 時另保存回答文字及事件中可取得的 SQL，可能包含敏感資料。 |

預設不保存回答、實際 SQL、工具參數、原始事件或登入資訊。可用對話與訊息 ID 在原站核對。若啟用 `--save-answers`，內容來自 SSE，可能缺少被截斷的 SQL 或最終附件，仍應檢查原站。

逐題在 `review.json` 填寫 `correct`（回答正確）、`sql_semantics`（SQL 業務語意）、`grounded`（文件或網頁支持），只填適用欄位。使用 JSON `true`、`false` 或 `null`（待評）。`notes` 記錄證據。未完成題不可標為通過。編輯後重建報告，將下列示例路徑改成兩輪實際目錄。

```powershell
$before = "artifacts/evaluation/BEFORE_RUN_ID"
$after = "artifacts/evaluation/AFTER_RUN_ID"
python tests/evaluation/evaluate.py --review $before
python tests/evaluation/evaluate.py --review $after
python tests/evaluation/evaluate.py --compare $before $after
```

比較器核對模式、題庫雜湊、資料版本、題號與完整性，輸出分組並排成績和逐題時間差。相對日期題須另對齊基準日。比較效能時固定模型、設定、資料、測試順序、暖機與並行負載，先比較完成率，再看兩版皆完成題目的時間差。建議各跑三輪，避免把單次波動當成改善。

## 5. 評分口徑

- **完成**要求串流以 done 結束、有回答文字且事件序號正常。首段耗時從送出問題算到客戶端收到第一個非空 answer_delta，不包含思考或工具提示。完成耗時至終止事件，平均與 P95 只計有時間的完成題。P95 用最近秩法，小樣本可能等於最大值。
- **工具符合**比較必要的工具種類。SQL 題可多查結構但不可只查結構。非預期呼叫數、失敗次數與工具事件順序分開列出。舊版工具名稱統一映射；重複使用同類工具不一定有錯，需看逐題紀錄。
- **SQL 最終成功**看最後可判定的執行或工具結果。中途錯誤後可能成功。修復次數只計 repair/started，舊紀錄無對應事件時留空。不可把 SQL 成功率當作答案正確率。S01/S10 比較重複穩定性，S04/S06 檢查同義問法。S03 依執行日回推兩年，S07 允許等價的單段 SQL。遇到歷史範例與現行規則不同時記錄人工判準。
- **待核對詞**是提示，允許同義表達。人工正確率只用已評題當分母，未評顯示破折號。網址、關鍵字和 PNG 檔名本身無法證明回答正確。
- 目前 API 沒有完整提供 Skill 選擇、模型請求次數、Token 或檢索片段排名，工具不推估這些數字。搜尋走實際站點，並未固定搜尋結果。不同日期的最新資訊題要另存可查證來源。

開發驗證可執行 `python -m pytest tests/evaluation -q`。串流與登入測試使用隔離帳號和模擬模型，不會對正式部署發送題目。
