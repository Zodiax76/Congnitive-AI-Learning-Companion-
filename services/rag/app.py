"""RAG engine: the only owner of the vector database.

index   chunk a lecture (~120-word passages that keep their timestamps or page; a passage never
        spans two pages), embed each with the
        local embedding model, store them in the vector DB.
search  rank passages for a question by a blend of meaning (cosine similarity of embeddings) and
        wording (BM25), so both paraphrases and exact terms are found. Lessons without stored
        vectors (or with the embedding model down) are searched by wording alone.
"""
import logging
import time

from fastapi import Depends
from pydantic import BaseModel, Field

from companion import chunking, offline, retrieval
from platform_core import auth, logs, metrics, models, vectors
from platform_core.service import create_app

log = logging.getLogger("companion.rag")
# On the platform's registry, so /metrics exports it (before section 15 it sat on the default one and wasn't).
RAG_QUERIES = metrics.RAG_QUERIES


def _check_store():
    return True, f"{vectors.store().describe()}: {vectors.store().count()} passages"


def _check_embedder():
    e = models.embedder()
    return e.available(), e.name if e.available() else f"{e.name or 'no embedding model'} unavailable: keyword search only"


app = create_app("rag", "Cognitive Companion — RAG engine",
                 {"vector_store": (_check_store, True), "embedding_model": (_check_embedder, False)},
                 on_shutdown=vectors.reset)   # embedded Qdrant must be closed explicitly
internal = [Depends(auth.require_service)]


META = ("chunk_id", "document_id", "lecture_id", "chapter_id", "section_id", "topic", "source_type", "page_number",
        "page_end", "timestamp_start", "timestamp_end", "words")


def chunks_for(segments: list[dict], source_type: str = "", lesson_id: int | None = None, document_id: str | None = None,
               embed=None) -> tuple[list[dict], dict]:
    """Semantic chunks (companion/chunking.py) with an index number, and the structure found."""
    chunks, structure = chunking.analyse(segments, source_type, lesson_id, document_id, embed=embed)
    return [{"idx": i, **chunking.public(c)} for i, c in enumerate(chunks)], structure


def _hit(src, passage: dict) -> dict:
    return {"title": src.title, "lesson_id": src.lesson_id, "loc": passage["loc"],
            "end_loc": passage.get("end_loc") or passage["loc"], "page": passage.get("page"), "text": passage["text"],
            **{k: passage.get(k) for k in META}}


class IndexIn(BaseModel):
    lesson_id: int
    segments: list[dict]
    source_type: str = ""
    document_id: str | None = None


@app.post("/internal/index", dependencies=internal)
def index(body: IndexIn):
    store = vectors.store()
    store.delete(body.lesson_id)
    embedder = models.embedder()
    embed = embedder.embed if embedder.available() else None
    try:
        chunks, structure = chunks_for(body.segments, body.source_type, body.lesson_id, body.document_id, embed=embed)
    except models.ModelError as exc:   # the embedder failed part-way: segment by wording instead
        log.warning("lesson %s: embedding for segmentation failed, using wording: %s", body.lesson_id, exc)
        chunks, structure = chunks_for(body.segments, body.source_type, body.lesson_id, body.document_id)
        embed = None
    if not chunks or embed is None:
        return {"indexed": 0, "structure": structure,
                "reason": "no text" if not chunks else "embedding model unavailable"}
    try:
        matrix = embedder.embed([chunking.embedding_text(c) for c in chunks])
    except models.ModelError as exc:
        log.warning("lesson %s: embedding failed: %s", body.lesson_id, exc)
        return {"indexed": 0, "structure": structure, "reason": str(exc)}
    with metrics.Timer(metrics.VECTOR_SECONDS, operation="upsert"), \
            logs.span("vector.upsert", lesson_id=body.lesson_id, passages=len(chunks)):
        store.upsert(body.lesson_id, [{**c, "vector": v} for c, v in zip(chunks, matrix)])
    return {"indexed": len(chunks), "structure": structure, "model": embedder.name, "dimensions": int(matrix.shape[1])}


@app.get("/internal/index/{lesson_id}/passages", dependencies=internal)
def passages(lesson_id: int):
    return [{k: v for k, v in p.items() if k != "vector"} for p in vectors.store().passages(lesson_id)]


@app.post("/internal/index/{lesson_id}/delete", dependencies=internal)
def delete(lesson_id: int):
    vectors.store().delete(lesson_id)
    return {"ok": True}


class Source(BaseModel):
    lesson_id: int | None = None
    title: str
    segments: list[dict] = Field(default_factory=list)


class SearchIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    sources: list[Source]
    k: int = Field(default=6, ge=1, le=50)
    mode: str = Field(default="hybrid", pattern="^(hybrid|dense|bm25)$")
    lexical_query: str | None = Field(default=None, max_length=8000)   # graph-aided retrieval (brief section 9)


@app.post("/internal/search", dependencies=internal)
def search(body: SearchIn):
    """Query embedding → vector search (blended with BM25) → the most relevant passages."""
    store = vectors.store()
    candidates, vecs = [], []
    started = time.perf_counter()
    for src in body.sources:
        with metrics.Timer(metrics.VECTOR_SECONDS, operation="read"):
            stored = store.passages(src.lesson_id) if src.lesson_id is not None else []
        if stored:
            for p in stored:
                candidates.append(_hit(src, p))
                vecs.append(p["vector"])
        else:
            for c in chunks_for(src.segments, lesson_id=src.lesson_id)[0]:
                candidates.append(_hit(src, c))
                vecs.append(None)
    if not candidates:
        return {"hits": [], "mode": "none"}
    query = None
    if any(v is not None for v in vecs) and models.embedder().available():
        try:
            query = models.embedder().embed([body.question])[0]
        except models.ModelError as exc:
            log.warning("query embedding failed, keyword search only: %s", exc)
    hits, mode = retrieval.rank(body.question, candidates, vecs, query, k=body.k, mode=body.mode, lexical_query=body.lexical_query)
    RAG_QUERIES.labels(mode=mode).inc()
    logs.event("rag.search", "ok", (time.perf_counter() - started) * 1000, mode=mode, candidates=len(candidates),
               hits=len(hits), lessons=len(body.sources), query_embedded=query is not None)
    return {"hits": hits, "mode": "keywords" if mode == "bm25" and body.mode != "bm25" else mode}


@app.get("/internal/stats", dependencies=internal)
def stats():
    e = models.embedder()
    return {"vector_store": vectors.store().describe(), "passages": vectors.store().count(),
            "embedding_model": e.name, "embedding_available": e.available()}
