"""Sylva API: 轻量 FastAPI 服务，将三大原语暴露为 REST 接口。

启动:
    uvicorn sylva.api:app --host 127.0.0.1 --port 8420

接口:
    GET  /health     健康检查
    POST /inject     请求前组装上下文
    POST /ingest     原子写入年轮
    POST /ring       整理年轮
    POST /core       写入核心记忆
    GET  /core       列出核心记忆
    POST /checkpoint 记录断点
    GET  /checkpoint/{session_id} 读取断点
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from sylva.consolidate import sleep_consolidate
from sylva.core import SylvaStore
from sylva.dashboard import mount_dashboard
from sylva import core_memory as cmem
from sylva import governance as gov
from sylva.core import get_connection
from sylva.llm import llm_available, llm_health
from sylva.primitives import SylvaKernel
from sylva.relations import ingest_relations

RING_TYPES = ("fact", "rule", "decision", "interaction")


def _extract_token(request: Request) -> str:
    """從請求提取密鑰：Bearer header / X-API-Key header / ?key= query。"""
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    key = request.headers.get("x-api-key", "")
    if key:
        return key.strip()
    return ""  # 不再接受 URL ?key=，避免进入历史/日志


class _AuthMiddleware(BaseHTTPMiddleware):
    """所有請求（除 /health 健康檢查）需密鑰（Bearer Token）認證，含本機 hook。

    密鑰由環境變量 SYLVA_AUTH_TOKEN 提供（systemd EnvironmentFile），
    未設置時放行（向後兼容，開發 / 測試環境）。接受三種傳遞方式：
    Authorization: Bearer <token>、X-API-Key: <token>、URL ?key=<token>。
    hook 從同一密鑰來源讀取並用 Bearer 攜帶，同機其他進程無法免密讀寫記憶。
    """

    async def dispatch(self, request: Request, call_next):
        # /health 健康檢查與 / 看板 HTML 頁面免密（HTML 本身無數據，數據在唯讀端點）
        if request.url.path in ("/health", "/", "/api/v2/auth/login") or request.url.path.startswith("/static/"):
            resp = await call_next(request)
            resp.headers.setdefault("X-Content-Type-Options", "nosniff")
            resp.headers.setdefault("X-Frame-Options", "DENY")
            resp.headers.setdefault("Referrer-Policy", "no-referrer")
            return resp

        token = os.environ.get("SYLVA_AUTH_TOKEN", "")
        if not token:
            return await call_next(request)

        provided = _extract_token(request)
        cookie = request.cookies.get("sylva_session", "")
        expected = hmac.new(token.encode(), b"sylva-session-v2", hashlib.sha256).hexdigest()
        if (provided and hmac.compare_digest(provided, token)) or (
                cookie and hmac.compare_digest(cookie, expected)):
            resp = await call_next(request)
            resp.headers.setdefault("X-Content-Type-Options", "nosniff")
            resp.headers.setdefault("X-Frame-Options", "DENY")
            resp.headers.setdefault("Referrer-Policy", "no-referrer")
            resp.headers.setdefault("Cache-Control", "no-store")
            return resp

        return JSONResponse(
            status_code=401,
            content={"detail": "需要密鑰"},
            headers={"WWW-Authenticate": 'Bearer realm="Sylva"'},
        )


class InjectRequest(BaseModel):
    query: str = ""
    session_id: str | None = None
    max_chars: int = Field(default=4000, ge=100, le=200_000)
    recall_limit: int = Field(default=5, ge=1, le=50)


class IngestRequest(BaseModel):
    content: str = Field(min_length=1)
    ring_type: str = "fact"
    importance: float = Field(default=1.0, ge=0.0, le=1.0)


class RingRequest(BaseModel):
    ttl_days: float = Field(default=30.0, ge=0.0)


class CoreRequest(BaseModel):
    key: str = Field(min_length=1)
    content: str


class CheckpointRequest(BaseModel):
    session_id: str = Field(min_length=1)
    context: str
    metadata: str = "{}"


class MentalModelCreateRequest(BaseModel):
    module: str = Field(min_length=1)
    topic: str = Field(min_length=1)
    principle: str = Field(min_length=1)
    rationale: str = ""
    is_active: bool = True


class MentalModelUpdateRequest(BaseModel):
    principle: str | None = None
    rationale: str | None = None
    is_active: bool | None = None


class ReflectRequest(BaseModel):
    mistake: str = Field(min_length=1)
    context: str = ""
    module: str | None = None
    topic: str | None = None
    auto_apply: bool = False  # 自动沉淀默认先审核


class SettingsRequest(BaseModel):
    llm_base_url: str | None = None
    llm_model: str | None = None
    api_key: str | None = None


def _mask_key(key: str) -> str:
    """API Key 脫敏：只暴露前 4 後 4 位。"""
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:4]}{'*' * 12}{key[-4:]}"


class LoginRequest(BaseModel):
    token: str = ""

class MemoryCreate(BaseModel):
    content: str = Field(min_length=1)
    ring_type: str = "fact"
    importance: float = Field(default=1.0, ge=0.0, le=1.0)

class MemoryUpdate(BaseModel):
    content: str | None = None
    ring_type: str | None = None
    importance: float | None = Field(default=None, ge=0.0, le=1.0)

class MergeRequest(BaseModel):
    ids: list[int]
    content: str = Field(min_length=1)

class BatchRequest(BaseModel):
    ids: list[int]
    action: str

class CorePut(BaseModel):
    content: str

class ReviewResolve(BaseModel):
    payload: dict | None = None


def create_app(db_path: Path | None = None) -> FastAPI:
    """构造一个绑定到指定数据库的 Sylva API 实例。"""
    kernel = SylvaKernel(SylvaStore(db_path) if db_path else None)

    app = FastAPI(
        title="Sylva",
        version="0.1.0",
        description="Ultra-lean agent memory engine — Inject / Ingest / Ring.",
    )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "service": "sylva"}

    @app.post("/inject")
    def inject(req: InjectRequest) -> dict:
        return kernel.inject(
            query=req.query,
            session_id=req.session_id,
            max_chars=req.max_chars,
            recall_limit=req.recall_limit,
        )

    @app.post("/ingest")
    def ingest(req: IngestRequest) -> dict:
        if req.ring_type not in RING_TYPES:
            raise HTTPException(status_code=422, detail=f"ring_type 必须是 {RING_TYPES} 之一")
        written = kernel.ingest(
            content=req.content, ring_type=req.ring_type, importance=req.importance
        )
        extracted = 0
        if written and req.ring_type != "interaction":
            extracted = ingest_relations(kernel.store, req.content)
        return {
            "written": written,
            "ring_type": req.ring_type,
            "relations_extracted": extracted,
        }

    @app.post("/ring")
    def ring(req: RingRequest) -> dict:
        return kernel.ring_consolidate(ttl_days=req.ttl_days)

    @app.post("/sleep")
    def sleep_consolidation() -> dict:
        """夜間睡眠昇華：掃描低頻碎片，LLM 歸納為語義記憶並歸檔。"""
        return sleep_consolidate(kernel.store)

    @app.get("/settings")
    def get_settings() -> dict:
        """看板功能設置：返回 LLM 配置（API Key 脫敏）。"""
        store = kernel.store
        key = store.get_setting("llm_api_key", "")
        return {
            "llm_base_url": store.get_setting("llm_base_url", ""),
            "llm_model": store.get_setting("llm_model", ""),
            "api_key_masked": _mask_key(key),
            "has_key": bool(key),
            "llm_available": llm_available(), "llm_configured": llm_available(),
            "llm_status": "configured_unverified" if llm_available() else "not_configured",
        }

    @app.post("/settings")
    def update_settings(req: SettingsRequest) -> dict:
        """看板功能設置：更新 LLM 配置（api_key 留空則保持原值）。"""
        store = kernel.store
        if req.llm_base_url is not None:
            store.set_setting("llm_base_url", req.llm_base_url.strip())
        if req.llm_model is not None:
            store.set_setting("llm_model", req.llm_model.strip())
        if req.api_key:
            store.set_setting("llm_api_key", req.api_key.strip())
        return {"ok": True, "llm_configured": llm_available(), "llm_status": "configured_unverified"}

    @app.get("/relations")
    def list_relations(include_invalid: bool = False) -> dict:
        """看板圖譜：返回三元組（節點+邊）。include_invalid=True 時含已失效關係。"""
        return {"relations": kernel.store.all_relations(include_invalid=include_invalid)}

    @app.post("/core")
    def set_core(req: CoreRequest) -> dict:
        kernel.store.set_core(req.key, req.content)
        return {"key": req.key, "updated": True}

    @app.get("/core")
    def list_core() -> dict:
        return {"cores": kernel.store.list_cores()}

    @app.post("/checkpoint")
    def set_checkpoint(req: CheckpointRequest) -> dict:
        kernel.store.set_checkpoint(req.session_id, req.context, req.metadata)
        return {"session_id": req.session_id, "updated": True}

    @app.get("/checkpoint/{session_id}")
    def get_checkpoint(session_id: str) -> dict:
        ctx = kernel.store.get_checkpoint(session_id)
        if ctx is None:
            raise HTTPException(status_code=404, detail=f"断点 [{session_id}] 不存在")
        return {"session_id": session_id, "context": ctx}

    # ---------------------------------------------------------
    # Mental Models API
    # ---------------------------------------------------------
    @app.get("/mental")
    def list_mentals(module: str | None = None, only_active: bool = False) -> dict:
        """獲取心智模型清單（可選按 module 過濾）。"""
        return {"mental_models": kernel.store.list_mental_models(module=module, only_active=only_active)}

    @app.post("/mental")
    def create_mental(req: MentalModelCreateRequest) -> dict:
        """新建心智模型條目。"""
        new_id = kernel.store.add_mental_model(
            module=req.module,
            topic=req.topic,
            principle=req.principle,
            rationale=req.rationale,
            is_active=req.is_active,
        )
        return {"id": new_id, "created": True}

    @app.patch("/mental/{model_id}")
    def update_mental(model_id: int, req: MentalModelUpdateRequest) -> dict:
        """更新心智模型內容或啟用狀態。"""
        ok = kernel.store.update_mental_model(
            model_id=model_id,
            principle=req.principle,
            rationale=req.rationale,
            is_active=req.is_active,
        )
        if not ok:
            raise HTTPException(status_code=404, detail=f"心智條目 [{model_id}] 不存在或未變更")
        return {"id": model_id, "updated": True}

    @app.delete("/mental/{model_id}")
    def delete_mental(model_id: int) -> dict:
        """刪除心智模型條目。"""
        ok = kernel.store.delete_mental_model(model_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"心智條目 [{model_id}] 不存在")
        return {"id": model_id, "deleted": True}

    @app.post("/reflect")
    def trigger_reflexion(req: ReflectRequest) -> dict:
        """即時反思接口：當前置出錯或被用戶糾正時，立即推導因果根因並沉澱心智紅線。"""
        from sylva.reflexion import reflect_and_learn

        res = reflect_and_learn(
            store=kernel.store,
            mistake=req.mistake,
            context=req.context,
            module_override=req.module,
            topic_override=req.topic,
            auto_apply=req.auto_apply,
        )
        if not res.get("success"):
            raise HTTPException(status_code=400, detail=res.get("error", "Reflexion failed"))
        return res


    # ---------------- v2 治理 API ----------------
    @app.post("/api/v2/auth/login")
    def auth_login(req: LoginRequest):
        token = os.environ.get("SYLVA_AUTH_TOKEN", "").strip()
        if token and not hmac.compare_digest(req.token.strip(), token):
            raise HTTPException(status_code=401, detail="令牌不正确")
        resp = JSONResponse({"ok": True, "auth_required": bool(token)})
        if token:
            val = hmac.new(token.encode(), b"sylva-session-v2", hashlib.sha256).hexdigest()
            resp.set_cookie("sylva_session", val, httponly=True, samesite="strict",
                            max_age=30 * 86400, path="/")  # LAN http 无 Secure，勿公网暴露
        return resp

    @app.get("/api/v2/auth/me")
    def auth_me():
        return {"ok": True, "auth_required": bool(os.environ.get("SYLVA_AUTH_TOKEN", "").strip())}

    @app.post("/api/v2/auth/logout")
    def auth_logout():
        resp = JSONResponse({"ok": True})
        resp.delete_cookie("sylva_session", path="/")
        return resp

    @app.get("/api/v2/overview")
    def v2_overview():
        return gov.overview(kernel.store)

    @app.get("/api/v2/memories")
    def v2_memories(query: str = "", type: str = "", status: str = "active",
                    limit: int = 50, offset: int = 0, sort: str = "recent"):
        return gov.list_memories(kernel.store, query, type, status, limit, offset, sort)

    @app.post("/api/v2/memories")
    def v2_memory_create(req: MemoryCreate):
        if req.ring_type not in RING_TYPES:
            raise HTTPException(422, "ring_type 不合法")
        written = kernel.ingest(req.content, req.ring_type, req.importance)
        gov.audit(kernel.store, "memory_create", "ring", "", req.ring_type)
        return {"ok": True, "written": written}

    @app.get("/api/v2/memories/{mid}")
    def v2_memory_get(mid: int):
        m = gov.get_memory(kernel.store, mid)
        if not m:
            raise HTTPException(404, "记忆不存在")
        return m

    @app.patch("/api/v2/memories/{mid}")
    def v2_memory_patch(mid: int, req: MemoryUpdate):
        if not gov.update_memory(kernel.store, mid, req.content, req.ring_type, req.importance):
            raise HTTPException(409, "更新失败（不存在或与已有记忆重复）")
        return gov.get_memory(kernel.store, mid)

    @app.post("/api/v2/memories/{mid}/archive")
    def v2_archive(mid: int):
        return {"ok": gov.set_memory_status(kernel.store, mid, "archived")}

    @app.post("/api/v2/memories/{mid}/trash")
    def v2_trash(mid: int):
        return {"ok": gov.set_memory_status(kernel.store, mid, "trash")}

    @app.post("/api/v2/memories/{mid}/restore")
    def v2_restore(mid: int):
        return {"ok": gov.set_memory_status(kernel.store, mid, "active")}

    @app.post("/api/v2/memories/merge")
    def v2_merge(req: MergeRequest):
        r = gov.merge_memories(kernel.store, req.ids, req.content)
        if not r.get("ok"):
            raise HTTPException(400, r.get("error", "合并失败"))
        return r

    @app.get("/api/v2/memories/{mid}/similar")
    def v2_similar(mid: int, limit: int = 5):
        return {"items": gov.similar_memories(kernel.store, mid, limit)}

    @app.post("/api/v2/memories/batch")
    def v2_batch(req: BatchRequest):
        mapping = {"archive": "archived", "trash": "trash", "restore": "active"}
        if req.action not in mapping:
            raise HTTPException(422, "action 必须是 archive/trash/restore")
        n = sum(1 for i in req.ids if gov.set_memory_status(kernel.store, i, mapping[req.action]))
        return {"ok": True, "updated": n}

    @app.get("/api/v2/core")
    def v2_core_list():
        with get_connection(kernel.store.db_path) as conn:
            rows = conn.execute("SELECT key,content,updated_at FROM core_memory ORDER BY key").fetchall()
        return {"items": [dict(r) for r in rows]}

    @app.put("/api/v2/core/{key}")
    def v2_core_put(key: str, req: CorePut):
        kernel.store.set_core(key, req.content)
        gov.audit(kernel.store, "core_update", "core", key)
        return {"ok": True, "key": key}

    @app.delete("/api/v2/core/{key}")
    def v2_core_delete(key: str):
        with get_connection(kernel.store.db_path) as conn:
            cur = conn.execute("DELETE FROM core_memory WHERE key=?", (key,))
        gov.audit(kernel.store, "core_delete", "core", key)
        return {"ok": cur.rowcount > 0}

    @app.get("/api/v2/mental")
    def v2_mental_list():
        return {"items": kernel.store.list_mental_models(only_active=False)}

    @app.post("/api/v2/mental")
    def v2_mental_create(req: MentalModelCreateRequest):
        mid = kernel.store.add_mental_model(req.module, req.topic, req.principle,
                                            req.rationale, req.is_active)
        gov.audit(kernel.store, "mental_create", "mental", mid)
        return {"ok": True, "id": mid}

    @app.patch("/api/v2/mental/{mid}")
    def v2_mental_patch(mid: int, req: MentalModelUpdateRequest):
        ok = kernel.store.update_mental_model(mid, req.principle, req.rationale, req.is_active)
        if not ok:
            raise HTTPException(404, "心智条目不存在或未变更")
        gov.audit(kernel.store, "mental_update", "mental", mid)
        return {"ok": True, "id": mid}

    @app.delete("/api/v2/mental/{mid}")
    def v2_mental_delete(mid: int):
        # 删除先进停用（可恢复），不物理删除
        ok = kernel.store.update_mental_model(mid, is_active=False)
        gov.audit(kernel.store, "mental_disable", "mental", mid)
        return {"ok": ok, "disabled": True}

    @app.get("/api/v2/review")
    def v2_review(status: str = "pending"):
        return {"items": gov.list_review(kernel.store, status)}

    @app.post("/api/v2/review/{rid}/accept")
    def v2_review_accept(rid: int, req: ReviewResolve):
        r = gov.resolve_review(kernel.store, rid, True, req.payload)
        if not r.get("ok"):
            raise HTTPException(400, r.get("error", "审核失败"))
        return r

    @app.post("/api/v2/review/{rid}/reject")
    def v2_review_reject(rid: int):
        r = gov.resolve_review(kernel.store, rid, False)
        if not r.get("ok"):
            raise HTTPException(400, r.get("error", "审核失败"))
        return r

    @app.post("/api/v2/recall/preview")
    def v2_recall(req: InjectRequest):
        return kernel.inject(req.query, req.session_id, req.max_chars, req.recall_limit)

    @app.get("/api/v2/relations/entities")
    def v2_entities(query: str = "", limit: int = 50, offset: int = 0):
        limit = max(1, min(limit, 200))
        with get_connection(kernel.store.db_path) as conn:
            rows = conn.execute(
                "SELECT entity, SUM(n) degree FROM ("
                " SELECT subject entity, COUNT(*) n FROM entity_relations WHERE invalid_at IS NULL GROUP BY subject"
                " UNION ALL SELECT object, COUNT(*) FROM entity_relations WHERE invalid_at IS NULL GROUP BY object)"
                " WHERE entity LIKE ? GROUP BY entity ORDER BY degree DESC LIMIT ? OFFSET ?",
                (f"%{query}%", limit, max(0, offset))).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) FROM (SELECT subject e FROM entity_relations WHERE invalid_at IS NULL"
                " UNION SELECT object FROM entity_relations WHERE invalid_at IS NULL) WHERE e LIKE ?",
                (f"%{query}%",)).fetchone()[0]
        return {"items": [dict(r) for r in rows], "total": total}

    @app.get("/api/v2/relations")
    def v2_relations(entity: str = "", depth: int = 1, limit: int = 100, offset: int = 0,
                     include_invalid: bool = False):
        limit = max(1, min(limit, 500))
        with get_connection(kernel.store.db_path) as conn:
            if entity:
                hops = kernel.store.query_relations(entity, max_depth=2 if depth >= 2 else 1)
                keys = {(h["subject"], h["predicate"], h["object"]) for h in hops}
                rows = conn.execute(
                    "SELECT * FROM entity_relations WHERE subject=? OR object=? ORDER BY created_at DESC",
                    (entity, entity)).fetchall()
                items = [dict(r) for r in rows]
                if depth >= 2:
                    seen = {i["id"] for i in items}
                    for h in hops:
                        if (h["subject"], h["predicate"], h["object"]) in keys:
                            for r in conn.execute(
                                    "SELECT * FROM entity_relations WHERE subject=? AND predicate=? AND object=?",
                                    (h["subject"], h["predicate"], h["object"])).fetchall():
                                if r["id"] not in seen:
                                    items.append(dict(r)); seen.add(r["id"])
                if not include_invalid:
                    items = [i for i in items if not i.get("invalid_at")]
                return {"items": items[offset:offset + limit], "total": len(items)}
            clause = "" if include_invalid else "WHERE invalid_at IS NULL"
            total = conn.execute(f"SELECT COUNT(*) FROM entity_relations {clause}").fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM entity_relations {clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (limit, max(0, offset))).fetchall()
        return {"items": [dict(r) for r in rows], "total": total}

    @app.get("/api/v2/system")
    def v2_system():
        with get_connection(kernel.store.db_path) as conn:
            jobs = [dict(r) for r in conn.execute(
                "SELECT * FROM jobs ORDER BY started_at DESC LIMIT 20")]
            audit_rows = [dict(r) for r in conn.execute(
                "SELECT * FROM audit_events ORDER BY created_at DESC LIMIT 50")]
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        store = kernel.store
        return {"health": {"status": "ok", "db_integrity": integrity,
                           "db_bytes": store.db_path.stat().st_size},
                "jobs": jobs, "audit": audit_rows,
                "settings": {"llm_base_url": store.get_setting("llm_base_url", ""),
                             "llm_model": store.get_setting("llm_model", ""),
                             "has_key": bool(store.get_setting("llm_api_key", "")),
                             "llm_configured": llm_available()},
                "counts": gov.overview(store)["counts"]}

    @app.post("/api/v2/system/backup")
    def v2_backup():
        return gov.backup_db(kernel.store)

    @app.get("/api/v2/export")
    def v2_export():
        data = gov.export_data(kernel.store)
        return JSONResponse(data, headers={
            "Content-Disposition": "attachment; filename=sylva-export.json"})

    @app.post("/api/v2/system/llm-test")
    def v2_llm_test():
        return llm_health()

    @app.post("/api/v2/system/sleep")
    def v2_sleep():
        return sleep_consolidate(kernel.store)


    @app.get("/api/v2/hermes-memory")
    def v2_hermes_memory():
        return {"scan": cmem.scan(), "previews": cmem.list_previews(kernel.store)}

    @app.post("/api/v2/hermes-memory/preview")
    def v2_hermes_memory_preview():
        r = cmem.generate_preview(kernel.store)
        if not r.get("ok"):
            raise HTTPException(502, r.get("error", "生成预览失败"))
        return r

    @app.get("/api/v2/hermes-memory/preview/{pid}")
    def v2_hermes_memory_get(pid: int):
        r = cmem.get_preview(kernel.store, pid)
        if not r:
            raise HTTPException(404, "预览不存在")
        return r

    @app.post("/api/v2/hermes-memory/preview/{pid}/reject")
    def v2_hermes_memory_reject(pid: int):
        r = cmem.reject_preview(kernel.store, pid)
        if not r.get("ok"):
            raise HTTPException(400, r.get("error", "拒绝失败"))
        return r

    @app.post("/api/v2/hermes-memory/preview/{pid}/apply")
    def v2_hermes_memory_apply(pid: int):
        r = cmem.apply_preview(kernel.store, pid)
        if not r.get("ok"):
            raise HTTPException(400, r.get("error", "应用失败"))
        return r

    @app.post("/api/v2/hermes-memory/preview/{pid}/rollback")
    def v2_hermes_memory_rollback(pid: int):
        r = cmem.rollback_preview(kernel.store, pid)
        if not r.get("ok"):
            raise HTTPException(400, r.get("error", "回滚失败"))
        return r

    app.add_middleware(_AuthMiddleware)

    mount_dashboard(app, kernel)

    return app


# 默认实例，供 `uvicorn sylva.api:app` 直接启动。
app = create_app()
