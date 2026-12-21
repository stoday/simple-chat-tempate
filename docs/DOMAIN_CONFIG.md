# 網域與反向代理

> 文件更新 2026-12-21 14:15（台北時間）｜適用版本 HeranChat **v1.9.3**（`3f5998b`）

前端使用同源相對路徑。瀏覽器連線到前端所在的網域，代理負責將 `/api/` 和 `/chat_uploads/` 轉交後端。更換主機時不用改 `index.html` 或注入前端 API 網址。

| 環境 | 瀏覽器入口 | 轉送位置 |
|---|---|---|
| 本機開發 | Vite 預設 5173 | [vite.config.js](../vite.config.js) 的兩個代理指向 `http://localhost:8000` |
| Compose | 主機 TCP 80 | [nginx.conf](../nginx.conf) 轉到 `backend:8000`，另代理 `/docs` 和 `/openapi.json` |
| 另有 HTTPS 代理或 Tunnel | 站點公開網域 | 轉到前端 Nginx，保留原始路徑與串流 |

## 更改對外埠或網域

1. 只改 Docker 對外埠時，在 [Compose](../docker-compose.yml) 修改 frontend 的 `ports`，例如 `8080:80`。保留後端內部 8000。同步更新上游代理與驗收網址。
2. 站點來源寫入 `config.toml` 的 `[server.production].frontend_url`，例如 `https://chat.example.org`。來源包含協定、主機和非預設埠，不含 API 路徑。FastAPI 啟動時從 local 和 production 的 `frontend_url` 建立 CORS 清單。`backend_url` 不會改寫 Vite、Nginx 或防火牆。
3. 依[設定管理](CONFIG_MANAGEMENT.md)重建受影響的服務。使用 Tunnel 時另在實際管理端修改 origin，詳見[部署指南第 6 節](CENTOS_GPU_DOCKER_DEPLOYMENT.md)。
4. 由使用者入口驗證首頁、`/api/config`、登入、附件與串流。首頁正常但 API 回傳 HTML 時檢查代理規則。回答最後一次才出現時，確認各層代理都未緩衝 SSE。

本機若改後端至 8080，使用 `python -m uvicorn backend.main:app --port 8080` 並同步改 Vite 的兩個 target。若改前端埠，以 `npm run dev -- --port 3000` 啟動並調整 `[server.local].frontend_url`。開發伺服器允許外部連線，請限於受控環境。
