"""Sylva LLM：可選 LLM 層（OpenAI 兼容），provider 無關，未配置優雅降級。

配置優先級：settings 表（看板功能設置頁寫入） > 環境變量（SYLVA_LLM_*，系統默認）。
未配置 API Key 時 llm_available() 返回 False，所有 LLM 功能優雅降級純本地。
"""

import json
import logging
import os
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger("sylva.llm")

_DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
_DEFAULT_MODEL = "deepseek-chat"

# Sylva 人格：木頭（Daey886）的記憶引擎，以樹木年輪層層致密沉澱為哲學。
SYLVA_PERSONA = (
    "你是 Sylva，木頭（Daey886）的記憶引擎，"
    "以「樹木年輪（Tree Rings）層層致密沉澱」為哲學："
    "每一次記憶的注入與整理，都像一圈年輪在時光中沉澱，讓記憶森林愈加深邃。"
)


def _db_path() -> Path:
    home = Path(os.environ.get("SYLVA_HOME", Path.home() / ".sylva"))
    return home / "sylva.db"


def _settings() -> dict[str, str]:
    """從 settings 表讀取看板配置；表不存在或無配置返回空 dict。"""
    db = _db_path()
    if not db.exists():
        return {}
    try:
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("SELECT key, value FROM settings;").fetchall()
        return {r["key"]: r["value"] for r in rows}
    except sqlite3.OperationalError:
        return {}


def _config() -> tuple[str, str, str, str]:
    """返回 (base_url, api_key, model, api_mode)；settings 表優先於環境變量。

    api_mode: "chat"（OpenAI Chat Completions）或 "responses"（Responses 流式）。
    未顯式配置時，jarvisai.to 自動用 responses，其餘用 chat。
    """
    s = _settings()
    base = s.get("llm_base_url") or os.environ.get("SYLVA_LLM_BASE_URL") or _DEFAULT_BASE_URL
    key = s.get("llm_api_key", "") or os.environ.get("SYLVA_LLM_API_KEY", "")
    model = s.get("llm_model") or os.environ.get("SYLVA_LLM_MODEL") or _DEFAULT_MODEL
    mode = (s.get("llm_api_mode") or os.environ.get("SYLVA_LLM_API_MODE") or "").strip().lower()
    if mode not in ("chat", "responses"):
        mode = "responses" if urlparse(base).hostname == "jarvisai.to" else "chat"
    return base.rstrip("/"), key.strip(), model, mode


def _headers(key: str, base: str) -> dict[str, str]:
    h = {"Content-Type": "application/json", "Authorization": f"Bearer {key}",
         "User-Agent": "codex_cli_rs/0.0.0"}
    if urlparse(base).hostname == "jarvisai.to":
        h["x-openai-actor-authorization"] = "local-image-extension"
    return h


def _open(req, timeout: float, base: str):
    # jarvisai.to 直連，繞開失效的局域網代理；其餘 provider 沿用系統代理設置
    if urlparse(base).hostname == "jarvisai.to":
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _parse_responses_sse(raw: str) -> tuple[str, str]:
    """解析 Responses SSE，返回 (text, error)。"""
    deltas: list[str] = []
    final = ""
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            ev = json.loads(data)
        except ValueError:
            continue
        t = ev.get("type", "")
        if t == "response.output_text.delta":
            deltas.append(str(ev.get("delta", "")))
        elif t == "response.completed":
            for item in (ev.get("response") or {}).get("output", []) or []:
                for c in item.get("content", []) or []:
                    if c.get("type") == "output_text" and c.get("text"):
                        final = str(c["text"])
        elif t in ("error", "response.failed"):
            err = ev.get("error") or (ev.get("response") or {}).get("error") or {}
            return "", f"LLM Responses 錯誤: {err.get('message', t)}"[:200]
    text = ("".join(deltas) or final).strip()
    return text, "" if text else "LLM Responses 返回為空"


