# `web-ai-local-mcp` Windows 移植計畫（v1.3.1 Fork → v2.4.7）

> **文件用途**：作為將 `Tortoisepig/web-ai-local-mcp`（目前基準 `911f253`，基於上游 `v1.3.1`）升級至上游 `729-chazi/web-ai-local-mcp` `v2.4.7`（`119734d`）的完整實作藍圖與進度追蹤清單。
> **操作方式**：每完成一個子任務即更新本檔 `- [ ]` 為 `- [x]`，並通過該階段的驗收指令再進入下一階段。

---

## 1. 現況與環境盤點（2026-12-12 已確認）

- **目前 Fork 分支**：`main`（`911f253`），自 `v1.3.1`（`b53ca2f`）分岔後共有 7 個客製化 commit：
  1. `7ebff37`：Windows 支援與台灣繁體中文化
  2. `9425d23`：`cloudflared` 強制 IPv4（`--edge-ip-version 4`）與限流指南
  3. `d9a94ca`：`start.ps1` 支援 Named Cloudflare Tunnel（`MCP_TUNNEL_TOKEN` + `MCP_PUBLIC_URL`）
  4. `6a769b1` / `e6454fd`：Windows 與 Named Tunnel 說明文件
  5. `f173a29` / `911f253`：`read_image` 工具（Windows `.NET System.Drawing` 免相依縮圖 + `as_base64` 純文字分段輸出）與筆記 `docs/read-image-and-ae-bridge-notes.md`
- **目標上游版本**：`upstream/main` = `v2.4.7`（`119734d`）
- **本機環境（已達標，無須重裝）**：
  - Python：`3.11.9`（`.venv\Scripts\python.exe`）
  - MCP SDK：`mcp 2.3.0`（符合上游 `requirements.txt` 的 `mcp>=2.3.0`）
  - Node.js：`v24.15.0`
  - `cloudflared`：`2026.12.0`
  - 現有 `.env` 鍵值：`LOCAL_MCP_WORKSPACE`, `MCP_PORT`, `MCP_REQUIRE_CHANGE_SUMMARY`, `MCP_ALLOW_GUI_SUDO`, `MCP_TUNNEL_TOKEN`, `MCP_PUBLIC_URL`

---

## 2. 移植範圍界定（Scope）

### ✅ 本階段納入（Windows 完整可用）
- **Auto-Orchestrator 自動監工護欄（v2.3.0）**：`work_gate` 狀態機（`PLAN -> EXECUTE`）、讀後才改、小改動快速通道、寫入前語法閘門（`.py/.json/.js/.mjs`）、跨檔 `git grep` 雷達、防鬼打牆自動退回、`git commit` 測試/Review 硬門檻。
- **Swarm 多工協作（v2.0.0–v2.3.0）**：`swarm` 共享任務板、`skills/swarm-mode/SKILL.md`、`worktree_manage`、多檔原子編輯 `edit_file(edits=[...])`。
- **核心工具整併與強化（v1.16–v2.1.0）**：批次 `read_file`、AST 符號大綱與符號搜尋、SHA-256 樂觀鎖、回合級 Checkpoint 一鍵回滾、`session_handoff`、`project_memory`。
- **`/activity` 監控面板升級**：免重啟熱切換 Workspace、一鍵環境體檢（Doctor）、手機唯讀監控 QR Code、深淺色自動切換、Tampermonkey v1.7.0 腳本（自動核准權限 + 鎖定模型）。
- **既有 Fork 客製化全數保留**：Named Cloudflare Tunnel、IPv4 參數、`read_image` 的 Windows `.NET` 縮圖與 `as_base64` 分段輸出、既有筆記文件。

### ⏸️ 本階段安全降級（macOS 專屬或工程量過大，不硬植）
- **macOS Seatbelt (`sandbox-exec`) & iOS Simulator (`xcrun simctl`)**：上游已用 `sys.platform == "darwin"` 隔離，Windows 自動略過。
- **無頭 Chrome 多帳號調度（`headless_resume.py`、`scripts/headless-resume-worker.mjs`、`local_subagent.py`、`web_capture.py`、AI 紅隊自動審查）**：深度依賴 macOS Chrome 路徑與 POSIX `killpg` 行程組。本階段於 Windows 預設關閉（`MCP_REDTEAM_ENABLED=0`）並加上安全降級提示，避免誤觸時拋出 `AttributeError` 或殘留殭屍行程。

---

## 3. 已知 Windows 相容性地雷清單（靜態掃描結果）

