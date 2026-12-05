# Windows、Cloudflare Tunnel 與 Gemini 連接器實作筆記

本文件記錄本 fork 在「Windows 化、繁體台灣用語、Cloudflare named tunnel、Gemini 網頁版連接器」實作與實測時遇到的問題與解法，方便日後排錯。

> **安全**：本文件不含任何真實金鑰。請以 `<金鑰>`、`<token>`、`mcp.example.com` 等佔位符代入，切勿把 `.env`、`.mcp_secret`、tunnel token 提交進 repo。

---

## 1. Windows 化與跨平台執行

- 以 `sys.platform` / `IS_WINDOWS` 分流，不破壞 macOS 行為。
- `run_command` / `start_background_command`：
  - Windows 用 `powershell.exe -NoProfile -NonInteractive -Command ...`
  - macOS 用 `/bin/zsh -c ...`
  - 命令外層會補上：`$OutputEncoding=[Console]::OutputEncoding=UTF8` 與 `exit $LASTEXITCODE`，讓原生程式退出碼正確回傳、中文輸出正常。
- 子程序清理：
  - Windows：`taskkill /F /T /PID`（含子程序樹）
  - POSIX：`os.killpg(...)`
- `start_ps1` / `start.bat`：
  - `start.bat` 以 `-ExecutionPolicy Bypass` 呼叫 `start.ps1`，避免執行原則阻擋。
  - 首次啟動自動建立 `.venv` 並安裝 `requirements.txt`。
  - `.env` 以安全方式逐行解析（不 `Invoke-Expression`）。
- `start.ps1` 必須存成 **UTF-8 with BOM**，否則 Windows PowerShell 5.1 會以系統 ANSI 解讀中文而解析失敗。

## 2. 繁體台灣用語轉換

- 先以 OpenCC `s2twp`（簡→繁台灣，含詞彙轉換）掃描所有文字檔。
- 再人工校正常見台灣用語：
  - 自定義→自訂、許可權→權限、逾時、彈出視窗、背景任務、唯讀、回傳、存取、偵測、當機
  - 網域、協定、即時、帳號、維運、分割區、管線、回報、橋梁、設定、連接、複製、斷線、結束代碼
  - 按「回車鍵」→ 按 **Enter** 鍵
- 注意 OpenCC 可能把 `系統` 誤轉成 `係統`、`衝突` 誤轉成 `沖突`，需人工複查；`群` 是台灣標準字（`羣` 為異體），不需再轉。

## 3. Cloudflare quick tunnel 除錯

| 症狀 | 原因 | 解法 |
| :--- | :--- | :--- |
| `failed to parse quick Tunnel ID: invalid UUID length: 0` | cloudflared 版本過舊，與目前 quick tunnel API 不相容 | `winget upgrade --id Cloudflare.cloudflared`，並確認 `cloudflared --version` |
| `quick tunnel provisioning failed with status 429: [10000] Tunnelstore request failed` | Cloudflare 對免費 quick tunnel 有**每個對外 IP 的建立頻率限制** | 等候 10～30 分鐘、換網路（手機熱點），或改用 named tunnel |
| quick tunnel 建立不起來、疑似 IPv6 問題 | 機器只有 link-local IPv6、無全域 IPv6 路由，但 `trycloudflare.com` 先回 AAAA | 啟動器已加 `--edge-ip-version 4` 強制走 IPv4 邊緣節點 |

- 診斷順序：先升級 cloudflared → 看日誌是哪一種錯誤 → 再決定等待或改 named tunnel。
- 啟動器（`start.ps1` / `start.sh`）會自動辨識 429 與 invalid UUID，印出對應指引。

## 4. Cloudflare named tunnel（固定網址，選用但建議）

quick tunnel 每次重開都換網址，且會遇到 429；named tunnel 網址固定，Gemini 只要加一次。

### 4.1 在 Dashboard 建立（實際 UI）

1. Zero Trust → **Networks → Tunnels → Create a tunnel** → 選 **Cloudflared** → 命名（例如 `web-ai-local-mcp`）。
2. `Tunnel token` 區塊可取得 token。**不需要**執行頁面上的 `cloudflared.exe service install ...`（那是常駐 Windows 服務；本專案採隨用隨開）。
3. 切到 **路由（Routes）** → **新增路由（Add route）→ 公開主機名稱（Public hostname）**：
   - 子網域：`mcp`
   - 網域：`example.com`
   - **路徑：留空**（常見錯誤：把 `HTTP` 填進「路徑」，會導致所有請求被路由規則濾掉）
   - **服務 URL：`http://127.0.0.1:8765`**（不是 `https://`；本地 server 無 TLS）
4. 儲存後會自動建立 `mcp.example.com` 的 DNS。

### 4.2 Token 模式（隨用隨開）

`.env`：

