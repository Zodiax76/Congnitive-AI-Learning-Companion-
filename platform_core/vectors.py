"""Vector database for lecture passages.

Default backend: Qdrant. Embedded on one machine (a folder under data/), or a Qdrant server in the
container deployment (COMPANION_QDRANT_URL). Embedded Qdrant allows one process at a time, which
is why only the RAG service opens it. Fallback "sqlite" keeps vectors in a SQLite table.

Collections are named by vector size, so switching to an embedding model of another size never
mixes incompatible vectors. Each passage keeps its chunk metadata (META: document, lecture, chapter,
page, timestamps, source type, topic …) next to its text.
"""
import json
import logging
import threading

import numpy as np

from . import config, db

log = logging.getLogger("companion.vectors")
META = ("document_id", "lecture_id", "chapter_id", "chapter", "page_number", "page_label", "timestamp_start",
        "timestamp_end", "source_type", "topic", "section_path", "kinds", "speakers", "words")   # = chunking.META_FIELDS


def _meta(item: dict) -> dict:
    return {k: item.get(k) for k in META if item.get(k) is not None}


class QdrantStore:
    def __init__(self):
        from qdrant_client import QdrantClient

        url = config.env("COMPANION_QDRANT_URL")
        self.where = url or str(config.data_dir() / "vectors")
        self.client = QdrantClient(url=url) if url else QdrantClient(path=self.where)
        self.lock = threading.Lock()  # the embedded engine isn't thread-safe

    def _collection(self, dim: int, create: bool) -> str | None:
        from qdrant_client import models

        name = f"passages_{dim}"
        if not self.client.collection_exists(name):
            if not create:
                return None
            self.client.create_collection(name, vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE))
            if config.env("COMPANION_QDRANT_URL"):  # payload indexes exist only on a Qdrant server
                self.client.create_payload_index(name, "lesson_id", models.PayloadSchemaType.INTEGER)
        return name

    def _collections(self) -> list[str]:
        return [c.name for c in self.client.get_collections().collections if c.name.startswith("passages_")]

    def upsert(self, lesson_id: int, items: list[dict]) -> None:
        from qdrant_client import models

        if not items:
            return
        with self.lock:
            name = self._collection(len(items[0]["vector"]), create=True)
            points = [models.PointStruct(id=lesson_id * 100_000 + it["idx"], vector=[float(x) for x in it["vector"]],
                                         payload={"lesson_id": lesson_id, "idx": it["idx"], "loc": it["loc"], "text": it["text"],
                                                  "end_loc": it.get("end_loc"), "page": it.get("page"), **_meta(it)})
                      for it in items]
            self.client.upsert(name, points=points)

    def delete(self, lesson_id: int) -> None:
        from qdrant_client import models

        with self.lock:
            for name in self._collections():
                self.client.delete(name, points_selector=models.FilterSelector(filter=models.Filter(
                    must=[models.FieldCondition(key="lesson_id", match=models.MatchValue(value=lesson_id))])))

    def search(self, vector, lesson_ids: list[int], k: int) -> list[dict]:
        from qdrant_client import models

        with self.lock:
            name = self._collection(len(vector), create=False)
            if not name or not lesson_ids:
                return []
            result = self.client.query_points(name, query=[float(x) for x in vector], limit=k, query_filter=models.Filter(
                must=[models.FieldCondition(key="lesson_id", match=models.MatchAny(any=list(lesson_ids)))]))
        return [{**p.payload, "score": float(p.score)} for p in result.points]

    def passages(self, lesson_id: int) -> list[dict]:
        from qdrant_client import models

        out = []
        with self.lock:
            for name in self._collections():
                points, _ = self.client.scroll(name, limit=10_000, with_vectors=True, scroll_filter=models.Filter(
                    must=[models.FieldCondition(key="lesson_id", match=models.MatchValue(value=lesson_id))]))
                out += [{**p.payload, "vector": np.asarray(p.vector, dtype=np.float32)} for p in points]
        return sorted(out, key=lambda p: p["idx"])

    def count(self) -> int:
        with self.lock:
            return sum(self.client.count(name).count for name in self._collections())

    def describe(self) -> str:
        return f"Qdrant ({'server ' + self.where if config.env('COMPANION_QDRANT_URL') else 'embedded at ' + self.where})"

    def close(self) -> None:
        with self.lock:
            self.client.close()


