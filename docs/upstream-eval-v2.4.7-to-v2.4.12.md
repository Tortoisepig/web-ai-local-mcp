# 上游版本比對與升級評估紀錄（`win-v2.4.7` → `v2.4.12`）

> **評估日期**：2026-12-14  
> **本機 Fork 基準**：分支 `win-v2.4.7`（commit `1342469`，原分岔基準 `v2.4.7` = `119734d`）  
> **比對上游版本**：`upstream/main` = `v2.4.12`（commit `9db21ba`，上游歷史重寫後之 `v2.4.7` = `824a4eb`）  
> **最終決策**：**暫不升級**，維持穩定運行 `win-v2.4.7`；待日後有「多視窗平行開發不同專案」需求，或累積更多對 Windows 有感的功能／修復後再一次跳版。

---

## 1. 背景與評估結論

本機 Windows Fork（`win-v2.4.7`）主要使用以下能力：
- 核心檔案與指令 MCP 工具、`work_gate` 自動監工護欄、`swarm` 任務板
- `/activity` 繁體化監控面板
- Named Cloudflare Tunnel（`start.ps1`）與 `read_image`（Windows `.NET` 縮圖＋分段 Base64）
- 選用的 Tampermonkey 自動續接腳本（`scripts/gemini-mcp-auto-resume.user.js`）

而上游的 **macOS 無頭 Chrome 多帳號調度**（`headless_resume.py`）、**AI 紅隊自動審查**（`MCP_REDTEAM_ENABLED=0`）與 **CLI 委派腳本**（`scripts/delegate-to-gemini.py`）於 Windows 環境皆處於停用或未使用狀態。

經過逐版檢查 `v2.4.8`～`v2.4.12` 的程式碼與變更紀錄後，**前 4 個版本（`v2.4.8`～`v2.4.11`）對 Windows 現行流程幾乎無影響；唯一有實質關聯的只有 `v2.4.12`**。考量目前採單一視窗專心處理單一專案即可滿足需求，且 `v2.4.12` 剛大幅重寫了約 2,000 行 Shell 解析器，**現階段不急於升級**。

---

## 2. 逐版差異盤點（`v2.4.8` → `v2.4.12`）

| 版本 | 上游 Commit | 變更摘要 | 對 Windows Fork 的影響 |
| :--- | :--- | :--- | :--- |
| **v2.4.8** | `31110a2` | 釐清 AI Studio 遇「權限遭拒」主因為常駐無頭 Chrome 取權杖回傳 401，改為關閉該帳號無頭瀏覽器重開並同帳號重試一次。 | **無影響**。Windows 已停用無頭 Chrome 調度。 |
| **v2.4.9** | `715b338` | 將 AI Studio 無頭複審的 Google 搜尋（`MCP_AISTUDIO_GROUNDING`）預設改回開啟（`1`）。 | **無影響**。僅在無頭 AI Studio 複審生效。 |
| **v2.4.10** | `690205b` | 無頭 Chrome 關閉前改先送 `Browser.close` 等候正常結束再強制關閉，且預設不再從外部設定檔複製 Google 登入 Cookie（`MCP_SYNC_EXTERNAL_COOKIES=0`）。 | **無影響**。僅影響無頭 Chrome 生命週期管理。 |
| **v2.4.11** | `c091a93` | `scripts/delegate-to-gemini.py` 改以獨立背景行程執行（`start_new_session=True`）與 `0600`/`0700` 持久化帳本紀錄，新增 `--status` / `--resume` / `--list-runs`。 | **無影響**。Windows 未使用該 CLI 委派腳本（且新功能含 POSIX 專屬行程與權限呼叫）。 |
| **v2.4.12** | `9db21ba` | ① **多視窗按專案根目錄隔離 `work_gate` 與背景任務心跳**<br>② **重寫 POSIX Shell 解析器加固 `git commit` 門禁與測試偵測**<br>③ **油猴腳本升至 `v1.7.1`（防誤切模型）** | **唯一相關版本**（詳見第 3 節分析）。 |

---

## 3. `v2.4.12` 三項改動深入評估

1. **多視窗「按專案隔離」門禁與背景任務心跳**（`server.py`、`orchestrator/guard.py`、`mcp_server/work_gate_tool.py`）
   - **解決的問題**：在 `stateless_http=True` 模式下，無 `mcp-session-id` 的網頁端視窗預設會落入共用 key（如 `client:...` 或 `default`）。若同時開啟兩個 Gemini 視窗操作不同專案，彼此的已讀清單、修改計數、測試通過狀態與背景任務心跳會互相汙染。
   - **上游改法**：新增 `_resolve_project_scope` 往上搜尋 `.git` / `.hg` / `.svn` 與建置檔（`package.json`、`pyproject.toml` 等）判定專案根目錄，讓各專案擁有獨立門禁狀態。
   - **評估**：若只開單一視窗處理單一專案，幾乎無感；僅在「多視窗同時開發不同專案」時才成為剛需。

