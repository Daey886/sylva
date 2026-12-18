"""Sylva Search: 雙軌檢索（FTS5 關鍵詞 + FastEmbed 語義向量）。

語義召回為可選增強：未裝 fastembed 時優雅降級純 FTS5；向量以 float32 BLOB 存
SQLite 單庫，內存暴力餘弦（個人規模毫秒級），不引入重型向量數據庫。
"""

import re
import struct

from sylva.core import SylvaStore

MODEL_NAME = "BAAI/bge-small-zh-v1.5"
_embedder = None


def semantic_available() -> bool:
    try:
        import fastembed  # noqa: F401

        return True
    except ImportError:
        return False


def _get_embedder():
    """懶加載 FastEmbed 嵌入器（首次調用才初始化，模型常駐記憶體）。"""
    global _embedder
    if _embedder is None:
        from fastembed import TextEmbedding

        _embedder = TextEmbedding(model_name=MODEL_NAME)
    return _embedder


def encode(texts: list[str]) -> list[list[float]]:
    return [vec.tolist() for vec in _get_embedder().embed(texts)]


def pack(vec: list[float]) -> bytes:
    """float32 向量序列化為 BLOB。"""
    return struct.pack(f"{len(vec)}f", *vec)


def unpack(blob: bytes) -> list[float]:
    """BLOB 反序列化為 float 向量。"""
    return list(struct.unpack(f"{len(blob) // 4}f", blob))


def cosine(a: list[float], b: list[float]) -> float:
    """餘弦相似度，含零向量保護。"""
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def _ensure_embeddings(store: SylvaStore) -> None:
    pending = store.get_rings_without_embedding()
    if not pending:
        return
    vecs = encode([ring["content"] for ring in pending])
    for ring, vec in zip(pending, vecs):
        store.set_embedding(ring["id"], pack(vec))


SEMANTIC_THRESHOLD = 0.55
# 语义相似度在 0.50-0.55 之间时，必须同时有词面证据才接受；
# 低于 0.50 一律不靠语义补满。FTS 的 trigram OR 很容易被乱码的
# 3 字碎片（如 qwerty... 中的 ert）和常见词（不存在）触发，因此
# FTS 候选还要过词面证据门，不能只看 bm25 rank。
SEMANTIC_SOFT_THRESHOLD = 0.50

_ASCII_STOPWORDS = {
    "the", "and", "for", "with", "what", "how", "why", "when", "where",
    "which", "please", "tell", "about", "this", "that", "from", "into",
    "your", "you", "are", "was", "were", "have", "has", "can", "could",
    "should", "would", "does", "did", "not", "but", "all", "any",
}
_GENERIC_PHRASES = {
    "不存在", "不存在的", "没有", "什么", "怎么", "如何", "为什么",
    "请问", "帮我", "一下", "这个", "那个", "是否", "可以", "是不是",
    "有没有", "之前", "现在", "时候", "问题", "事情", "东西",
}


def _query_terms(query: str) -> list[str]:
    """把 query 切成可核验的词面证据词。

    ASCII 词按词切；CJK 短串（<=6 字）整串为词，长句不硬切，
    改由 _lexical_evidence 用 >=4 字连续子串核验，避免把长句切成
    trigram 后被常见碎片误触发。
    """
    terms: list[str] = []
    for tok in re.findall(r"[A-Za-z][A-Za-z0-9_-]*|\d+|[\u4e00-\u9fff]+", query):
        low = tok.lower()
        if low in _ASCII_STOPWORDS:
            continue
        if re.fullmatch(r"[\u4e00-\u9fff]+", tok):
            if len(tok) <= 6:
                terms.append(tok)
            continue
        if len(tok) >= 3 or tok.isdigit():
            terms.append(low)
    return list(dict.fromkeys(terms))


def _lexical_evidence(query: str, content: str) -> dict:
    """评估一条候选记忆与 query 的词面证据强度。

    passed 规则（任一满足）：
    - >=2 个有意义词精确命中；
    - 1 个词命中且词面覆盖率 >=30%（或 query 本身只有 <=2 个词）；
    - 存在 >=4 字的非通用连续子串命中（长句 query 的关键词组）；
    - 单词 query 精确命中（用户明确在查这个词）。
    仅 trigram 碎片命中、仅通用词命中均不通过。
    """
    terms = _query_terms(query)
    text = content.lower()
    hits = [t for t in terms if t.lower() in text]
    meaningful_hits = [t for t in hits if t not in _GENERIC_PHRASES]
    total = sum(len(t) for t in terms if t not in _GENERIC_PHRASES)
    covered = sum(len(t) for t in meaningful_hits)
    coverage = covered / total if total else 0.0

    compact = re.sub(r"[^\w\u4e00-\u9fff]", "", query.lower())[:200]
    longest = max((len(t) for t in hits), default=0)
    substring_hit = False
    if len(compact) >= 4:
        grams = {compact[i:i + 4] for i in range(len(compact) - 3)}
        good = [g for g in grams if g not in _GENERIC_PHRASES and g in text]
        if good:
            substring_hit = True
            longest = max(longest, 4)

    single_term_query = len(terms) == 1 and len(compact) <= 8
    passed = (
        len(meaningful_hits) >= 2
        or (len(meaningful_hits) == 1
            and (coverage >= 0.30 or len(terms) <= 2))
        or substring_hit
        or (single_term_query and bool(hits))
    )
    return {"passed": passed, "coverage": coverage, "hits": hits,
            "meaningful_hits": meaningful_hits, "longest": longest,
            "terms": terms}


