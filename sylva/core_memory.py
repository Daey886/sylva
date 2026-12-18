"""Hermes 核心记忆文件（MEMORY.md / USER.md）治理：扫描、压缩预览、审核后应用。

原则：预览先进待审核状态，用户确认才应用；应用前自动备份、原子写入；
被移出的长期信息转入 Sylva 待审核队列，不直接生效。本模块不打印记忆正文到日志。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

from sylva.core import SylvaStore, get_connection
from sylva.governance import audit, enqueue_review
from sylva.llm import complete_with_status

FILES = {"MEMORY.md": 2200, "USER.md": 1375}
TARGET_RATIO = 0.75  # 目标约 70%-80% 容量


def memories_dir() -> Path:
    return Path(os.environ.get("HERMES_MEMORIES_DIR", "/root/.hermes/memories"))


def _entries(text: str) -> list[str]:
    # Hermes 核心记忆以 § 分隔条目；无 § 时退回空行分段
    if "§" in text:
        return [b.strip() for b in text.split("§") if b.strip()]
    return [b.strip() for b in text.replace("\r\n", "\n").split("\n\n") if b.strip()]


def scan(base: Path | None = None) -> dict:
    base = base or memories_dir()
    out = {}
    for name, limit in FILES.items():
        p = base / name
        if not p.exists():
            out[name] = {"exists": False, "chars": 0, "limit": limit, "usage": 0,
                         "entries": 0, "mtime": None}
            continue
        text = p.read_text(errors="ignore")
        out[name] = {
            "exists": True, "chars": len(text), "limit": limit,
            "usage": round(len(text) / limit, 4),
            "entries": len(_entries(text)),
            "mtime": p.stat().st_mtime,
            "target_chars": int(limit * TARGET_RATIO),
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
        }
    return {"dir": str(base), "files": out}


def _ensure_table(store: SylvaStore) -> None:
    with get_connection(store.db_path) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS core_memory_previews("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT NOT NULL DEFAULT 'pending',"
            "payload TEXT NOT NULL, backup_path TEXT DEFAULT '',"
            "created_at REAL NOT NULL, reviewed_at REAL)")


_PROMPT = """你是 Hermes 核心记忆整理者。下面是两个核心记忆文件原文。
MEMORY.md 上限 {mem_limit} 字符，目标压缩到约 {mem_target} 字符（70%-80%）。
USER.md 上限 {user_limit} 字符，目标压缩到约 {user_target} 字符（70%-80%）。

规则：
- 保留：长期偏好、身份信息、红线/禁忌、重要项目背景、长期目标。
- 建议移出到 Sylva：过期状态、临时任务、一次性事件、已被新信息取代的内容。
- 合并重复或相近条目，删去冗余措辞，但不得改变事实含义，不得编造新信息。
- 压缩版保持与原文相同的 Markdown 结构风格（条目分隔方式）。

只输出严格 JSON，不要多余文字：
{{"files":{{"MEMORY.md":{{"compressed":"压缩后全文","decisions":[{{"action":"keep|merge|move_to_sylva|delete","summary":"条目概要（不抄全文）","reason":"理由"}}],"risks":["风险提示"]}},
"USER.md":{{"compressed":"压缩后全文","decisions":[],"risks":[]}}}},
"moved":[{{"content":"建议移出并转存 Sylva 的长期信息","ring_type":"fact"}}]}}

=== MEMORY.md 原文 ===
{memory}

