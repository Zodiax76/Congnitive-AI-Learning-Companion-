"""Retrieval for "chat with the lecture": local embeddings + BM25, fused.

Chunks of ~120 words keep their locator. Each chunk is embedded once, when the lesson is
processed, by the local embedding model and stored L2-normalised in SQLite. A question is
answered from the chunks that score best on a blend of meaning (cosine similarity) and exact
wording (BM25), so both paraphrases and precise terms are found. Without the embedding model
the search is BM25 only.
"""
import logging
import os

import httpx
import numpy as np

from . import db, offline

log = logging.getLogger("companion.rag")

OLLAMA_HOST = os.environ.get("COMPANION_OLLAMA_HOST", "http://127.0.0.1:11435")
EMBED_MODEL = os.environ.get("COMPANION_EMBED_MODEL", "qwen3-embedding:0.6b")
SEMANTIC_WEIGHT = 0.6  # share of the score from meaning; the rest from wording


def embed(texts: list[str]) -> np.ndarray:
    """Normalised float32 vectors, one row per text. Raises when the local model is unavailable."""
    vectors = []
    for start in range(0, len(texts), 32):
        r = httpx.post(f"{OLLAMA_HOST}/api/embed", json={"model": EMBED_MODEL, "input": texts[start:start + 32],
                                                         "keep_alive": "30m"},
                       timeout=httpx.Timeout(600, connect=5))
        r.raise_for_status()
        vectors += r.json()["embeddings"]
    matrix = np.asarray(vectors, dtype=np.float32)
    return matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)


def chunks_for(segments: list[dict]) -> list[dict]:
    return [{"idx": i, "loc": c["loc"], "text": c["text"]}
            for i, c in enumerate(offline.build_chunks(offline.build_units(segments)))]


def index_lesson(lesson_id: int, segments: list[dict]) -> int:
    """Embed and store a lesson's chunks. Returns the number indexed (0 if embeddings are unavailable)."""
    chunks = chunks_for(segments)
    with db.connect() as conn:
        conn.execute("DELETE FROM chunk_embeddings WHERE lesson_id=?", (lesson_id,))
    if not chunks or not EMBED_MODEL:  # COMPANION_EMBED_MODEL="" turns semantic search off
        return 0
    try:
        vectors = embed([c["text"] for c in chunks])
    except Exception as exc:
        log.warning("lesson %s: embeddings unavailable, chat will use keyword search: %s", lesson_id, exc)
        return 0
    with db.connect() as conn:
        conn.executemany("INSERT INTO chunk_embeddings (lesson_id, idx, loc, text, vector) VALUES (?,?,?,?,?)",
                         [(lesson_id, c["idx"], c["loc"], c["text"], v.tobytes()) for c, v in zip(chunks, vectors)])
    return len(chunks)


def _stored(lesson_id: int) -> list[dict]:
    with db.connect() as conn:
        return db.all_(conn, "SELECT idx, loc, text, vector FROM chunk_embeddings WHERE lesson_id=? ORDER BY idx", lesson_id)


def search(question: str, sources: list[dict], k: int = 6) -> list[dict]:
    """Best chunks across sources: [{"title", "loc", "text", "score"}]. sources may carry "lesson_id"."""
    candidates, vectors = [], []
    for src in sources:
        rows = _stored(src["lesson_id"]) if src.get("lesson_id") else []
        if rows:
            for r in rows:
                candidates.append({"title": src["title"], "loc": r["loc"], "text": r["text"]})
                vectors.append(np.frombuffer(r["vector"], dtype=np.float32))
        else:
            for c in chunks_for(src["segments"]):
                candidates.append({"title": src["title"], "loc": c["loc"], "text": c["text"]})
                vectors.append(None)
    if not candidates:
        return []

    lexical = np.asarray(offline.BM25([c["text"] for c in candidates]).scores(question), dtype=np.float32)
    if lexical.max() > 0:
        lexical /= lexical.max()
    semantic = np.zeros(len(candidates), dtype=np.float32)
    if any(v is not None for v in vectors):
        try:
            q = embed([question])[0]
            semantic = np.asarray([float(v @ q) if v is not None else 0.0 for v in vectors], dtype=np.float32)
            semantic = np.clip(semantic, 0, None)
            if semantic.max() > 0:
                semantic /= semantic.max()
        except Exception as exc:
            log.warning("query embedding failed, keyword search only: %s", exc)
    weight = SEMANTIC_WEIGHT if semantic.any() else 0.0
    scores = weight * semantic + (1 - weight) * lexical
    ranked = np.argsort(-scores)[:k]
    return [{**candidates[i], "score": round(float(scores[i]), 4)} for i in ranked if scores[i] > 0]
