"""Processing pipeline: the jobs a worker runs for each lesson.

    lesson.ingest   → extract text or transcribe speech          (Whisper, PDF, captions)
    lesson.index    → semantic chunks + metadata, embedded         (RAG service)
    lesson.generate → build the study kit with the local model    (Ollama via the model layer)

Each stage enqueues the next, so a failure is retried from that stage only (a slow
transcription is never redone because generation failed). Handlers are idempotent: running one
twice leaves the same result, which the queue's at-least-once delivery requires.
"""
import json
import logging
import time
from pathlib import Path

from companion import ai, chunking, ingest, speech, youtube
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


class Reporter:
    """Shows what a stage is doing on the lesson ("Transcribing speech locally (40%)"), at most every
    few seconds so a long transcription doesn't flood the database and the owner's browser."""

    def __init__(self, lesson_id: int, status: str, heartbeat, every: float = 2.5):
        self.lesson_id, self.status, self.heartbeat, self.every = lesson_id, status, heartbeat, every
        self.last, self.shown = 0.0, None

    def __call__(self, detail: str) -> None:
        now = time.monotonic()
        stage = detail.split(" (")[0]   # a new stage shows at once; a new percentage waits its turn
        if stage != (self.shown or "").split(" (")[0] or now - self.last >= self.every:
            store.set_status(self.lesson_id, self.status, detail)
            self.heartbeat(detail)
            self.last, self.shown = now, detail


def _summary(kind: str, segments: list[dict], details: dict) -> str:
    if kind == "pdf":
        ocr = details.get("ocr_pages") or []
        st = details.get("structure") or {}
        found = [f"{st[k]} {k if st[k] != 1 else k[:-1]}" for k in ("headings", "tables", "figures") if st.get(k)]
        return (f"{len(segments)} blocks from {details.get('text_pages', 0) + len(ocr)} pages" + (f", {len(ocr)} by OCR" if ocr else "")
                + (f" ({', '.join(found)})" if found else ""))
    source = details.get("transcript_source")
    return f"{len(segments)} segments" + (f" from {source}" if source else "")


def _speech(kind: str, segments: list[dict], meta: dict, details: dict, report) -> tuple[list[dict], dict]:
    """Phase 4 for a timed transcript: clean it and find its speakers and topic sections."""
    if kind == "pdf" or not segments or any(s.get("start") is None for s in segments):
        return segments, details
    report("Cleaning the transcript and finding its topics")
    cleaned, found = speech.process(segments, chapters=meta.get("chapters"), duration=meta.get("duration"),
                                    transcript_source=meta.get("transcript_source"))
    if not cleaned:
        raise Permanent("the transcript has no spoken words once caption cues such as [Music] are removed")
    return cleaned, {**details, "speech": found}


def ingest_lesson(payload: dict, progress) -> None:
    lesson = _lesson(payload["lesson_id"])
    kind = lesson["source_type"]
    report = Reporter(lesson["id"], "extracting", progress)
    report("Reading the PDF" if kind == "pdf" else "Preparing the recording" if kind in ("audio", "video")
           else "Reading the source")
    known = db.loads(lesson["source_meta"], {})
    try:
        if kind == "sample":
            _title, segments = sample_segments(lesson["source_ref"])
            details = {"kind": "sample", "transcript_source": "bundled sample"}
        elif kind == "youtube":
            segments, details = youtube.ingest(lesson["source_ref"], report, known)
        else:
            with storage.store().decrypted_copy(lesson["source_ref"], suffix=Path(lesson["source_ref"]).suffix) as path:
                segments, details = ingest.extract_file(path, kind, report, known)
    except ingest.IngestError as exc:
        raise Permanent(str(exc)) from exc
    segments, details = _speech(kind, segments, {**known, **details}, details, report)
    with db.connect(store.DB) as conn:
        conn.execute("UPDATE lessons SET segments=? WHERE id=?", (json.dumps(segments), lesson["id"]))
        if kind == "youtube" and details.get("title") and lesson["title"].startswith("YouTube video "):
            conn.execute("UPDATE lessons SET title=? WHERE id=?", (details["title"][:200], lesson["id"]))
    store.merge_meta(lesson["id"], {**details, "extracted_at": db.now(), "segment_count": len(segments)})
    progress(_summary(kind, segments, details))
    queue.enqueue("lesson.index", {"lesson_id": lesson["id"]}, dedupe_key=f"index:{lesson['id']}")


def index_lesson(payload: dict, progress) -> None:
    """Chunk and embed a lesson. With then_generate False it only rebuilds the index (after an upgrade
    of the chunker): the lesson keeps its status, study kit and learners' progress throughout."""
    lesson = _lesson(payload["lesson_id"])
    rebuild_only = not payload.get("then_generate", True)
    if not rebuild_only:
        store.set_status(lesson["id"], "indexing", "Building the search index with the local embedding model")
    segments = db.loads(lesson["segments"], [])
    meta = db.loads(lesson["source_meta"], {})
    context = {"document_id": chunking.document_id(lesson["source_type"], lesson["source_ref"], lesson["source_sha256"],
                                                   lesson["id"]),
               "source_type": lesson["source_type"], "outline": (meta.get("speech") or {}).get("outline") or []}
    try:
        result = http.post_json("rag", "/internal/index", {"lesson_id": lesson["id"], "segments": segments, "context": context},
                                timeout=1800)
        indexed = result.get("indexed", 0)
    except Exception as exc:  # search falls back to keywords; the study kit doesn't depend on the index
        log.warning("lesson %s: indexing failed, continuing without semantic search: %s", lesson["id"], exc)
        result, indexed = {}, 0
    with db.connect(store.DB) as conn:
        conn.execute("UPDATE lessons SET indexed_chunks=? WHERE id=?", (indexed, lesson["id"]))
    if result.get("chunking"):   # absent when the RAG service couldn't be reached: the next start retries
        store.merge_meta(lesson["id"], {"chunking": {**result["chunking"], "document_id": context["document_id"],
                                                     "indexed_at": db.now()}})
    progress(f"{indexed} passages indexed" + (f" ({result['chunking']['chunks']} chunks)" if result.get("chunking") else ""))
    if not rebuild_only:
        queue.enqueue("lesson.generate", {"lesson_id": lesson["id"]}, dedupe_key=f"generate:{lesson['id']}")


def reindex_stale() -> int:
    """Queue a rebuild of every ready lesson whose passages were made by an older chunker (or before
    chunk metadata existed). Safe to call from every worker at start: duplicates are not queued."""
    with db.connect(store.DB) as conn:
        rows = db.all_(conn, "SELECT id, source_meta FROM lessons WHERE status='ready' AND segments NOT IN ('', '[]')")
    queued = 0
    for row in rows:
        version = (db.loads(row["source_meta"], {}).get("chunking") or {}).get("version")
        if version != chunking.CHUNKER_VERSION:
            if queue.enqueue("lesson.index", {"lesson_id": row["id"], "then_generate": False},
                             dedupe_key=f"index:{row['id']}") is not None:
                queued += 1
    return queued


def generate_lesson(payload: dict, progress) -> None:
    lesson = _lesson(payload["lesson_id"])
    status = ai.status()
    store.set_status(lesson["id"], "analyzing", f"Analysing with {status['model']} ({status['engine']}) — "
                     "a local model on CPU can take several minutes")
    segments = db.loads(lesson["segments"], [])
    if not segments:
        raise Permanent("the lesson has no extracted text")
    outline = (db.loads(lesson["source_meta"], {}).get("speech") or {}).get("outline") or None
    pack, engine = ai.study_pack(lesson["title"], segments, outline)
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