=== USER.md 原文 ===
{user}
"""


def _parse(raw: str) -> dict:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        parts = cleaned.split("```")
        cleaned = parts[1].lstrip("json").strip() if len(parts) >= 2 else cleaned
    data = json.loads(cleaned)
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise ValueError("结构不合法")
    return data


def generate_preview(store: SylvaStore, base: Path | None = None, llm_fn=None) -> dict:
    base = base or memories_dir()
    _ensure_table(store)
    originals, stats = {}, scan(base)["files"]
    for name in FILES:
        p = base / name
        originals[name] = p.read_text(errors="ignore") if p.exists() else ""
    data = {"files": {}, "moved": []}
    for name, limit in FILES.items():
        prompt = _PROMPT.format(
            mem_limit=FILES["MEMORY.md"], mem_target=int(FILES["MEMORY.md"] * TARGET_RATIO),
            user_limit=FILES["USER.md"], user_target=int(FILES["USER.md"] * TARGET_RATIO),
            memory=originals["MEMORY.md"], user=originals["USER.md"])
        prompt += f"\n\n本次只处理 {name}：只输出该文件的 JSON，格式 " \
            "{\"compressed\":\"压缩后全文\",\"decisions\":[{\"action\":\"keep|merge|move_to_sylva|delete\"," \
            "\"summary\":\"概要\",\"reason\":\"理由\"}],\"risks\":[],\"moved\":[{\"content\":\"移出内容\"}]}" \
            "，decisions 最多 14 条、每条 summary/reason 各不超过 30 字。"
        if llm_fn is None:
            raw, error = complete_with_status(
                [{"role": "user", "content": prompt}], temperature=0.2,
                max_tokens=1800, timeout=180)
        else:
            raw, error = llm_fn([{"role": "user", "content": prompt}],
                                temperature=0.2, max_tokens=1800)
        if error or not raw:
            audit(store, "core_memory_preview_failed", "hermes_memory", "",
                  f"{name} {(error or '空返回')[:150]}")
            return {"ok": False, "error": f"{name} 生成失败：{error or 'LLM 返回为空'}"}
        try:
            parsed = _parse(raw) if '"files"' in raw else json.loads(
                raw.strip().strip("`").removeprefix("json").strip())
        except (ValueError, TypeError) as e:
            audit(store, "core_memory_preview_failed", "hermes_memory", "",
                  f"{name} 解析失败 {type(e).__name__}")
            return {"ok": False, "error": f"{name} 输出无法解析为 JSON，未生成预览"}
        item = parsed.get("files", {}).get(name, parsed) if isinstance(parsed, dict) else {}
        data["files"][name] = item
        if isinstance(parsed, dict) and isinstance(parsed.get("moved"), list):
            data["moved"].extend(parsed["moved"])
    files_out = {}
    for name, limit in FILES.items():
        item = data["files"].get(name) or {}
        compressed = str(item.get("compressed", "")).strip()
        if not compressed:
            return {"ok": False, "error": f"{name} 压缩结果为空，未生成预览"}
        if len(compressed) > limit:
            return {"ok": False,
                    "error": f"{name} 压缩后 {len(compressed)} 字符仍超过上限 {limit}，未生成预览"}
        diff = "\n".join(difflib.unified_diff(
            originals[name].splitlines(), compressed.splitlines(),
            fromfile=f"{name} 原文", tofile=f"{name} 压缩版", lineterm=""))
        files_out[name] = {
            "original": originals[name], "compressed": compressed, "diff": diff,
            "decisions": item.get("decisions", []) if isinstance(item.get("decisions"), list) else [],
            "risks": item.get("risks", []) if isinstance(item.get("risks"), list) else [],
            "before_chars": len(originals[name]), "after_chars": len(compressed),
            "limit": limit,
            "before_entries": len(_entries(originals[name])),
            "after_entries": len(_entries(compressed)),
            "original_sha256": hashlib.sha256(originals[name].encode()).hexdigest(),
        }
    payload = {"dir": str(base), "files": files_out,
               "moved": data.get("moved", []) if isinstance(data.get("moved"), list) else [],
               "scan": stats, "generated_at": time.time()}
    with get_connection(store.db_path) as conn:
        cur = conn.execute(
            "INSERT INTO core_memory_previews(status,payload,created_at) VALUES('pending',?,?)",
            (json.dumps(payload, ensure_ascii=False), time.time()))
        pid = int(cur.lastrowid or 0)
    audit(store, "core_memory_preview", "hermes_memory", pid,
          "; ".join(f"{n} {f['before_chars']}->{f['after_chars']}" for n, f in files_out.items()))
    return {"ok": True, "id": pid, "status": "pending",
            "summary": {n: {"before_chars": f["before_chars"], "after_chars": f["after_chars"],
                            "before_entries": f["before_entries"],
                            "after_entries": f["after_entries"],
                            "decisions": len(f["decisions"])}
                        for n, f in files_out.items()},
            "moved_count": len(payload["moved"])}


def list_previews(store: SylvaStore, limit: int = 20) -> list[dict]:
    _ensure_table(store)
    with get_connection(store.db_path) as conn:
        rows = conn.execute(
            "SELECT id,status,backup_path,created_at,reviewed_at,payload "
            "FROM core_memory_previews ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            payload = json.loads(d.pop("payload"))
            d["summary"] = {n: {"before_chars": f["before_chars"], "after_chars": f["after_chars"]}
                            for n, f in payload.get("files", {}).items()}
            d["moved_count"] = len(payload.get("moved", []))
        except (ValueError, KeyError, TypeError):
            d.pop("payload", None)
        out.append(d)
    return out


def get_preview(store: SylvaStore, pid: int) -> dict | None:
    _ensure_table(store)
    with get_connection(store.db_path) as conn:
        row = conn.execute("SELECT * FROM core_memory_previews WHERE id=?", (pid,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["payload"] = json.loads(d["payload"])
    return d


def reject_preview(store: SylvaStore, pid: int) -> dict:
    _ensure_table(store)
    with get_connection(store.db_path) as conn:
        cur = conn.execute(
            "UPDATE core_memory_previews SET status='rejected',reviewed_at=? "
            "WHERE id=? AND status='pending'", (time.time(), pid))
    if not cur.rowcount:
        return {"ok": False, "error": "预览不存在或已处理"}
    audit(store, "core_memory_preview_reject", "hermes_memory", pid)
    return {"ok": True, "status": "rejected"}


def _atomic_write(path: Path, text: str) -> None:
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    tmp = path.with_suffix(path.suffix + ".sylva-tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(mode)
    os.replace(tmp, path)


def apply_preview(store: SylvaStore, pid: int) -> dict:
    """用户确认后应用：校验原文未变 → 备份 → 原子写入 → 移出项进 Sylva 待审核。"""
    prev = get_preview(store, pid)
    if not prev:
        return {"ok": False, "error": "预览不存在"}
    if prev["status"] != "pending":
        return {"ok": False, "error": f"已处理（{prev['status']}）"}
    payload = prev["payload"]
    base = Path(payload.get("dir") or memories_dir())
    for name, f in payload["files"].items():
        p = base / name
        current = p.read_text(errors="ignore") if p.exists() else ""
        if hashlib.sha256(current.encode()).hexdigest() != f["original_sha256"]:
            return {"ok": False, "error": f"{name} 已被修改，与预览原文不一致，请重新生成预览"}
        if len(f["compressed"]) > f["limit"]:
            return {"ok": False, "error": f"{name} 压缩版超过上限，拒绝应用"}
    backup_dir = store.db_path.parent / "backups" / f"hermes-memories-{time.strftime('%Y%m%d-%H%M%S')}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_dir.chmod(0o700)
    for name in payload["files"]:
        src = base / name
        if src.exists():
            shutil.copy2(src, backup_dir / name)
            (backup_dir / name).chmod(0o600)
    for name, f in payload["files"].items():
        _atomic_write(base / name, f["compressed"])
    moved_queued = 0
    for item in payload.get("moved", []):
        content = str(item.get("content", "")).strip() if isinstance(item, dict) else ""
        if content and enqueue_review(
                store, "fact", {"content": content, "ring_type": "fact"},
                source="core_memory_compact") is not None:
            moved_queued += 1
    verify = scan(base)["files"]
    with get_connection(store.db_path) as conn:
        conn.execute("UPDATE core_memory_previews SET status='applied',reviewed_at=?,"
                     "backup_path=? WHERE id=?", (time.time(), str(backup_dir), pid))
    audit(store, "core_memory_apply", "hermes_memory", pid,
          f"backup={backup_dir.name} moved_queued={moved_queued}")
    return {"ok": True, "status": "applied", "backup_path": str(backup_dir),
            "moved_queued": moved_queued, "verify": verify}


def rollback_preview(store: SylvaStore, pid: int) -> dict:
    prev = get_preview(store, pid)
    if not prev or prev["status"] != "applied" or not prev.get("backup_path"):
        return {"ok": False, "error": "仅已应用且有备份的预览可回滚"}
    base = Path(prev["payload"].get("dir") or memories_dir())
    backup_dir = Path(prev["backup_path"])
    for name in prev["payload"]["files"]:
        src = backup_dir / name
        if src.exists():
            _atomic_write(base / name, src.read_text(errors="ignore"))
    with get_connection(store.db_path) as conn:
        conn.execute("UPDATE core_memory_previews SET status='rolled_back',reviewed_at=? WHERE id=?",
                     (time.time(), pid))
    audit(store, "core_memory_rollback", "hermes_memory", pid)
    return {"ok": True, "status": "rolled_back", "verify": scan(base)["files"]}
