# HeranChat v1.10.1

2026-12-29

## 這次更新

- 管理員可測試 Ollama 上下文容量，選擇 32K、64K、128K 或 256K，並分別調整整體與工具預算。
- 長對話可自動摘要早期訊息，保留近期原文。使用遠端模型時，摘要也會將較早訊息送往該服務。
- 大型 SQL 結果暫存為 Parquet，Python 可在同一回覆中讀取完整資料、分析並匯出 Excel。回覆結束後清理暫存表。
- 新增合成銷售資料的預測測試，更新[架構與資料流](architecture/README.md)。

## 升版前的 QA 紀錄

2026-12-29 的報告使用升版前的 v1.10.0 版號，涵蓋本次新增功能。共 222 項案例，221 項通過，1 項需另行啟用 Ollama 的測試略過。

[PDF 報告](HeranChat-1.10.0-QA-20261229.pdf) · [Word 報告](HeranChat-1.10.0-QA-20261229.docx) · [逐項測試結果 CSV](HeranChat-1.10.0-QA-20261229-cases.csv)

## 升級注意事項

先備份整個資料卷、環境設定與 SQL 提示詞。舊版若將向量索引保存在容器內，請在重建前完成 [ChromaDB 遷移](CHROMADB_MIGRATION.md)。

請重建前後端映像以安裝新增的 Python 相依套件並套用 Nginx 設定。後端啟動時會新增對話摘要表與 LLM 設定欄位。升級後請驗證舊對話、附件、文件查詢和 ERP 匯出，並核對 LLM 預算。操作步驟見[既有主機升級指南](GITLAB_UPGRADE.md)，使用 GitHub 時請選擇對應的 GitHub remote。
