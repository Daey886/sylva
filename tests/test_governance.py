"""治理层测试：预算、审核、回收站、合并、睡眠失败可见、cookie 登录。"""
from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from sylva import governance as gov
from sylva.api import create_app
from sylva.consolidate import sleep_consolidate
from sylva.core import SylvaStore
from sylva.primitives import SylvaKernel


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.delenv("SYLVA_LLM_API_KEY", raising=False)
    monkeypatch.setenv("SYLVA_HOME", str(tmp_path))
    return SylvaStore(tmp_path / "test.db")


def _ring(store, content, ring_type="fact", importance=1.0):
    h = hashlib.sha256(content.encode()).hexdigest()
    store.add_ring(ring_type, content, h, importance)
    return gov.list_memories(store, query=content[:6])["items"][0]["id"]


def test_inject_budget_strict_and_mental_relevance(store):
    for i in range(24):
        store.add_mental_model("preference", f"topic{i}", "无关偏好内容" * 20, "")
    store.add_mental_model("redline", "safety", "不得泄露密钥", "")
    _ring(store, "用户喜欢用 SQLite 存储个人记忆数据")
    kernel = SylvaKernel(store)
    r = kernel.inject(query="SQLite 存储", max_chars=1000)
    assert r["char_count"] <= 1000
    assert r["mental_model_count"] < 24
    assert any(m["topic"] == "safety" for m in r["mentals_selected"])
    assert r["breakdown"]


def test_memory_edit_archive_restore_trash_merge(store):
    a = _ring(store, "第一条记忆内容甲")
    b = _ring(store, "第二条记忆内容乙")
    assert gov.update_memory(store, a, content="第一条记忆已修订")
    assert gov.set_memory_status(store, a, "archived")
    assert gov.list_memories(store, status="archived")["total"] == 1
    assert gov.set_memory_status(store, a, "active")
    r = gov.merge_memories(store, [a, b], "合并后的记忆")
    assert r["ok"] and gov.get_memory(store, b)["status"] == "superseded"
    assert gov.set_memory_status(store, a, "trash")
    assert gov.list_memories(store, status="trash")["total"] == 1
    assert gov.set_memory_status(store, a, "active")


def test_review_queue_accept_reject(store):
    rid = gov.enqueue_review(store, "fact", {"content": "待审核事实丙"}, source="sleep")
    assert rid and gov.list_review(store)[0]["id"] == rid
    assert gov.enqueue_review(store, "fact", {"content": "待审核事实丙"}) is None
    assert gov.resolve_review(store, rid, True)["ok"]
    assert gov.list_memories(store, query="待审核事实丙")["total"] == 1
    rid2 = gov.enqueue_review(store, "mental", {"module": "preference", "topic": "t",
                                                "principle": "不应生效"})
    assert gov.resolve_review(store, rid2, False)["ok"]
    assert not any(m["principle"] == "不应生效"
                   for m in store.list_mental_models(only_active=False))


def test_sleep_failure_visible(store):
    _ring(store, "低频碎片一", "interaction", 0.3)
    r = sleep_consolidate(store)
    assert r["status"] == "failed" and r["error"]
    assert gov.overview(store)["last_sleep"]["status"] == "failed"
    # 失败不归档原碎片
    assert gov.list_memories(store, status="active")["total"] == 1


def test_cookie_login_and_no_query_token(tmp_path, monkeypatch):
    monkeypatch.setenv("SYLVA_AUTH_TOKEN", "tok123")
    monkeypatch.setenv("SYLVA_HOME", str(tmp_path))
    client = TestClient(create_app(tmp_path / "t.db"))
    assert client.get("/api/v2/overview?key=tok123").status_code == 401
    assert client.post("/api/v2/auth/login", json={"token": "wrong"}).status_code == 401
    r = client.post("/api/v2/auth/login", json={"token": "tok123"})
    assert r.status_code == 200 and "httponly" in r.headers.get("set-cookie", "").lower()
    assert client.get("/api/v2/overview").status_code == 200
    assert client.get("/health").json() == {"status": "ok", "service": "sylva"}