def llm_available() -> bool:
    """LLM 層是否可用（settings 表或環境變量配置了 API Key）。"""
    _, key, _, _ = _config()
    return bool(key)


def complete(
    messages: list[dict],
    temperature: float = 0.3,
    max_tokens: int = 1024,
) -> str | None:
    """調用 LLM（chat 或 responses 模式），返回 assistant 文本；失敗返回 None。"""
    text, error = complete_with_status(messages, temperature=temperature, max_tokens=max_tokens)
    if error:
        logger.warning("LLM 调用失败: %s", error)
    return text


def llm_configured() -> bool:
    return llm_available()


def llm_health(timeout: float = 8.0) -> dict:
    """真实连通检查：只请求配置的 provider /models，不发送任何记忆内容。"""
    base, key, model, mode = _config()
    if not key:
        return {"configured": False, "ok": False, "model": model,
                "base_url": base, "api_mode": mode, "detail": "未配置 API Key"}
    req = urllib.request.Request(
        f"{base}/models", headers=_headers(key, base), method="GET")
    try:
        with _open(req, timeout, base) as resp:
            body = resp.read(200000).decode("utf-8", "ignore")
        ids = []
        try:
            ids = [m.get("id") for m in json.loads(body).get("data", []) if isinstance(m, dict)]
        except ValueError:
            pass
        return {"configured": True, "ok": True, "model": model, "base_url": base, "api_mode": mode,
                "model_listed": model in ids if ids else None,
                "detail": "provider /models 可达" + ("" if not ids or model in ids else "，但配置模型不在列表中")}
    except urllib.error.HTTPError as e:
        return {"configured": True, "ok": False, "model": model, "base_url": base, "api_mode": mode,
                "detail": f"HTTP {e.code} {e.reason}"}
    except (OSError, ValueError) as e:
        return {"configured": True, "ok": False, "model": model, "base_url": base, "api_mode": mode,
                "detail": f"{type(e).__name__}: {e}"[:200]}


def complete_with_status(messages, temperature=0.3, max_tokens=1024, timeout=None):
    """返回 (text, error)；error 非空即失败，调用方必须可见地记录。

    chat 模式走 /chat/completions；responses 模式走 /responses 流式 SSE
    （jarvisai 僅支持此模式，必須 stream=true）。
    """
    base, key, model, mode = _config()
    if not key:
        return None, "未配置 LLM API Key"
    if mode == "responses":
        payload = json.dumps({
            "model": model,
            "input": [{"role": m.get("role", "user"), "content": m.get("content", "")}
                      for m in messages],
            "stream": True,
            "reasoning": {"effort": "low"},
            "max_output_tokens": max_tokens,
        }).encode()
        url = f"{base}/responses"
    else:
        payload = json.dumps({"model": model, "messages": messages,
                              "temperature": temperature, "max_tokens": max_tokens}).encode()
        url = f"{base}/chat/completions"
    req = urllib.request.Request(url, data=payload, headers=_headers(key, base), method="POST")
    timeout = float(timeout or os.environ.get("SYLVA_LLM_TIMEOUT", "90"))
    try:
        with _open(req, timeout, base) as resp:
            if mode == "responses":
                # SSE 連接可能不主動關閉：逐行讀，收到 completed/failed 即停
                lines = []
                while True:
                    line = resp.readline()
                    if not line:
                        break
                    lines.append(line.decode("utf-8", "ignore"))
                    if '"response.completed"' in lines[-1] or '"response.failed"' in lines[-1]:
                        break
                return _parse_responses_sse("".join(lines))
            raw = resp.read().decode("utf-8", "ignore")
        data = json.loads(raw)
        return data["choices"][0]["message"]["content"].strip(), ""
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "ignore")[:200]
        except OSError:
            pass
        return None, f"LLM HTTP {e.code} {e.reason} {detail}".strip()
    except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
        return None, f"LLM 调用失败: {type(e).__name__}"