2. **重寫 POSIX Shell 解析器加固門禁與測試偵測**（`orchestrator/guard.py` 單檔新增約 1,990 行）
   - **解決的問題**：防範複雜語法（巢狀子 shell、`$(...)`、here-doc、`cd` / `git -C` / `env` / `sudo` / `xargs` / `find -exec` 包裝、`sh`/`bash`/`zsh`/`ksh` `-c`）繞過 `git commit` 門禁或誤判測試指令。
   - **評估**：針對 POSIX Shell 語法強化，對 Windows PowerShell 無額外補強；且剛重寫完近 2,000 行解析器，觀察一陣子確認無短期回歸修補再吸收較穩妥。

3. **Tampermonkey 油猴腳本 `v1.7.0` → `v1.7.1`**（`scripts/gemini-mcp-auto-resume.user.js`）
   - **改進內容**：新增 `getCleanMenuLines` 優先精準比對模型選單第一行標題，並於比對正則補上 `4.0` 與 `gemini`，防止自動續接腳本中途誤切換 Gemini 網頁端模型。
   - **評估**：該檔案完全獨立，若有需要可直接單獨採用新版 `.user.js` 匯入瀏覽器，**不需為此升級整個 MCP 伺服器**。

---

## 4. Windows 相容性靜態檢查結果

比對 `824a4eb..v2.4.12` 的上游變更，已確認以下相容性現況：
- **未引入新的伺服器啟動崩潰點**：`server.py`、`orchestrator/` 與 `mcp_server/` 並未新增 `fcntl`、`os.O_NOFOLLOW`、`dir_fd`、`os.killpg` 或 `signal.SIGKILL` 等 Windows 致命呼叫。（唯一新增的 `start_new_session=True` 與 `os.chmod(..., 0o600/0o700)` 位於未使用的 `scripts/delegate-to-gemini.py`。）
- **專案根目錄解析可在 Windows 正常終止**：`server.py` 的 `_resolve_project_scope` 使用 `Path.resolve()` 與 `cur == cur.parent` 向上迭代，在 Windows 磁碟路徑（如 `H:\...`）能安全抵達磁碟根目錄後停止。
- **既有 Windows 修補需保留**：`v2.4.12` 的 `orchestrator/guard.py` `_segment_is_test_runner` 仍未處理 Windows 可執行檔副檔名，未來升級時必須保留我們在 `1342469` 補上的 `.exe` / `.cmd` / `.bat` 剝離邏輯。

---

## 5. 重要 Git 注意事項與未來升級實操手冊

### ⚠️ 上游已重寫 Git 歷史（嚴禁直接 `git merge`）
- 上游在 `v2.4.7` 之後曾執行過 Git 歷史重寫（清理早期紀錄中的內部模型與工具代號），因此本機原本分岔自 `v2.4.7`（`119734d`）的歷史，與目前 `upstream/main`（`9db21ba`）**已無共同祖先**（`git merge-base v2.4.7 v2.4.12` 為空）。
- **禁止操作**：日後升級**嚴禁**在 `win-v2.4.7` 上直接執行 `git merge upstream/main`，否則會因無共同歷史（unrelated histories）失敗或產生大量假衝突。

### ✅ 建議的標準升級流程（日後要升版時使用）
由於我們所有 Windows 移植與客製化均已收斂在單一 commit `1342469` 中，日後升級可直接採「新分支 + `cherry-pick`」：

1. 先從最新上游建立新分支：
   ```powershell
   git fetch upstream --tags
   git checkout -b win-v2.4.x upstream/main
   ```
2. 將 Windows 移植 commit 移植過去：
   ```powershell
   git cherry-pick 1342469
   ```
3. **預期衝突盤點**（以 `v2.4.12` 實測比對結果為準）：
   - **零衝突檔案**（上游完全未改動，直接套用）：
     - `start.ps1`、`activity_monitor.py`、`interactive_handoff.py`、`hooks_engine.py`、`mcp_server/file_utils.py`、`requirements.txt`、`web_capture.py`、`docs/*`
   - **僅有輕微衝突的檔案**（人工保留 Windows 分支即可）：
     - `server.py`（`read_image` 縮圖與分段附近）
     - `orchestrator/guard.py`（`_segment_is_test_runner` 內的 `.exe`/`.cmd`/`.bat` 4 行判斷）
     - `headless_resume.py`、`local_subagent.py`、`orchestrator/redteam.py`（Windows 安全降級提示）
     - `CHANGELOG.md`
4. 解決衝突並跑過單元測試與測試埠冒煙驗證後，再切換正式服務。

---

## 6. 觸發重新評估／升級的條件

符合以下任一條件時，再重新啟動升級作業：
1. **開始頻繁同時開啟多個 Gemini 視窗平行處理不同專案**（需要 `v2.4.12` 的按專案隔離門禁與心跳）。
2. **上游釋出與核心工具、`/activity` 或 Windows 相容性直接相關的重大功能或 Bug 修復**。
3. **僅遇到網頁端自動續接誤切模型問題**：不需升級伺服器，直接單獨提取上游 `v2.4.12` 的 `scripts/gemini-mcp-auto-resume.user.js`（v1.7.1）更新 Tampermonkey 即可。
