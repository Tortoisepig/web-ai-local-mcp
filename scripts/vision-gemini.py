#!/usr/bin/env python3
"""Zero-dependency Gemini REST API vision bridge for `LOCAL_MCP_VISION_CMD`.

Invoked by `server.py` (`read_image(path, question=...)`) with `shell=False` and
`.env.secrets` automatically injected into the subprocess environment.

Outputs strict JSON on stdout:
  {"ok": true, "text": "..."}   (exit 0)
  {"ok": false, "error": "..."} (exit 1)
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_TIMEOUT = 90
MAX_IMAGE_BYTES = 18 * 1024 * 1024  # stay safely under Gemini inlineData 20 MB limit
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,80}$")

_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}

_DEFAULT_PROMPT = (
    "請客觀描述這張圖片中的主要內容、介面配置、文字內容與元素對齊，"
    "以及是否存在重疊、遮擋、截斷或對比度問題。"
)

_SYSTEM_INSTRUCTION = (
    "你是一個客觀、精準的視覺核驗代理。請使用台灣繁體中文回答（除非提問明確要求其他語言），"
    "忠實回報圖片中實際可見的文字、數值、座標相對位置與版面細節；看不清楚就明說看不清楚，絕不臆測或捏造。"
)


def _emit(ok: bool, *, text: str = "", error: str = "") -> int:
    payload: dict[str, Any] = {"ok": ok}
    if ok:
        payload["text"] = text
    else:
        payload["error"] = error
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if ok else 1


def _resolve_api_key() -> str:
    for env_name in ("GEMINI_API_KEY", "GOOGLE_AI_STUDIO_API_KEY", "GOOGLE_API_KEY"):
        val = os.environ.get(env_name, "").strip()
        if val:
            return val

    key_file_candidates = [
        os.environ.get("LOCAL_MCP_AI_STUDIO_KEY_FILE", "").strip(),
        os.environ.get("AI_STUDIO_API_KEY_FILE", "").strip(),
        str(Path.home() / ".gemini-local-mcp" / "aistudio_api_key.txt"),
    ]
    for raw in key_file_candidates:
        if not raw:
            continue
        p = Path(os.path.expanduser(raw))
        if p.is_symlink() or not p.is_file():
            continue
        try:
            for line in p.read_text(encoding="utf-8").splitlines():
                cleaned = line.strip()
                if cleaned and not cleaned.startswith("#"):
                    return cleaned
        except OSError:
            continue
    return ""


def _guess_mime(path: Path) -> str:
    mime = _MIME_BY_SUFFIX.get(path.suffix.lower())
    if mime:
        return mime
    guessed, _ = mimetypes.guess_type(str(path))
    if guessed and guessed.startswith("image/"):
        return guessed
    return "image/jpeg"


def _call_gemini_vision(
    *,
    api_key: str,
    model: str,
    image_bytes: bytes,
    mime_type: str,
    prompt: str,
    timeout: int,
) -> str:
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "systemInstruction": {
            "parts": [{"text": _SYSTEM_INSTRUCTION}],
        },
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "inlineData": {
                            "mimeType": mime_type,
                            "data": base64.b64encode(image_bytes).decode("ascii"),
                        }
                    },
                    {"text": prompt},
                ],
            }
        ],
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"Gemini API HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Gemini API 連線失敗：{exc.reason}") from exc

    candidates = data.get("candidates") or []
    if not candidates:
        block = data.get("promptFeedback") or data
        raise RuntimeError(f"Gemini API 未回傳候選結果：{str(block)[:300]}")

    parts = (candidates[0].get("content") or {}).get("parts") or []
    texts = [
        str(p.get("text") or "")
        for p in parts
        if isinstance(p, dict) and p.get("text") and not p.get("thought")
    ]
    result = "\n".join(t.strip() for t in texts if t.strip()).strip()
    if not result:
        raise RuntimeError("Gemini API 回傳內容為空。")
    return result


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Local Gemini REST API vision bridge for web-ai-local-mcp.")
    parser.add_argument("--image", "--attach", dest="image", required=True, help="Path to local image file")
    parser.add_argument("--prompt", default="", help="Visual inspection question")
    parser.add_argument(
        "--model",
        default=os.environ.get("LOCAL_MCP_VISION_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        help=f"Gemini model ID (default: {DEFAULT_MODEL})",
    )
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="HTTP timeout in seconds")
    args = parser.parse_args(argv)

    api_key = _resolve_api_key()
    if not api_key:
        return _emit(
            False,
            error="尚未設定 GEMINI_API_KEY：請在 .env.secrets 填入 GEMINI_API_KEY=...（或建立 ~/.gemini-local-mcp/aistudio_api_key.txt）。",
        )

    model = str(args.model or DEFAULT_MODEL).strip()
    if not _MODEL_ID_RE.match(model):
        return _emit(False, error=f"無效的模型名稱：{model!r}")

    img_path = Path(os.path.expanduser(args.image))
    if not img_path.is_file():
        return _emit(False, error=f"找不到圖片檔案：{img_path}")

    try:
        size = img_path.stat().st_size
        if size <= 0:
            return _emit(False, error=f"圖片檔案為空：{img_path}")
        if size > MAX_IMAGE_BYTES:
            return _emit(False, error=f"圖片體積過大（{size} bytes，上限 18 MB）：{img_path}")
        img_bytes = img_path.read_bytes()
    except OSError as exc:
        return _emit(False, error=f"讀取圖片失敗：{exc}")

    prompt = (args.prompt or "").strip() or _DEFAULT_PROMPT
    timeout = max(10, min(int(args.timeout or DEFAULT_TIMEOUT), 240))
    mime_type = _guess_mime(img_path)

    try:
        answer = _call_gemini_vision(
            api_key=api_key,
            model=model,
            image_bytes=img_bytes,
            mime_type=mime_type,
            prompt=prompt,
            timeout=timeout,
        )
    except Exception as exc:
        return _emit(False, error=str(exc)[:1500])

    return _emit(True, text=answer)


if __name__ == "__main__":
    raise SystemExit(main())
