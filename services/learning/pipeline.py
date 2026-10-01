"""Processing pipeline: the jobs a worker runs for each lesson.

    lesson.ingest   → extract text or transcribe speech          (Whisper, PDF, captions)
    lesson.index    → chunk + embed into the vector DB            (RAG service)
    lesson.generate → build the study kit with the local model    (Ollama via the model layer)

Each stage enqueues the next, so a failure is retried from that stage only (a slow
transcription is never redone because generation failed). Handlers are idempotent: running one
twice leaves the same result, which the queue's at-least-once delivery requires.
"""
import json
import logging
from pathlib import Path

from companion import ai, ingest
from platform_core import db, http, queue, storage

from . import store

log = logging.getLogger("companion.pipeline")
SAMPLES = Path(__file__).resolve().parents[2] / "companion" / "samples"
JOB_TYPES = ["lesson.ingest", "lesson.index", "lesson.generate"]


class Permanent(Exception):
    """A failure retrying can't fix (bad file, no speech): fail the lesson immediately."""


def sample_segments(name: str = "intro_to_ml") -> tuple[str, list[dict]]:
    """The bundled lecture: one caption per line, timed at a speaking pace of 2.5 words/second."""
    lines = (SAMPLES / f"{name}.txt").read_text(encoding="utf-8").splitlines()
    t, segments = 0.0, []
    for line in lines[1:]:
        if line.strip():
            segments.append({"text": line.strip(), "start": round(t, 1), "page": None})
            t += len(line.split()) / 2.5
    return lines[0], segments


def _lesson(lesson_id: int) -> dict:
    with db.connect(store.DB) as conn:
        lesson = db.one(conn, "SELECT * FROM lessons WHERE id=?", lesson_id)
    if not lesson:
        raise Permanent(f"lesson {lesson_id} no longer exists")
    return lesson


def ingest_lesson(payload: dict, progress) -> None:
    lesson = _lesson(payload["lesson_id"])
    kind = lesson["source_type"]
    store.set_status(lesson["id"], "extracting", "Transcribing speech locally — this can take a few minutes"
                     if kind in ("audio", "video") else "Extracting text")
    try:
        if kind == "sample":
            _title, segments = sample_segments(lesson["source_ref"])
        elif kind == "youtube":
            segments = ingest.youtube_segments(lesson["source_ref"])
        else:
            with storage.store().decrypted_copy(lesson["source_ref"], suffix=Path(lesson["source_ref"]).suffix) as path:
                segments = ingest.file_segments(path)
    except ingest.IngestError as exc:
        raise Permanent(str(exc)) from exc
    with db.connect(store.DB) as conn:
        conn.execute("UPDATE lessons SET segments=? WHERE id=?", (json.dumps(segments), lesson["id"]))
    progress(f"{len(segments)} segments extracted")
    queue.enqueue("lesson.index", {"lesson_id": lesson["id"]}, dedupe_key=f"index:{lesson['id']}")


def index_lesson(payload: dict, progress) -> None:
    lesson = _lesson(payload["lesson_id"])
    store.set_status(lesson["id"], "indexing", "Building the search index with the local embedding model")
    segments = db.loads(lesson["segments"], [])
    try:
        result = http.post_json("rag", "/internal/index", {"lesson_id": lesson["id"], "segments": segments}, timeout=1800)
        indexed = result.get("indexed", 0)
    except Exception as exc:  # search falls back to keywords; the study kit doesn't depend on the index
        log.warning("lesson %s: indexing failed, continuing without semantic search: %s", lesson["id"], exc)
        indexed = 0
    with db.connect(store.DB) as conn:
        conn.execute("UPDATE lessons SET indexed_chunks=? WHERE id=?", (indexed, lesson["id"]))
    progress(f"{indexed} passages indexed")
    if payload.get("then_generate", True):
        queue.enqueue("lesson.generate", {"lesson_id": lesson["id"]}, dedupe_key=f"generate:{lesson['id']}")
    else:  # re-index only (e.g. after an upgrade): keep the existing study kit and learners' progress
        store.set_status(lesson["id"], "ready")


def generate_lesson(payload: dict, progress) -> None:
    lesson = _lesson(payload["lesson_id"])
    status = ai.status()
    store.set_status(lesson["id"], "analyzing", f"Analysing with {status['model']} ({status['engine']}) — "
                     "a local model on CPU can take several minutes")
    segments = db.loads(lesson["segments"], [])
    if not segments:
        raise Permanent("the lesson has no extracted text")
    pack, engine = ai.study_pack(lesson["title"], segments)
    pack["provenance"].update(embedding_model=status["embedding_model"] if lesson["indexed_chunks"] else None,
                              indexed_chunks=lesson["indexed_chunks"])
    store.store_pack(lesson["id"], pack, engine)
    store.set_status(lesson["id"], "ready")
    log.info("lesson %s ready (%s engine, %d segments)", lesson["id"], engine, len(segments))


HANDLERS = {"lesson.ingest": ingest_lesson, "lesson.index": index_lesson, "lesson.generate": generate_lesson}


def on_dead(job: dict, error: str) -> None:
    """A job ran out of attempts (or failed permanently): show the reason on the lesson."""
    lesson_id = job["payload"].get("lesson_id")
    if lesson_id:
        try:
            store.set_status(lesson_id, "failed", error[:500])
        except Exception:
            log.exception("could not mark lesson %s failed", lesson_id)