def _fts_score(evidence: dict, ring: dict) -> float:
    """把词面证据校准成 0.58-0.98 的可读分数（bm25 量纲不直观）。"""
    score = 0.58 + 0.32 * min(evidence["coverage"], 1.0)
    if len(evidence["meaningful_hits"]) >= 2:
        score += 0.04
    if ring.get("ring_type") in ("fact", "rule", "decision"):
        score += 0.03
    score += 0.02 * min(float(ring.get("importance") or 0.0), 1.0)
    return round(min(score, 0.98), 4)


def hybrid_search(store: SylvaStore, query: str, limit: int = 5,
                  semantic_threshold: float = SEMANTIC_THRESHOLD) -> list[dict]:
    """双轨召回：FTS 词面证据门 + 语义阈值，弱匹配不强行补满。"""
    candidates = store.search_fts(query, limit=min(max(limit * 4, limit), 50))
    results: list[dict] = []
    for r in candidates:
        ev = _lexical_evidence(query, r["content"])
        if not ev["passed"]:
            continue
        r["score"] = _fts_score(ev, r)
        hit_text = "、".join(ev["meaningful_hits"][:3]) or "连续子串"
        r["match"] = f"全文命中（{hit_text}，覆盖 {ev['coverage']:.0%}）"
        results.append(r)
    results.sort(key=lambda r: (-r["score"], float(r.get("rank") or 0.0)))
    results = results[:limit]
    if not query.strip() or not semantic_available() or len(results) >= limit:
        return results
    try:
        _ensure_embeddings(store)
        rings = store.get_rings_with_embedding()
        if not rings:
            return results
        qvec = encode([query])[0]
        seen = {m["id"] for m in results}
        scored: list[tuple[float, dict]] = []
        try:
            import numpy as np  # type: ignore
            q_arr = np.array(qvec, dtype=np.float32)
            q_norm = np.linalg.norm(q_arr)
            if q_norm > 1e-12:
                q_arr /= q_norm
            matrix = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rings])
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            matrix = matrix / np.maximum(norms, 1e-12)
            sims = matrix @ q_arr
            scored = [(float(sims[i]), rings[i]) for i in np.argsort(-sims)]
        except ImportError:
            scored = sorted(
                ((cosine(qvec, unpack(ring["embedding"])), ring) for ring in rings),
                key=lambda pair: -pair[0],
            )
        for sim, ring in scored:
            if len(results) >= limit or sim < SEMANTIC_SOFT_THRESHOLD:
                break
            if ring["id"] in seen:
                continue
            # 0.50-0.55 软区间必须有词面证据；>=阈值才纯语义接受。
            # 乱码 query 语义相似度可达 ~0.52，靠这条挡住。
            if sim < semantic_threshold and not _lexical_evidence(
                    query, ring["content"])["passed"]:
                continue
            ring_copy = dict(ring)
            ring_copy.pop("embedding", None)
            ring_copy["score"] = round(float(sim), 4)
            ring_copy["match"] = f"语义相似 {float(sim):.2f}"
            results.append(ring_copy)
            seen.add(ring["id"])
    except (OSError, RuntimeError, ImportError, ValueError):
        return results
    return results


def find_similar_pairs(rings: list[dict], threshold: float = 0.92) -> list[tuple[int, int, float]]:
    """找出語義相似度超閾值的年輪對 (id_a, id_b, similarity)，用於去重合併。"""
    if len(rings) < 2:
        return []
    import numpy as np  # type: ignore
    ids = [r["id"] for r in rings]
    m = np.stack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rings])
    m = m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12)
    sim = m @ m.T
    return [
        (ids[i], ids[j], float(sim[i, j]))
        for i in range(len(rings))
        for j in range(i + 1, len(rings))
        if sim[i, j] > threshold
    ]
