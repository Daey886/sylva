"""Hermes 核心记忆整理测试：全部使用临时文件，不触碰真实 MEMORY.md/USER.md。"""
import json
from pathlib import Path

from sylva import core_memory as cmem
from sylva.core import SylvaStore


def _setup(tmp_path):
    base = tmp_path / "memories"; base.mkdir()
    (base / "MEMORY.md").write_text("偏好简体中文。\n\n临时任务：明天买票。\n\n项目背景：Sylva 记忆引擎。")
    (base / "USER.md").write_text("身份：个人用户。\n\n红线：不泄露密钥。")
    store = SylvaStore(tmp_path / "sylva.db")
    return base, store


def _fake_llm(messages, temperature=0.2, max_tokens=4096):
    return json.dumps({"files": {
        "MEMORY.md": {"compressed": "偏好简体中文。\n\n项目背景：Sylva 记忆引擎。",
                      "decisions": [{"action": "move_to_sylva", "summary": "临时任务", "reason": "过期"}],
                      "risks": ["移出项需确认"]},
        "USER.md": {"compressed": "身份：个人用户。\n\n红线：不泄露密钥。",
                    "decisions": [], "risks": []}},
        "moved": [{"content": "临时任务：明天买票。", "ring_type": "fact"}]},
        ensure_ascii=False), ""


def test_scan_and_preview_reject(tmp_path):
    base, store = _setup(tmp_path)
    s = cmem.scan(base)["files"]
    assert s["MEMORY.md"]["entries"] == 3 and s["MEMORY.md"]["limit"] == 2200
    assert s["USER.md"]["usage"] > 0
    r = cmem.generate_preview(store, base=base, llm_fn=_fake_llm)
    assert r["ok"] and r["summary"]["MEMORY.md"]["after_chars"] < r["summary"]["MEMORY.md"]["before_chars"]
    # 预览不改原文件
    assert "临时任务" in (base / "MEMORY.md").read_text()
    prev = cmem.get_preview(store, r["id"])
    assert "临时任务" in prev["payload"]["files"]["MEMORY.md"]["diff"]
    assert cmem.reject_preview(store, r["id"])["ok"]
    assert not cmem.apply_preview(store, r["id"])["ok"]


def test_preview_parse_failure(tmp_path):
    base, store = _setup(tmp_path)
    r = cmem.generate_preview(store, base=base, llm_fn=lambda *a, **k: ("不是JSON", ""))
    assert not r["ok"]


def test_apply_backup_and_rollback(tmp_path):
    base, store = _setup(tmp_path)
    orig = (base / "MEMORY.md").read_text()
    r = cmem.generate_preview(store, base=base, llm_fn=_fake_llm)
    applied = cmem.apply_preview(store, r["id"])
    assert applied["ok"] and Path(applied["backup_path"], "MEMORY.md").exists()
    assert "临时任务" not in (base / "MEMORY.md").read_text()
    assert applied["moved_queued"] == 1  # 移出项进 Sylva 待审核
    assert cmem.rollback_preview(store, r["id"])["ok"]
    assert (base / "MEMORY.md").read_text() == orig