```env
LOCAL_MCP_WORKSPACE=C:\Users\you\Projects
MCP_PORT=8765
MCP_TUNNEL_TOKEN=<token>
MCP_PUBLIC_URL=https://mcp.example.com
```

- `MCP_TUNNEL_TOKEN` 有值 → 啟動器執行 `cloudflared tunnel --no-autoupdate run --token <token>`，跳過 quick tunnel。
- `MCP_TUNNEL_TOKEN` 留空 → 回頭使用 quick tunnel。
- 對外固定網址 = `<MCP_PUBLIC_URL>/mcp/<金鑰>`。
- 關閉視窗即停止 cloudflared 與本地 server（隨用隨開）；網址不變，下次直接沿用。

### 4.3 驗證

- `start.bat` 執行中時，瀏覽器開 `https://mcp.example.com/health`，應回：
  ```json
  {"status":"ok","workspace_exists":true}
  ```
- 本機應有 `127.0.0.1:8765` listener。
- 若本機 Windows 解析不到 tunnel 網域（瀏覽器用 DoH 可解析、Gemini 在雲端也可解析），可用外部 DNS 確認：
  ```powershell
  Resolve-DnsName mcp.example.com -Server 1.1.1.1 -Type A
  ```
  本機解析失敗通常只是 DNS 快取／ISP resolver 問題，不影響 tunnel 與 Gemini。

## 5. Gemini 網頁版連接器

### 5.1 加入連接器

1. 設定 → **已連結的應用程式（Connected Services）** → **+ 新增自訂（+ Custom）**。
2. 貼上 **MCP 端點** `https://mcp.example.com/mcp/<金鑰>`（不是 `/health`）。
3. 驗證方式選 **無（None）**，金鑰已在路徑中。
4. 在應用詳情把工具權限設為 **「一律允許」**（尤其 `write_file`、`edit_file`、`run_command`）。

### 5.2 已連上、工具也同步，但 Gemini 不呼叫工具

常見原因與處理：

1. **在自訂 Gem／助理內使用**：自訂 Gem 未必支援連接器 → 改用**一般 Gemini 對話**。
2. **舊對話沒載入新工具**：連接器剛同步或剛改設定 → **開新對話**、重新整理頁面。
3. **需要明確指定**：在輸入框用 `@` 選連接器，或下更直接的指令，例如：
   ```
   @Web Ai Local Mcp 請呼叫 list_files 工具，path = H:\Work\Example，不要用記憶回答。
   ```
4. **確認是否真的呼叫**：開 `http://127.0.0.1:8765/activity`，若完全沒有事件，代表 Gemini 根本沒呼叫工具（回到第 1～3 點）。

> 伺服器端可先用 MCP 客戶端直連本機 `http://127.0.0.1:8765/mcp/<金鑰>` 驗證 `list_tools` 與 `list_files`，若本機能通，代表問題在 Gemini 端的模型／對話設定。

## 6. 安全與金鑰輪換

- `.env`、`.mcp_secret`、`*.log`、`activity.jsonl` 已列入 `.gitignore`，**不要提交**。
- named tunnel 的公開網址是固定的，`/mcp/<金鑰>` 就是保護；外洩時應立即輪換。
- **MCP 金鑰輪換**：
  1. 關閉 `start.bat`
  2. `.venv\Scripts\python.exe server.py --rotate-secret`
  3. 重開 `start.bat`（取得新網址）
  4. 在 Gemini 刪除舊連接器，用新網址重新加入（Gemini 目前不支援直接改 URL）
- **Cloudflare tunnel token 輪換**：Dashboard → 該 tunnel → `Tunnel token` → **輪換 Token（Refresh）**，更新 `.env` 的 `MCP_TUNNEL_TOKEN`。
- token、MCP 金鑰都屬秘密：不要貼進 issue／對話截圖；若外洩請立即輪換。

## 7. 本機驗證指令

```powershell
# Python 語法
.\.venv\Scripts\python.exe -m py_compile server.py safety.py skills_scanner.py activity_monitor.py

# start.ps1 解析（需 UTF-8 BOM）
$e=$null;$t=$null;[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path .\start.ps1),[ref]$t,[ref]$e)|Out-Null;$e
```

```bash
# start.sh 語法（macOS / Git Bash；檔案需 LF）
bash -n ./start.sh
```

```python
# 本機 MCP 端點驗證（venv python）
import asyncio
from mcp import Client

async def main(url):
    async with Client(url) as c:
        tools = await c.list_tools()
        print("TOOLS:", ",".join(sorted(t.name for t in tools.tools)))
        r = await c.call_tool("list_files", {"path": r"H:\Work\Example"})
        print(" ".join(getattr(x, "text", "") for x in r.content)[:300])

asyncio.run(main("http://127.0.0.1:8765/mcp/<金鑰>"))
```
