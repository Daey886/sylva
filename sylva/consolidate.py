"""Sylva Sleep Consolidation：夜間睡眠記憶昇華（補全 Consolidate 原語的「昇華」環）。

掃描低價值情景碎片（interaction + 低 importance），用 LLM 聚類歸納為穩定的
語義記憶（fact 年輪），原碎片標記 consolidated 歸檔。未配置 LLM 時優雅降級
為空操作，不阻塞核心記憶閉環。
"""

import hashlib
import json
from typing import Any

from sylva.core import SylvaStore
from sylva.governance import audit, enqueue_review, job_finish, job_start
from sylva.llm import SYLVA_PERSONA, complete_with_status, llm_available

_SLEEP_PROMPT = """以下是一組低頻情景記憶碎片，請分析並歸納：
1. 提取 1-3 條穩定的語義記憶（客觀事實）。
2. 若發現用戶的糾正、批評、禁忌、踩坑教訓或長期目標/偏好，提煉為心智條目 (mental_models)。

只輸出嚴格的 JSON 物件，格式如下：
{{{{
  "facts": [{{"content": "客觀語義事實"}}],
  "mentals": [
    {{{{
      "module": "preference" | "redline" | "goal" | "boundary",
      "topic": "簡短主題詞(如 actual_budget, code_style)",
      "principle": "核心準則或紅線要求",
      "rationale": "歷史踩坑或由來"
    }}}}
  ]
}}}}
若無可歸納的條目，對應陣列為空 []。不得輸出多餘文字。

碎片：
{fragments}
"""


def _parse_json_dict(raw: str) -> dict | list:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        parts = cleaned.split("```")
        cleaned = parts[1].lstrip("json").strip() if len(parts) >= 2 else cleaned
    try:
        data = json.loads(cleaned)
    except ValueError:
        return {}
    return data if isinstance(data, (dict, list)) else {}


def sleep_consolidate(store: SylvaStore, limit: int = 50) -> dict:
    """睡眠整理：结果进待审核，不直接生效/归档；失败明确记录 job 并返回 status=failed。"""
    job_id = job_start(store, "sleep")
    fragments = store.get_low_frequency_rings(limit=limit)
    base = {"fragments": len(fragments), "sublimated": 0, "consolidated": 0,
            "mentals": 0, "queued": 0, "job_id": job_id}
    if not llm_available():
        result = {**base, "status": "failed", "error": "未配置 LLM API Key"}
        job_finish(store, job_id, "failed", result)
        return result
    if not fragments:
        result = {**base, "status": "ok", "error": ""}
        job_finish(store, job_id, "ok", result)
        return result
    fragment_lines = "\n".join(f"- {f['content']}" for f in fragments)
    raw, error = complete_with_status(
        [{"role": "system", "content": SYLVA_PERSONA + "此刻你作为夜间沉睡者。只输出 JSON。"},
         {"role": "user", "content": _SLEEP_PROMPT.format(fragments=fragment_lines)}],
        temperature=0.4, max_tokens=1024)
    if error or not raw:
        result = {**base, "status": "failed", "error": error or "LLM 返回为空"}
        job_finish(store, job_id, "failed", result)
        audit(store, "sleep_failed", "job", job_id, result["error"])
        return result
    data = _parse_json_dict(raw)
    if not data:
        result = {**base, "status": "failed", "error": "LLM 输出无法解析为 JSON"}
        job_finish(store, job_id, "failed", result)
        return result
    facts = data if isinstance(data, list) else data.get("facts", [])
    mentals = [] if isinstance(data, list) else data.get("mentals", [])
    queued = 0
    for item in facts:
        content = str(item.get("content", "")).strip() if isinstance(item, dict) else ""
        if content and enqueue_review(store, "fact", {"content": content, "ring_type": "fact"},
                                      source="sleep") is not None:
            queued += 1
    for m in mentals:
        if isinstance(m, dict) and m.get("principle"):
            mod = str(m.get("module", "preference")).lower()
            if mod not in ("preference", "redline", "goal", "boundary"):
                mod = "preference"
            if enqueue_review(store, "mental",
                              {"module": mod, "topic": str(m.get("topic", "general")),
                               "principle": str(m["principle"]).strip(),
                               "rationale": str(m.get("rationale", ""))},
                              source="sleep") is not None:
                queued += 1
    # 不标记 consolidated、不直接生效：等用户在待审核中确认
    result = {**base, "status": "ok", "error": "", "queued": queued}
    job_finish(store, job_id, "ok", result)
    audit(store, "sleep_queued", "job", job_id, f"queued={queued}")
    return result