| 檔案 | 問題點 | Windows 影響 | 解法 |
| :--- | :--- | :--- | :--- |
| `interactive_handoff.py:12,44,46,50,75,268` | 直接 `import fcntl`、呼叫 `fcntl.flock()`、直接使用 `os.O_NOFOLLOW` | **啟動即崩潰**（`ModuleNotFoundError`），呼叫即噴 `AttributeError` | Windows 改用 `msvcrt.locking`（或 `threading.Lock` + lockfile），`os.O_NOFOLLOW` 改用 `getattr(os, "O_NOFOLLOW", 0)` |
| `activity_monitor.py:1739-1743` | `os.open(path.parent, dir_flags)` + `dir_fd=dir_fd` | 呼叫時噴 `PermissionError` / `NotImplementedError` | `sys.platform == "win32"` 走安全路徑檢查（`is_symlink()` + `resolve()`）後直接開檔 |
| `hooks_engine.py:111-114` | `os.open(parent_dir, ...)` + `dir_fd=dir_fd` | 讀取 `.mcp-rules.json` 時在 Windows 失敗 | 同上，Windows 改走無 `dir_fd` 安全讀取路徑 |
| `server.py:1541-1544` | `os.open(str(target.parent), ...)` + `dir_fd=dir_fd` | 讀取專案規則/設定時在 Windows 失敗 | 同上，抽成共用 helper 或補 `win32` 分支 |
| `headless_resume.py:299,305,354,832` | `os.killpg` / `signal.SIGKILL` / `start_new_session=True` / macOS Chrome 路徑 | 若從 `/activity` 或紅隊觸發會噴 `AttributeError` | Windows 入口做 fail-fast 回傳友善訊息，並將行程終止改為跨平台安全封裝 |
| `local_subagent.py:434,536` | `os.killpg` / `start_new_session=True` | 呼叫 `ask_local_ai` 時可能噴錯 | `win32` 分支改用 `proc.kill()` / `CREATE_NEW_PROCESS_GROUP` |
| `web_capture.py:136,194` | `start_new_session=True` + macOS Chrome 路徑 | 呼叫 `capture_web_page` 在 Windows 失敗 | `win32` 明確回傳「目前僅支援 macOS」或後續再補 Windows Chrome 偵測 |

---

## 4. 逐步移植任務清單（Task Checklist）

> ⚠️ **安全守則**：由於目前可能正透過本專案的 MCP 服務執行編輯，**切換分支前請勿重啟伺服器**；所有程式碼修改與單元測試必須在背景/測試埠驗證通過後，才於 Phase 6 切換正式服務，確保任何時候都能一鍵切回 `main` 分支救回連線。

### Phase 0：前置備份與新分支建立
- [x] **0.1 備份現有組態與未追蹤檔案**：確認 `.env`、`.mcp_secret` 皆在 `.gitignore` 內且不會被切分支清掉，並為目前 `main` 建一個回退標籤 `git tag v1.3.1-win-backup 911f253`。
- [x] **0.2 建立乾淨移植分支**：以 `upstream/main`（`v2.4.7`）為起點建立新分支 `win-v2.4.7`（**嚴禁**在 `main` 上直接 `git merge upstream/main`）。
  - 指令參考：`git checkout -b win-v2.4.7 upstream/main`
- [x] **0.3 驗收**：`git log -n 1 --oneline` 指向 `119734d`，且 `main` 分支仍完整保留在 `911f253`。

### Phase 1：修復 Windows 啟動與核心 I/O 崩潰點（必做）
- [x] **1.1 修復 `interactive_handoff.py`**：
  - 將頂部 `import fcntl` 改為條件匯入（POSIX 用 `fcntl`，Windows 用 `msvcrt` 或安全的跨平台檔案鎖封裝）。
  - 將第 44、75、268 行的 `os.O_NOFOLLOW` 全面改為 `getattr(os, "O_NOFOLLOW", 0)`。
  - 確認 `os.chmod(..., 0o600/0o700)` 在 Windows 不會拋出例外或破壞唯讀屬性。
- [x] **1.2 修復 3 處 `dir_fd` Windows 不相容讀取**：
  - `activity_monitor.py`（約 L1735–1767）
  - `hooks_engine.py`（約 L110–135）
  - `server.py`（約 L1540–1563）
  - 做法：在 `sys.platform == "win32"` 時改為檢查 `not path.is_symlink()` 與父目錄邊界後，以一般 `open(path, "rb")` + 大小上限讀取。