class SqliteStore:
    SCHEMA = """CREATE TABLE IF NOT EXISTS passages (
        lesson_id INTEGER NOT NULL, idx INTEGER NOT NULL, loc TEXT NOT NULL, text TEXT NOT NULL,
        vector BLOB NOT NULL, PRIMARY KEY (lesson_id, idx))"""

    MIGRATIONS = [("passages", "end_loc", "TEXT"), ("passages", "page", "INTEGER"),
                  ("passages", "meta", "TEXT NOT NULL DEFAULT '{}'")]   # chunk metadata, Phase 4

    def __init__(self):
        self.path = config.db_path("vectors")
        db.init(self.path, self.SCHEMA, self.MIGRATIONS)

    def upsert(self, lesson_id: int, items: list[dict]) -> None:
        with db.connect(self.path) as conn:
            conn.executemany("INSERT OR REPLACE INTO passages (lesson_id, idx, loc, text, vector, end_loc, page, meta) "
                             "VALUES (?,?,?,?,?,?,?,?)",
                             [(lesson_id, it["idx"], it["loc"], it["text"], np.asarray(it["vector"], dtype=np.float32).tobytes(),
                               it.get("end_loc"), it.get("page"), json.dumps(_meta(it))) for it in items])

    def delete(self, lesson_id: int) -> None:
        with db.connect(self.path) as conn:
            conn.execute("DELETE FROM passages WHERE lesson_id=?", (lesson_id,))

    def passages(self, lesson_id: int) -> list[dict]:
        with db.connect(self.path) as conn:
            rows = db.all_(conn, "SELECT * FROM passages WHERE lesson_id=? ORDER BY idx", lesson_id)
        return [{**{k: v for k, v in r.items() if k != "meta"}, **json.loads(r["meta"] or "{}"),
                 "vector": np.frombuffer(r["vector"], dtype=np.float32)} for r in rows]

    def search(self, vector, lesson_ids: list[int], k: int) -> list[dict]:
        q = np.asarray(vector, dtype=np.float32)
        hits = []
        for lid in lesson_ids:
            for p in self.passages(lid):
                if len(p["vector"]) == len(q):
                    hits.append({k2: p.get(k2) for k2 in ("lesson_id", "idx", "loc", "end_loc", "page", "text", *META)
                                 if p.get(k2) is not None} | {"score": float(p["vector"] @ q)})
        return sorted(hits, key=lambda h: -h["score"])[:k]

    def count(self) -> int:
        with db.connect(self.path) as conn:
            return db.one(conn, "SELECT COUNT(*) AS n FROM passages")["n"]

    def describe(self) -> str:
        return f"SQLite {self.path}"

    def close(self) -> None:
        pass


_store = None
_store_lock = threading.Lock()


def store():
    """The process-wide vector store. Created once even under concurrent first requests: embedded
    Qdrant refuses a second client on the same folder."""
    global _store
    if _store is not None:
        return _store
    with _store_lock:
        if _store is not None:
            return _store
        backend = config.env("COMPANION_VECTOR_BACKEND", "qdrant")
        if backend == "qdrant":
            try:
                _store = QdrantStore()
            except ImportError:
                log.warning("qdrant-client not installed; using the SQLite vector store")
                _store = SqliteStore()
        else:
            _store = SqliteStore()
    return _store


def reset():
    global _store
    with _store_lock:
        if _store is not None:
            _store.close()
        _store = None
