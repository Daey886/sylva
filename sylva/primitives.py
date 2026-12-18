"""
Sylva Primitives: The three foundational operations.
1. inject  - assemble structured context (Core + Checkpoint + Recall) before LLM call.
2. ingest  - atomic write facts/interactions into tree rings with idempotency.
3. ring    - consolidate memories, decay old ephemeral rings, and resolve conflicts.
"""

import hashlib
import logging
import time
from typing import Any

from sylva.core import SylvaStore, get_connection
from sylva.relations import relation_recall
from sylva.search import find_similar_pairs, hybrid_search, semantic_available

logger = logging.getLogger(__name__)


class SylvaKernel:
    """Sylva 认知微内核。"""

    def __init__(self, store: SylvaStore | None = None):
        self.store = store or SylvaStore()

    def inject(
        self,
        query: str = "",
        session_id: str | None = None,
        max_chars: int = 4000,
        recall_limit: int = 5,
    ) -> dict[str, Any]:
        """请求前组装上下文：分预算严格生效，Mental 按相关性选择，无关查询可 0 召回。"""
        max_chars = max(100, int(max_chars))
        budget = {
            "core": int(max_chars * 0.15), "mental": int(max_chars * 0.30),
            "checkpoint": int(max_chars * 0.10), "rings": int(max_chars * 0.35),
            "relations": max_chars - int(max_chars * 0.90),
        }
        blocks: dict[str, str] = {}
        truncated = False

        def fit(name: str, header: str, lines: list[str]) -> str:
            nonlocal truncated
            if not lines:
                return ""
            full = header + "\n" + "\n".join(lines)
            if len(full) <= budget[name]:
                return full
            truncated = True
            return full[: max(0, budget[name] - 1)] + "…" if budget[name] > 1 else ""

        cores = self.store.list_cores()
        if cores:
            blocks["core"] = fit("core", "[Core Memory]",
                                 [f"- {k}: {v}" for k, v in cores.items()])

        # Mental：红线/边界优先，其余按与 query 的词面相关性排序，预算内截取
        mentals = self.store.list_mental_models(only_active=True)
        qgrams = {query[i:i+2] for i in range(max(0, len(query) - 1))} if query else set()
        def mscore(m):
            text = m["topic"] + m["principle"] + (m.get("rationale") or "")
            overlap = sum(1 for g in qgrams if g in text)
            base = {"redline": 100, "boundary": 90}.get(m["module"], 0)
            return base + overlap * 10 + min(float(m.get("hit_count") or 0), 5)
        ranked = sorted(mentals, key=mscore, reverse=True)
        # 非红线/边界且与 query 零重叠时不注入（query 为空时只注入红线/边界）
        selected = [m for m in ranked
                    if m["module"] in ("redline", "boundary") or mscore(m) >= 10][:10]
        mental_lines, mentals_selected = [], []
        used = len("[Mental Models & Redlines]")
        for m in selected:
            line = f"- [{m['module'].upper()}] {m['topic']}: {m['principle']}"
            if used + len(line) + 1 > budget["mental"]:
                truncated = True
                continue
            mental_lines.append(line); mentals_selected.append(
                {"id": m["id"], "module": m["module"], "topic": m["topic"],
                 "score": mscore(m)})
            used += len(line) + 1
        if mental_lines:
            blocks["mental"] = "[Mental Models & Redlines]\n" + "\n".join(mental_lines)
            for ms in mentals_selected:
                try:
                    self.store.record_mental_hit(ms["id"])
                except Exception:
                    logger.debug("record_mental_hit failed", exc_info=True)

        cp_context = None
        if session_id:
            cp_context = self.store.get_checkpoint(session_id)
        elif session_id is None:
            latest = self.store.get_latest_checkpoint()
            if latest:
                cp_context = f"[Last Session: {latest[0]}]\n{latest[1]}"
        if cp_context:
            blocks["checkpoint"] = fit("checkpoint", "[Checkpoint]", [cp_context])

        matches: list[dict] = []
        if query and query.strip():
            matches = hybrid_search(self.store, query, limit=recall_limit)
            if matches:
                blocks["rings"] = fit(
                    "rings", "[Relevant Tree Rings]",
                    [f"- ({m['ring_type']}) {m['content']}" for m in matches])
                try:
                    import time as _t
                    with get_connection(self.store.db_path) as conn:
                        for m in matches:
                            conn.execute(
                                "UPDATE rings SET recall_count=COALESCE(recall_count,0)+1,"
                                "last_recalled_at=? WHERE id=?", (_t.time(), m["id"]))
                except Exception:
                    logger.debug("recall_count update failed", exc_info=True)

        rel_lines: list[str] = []
        if query and query.strip():
            rel_lines = relation_recall(self.store, query)
            if rel_lines:
                blocks["relations"] = fit("relations", "[Entity Relations]",
                                           [f"- {r}" for r in rel_lines])

        ordered = [blocks[k] for k in ("core", "mental", "checkpoint", "rings", "relations")
                   if blocks.get(k)]
        full_context = "\n\n".join(ordered).strip()
        if len(full_context) > max_chars:  # 分隔符兜底，严格不超限
            full_context = full_context[:max_chars]
            truncated = True
        return {
            "context": full_context,
            "char_count": len(full_context),
            "max_chars": max_chars,
            "budget": budget,
            "breakdown": {k: len(v) for k, v in blocks.items() if v},
            "truncated": truncated,
            "has_core": bool(cores),
            "has_checkpoint": bool(cp_context),
            "mental_model_count": len(mentals_selected),
            "mental_total_active": len(mentals),
            "mentals_selected": mentals_selected,
            "recalled_count": len(matches),
            "recalled": [{"id": m["id"], "ring_type": m["ring_type"],
                          "score": m.get("score"), "match": m.get("match"),
                          "preview": m["content"][:120]} for m in matches],
            "relation_count": len(rel_lines),
        }

    def ingest(
        self,
        content: str,
        ring_type: str = "fact",
        importance: float = 1.0,
    ) -> bool:
        """原语二：原子写入年轮。
        返回 True 表示成功写入，False 表示已存在（防重复）。
        """
        clean_content = content.strip()
        if not clean_content:
            return False

        ring_hash = hashlib.sha256(clean_content.encode("utf-8")).hexdigest()
        written = self.store.add_ring(
            ring_type=ring_type,
            content=clean_content,
            ring_hash=ring_hash,
            importance=importance,
        )
        return written

    def ring_consolidate(
        self,
        ttl_days: float = 30.0,
        similarity_threshold: float = 0.92,
    ) -> dict[str, int]:
        """原語三：年輪整理 (Consolidate)。遺忘衰減 + 語義去重合併，保持年輪緻密。"""
        cutoff = time.time() - ttl_days * 86400.0
        merged_count = 0

        # 1. 遺忘衰減：清理過期低權重交互年輪
        with get_connection(self.store.db_path) as conn:
            cur = conn.execute(
                "UPDATE rings SET status='archived',consolidated=1,decayed_at=? "
                "WHERE ring_type='interaction' AND importance < 0.5 AND created_at < ? "
                "AND COALESCE(status,'active')='active';",
                (time.time(), cutoff),
            )
            decayed_count = max(0, cur.rowcount)

        # 2. 語義去重合併：相似年輪保留權重高/更新者
        if semantic_available():
            try:
                rings = self.store.get_rings_with_embedding()
                by_id = {r["id"]: r for r in rings}
                merged: set[int] = set()
                for id_a, id_b, _sim in sorted(
                    find_similar_pairs(rings, threshold=similarity_threshold),
                    key=lambda p: -p[2],
                ):
                    if id_a in merged or id_b in merged:
                        continue
                    a, b = by_id[id_a], by_id[id_b]
                    loser = id_b if (a["importance"], a["created_at"]) >= (
                        b["importance"], b["created_at"]) else id_a
                    winner = id_a if loser == id_b else id_b
                    with get_connection(self.store.db_path) as conn:
                        conn.execute(
                            "UPDATE rings SET status='superseded',consolidated=1,"
                            "supersedes_id=?,decayed_at=? WHERE id=?;",
                            (winner, time.time(), loser))
                    merged.add(loser)
                    merged_count += 1
            except (OSError, RuntimeError, ImportError, ValueError):
                pass  # 語義去重失敗降級：只做遺忘衰減

        return {"decayed_rings": decayed_count, "merged_rings": merged_count}