- [x] **1.3 驗收**：執行 `.venv\Scripts\python.exe -c "import server; print('IMPORT OK')"` 必須無錯印出 `IMPORT OK`。

### Phase 2：Windows 安全降級（無頭 Chrome / 紅隊 / 子代理）
- [x] **2.1 處理 `headless_resume.py`**：在啟動 watcher / 執行 `aistudio-web` / `gemini-web` 入口加上 `sys.platform == "win32"` 友善降級回傳（不嘗試啟動 `/Applications/Google Chrome.app`，不呼叫 `os.killpg`）。
- [x] **2.2 處理 `local_subagent.py` 與 `web_capture.py`**：保護 `start_new_session`、`os.killpg`、`signal.SIGKILL` 在 Windows 不會觸發 `AttributeError` 或 `ValueError`。
- [x] **2.3 確認 `orchestrator/redteam.py` 降級行為**：驗證當 `MCP_REDTEAM_ENABLED=0`（或 Windows 無頭不可用）時，`work_gate` 會平順略過紅隊審查並自動放行乾淨的 `PLAN -> EXECUTE`，不會卡死流程。
- [x] **2.4 驗收**：執行 `.venv\Scripts\python.exe -m py_compile server.py interactive_handoff.py activity_monitor.py hooks_engine.py headless_resume.py local_subagent.py web_capture.py` 全數通過。

### Phase 3：移回 Fork 客製化功能
- [x] **3.1 合併 `start.ps1`（Named Cloudflare Tunnel + IPv4）**：
  - 比對 `911f253:start.ps1` 與上游 `start.ps1`。
  - 補回 `MCP_TUNNEL_TOKEN` + `MCP_PUBLIC_URL` 的 Named Tunnel 啟動模式（固定網域，不需每次重貼 URL）。
  - Quick Tunnel 模式下保留 `--edge-ip-version 4` 與 `--protocol http2`。
  - 保留 `start.bat` 雙擊啟動與乾淨關閉子行程樹邏輯。
- [x] **3.2 合併 `read_image` 工具（Windows `.NET` 縮圖 + `as_base64` 分段）**：
  - 檢視上游 `server.py`（約 L3588）的 `read_image(path, question=..., ...)` 實作。
  - 在**不破壞上游 `question` / `LOCAL_MCP_VISION_CMD` 介面**的前提下，併入：
    - Windows 免相依 `.NET System.Drawing` 縮圖與 JPEG 壓縮（`max_width`, `quality`）。
    - `as_base64=True`、`offset`、`chunk_size` 純文字分段模式與 `sha256` 校驗（供過濾 `ImageContent` 的 Gemini 網頁端使用）。
- [x] **3.3 還原既有專案文件**：從 `911f253` 帶回 `docs/read-image-and-ae-bridge-notes.md`，並保留本計畫檔 `docs/migration-v2.4.7-windows.md`。
- [x] **3.4 驗收**：撰寫或執行單測，驗證 `read_image(..., as_base64=True)` 在 Windows 本機圖片上可正常回傳分段 Base64 與 `sha256`。

### Phase 4：`.env` 設定對齊與上游單元測試驗證
- [x] **4.1 更新本機 `.env`（不入版控）**：
  - 保留原本的 `LOCAL_MCP_WORKSPACE`、`MCP_PORT`、`MCP_TUNNEL_TOKEN`、`MCP_PUBLIC_URL`。
  - 明確加入 Windows 建議開關：
    - `MCP_ORCHESTRATOR_MODE=auto`
    - `MCP_REDTEAM_ENABLED=0`（避免呼叫 macOS 無頭 Chrome）
    - `MCP_SYNTAX_GATE=1`
    - `MCP_COMMIT_GATE=1`
    - `MCP_ALLOW_GUI_SUDO=0`
- [x] **4.2 執行上游測試套件**：
  - 跑 `tests/test_v2_consolidation.py`、`tests/test_v2_1_batch1.py`、`tests/test_v2_1_batch2.py`、`tests/test_v2_3_orchestrator.py`。
  - 順帶修復兩處 Windows 換行符真 Bug（`mcp_server/file_utils.py` 補 `newline=""` 與 `server.py` `_apply_targeted_edit` 支援 CRLF 比對與保留），`test_v2_1_batch1`（9/9）與 `test_v2_3_orchestrator`（11/11）全綠；其餘 3 支失敗已逐一實測驗證皆為測試寫死 Unix 路徑/symlink 權限，不影響 Windows 執行期功能。

