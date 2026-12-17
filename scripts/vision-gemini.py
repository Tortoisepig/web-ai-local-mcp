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
import http.client
import json
import mimetypes
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACK_MODELS = ("gemini-3.1-flash-lite",)
DEFAULT_TIMEOUT = 90
MIN_ATTEMPT_TIMEOUT = 5.0
PRIMARY_ATTEMPT_TIMEOUT = 35.0
FALLBACK_ATTEMPT_TIMEOUT = 50.0
PRIMARY_RETRY_DELAYS = (1.5, 3.0)
FALLBACK_RETRY_DELAYS = (1.5,)
RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}
_DAILY_QUOTA_MARKERS = ("perday", "per day", "per_day", "requestsperday", "limit: 0", "daily quota")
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


def _emit(ok: bool, *, text: str = "", error: str = "", **meta: Any) -> int:
    payload: dict[str, Any] = {"ok": ok}
    if ok:
        payload["text"] = text
    else:
        payload["error"] = error
    payload.update(meta)
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if ok else 1


def _resolve_model_chain(primary: str, raw_fallbacks: str | None) -> list[str]:
    """Build deduplicated [primary, *fallbacks] model chain."""
    chain = [primary]
    if raw_fallbacks is None:
        candidates = list(DEFAULT_FALLBACK_MODELS)
    else:
        cleaned = raw_fallbacks.strip()
        if not cleaned or cleaned.lower() in {"none", "off", "disabled", "-"}:
            candidates = []
        else:
            candidates = [item.strip() for item in cleaned.split(",") if item.strip()]
    for m in candidates:
        if not _MODEL_ID_RE.match(m):
            raise ValueError(f"無效的備援模型名稱：{m!r}")
        if m not in chain:
            chain.append(m)
    return chain


class _VisionAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        retryable_same_model: bool = False,
        allow_fallback: bool = False,
        is_timeout: bool = False,
    ) -> None:
        super().__init__(message)
        self.retryable_same_model = retryable_same_model
        self.allow_fallback = allow_fallback
        self.is_timeout = is_timeout


def _summarize_http_error(code: int, body: str) -> str:
    try:
        parsed = json.loads(body)
        err = parsed.get("error") if isinstance(parsed, dict) else None
        if isinstance(err, dict):
            status = str(err.get("status") or "").strip()
            msg = str(err.get("message") or "").strip()
            if msg:
                tag = f" ({status})" if status else ""
                return f"Gemini API HTTP {code}{tag}: {msg[:300]}"
    except json.JSONDecodeError:
        pass
    compact = " ".join(body.split())[:300]
    return f"Gemini API HTTP {code}: {compact}"


def _is_daily_quota_error(body: str) -> bool:
    lower = body.lower()
    return any(marker in lower for marker in _DAILY_QUOTA_MARKERS)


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
    timeout: float,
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
            raw_body = resp.read().decode("utf-8")
        data = json.loads(raw_body)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:1000]
        summary = _summarize_http_error(exc.code, body)
        if exc.code == 429:
            is_daily = _is_daily_quota_error(body)
            raise _VisionAPIError(
                summary,
                retryable_same_model=not is_daily,
                allow_fallback=True,
            ) from exc
        if exc.code in RETRYABLE_HTTP_CODES:
            raise _VisionAPIError(
                summary,
                retryable_same_model=True,
                allow_fallback=True,
            ) from exc
        if exc.code == 404:
            raise _VisionAPIError(
                summary,
                retryable_same_model=False,
                allow_fallback=True,
            ) from exc
        raise _VisionAPIError(
            summary,
            retryable_same_model=False,
            allow_fallback=False,
        ) from exc
    except TimeoutError as exc:
        raise _VisionAPIError(
            f"Gemini API 連線逾時（{timeout:.0f}s）",
            retryable_same_model=False,
            allow_fallback=True,
            is_timeout=True,
        ) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise _VisionAPIError(
                f"Gemini API 連線逾時（{timeout:.0f}s）",
                retryable_same_model=False,
                allow_fallback=True,
                is_timeout=True,
            ) from exc
        raise _VisionAPIError(
            f"Gemini API 連線失敗：{exc.reason}",
            retryable_same_model=True,
            allow_fallback=True,
        ) from exc
    except (http.client.HTTPException, ConnectionError) as exc:
        raise _VisionAPIError(
            f"Gemini API 傳輸中斷：{exc}",
            retryable_same_model=True,
            allow_fallback=True,
        ) from exc
    except json.JSONDecodeError as exc:
        raise _VisionAPIError(
            f"Gemini API 回應 JSON 解析失敗：{exc}",
            retryable_same_model=True,
            allow_fallback=True,
        ) from exc

    candidates = data.get("candidates") or []
    if not candidates:
        block = data.get("promptFeedback") or data
        raise _VisionAPIError(
            f"Gemini API 未回傳候選結果：{str(block)[:300]}",
            retryable_same_model=False,
            allow_fallback=False,
        )

    parts = (candidates[0].get("content") or {}).get("parts") or []
    texts = [
        str(p.get("text") or "")
        for p in parts
        if isinstance(p, dict) and p.get("text") and not p.get("thought")
    ]
    result = "\n".join(t.strip() for t in texts if t.strip()).strip()
    if not result:
        raise _VisionAPIError(
            "Gemini API 回傳內容為空。",
            retryable_same_model=False,
            allow_fallback=False,
        )
    return result


