"""Ranking passages for a question: dense (embeddings), sparse (BM25) or both.

    rank(question, passages, vectors, query_vector, k, mode) -> hits

Each hit keeps the passage's metadata and adds three scores:
    cosine  similarity of meaning, -1..1 (None when the passage has no vector)
    bm25    the raw BM25 score for the question's words
    score   what the hits are ordered by: for "hybrid", 0.8 × normalised cosine + 0.2 × normalised BM25

The RAG service uses this for every search; the evaluation (tools/evaluate_rag.py) uses the same
function to compare the three modes, so the numbers describe the code that answers students.
"""
import numpy as np

from . import offline

SEMANTIC_WEIGHT = 0.8   # chosen by the weight sweep in docs/phase-6/RAG.md (was 0.6 in Phase 2)
MODES = ("hybrid", "dense", "bm25")


def rank(question: str, passages: list[dict], vectors: list, query_vector=None, k: int = 6, mode: str = "hybrid",
         lexical_query: str | None = None) -> tuple[list[dict], str]:
    """(top-k hits, the mode actually used: falls back to bm25 when there are no vectors).

    lexical_query, when given, is what BM25 scores instead of the question; graph-aided retrieval
    passes the question plus its concepts' graph neighbours. The embedding is always of the question."""
    if not passages:
        return [], "none"
    bm25 = np.asarray(offline.BM25([p["text"] for p in passages]).scores(lexical_query or question), dtype=np.float32)
    cosine = np.full(len(passages), np.nan, dtype=np.float32)
    have_vectors = query_vector is not None and any(v is not None for v in vectors)
    if have_vectors:
        q = np.asarray(query_vector, dtype=np.float32)
        cosine = np.asarray([float(np.dot(v, q)) if v is not None and len(v) == len(q) else np.nan for v in vectors],
                            dtype=np.float32)
    used = mode if have_vectors else "bm25"

    def norm(x):
        x = np.nan_to_num(x, nan=0.0).clip(0, None)
        return x / x.max() if x.max() > 0 else x

    if used == "dense":
        scores = norm(cosine)
    elif used == "bm25":
        scores = norm(bm25)
    else:
        scores = SEMANTIC_WEIGHT * norm(cosine) + (1 - SEMANTIC_WEIGHT) * norm(bm25)
    order = np.argsort(-scores)[:k]
    hits = []
    for i in order:
        if scores[i] <= 0:
            continue
        hits.append({**passages[i], "score": round(float(scores[i]), 4), "bm25": round(float(bm25[i]), 4),
                     "cosine": None if np.isnan(cosine[i]) else round(float(cosine[i]), 4)})
    return hits, used


CANDIDATES = 20   # how many passages retrieval hands the re-ranker, which keeps the best k


def rerank(question: str, hits: list[dict], k: int, reranker) -> tuple[list[dict], dict]:
    """(the best k hits by the re-ranker's score, what happened). Each hit keeps its retrieval scores and gains
    `rerank_score` and `retrieval_rank`; with no re-ranker, or nothing to choose between, the order stays.
    Used by the chat pipeline's rerank_passages hook and by tools/evaluate_rag.py, so both measure one thing."""
    info = {"reranker": getattr(reranker, "name", None), "candidates": len(hits), "kept": min(k, len(hits)), "moved": 0}
    if reranker is None or len(hits) <= 1:
        return hits[:k], info
    scores = reranker.score(question, [h["text"] for h in hits])
    ranked = sorted(({**h, "rerank_score": round(s, 4), "retrieval_rank": i + 1} for i, (h, s) in enumerate(zip(hits, scores))),
                    key=lambda h: -h["rerank_score"])[:k]
    info["moved"] = sum(1 for new, h in enumerate(ranked, 1) if h["retrieval_rank"] != new)
    info["promoted"] = sum(1 for h in ranked if h["retrieval_rank"] > k)   # came from beyond the top k
    return ranked, info