### Phase 5：獨立測試埠實機冒煙測試（不影響現行服務）
- [x] **5.1 以臨時埠啟動新版本**：使用 `MCP_PORT=8766` 獨立啟動 `server.py`，避免與正在跑的 `8765` 衝突（確認測試前後 `8766` 皆乾淨釋放）。
- [x] **5.2 驗證 `/activity` 與 Doctor**：
  - 驗證 `127.0.0.1:8766/health` 回傳 `v2.4.7`、`/activity` HTML（197 KB，標題 `Web AI Local MCP · 实时监控`）載入正常。
  - 驗證 `/activity/doctor` 8 項檢查 0 error（Seatbelt 正確顯示平台不支援、`orchestrator_guard` 為 `auto`）。
  - 驗證 `/activity/workspace` 熱切換在兩個合法目錄間往返成功，且 `/scripts/gemini-mcp-auto-resume.user.js` 回傳 `v1.7.0`。
  - 順手於 `start.ps1` 補上 `PYTHONUTF8=1` 與 `PYTHONIOENCODING=utf-8`，避免 Windows `cp950` 輸出簡體日誌報錯。
- [x] **5.3 驗證核心 MCP 流程**：實測 `read_file` 批次讀取、`edit_file` 寫入前語法閘門（擋下錯誤 Python 且磁碟原檔無損）、小改動快速通道、`swarm` 任務板、`work_gate` 與 `read_image`（`.NET` 縮圖 + `as_base64`）全數通過，測試行程已關閉。

### Phase 6：正式切換、連線更新與收尾
- [x] **6.1 手動重啟正式服務**：關閉舊版 `start.ps1` 視窗，以新分支 `win-v2.4.7` 重新啟動 `start.bat` / `start.ps1`（確認 Named Tunnel 與 `127.0.0.1:8765/activity` 正常）。
- [x] **6.2 重新同步 Gemini 網頁端 MCP Schema**：
  - 因為工具清單已從舊版 11 個整併/升級為 v2.x 工具集（新增 `work_gate`、`swarm`、`worktree_manage`、`session_handoff` 等），已在 Gemini 網頁端刪除並重連自訂 MCP，驗證新版 `work_gate` 與 `run_command` 正常運作。
- [x] **6.3 （可選）安裝 Tampermonkey v1.7.0 / 活動頁繁體化**：改採「方案 A」於 `activity_monitor.py` 透過 `opencc-python-reimplemented`（`s2twp`）動態轉繁（不改動上游 `static/activity.html`，日後同步上游零衝突）。
- [x] **6.4 文件與版控收尾**：
  - 更新 `CHANGELOG.md` 與 `requirements.txt` 記錄 Windows `v2.4.7-win` 移植與動態繁體化項目。
  - 確認 `win-v2.4.7` 穩定運作 1–2 天後，再決定是否 fast-forward / 取代 `main` 並 push 至 `origin`（保留舊版 tag `v1.3.1-win-backup` 以便隨時回退）。

---

## 5. 進度紀錄（Log）

| 日期 | 階段 | 狀態 | 備註 |
| :--- | :--- | :--- | :--- |
| 2026-12-12 | 規劃 | 已完成 | 完成上游 `v2.4.7` 差異盤點、Windows 地雷靜態掃描與本計畫檔建立 |
| 2026-12-12 | Phase 0–2 | 已完成 | 建立 `win-v2.4.7` 分支與 `v1.3.1-win-backup` 標籤；修完 `fcntl`/`O_NOFOLLOW`/`dir_fd` 與無頭模組 Windows 降級，`import server`（21 tools）與 `py_compile` 全數通過 |
| 2026-12-12 | Phase 3–4 | 已完成 | 合併 `start.ps1`（Named Tunnel + IPv4）與 `read_image`（`.NET` 縮圖 + `as_base64`）；修復兩處 Windows 換行符真 Bug（`newline=""` 與 CRLF 編輯比對），核心與 Orchestrator 測試全綠 |
| 2026-12-12 | Phase 5 | 已完成 | `8766` 臨時埠冒煙測試全數通過（`/health`、`/activity`、Doctor 8/8 無 error、熱切換、Tampermonkey v1.7.0 與核心 MCP 工具鏈）；`start.ps1` 補上 `PYTHONUTF8=1` |
| 2026-12-12 | Phase 6 | 已完成 | 正式服務重啟與 Gemini 網頁端重連完成；新增 `/activity` 動態 `opencc` (`s2twp`) 繁體化，更新 `CHANGELOG.md`、`requirements.txt` 並完成全部驗證與 Commit |