def _call_gemini_vision_with_fallback(
    *,
    api_key: str,
    models: list[str],
    image_bytes: bytes,
    mime_type: str,
    prompt: str,
    total_timeout: int,
    sleep_fn: Any = time.sleep,
    monotonic_fn: Any = time.monotonic,
) -> tuple[str, str, int, list[str]]:
    deadline = monotonic_fn() + float(total_timeout)
    failures: list[str] = []
    total_attempts = 0

    for idx, model in enumerate(models):
        is_primary = idx == 0
        has_next_model = idx < len(models) - 1
        retry_delays = PRIMARY_RETRY_DELAYS if is_primary else FALLBACK_RETRY_DELAYS
        attempt_cap = (
            (PRIMARY_ATTEMPT_TIMEOUT if has_next_model else float(total_timeout))
            if is_primary
            else FALLBACK_ATTEMPT_TIMEOUT
        )

        for retry_idx in range(len(retry_delays) + 1):
            remaining = deadline - monotonic_fn()
            if remaining < MIN_ATTEMPT_TIMEOUT:
                failures.append(f"{model}: 總逾時預算已耗盡")
                break

            req_timeout = max(MIN_ATTEMPT_TIMEOUT, min(attempt_cap, remaining))
            total_attempts += 1
            try:
                text = _call_gemini_vision(
                    api_key=api_key,
                    model=model,
                    image_bytes=image_bytes,
                    mime_type=mime_type,
                    prompt=prompt,
                    timeout=req_timeout,
                )
                return text, model, total_attempts, failures
            except _VisionAPIError as exc:
                failures.append(f"{model}#{retry_idx + 1}: {exc}")
                if not exc.allow_fallback:
                    raise RuntimeError(str(exc)) from exc
                can_retry_here = (
                    retry_idx < len(retry_delays)
                    and exc.retryable_same_model
                    and not (exc.is_timeout and has_next_model)
                )
                if can_retry_here:
                    delay = retry_delays[retry_idx]
                    if deadline - monotonic_fn() <= delay + MIN_ATTEMPT_TIMEOUT:
                        break
                    sleep_fn(delay)
                    continue
                break

    raise RuntimeError(" | ".join(failures)[:1500] or "Gemini API 全部嘗試皆失敗。")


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
    parser.add_argument(
        "--fallback-models",
        default=None,
        help=(
            "Comma-separated fallback Gemini model IDs "
            f"(default env LOCAL_MCP_VISION_FALLBACK_MODELS or {','.join(DEFAULT_FALLBACK_MODELS)}; 'none' to disable)"
        ),
    )
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Total HTTP timeout budget in seconds")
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

    raw_fallbacks = (
        args.fallback_models
        if args.fallback_models is not None
        else os.environ.get("LOCAL_MCP_VISION_FALLBACK_MODELS")
    )
    try:
        models = _resolve_model_chain(model, raw_fallbacks)
    except ValueError as exc:
        return _emit(False, error=str(exc))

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
        answer, used_model, attempts, _ = _call_gemini_vision_with_fallback(
            api_key=api_key,
            models=models,
            image_bytes=img_bytes,
            mime_type=mime_type,
            prompt=prompt,
            total_timeout=timeout,
        )
    except Exception as exc:
        return _emit(False, error=str(exc)[:1500])

    fallback_used = used_model != model
    if fallback_used:
        answer = f"{answer}\n\n（註：主模型 {model} 暫時無法使用，已自動改由備援模型 {used_model} 完成）"
    return _emit(True, text=answer, model=used_model, attempts=attempts, fallback_used=fallback_used)


if __name__ == "__main__":
    raise SystemExit(main())
