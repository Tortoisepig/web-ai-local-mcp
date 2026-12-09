# `read_image` 工具實作與 AE Bridge 串接筆記

本文件記錄在 `web-ai-local-mcp` 新增 `read_image` 工具，以及搭配 After Effects File IPC Bridge 進行畫面檢視時所遇到的技術細節、相容性陷阱與平台限制。

---

## 1. `read_image` 實作設計與無外部依賴縮圖

### 1.1 MCP Python SDK 2.x 匯入路徑變更
- 本專案 `.venv` 使用 MCP SDK 2.x，舊版教學常見的 `from mcp.server.fastmcp import Image` 會觸發 `ModuleNotFoundError`。
- 正確匯入方式為：
  ```python
  from mcp.server.mcpserver import Image
  ```
- 工具回傳 `Image(data=..., format="png" | "jpeg" | ...)` 即可輸出標準 MCP `ImageContent`。

### 1.2 Windows 零相依圖片縮放（`.NET System.Drawing`）
- 預設 `.venv` 未安裝 `Pillow`，若只為了縮圖新增二進位套件會增加跨平台安裝成本。
- `_resize_image_windows(src, max_width, quality)` 改用 Windows 內建 PowerShell 呼叫 `.NET System.Drawing`：
  - 支援 `.png`、`.jpg`、`.jpeg`、`.webp`、`.gif`、`.bmp`，單檔上限 `25 MB`。
  - 當檔案超過 `512 KB` 或為 `.bmp` 且 `max_width > 0` 時，自動等比縮小至 `max_width`（預設 `1280`）並以高品質雙三次插值（`HighQualityBicubic`）轉存為 JPEG（預設品質 `85`），大幅降低傳輸體積與隧道延遲。

---

## 2. 新增 MCP 工具後的生效流程

修改 `server.py` 新增或調整工具 schema 後，只重啟本機 server 還不夠讓網頁端 AI 看到新工具：
1. 重啟本機 `start.bat`（或 `start.ps1` / `start.sh`）。
2. 在 Gemini 的 MCP 設定中**先取消連結，再重新連結**，強制客戶端重新拉取 `tools/list` schema。

---

## 3. 已知平台限制：Gemini 外部自訂 MCP 過濾 `ImageContent`

- **實測結果（2026-12-09）**：
  - 本機單元測試驗證 `read_image()` 回傳的 `Image` 物件完全正常（`image/png`、有效 base64 payload）。
  - 但透過 Gemini 網頁端自訂 MCP 連接器呼叫 `read_image` 時，Gemini 平台端目前會將外部 MCP 工具回傳的 `ImageContent` 二進位內容過濾，模型實際收到的工具結果為空物件 `{}`。
- **實測解法：`as_base64=True` 純文字回傳 + 沙盒解碼（已驗證可行）**：
  - `read_image` 支援 `as_base64=True`（以及選用 `offset` / `chunk_size` 分段參數），會先強制經由 `.NET System.Drawing` 縮圖與 JPEG 壓縮，再回傳含 `base64`、`bytes`、`sha256`、`base64_length`、`has_more` 的純文字 JSON。
  - 實測在 AE 1080p 畫面以 `max_width=360, quality=40` 壓縮後僅約 `8 KB`（`10,724` 字元 Base64），可直接單次透過純文字工具回傳、在沙盒內以 Python 解碼並校驗 `sha256` 後視覺檢視，構圖、配色、對齊與標題文字皆清晰可辨。
  - 若需要更高解析度檢視細節，可調高 `max_width=640, quality=45`（約 `19 KB`）或搭配 `offset` / `chunk_size` 分段傳輸。
  - 若搭配 After Effects `comp.saveFrameToPng()` 匯出，記得該 API 為非同步落盤（約需 0.5–2 秒），不可在呼叫當下立即讀取。
