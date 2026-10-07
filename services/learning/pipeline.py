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
import time
from pathlib import Path

from companion import ai, ingest, transcript, youtube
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
        blocks = (details.get("structure") or {}).get("blocks", {})
        extra = ", ".join(f"{blocks[k]} {k}{'s' if blocks[k] > 1 else ''}" for k in ("heading", "table", "figure", "reference")
                          if blocks.get(k))
        return (f"{len(segments)} blocks from {details.get('text_pages', 0) + len(ocr)} pages" + (f", {len(ocr)} by OCR" if ocr else "")
                + (f" ({extra})" if extra else ""))
    source = details.get("transcript_source")
    return f"{len(segments)} segments" + (f" from {source}" if source else "")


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
    if segments and segments[0].get("start") is not None:   # speech: normalise, find sentences and speakers
        report("Normalising the transcript")
        segments, details["speech"] = transcript.process(segments, details.get("transcript_source") or kind)
    with db.connect(store.DB) as conn:
        conn.execute("UPDATE lessons SET segments=? WHERE id=?", (store.seal(json.dumps(segments)), lesson["id"]))
        if kind == "youtube" and details.get("title") and lesson["title"].startswith("YouTube video "):
            conn.execute("UPDATE lessons SET title=? WHERE id=?", (details["title"][:200], lesson["id"]))
    store.merge_meta(lesson["id"], {**details, "extracted_at": db.now(), "segment_count": len(segments)})
    progress(_summary(kind, segments, details))
    queue.enqueue("lesson.index", {"lesson_id": lesson["id"]}, dedupe_key=f"index:{lesson['id']}")


def index_lesson(payload: dict, progress) -> None:
    lesson = _lesson(payload["lesson_id"])
    segments = db.loads(lesson["segments"], [])
    words = sum(len(s["text"].split()) for s in segments)
    store.set_status(lesson["id"], "indexing", "Finding topics and building the search index with the local embedding model"
                     + (f" — {words:,} words, which takes a while on a CPU (a 10-hour course: about half an hour)"
                        if words > 20_000 else ""))
    body = {"lesson_id": lesson["id"], "segments": segments, "source_type": lesson["source_type"],
            "document_id": f"doc-{(lesson['source_sha256'] or lesson['source_ref'])[:16]}"}
    try:
        # A 10-hour course (92,000 words) took 27 minutes on this CPU: the wait grows with the material
        result = http.post_json("rag", "/internal/index", body, timeout=max(1800, words * 0.06))
        indexed, structure = result.get("indexed", 0), result.get("structure") or {}
    except Exception as exc:  # search falls back to keywords; the study kit doesn't depend on the index
        log.warning("lesson %s: indexing failed, continuing without semantic search: %s", lesson["id"], exc)
        from companion import chunking
        indexed, structure = 0, chunking.analyse(segments, lesson["source_type"], lesson["id"])[1]
    with db.connect(store.DB) as conn:
        conn.execute("UPDATE lessons SET indexed_chunks=?, structure=? WHERE id=?",
                     (indexed, json.dumps(structure), lesson["id"]))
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
    pack, engine = ai.study_pack(lesson["title"], segments, db.loads(lesson["structure"], {}),
                                 Reporter(lesson["id"], "analyzing", progress))   # long material: "part 3 of 36"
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
