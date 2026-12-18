"""Sylva 治理层：审核队列、任务、审计、备份与 v2 记忆管理。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from sylva.core import SylvaStore, get_connection

RING_COLS = ("id,ring_type,content,importance,created_at,updated_at,decayed_at,consolidated,"
             "status,source_type,source_session_id,confidence,last_recalled_at,recall_count,"
             "supersedes_id,deleted_at")


def audit(store: SylvaStore, action: str, entity_type: str = "", entity_id: Any = "",
          detail: str = "") -> None:
    try:
        with get_connection(store.db_path) as conn:
            conn.execute(
                "INSERT INTO audit_events(action,entity_type,entity_id,detail,created_at) VALUES(?,?,?,?,?)",
                (action, entity_type, str(entity_id), detail[:500], time.time()))
    except sqlite3.Error:
        pass


def job_start(store: SylvaStore, kind: str) -> int:
    with get_connection(store.db_path) as conn:
        cur = conn.execute("INSERT INTO jobs(kind,status,started_at) VALUES(?,?,?)",
                           (kind, "running", time.time()))
        return int(cur.lastrowid or 0)


def job_finish(store: SylvaStore, job_id: int, status: str, detail: Any = "") -> None:
    text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
    with get_connection(store.db_path) as conn:
        conn.execute("UPDATE jobs SET status=?,detail=?,finished_at=? WHERE id=?",
                     (status, text[:2000], time.time(), job_id))


def enqueue_review(store: SylvaStore, kind: str, payload: dict, source: str = "") -> int | None:
    """自动沉淀先进待审核；同 payload 去重。返回 id，已存在返回 None。"""
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    h = hashlib.sha256((kind + raw).encode()).hexdigest()
    with get_connection(store.db_path) as conn:
        try:
            cur = conn.execute(
                "INSERT INTO review_queue(kind,payload,payload_hash,status,source,created_at) "
                "VALUES(?,?,?,'pending',?,?)", (kind, raw, h, source, time.time()))
            return int(cur.lastrowid or 0)
        except sqlite3.IntegrityError:
            return None


def list_review(store: SylvaStore, status: str = "pending", limit: int = 100) -> list[dict]:
    with get_connection(store.db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM review_queue WHERE status=? ORDER BY created_at DESC LIMIT ?",
            (status, max(1, min(limit, 500)))).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["payload"] = json.loads(d["payload"])
        except ValueError:
            pass
        out.append(d)
    return out


def resolve_review(store: SylvaStore, review_id: int, accept: bool,
                   payload_override: dict | None = None) -> dict:
    with get_connection(store.db_path) as conn:
        row = conn.execute("SELECT * FROM review_queue WHERE id=?", (review_id,)).fetchone()
    if not row:
        return {"ok": False, "error": "审核项不存在"}
    if row["status"] != "pending":
        return {"ok": False, "error": f"已处理（{row['status']}）"}
    payload = payload_override or json.loads(row["payload"])
    result_ref = ""
    if accept:
        kind = row["kind"]
        if kind in ("fact", "ring"):
            content = str(payload.get("content", "")).strip()
            if not content:
                return {"ok": False, "error": "内容为空"}
            h = hashlib.sha256(content.encode()).hexdigest()
            store.add_ring(payload.get("ring_type", "fact"), content, h,
                           float(payload.get("importance", 1.0)))
            with get_connection(store.db_path) as conn:
                r = conn.execute("SELECT id FROM rings WHERE hash=?", (h,)).fetchone()
                if r:
                    conn.execute("UPDATE rings SET source_type='review',status='active',"
                                 "consolidated=0,reviewed_at=? WHERE id=?", (time.time(), r["id"]))
                    result_ref = f"ring:{r['id']}"
        elif kind == "mental":
            mid = store.add_mental_model(
                module=str(payload.get("module", "preference")),
                topic=str(payload.get("topic", "general")),
                principle=str(payload.get("principle", "")).strip(),
                rationale=str(payload.get("rationale", "")), is_active=True)
            result_ref = f"mental:{mid}"
        else:
            return {"ok": False, "error": f"未知审核类型 {kind}"}
    with get_connection(store.db_path) as conn:
        conn.execute("UPDATE review_queue SET status=?,reviewed_at=?,result_ref=?,payload=? WHERE id=?",
                     ("accepted" if accept else "rejected", time.time(), result_ref,
                      json.dumps(payload, ensure_ascii=False), review_id))
    audit(store, "review_accept" if accept else "review_reject", "review", review_id, result_ref)
    return {"ok": True, "status": "accepted" if accept else "rejected", "result_ref": result_ref}


def list_memories(store: SylvaStore, query: str = "", ring_type: str = "", status: str = "active",
                  limit: int = 50, offset: int = 0, sort: str = "recent") -> dict:
    status = {"trashed": "trash", "deleted": "trash"}.get(status, status)
    where, params = [], []
    if status and status != "all":
        where.append("COALESCE(status,'active')=?"); params.append(status)
    if ring_type:
        where.append("ring_type=?"); params.append(ring_type)
    if query.strip():
        where.append("content LIKE ?"); params.append(f"%{query.strip()}%")
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    order = {"recent": "created_at DESC,id DESC", "oldest": "created_at ASC,id ASC",
             "importance": "importance DESC,created_at DESC",
             "recalled": "COALESCE(recall_count,0) DESC,created_at DESC",
             "created_at_desc": "created_at DESC,id DESC",
             "created_at_asc": "created_at ASC,id ASC",
             "importance_desc": "importance DESC,created_at DESC",
             "importance_asc": "importance ASC,created_at DESC",
             "updated_at_desc": "COALESCE(updated_at,created_at) DESC,id DESC",
             "recall_count_desc": "COALESCE(recall_count,0) DESC,created_at DESC",
             }.get(sort, "created_at DESC,id DESC")
    limit = max(1, min(limit, 200)); offset = max(0, offset)
    with get_connection(store.db_path) as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM rings{clause}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT {RING_COLS} FROM rings{clause} ORDER BY {order} LIMIT ? OFFSET ?",
            params + [limit, offset]).fetchall()
    return {"items": [dict(r) for r in rows], "total": total, "limit": limit, "offset": offset}


def get_memory(store: SylvaStore, mid: int) -> dict | None:
    with get_connection(store.db_path) as conn:
        row = conn.execute(f"SELECT {RING_COLS} FROM rings WHERE id=?", (mid,)).fetchone()
    return dict(row) if row else None


def update_memory(store: SylvaStore, mid: int, content: str | None = None,
                  ring_type: str | None = None, importance: float | None = None) -> bool:
    sets, params = [], []
    if content is not None:
        sets.append("content=?"); params.append(content.strip())
        sets.append("hash=?"); params.append(hashlib.sha256(content.strip().encode()).hexdigest())
        sets.append("embedding=NULL")
    if ring_type:
        sets.append("ring_type=?"); params.append(ring_type)
    if importance is not None:
        sets.append("importance=?"); params.append(importance)
    if not sets:
        return False
    sets.append("updated_at=?"); params.append(time.time()); params.append(mid)
    try:
        with get_connection(store.db_path) as conn:
            cur = conn.execute(f"UPDATE rings SET {','.join(sets)} WHERE id=?", params)
            ok = cur.rowcount > 0
    except sqlite3.IntegrityError:
        return False
    if ok:
        audit(store, "memory_update", "ring", mid)
    return ok


def set_memory_status(store: SylvaStore, mid: int, status: str) -> bool:
    now = time.time()
    with get_connection(store.db_path) as conn:
        cur = conn.execute(
            "UPDATE rings SET status=?,updated_at=?,deleted_at=?,consolidated=? WHERE id=?",
            (status, now, now if status == "trash" else None,
             1 if status in ("archived", "trash", "superseded") else 0, mid))
        ok = cur.rowcount > 0
    if ok:
        audit(store, f"memory_{status}", "ring", mid)
    return ok


def merge_memories(store: SylvaStore, ids: list[int], content: str) -> dict:
    ids = [int(i) for i in ids]
    if len(ids) < 2 or not content.strip():
        return {"ok": False, "error": "至少选择 2 条且合并内容不能为空"}
    keep, others = ids[0], ids[1:]
    if not update_memory(store, keep, content=content):
        return {"ok": False, "error": "合并写入失败（可能与已有记忆重复）"}
    with get_connection(store.db_path) as conn:
        conn.execute("UPDATE rings SET status='active',consolidated=0 WHERE id=?", (keep,))
        for oid in others:
            conn.execute("UPDATE rings SET status='superseded',consolidated=1,supersedes_id=?,"
                         "updated_at=? WHERE id=?", (keep, time.time(), oid))
    audit(store, "memory_merge", "ring", keep, f"merged={others}")
    return {"ok": True, "id": keep, "superseded": others}


def similar_memories(store: SylvaStore, mid: int, limit: int = 5) -> list[dict]:
    from sylva.search import cosine, unpack
    with get_connection(store.db_path) as conn:
        row = conn.execute("SELECT embedding FROM rings WHERE id=?", (mid,)).fetchone()
        if not row or not row["embedding"]:
            return []
        base = unpack(row["embedding"])
        rows = conn.execute(
            f"SELECT {RING_COLS},embedding FROM rings WHERE id!=? AND embedding IS NOT NULL "
            "AND COALESCE(status,'active')='active'", (mid,)).fetchall()
    scored = []
    for r in rows:
        d = dict(r); emb = d.pop("embedding")
        d["similarity"] = round(cosine(base, unpack(emb)), 4)
        scored.append(d)
    return sorted(scored, key=lambda x: -x["similarity"])[:limit]


def overview(store: SylvaStore) -> dict:
    with get_connection(store.db_path) as conn:
        def one(sql, p=()):
            return conn.execute(sql, p).fetchone()[0]
        counts = {
            "rings_active": one("SELECT COUNT(*) FROM rings WHERE COALESCE(status,'active')='active'"),
            "rings_archived": one("SELECT COUNT(*) FROM rings WHERE status='archived'"),
            "rings_trash": one("SELECT COUNT(*) FROM rings WHERE status='trash'"),
            "core": one("SELECT COUNT(*) FROM core_memory"),
            "mental_active": one("SELECT COUNT(*) FROM mental_models WHERE is_active=1"),
            "mental_total": one("SELECT COUNT(*) FROM mental_models"),
            "relations": one("SELECT COUNT(*) FROM entity_relations WHERE invalid_at IS NULL"),
            "review_pending": one("SELECT COUNT(*) FROM review_queue WHERE status='pending'"),
            "checkpoints": one("SELECT COUNT(*) FROM checkpoints"),
        }
        by_type = {r["ring_type"]: r["n"] for r in conn.execute(
            "SELECT ring_type,COUNT(*) n FROM rings WHERE COALESCE(status,'active')='active' "
            "GROUP BY ring_type")}
        recent = [dict(r) for r in conn.execute(
            f"SELECT {RING_COLS} FROM rings WHERE COALESCE(status,'active')='active' "
            "ORDER BY created_at DESC LIMIT 8")]
        last_job = conn.execute("SELECT * FROM jobs ORDER BY started_at DESC LIMIT 1").fetchone()
        last_sleep = conn.execute(
            "SELECT * FROM jobs WHERE kind='sleep' ORDER BY started_at DESC LIMIT 1").fetchone()
        dup = one("SELECT COUNT(*) FROM (SELECT content FROM rings GROUP BY content HAVING COUNT(*)>1)")
    return {"counts": counts, "by_type": by_type, "recent": recent,
            "last_job": dict(last_job) if last_job else None,
            "last_sleep": dict(last_sleep) if last_sleep else None,
            "duplicate_groups": dup, "db_bytes": store.db_path.stat().st_size}


def backup_db(store: SylvaStore) -> dict:
    dest_dir = store.db_path.parent / "backups"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_dir.chmod(0o700)
    dest = dest_dir / f"sylva-{time.strftime('%Y%m%d-%H%M%S')}.db"
    src = sqlite3.connect(store.db_path)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    dest.chmod(0o600)
    audit(store, "backup", "db", dest.name)
    return {"ok": True, "path": str(dest), "bytes": dest.stat().st_size}


def export_data(store: SylvaStore) -> dict:
    with get_connection(store.db_path) as conn:
        rings = [dict(r) for r in conn.execute(f"SELECT {RING_COLS} FROM rings ORDER BY id")]
        core = [dict(r) for r in conn.execute("SELECT * FROM core_memory ORDER BY key")]
        mental = [dict(r) for r in conn.execute("SELECT * FROM mental_models ORDER BY id")]
        rels = [dict(r) for r in conn.execute(
            "SELECT id,subject,predicate,object,confidence,created_at,valid_at,invalid_at,"
            "source_ring_id FROM entity_relations ORDER BY id")]
    audit(store, "export", "db", "", f"rings={len(rings)}")
    return {"exported_at": time.time(), "rings": rings, "core": core,
            "mental_models": mental, "relations": rels}
