"""Learning service: lessons, study kits, practice, sharing, progress and exports.

Creating a lesson stores the source (encrypted) and queues the pipeline; workers do the slow
work. The service owns the learning database and the permission model for shared material.
"""
import hashlib
import json
import logging
import re
import tempfile
import time
from pathlib import Path

from fastapi import Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from companion import adaptive, ai, analytics, bloom, exports, graph as kg, ingest, learning, offline, practice, srs, youtube
from platform_core import audit, auth, config, crypto, db, http, privacy, queue, storage
from platform_core.service import client_ip, create_app

from . import pipeline, store
from .store import ITEM_HELP, ITEMS, LEGACY, PERM_HELP, PERMS, Access, Grant

log = logging.getLogger("companion.learning")
MAX_UPLOAD_BYTES = 500 * 1024 * 1024
DB = store.DB


def _check_db():
    with db.connect(DB) as conn:
        return True, f"{db.one(conn, 'SELECT COUNT(*) AS n FROM lessons')['n']} lessons"


def _check_queue():
    counts = queue.stats()["counts"]
    return True, f"{counts['queued']} queued, {counts['running']} running, {counts['dead']} dead"


def _check_model():
    status = ai.status()
    if status["engine"] == "ollama":
        return True, f"{status['model']} in use"
    if status["llm_available"]:
        return True, "installed, but COMPANION_ENGINE=offline is set"
    return False, "local model unavailable: the offline engine is in use"


store.init()
queue.init()
app = create_app("learning", "Cognitive Companion — learning service",
                 {"database": (_check_db, True), "queue": (_check_queue, True), "local_model": (_check_model, False)})


def record(request: Request, action: str, user: auth.User, **kwargs):
    audit.record(DB, action, actor_id=user.id, actor=user.username, ip=client_ip(request), **kwargs)


def _names(user_ids: set[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    try:
        rows = http.get_json("users", "/internal/users", params={"ids": ",".join(map(str, user_ids))})
        return {r["id"]: r["display_name"] for r in rows}
    except Exception:
        return {}


@app.get("/api/system/engine")
def engine(user: auth.User = Depends(auth.current_user)):
    return ai.status()


@app.get("/api/system/privacy")
def privacy_model(user: auth.User = Depends(auth.current_user)):
    """Brief section 12, for every learner to read: the data classes, what is stored where and how it is
    protected, and where each AI processing stage runs."""
    stages = privacy.ai_locations()
    return {"classes": privacy.CLASSES, "inventory": privacy.INVENTORY, "stores": privacy.STORES, "ai": stages,
            "all_local": all(s["local"] for s in stages), "remote_ai_allowed": privacy.remote_allowed(),
            "tls": config.tls_enabled()}


# ================================================================ lessons

def _new_lesson(owner: auth.User, title: str, source_type: str, source_ref: str, sha: str = "", meta: dict | None = None) -> int:
    with db.connect(DB) as conn:
        lesson_id = db.insert(conn, """INSERT INTO lessons (owner_id, title, source_type, source_ref, status, source_sha256,
                                                          source_meta, created_at, tenant_id)
                                       VALUES (?,?,?,?, 'queued', ?, ?, ?, ?)""",
                              owner.id, title[:200], source_type, source_ref, sha, json.dumps(meta or {}), db.now(), owner.tenant)
    queue.enqueue("lesson.ingest", {"lesson_id": lesson_id}, dedupe_key=f"ingest:{lesson_id}")
    return lesson_id


class YouTubeIn(BaseModel):
    url: str = Field(min_length=5, max_length=500)


@app.post("/api/lessons/youtube/preview")
def preview_youtube(body: YouTubeIn, user: auth.User = Depends(auth.require("lesson:create"))):
    """Validate a video and show its details and caption availability before it is added."""
    try:
        return youtube.preview(body.url)
    except ingest.IngestError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/lessons/youtube")
def add_youtube(body: YouTubeIn, request: Request, user: auth.User = Depends(auth.require("lesson:create"))):
    try:
        video_id = youtube.video_id(body.url)
        meta = youtube.quick_check(video_id)   # rejects a video that doesn't exist; the worker gets the rest
    except ingest.IngestError as exc:
        raise HTTPException(400, str(exc))
    lesson_id = _new_lesson(user, meta["title"], "youtube", video_id, meta=meta)
    record(request, "lesson.create", user, target_type="lesson", target_id=lesson_id, details={"source": "youtube"})
    return {"id": lesson_id}


@app.post("/api/lessons/upload")
async def add_upload(request: Request, file: UploadFile = File(...), title: str = Form(default=""),
                     user: auth.User = Depends(auth.require("lesson:create"))):
    name = Path(file.filename or "upload").name
    try:
        source_type = ingest.source_type_for(name)
    except ingest.IngestError as exc:
        raise HTTPException(400, str(exc))
    size, digest = 0, hashlib.sha256()
    with tempfile.NamedTemporaryFile(prefix="cc-upload-", delete=False) as tmp:
        try:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "File is larger than 500 MB")
                digest.update(chunk)
                tmp.write(chunk)
        except HTTPException:
            tmp.close()
            Path(tmp.name).unlink(missing_ok=True)
            raise
    try:
        # Check the contents, not just the name: a renamed file, a locked PDF or a silent video stops here.
        source_type, meta = await run_in_threadpool(ingest.validate_file, Path(tmp.name), name)
    except ingest.IngestError as exc:
        Path(tmp.name).unlink(missing_ok=True)
        raise HTTPException(400, f"{name}: {exc}")
    key = f"lessons/{digest.hexdigest()[:16]}-{int(time.time() * 1000)}{Path(name).suffix.lower()}"
    storage.store().save(key, Path(tmp.name))   # encrypted at rest
    Path(tmp.name).unlink(missing_ok=True)
    default_title = (meta.get("title") if source_type == "pdf" else (meta.get("tags") or {}).get("title")) or ""
    lesson_id = _new_lesson(user, title.strip() or default_title.strip() or Path(name).stem.replace("_", " "),
                            source_type, key, digest.hexdigest(), meta={**meta, "sha256": digest.hexdigest()})
    record(request, "lesson.create", user, target_type="lesson", target_id=lesson_id,
           details={"source": source_type, "bytes": size, "sha256": digest.hexdigest()})
    return {"id": lesson_id}


@app.post("/api/lessons/sample")
def add_sample(request: Request, user: auth.User = Depends(auth.require("lesson:create"))):
    title, _segments = pipeline.sample_segments()
    lesson_id = _new_lesson(user, title, "sample", "intro_to_ml")
    record(request, "lesson.create", user, target_type="lesson", target_id=lesson_id, details={"source": "sample"})
    return {"id": lesson_id}


def _summary_row(conn, acc: Access, lesson: dict, user_id: int, names: dict) -> dict:
    analysis = db.loads(lesson["analysis"], {})
    mastery = learning.lesson_mastery(learning.concept_mastery(conn, user_id, lesson["id"])) if lesson["status"] == "ready" else None
    return {
        "id": lesson["id"], "title": lesson["title"], "source_type": lesson["source_type"],
        "status": lesson["status"], "status_detail": lesson["status_detail"], "engine": lesson["engine"],
        "created_at": lesson["created_at"], "owner": names.get(lesson["owner_id"], "someone"),
        "mine": lesson["owner_id"] == user_id, "topics": analysis.get("topics", [])[:4],
        "difficulty": analysis.get("difficulty"), "study_minutes": analysis.get("study_minutes"),
        "mastery": mastery, "access": lesson.get("access") or acc.level(lesson, user_id),
        "source": _source_card(db.loads(lesson.get("source_meta"), {})),
    }


def shared_analysis(analysis: dict, g: Grant) -> dict:
    """The study kit, cut to the items a share covers. Difficulty and study time always show."""
    out = {k: analysis[k] for k in ("difficulty", "difficulty_reason", "study_minutes", "topics") if k in analysis}
    if "summary" in g.items:
        out.update({k: v for k, v in analysis.items() if k not in ("graph", "relations")})
    if "graph" in g.items:
        out.update({k: analysis[k] for k in ("graph", "relations", "concepts", "glossary") if k in analysis})
    out.setdefault("concepts", [])
    out.setdefault("sections", [])
    return out


def _source_card(meta: dict) -> dict:
    """The few source facts a library card shows."""
    return {k: meta[k] for k in ("thumbnail", "duration", "pages", "channel", "kind", "transcript_source") if meta.get(k)}


@app.get("/api/lessons")
def list_lessons(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        acc = Access(conn)
        ids = acc.visible_ids(user.id)
        if not ids:
            return []
        lessons = db.all_(conn, f"SELECT * FROM lessons WHERE id IN ({db.placeholders(ids)}) ORDER BY created_at DESC", *ids)
        names = _names({l["owner_id"] for l in lessons})
        return [_summary_row(conn, acc, l, user.id, names) for l in lessons]


@app.get("/api/lessons/{lesson_id}")
def get_lesson(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        acc = Access(conn)
        lesson = acc.load(lesson_id, user.id)
        row = _summary_row(conn, acc, lesson, user.id, _names({lesson["owner_id"]}))
        questions = db.all_(conn, """SELECT id, concept, question, options, bloom, qtype, difficulty, chapter_id, loc
                                     FROM quiz_questions WHERE lesson_id=?""", lesson_id)
        mastery = learning.concept_mastery(conn, user.id, lesson_id) if lesson["status"] == "ready" else {}
        cards = db.one(conn, "SELECT COUNT(*) AS n FROM flashcards WHERE lesson_id=?", lesson_id)["n"]
        card_chapters = {r["chapter_id"]: r["n"] for r in db.all_(conn, """SELECT chapter_id, COUNT(*) AS n FROM flashcards
                                                                       WHERE lesson_id=? GROUP BY chapter_id""", lesson_id)}
    for q in questions:
        q["options"] = json.loads(q["options"])
    analysis = db.loads(lesson["analysis"], {})
    for ch in analysis.get("sections", []):   # what practice each chapter links to
        ch["question_count"] = sum(1 for q in questions if q["chapter_id"] == ch.get("id"))
        ch["card_count"] = card_chapters.get(ch.get("id"), 0)
    g: Grant = lesson["grant"]
    lecture = "lecture" in g.items
    return {**row, "source_ref": lesson["source_ref"] if lesson["source_type"] == "youtube" and lecture else "",
            "segments": db.loads(lesson["segments"], []) if lecture else [], "analysis": shared_analysis(analysis, g),
            "notes_md": lesson["notes_md"] if "notes" in g.items else "", "quiz": questions if "quiz" in g.items else [],
            "flashcard_count": cards if "flashcards" in g.items else 0,
            "perms": sorted(g.perms, key=PERMS.index), "items": sorted(g.items, key=ITEMS.index),
            "concept_mastery": list(mastery.values()), "provenance": db.loads(lesson["provenance"], {}),
            "source_sha256": lesson["source_sha256"], "source_meta": db.loads(lesson["source_meta"], {}),
            "structure": db.loads(lesson["structure"], {})}


@app.get("/api/lessons/{lesson_id}/passages")
def lesson_passages(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    """The search passages (chunks) the lesson was indexed as, with their metadata."""
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id, item="lecture")
    try:
        stored = http.get_json("rag", f"/internal/index/{lesson_id}/passages")
    except Exception:
        stored = []
    if not stored:  # not indexed (yet, or no embedding model): show how it would be chunked
        from companion import chunking
        stored = [chunking.public(c) for c in chunking.analyse(db.loads(lesson["segments"], []), lesson["source_type"], lesson_id)[0]]
    return {"indexed": bool(lesson["indexed_chunks"]), "passages": stored, "structure": db.loads(lesson["structure"], {})}


LESSON_ROWS = ("DELETE FROM quiz_attempts WHERE question_id IN (SELECT id FROM quiz_questions WHERE lesson_id=?)",
               "DELETE FROM quiz_questions WHERE lesson_id=?",
               "DELETE FROM card_reviews WHERE card_id IN (SELECT id FROM flashcards WHERE lesson_id=?)",
               "DELETE FROM flashcards WHERE lesson_id=?", "DELETE FROM explanations WHERE lesson_id=?",
               "DELETE FROM review_log WHERE lesson_id=?", "DELETE FROM study_time WHERE lesson_id=?",
               "DELETE FROM shares WHERE lesson_id=?", "DELETE FROM lessons WHERE id=?")


def purge_lesson(conn, lesson_id: int) -> None:
    """Every row of a lesson, everyone's progress on it included."""
    for sql in LESSON_ROWS:
        conn.execute(sql, (lesson_id,))


def purge_lesson_elsewhere(lesson: dict) -> None:
    """The lesson's file and what other services derived from it. A failure is logged, not fatal."""
    if lesson["source_type"] not in ("youtube", "sample") and lesson["source_ref"]:
        storage.store().delete(lesson["source_ref"])
    http.notify("rag", f"/internal/index/{lesson['id']}/delete")
    http.notify("chat", f"/internal/lessons/{lesson['id']}/delete")


@app.delete("/api/lessons/{lesson_id}")
def delete_lesson(lesson_id: int, request: Request, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id)
        if not lesson["grant"].owner:
            raise HTTPException(403, "Only the owner can delete a lesson")
        purge_lesson(conn, lesson_id)
    purge_lesson_elsewhere(lesson)
    record(request, "lesson.delete", user, target_type="lesson", target_id=lesson_id, details={"title": lesson["title"]})
    return {"ok": True}


@app.post("/api/lessons/{lesson_id}/regenerate")
def regenerate(lesson_id: int, request: Request, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id, need="edit")
    has_text = bool(db.loads(lesson["segments"], []))
    store.set_status(lesson_id, "queued", "Waiting for a worker")
    if has_text:
        queue.enqueue("lesson.index", {"lesson_id": lesson_id}, dedupe_key=f"index:{lesson_id}")
    else:
        queue.enqueue("lesson.ingest", {"lesson_id": lesson_id}, dedupe_key=f"ingest:{lesson_id}")
    record(request, "lesson.regenerate", user, target_type="lesson", target_id=lesson_id)
    return {"ok": True}


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


@app.put("/api/lessons/{lesson_id}")
def rename_lesson(lesson_id: int, body: RenameIn, request: Request, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        Access(conn).load(lesson_id, user.id, need="edit")
        conn.execute("UPDATE lessons SET title=? WHERE id=?", (body.title.strip(), lesson_id))
    record(request, "lesson.rename", user, target_type="lesson", target_id=lesson_id)
    return {"ok": True}


# ================================================================ reports & exports

def _safe_name(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", title).strip("_")[:60] or "lesson"


def build_report(conn, lesson: dict, user: auth.User) -> dict:
    """The lecture report: content, how it was generated, and this learner's results on it."""
    segments = db.loads(lesson["segments"], [])
    cm = learning.concept_mastery(conn, user.id, lesson["id"])
    answers = db.one(conn, """SELECT COUNT(*) AS n, SUM(a.correct) AS c FROM quiz_attempts a
                              JOIN quiz_questions q ON q.id=a.question_id WHERE a.user_id=? AND q.lesson_id=?""", user.id, lesson["id"])
    reviewed = db.one(conn, """SELECT COUNT(*) AS n FROM card_reviews r JOIN flashcards f ON f.id=r.card_id
                               WHERE r.user_id=? AND f.lesson_id=?""", user.id, lesson["id"])["n"]
    explained = db.one(conn, "SELECT COUNT(*) AS n FROM explanations WHERE user_id=? AND lesson_id=?", user.id, lesson["id"])["n"]
    quiz = db.all_(conn, """SELECT question, options, answer_index, explanation, bloom, qtype, difficulty, answer_text
                          FROM quiz_questions WHERE lesson_id=?""", lesson["id"])
    for q in quiz:
        q["options"] = json.loads(q["options"])
    source = {"youtube": f"https://youtu.be/{lesson['source_ref']}", "sample": "bundled sample lecture"}.get(
        lesson["source_type"], f"uploaded {lesson['source_type']} file")
    return {
        "meta": {"title": lesson["title"], "source_type": lesson["source_type"], "source": source,
                 "length": exports.length_label(segments), "reader": user.name, "source_sha256": lesson["source_sha256"]},
        "analysis": db.loads(lesson["analysis"], {}), "provenance": db.loads(lesson["provenance"], {}), "quiz": quiz,
        "learner": {"mastery": learning.lesson_mastery(cm), "quiz_answers": answers["n"],
                    "quiz_accuracy": round(100 * answers["c"] / answers["n"]) if answers["n"] else None,
                    "cards_reviewed": reviewed, "explanations": explained,
                    "concepts": [{"term": c["term"], "mastery": c["mastery"]} for c in cm.values()]},
    }


def _ready(conn, lesson_id: int, user: auth.User, need: str = "view", item: str = "report") -> dict:
    lesson = Access(conn).load(lesson_id, user.id, need=need, item=item)
    if lesson["status"] != "ready":
        raise HTTPException(409, "This lesson is still being processed")
    return lesson


@app.get("/api/lessons/{lesson_id}/report")
def lesson_report(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        return build_report(conn, _ready(conn, lesson_id, user), user)


@app.get("/api/lessons/{lesson_id}/report.pdf")
def lesson_report_pdf(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        lesson = _ready(conn, lesson_id, user, need="download")
        report = build_report(conn, lesson, user)
    return Response(exports.report_pdf(report), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{_safe_name(lesson["title"])}_report.pdf"'})


def _source_info(lesson: dict) -> dict:
    """How exports cite the lecture: title, author, link, and a one-line citation."""
    meta = db.loads(lesson["source_meta"], {})
    url = f"https://www.youtube.com/watch?v={lesson['source_ref']}" if lesson["source_type"] == "youtube" else ""
    author = meta.get("channel") or (meta.get("tags") or {}).get("artist") or meta.get("author") or ""
    kind = {"youtube": "YouTube video", "pdf": "PDF document", "audio": "audio recording", "video": "video recording",
            "sample": "sample lecture", "text": "text"}.get(lesson["source_type"], lesson["source_type"])
    added = time.strftime("%Y-%m-%d", time.localtime(lesson["created_at"]))
    parts = [f"“{lesson['title']}”", author, kind, url or meta.get("filename") or "", f"added {added}"]
    return {"title": lesson["title"], "author": author, "url": url, "source_label": f"{kind}{' · ' + author if author else ''}",
            "source_citation": ". ".join(p for p in parts if p) + "."}


def _anki_notes(conn, lesson: dict) -> list[dict]:
    cards = db.all_(conn, "SELECT id, concept, front, back, bloom, chapter_id, loc FROM flashcards WHERE lesson_id=? ORDER BY id",
                    lesson["id"])
    chapters = {s.get("id"): s.get("title", "") for s in db.loads(lesson["analysis"], {}).get("sections", []) if s.get("id")}
    return exports.anki_notes(lesson["title"], cards, chapters, _source_info(lesson))


@app.get("/api/lessons/{lesson_id}/flashcards.apkg")
def lesson_anki(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        lesson = _ready(conn, lesson_id, user, need="download", item="flashcards")
        notes = _anki_notes(conn, lesson)
    return Response(exports.anki_deck(lesson_id, lesson["title"], notes), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{_safe_name(lesson["title"])}.apkg"'})


@app.get("/api/lessons/{lesson_id}/flashcards.txt")
def lesson_anki_text(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    """The deck as text Anki imports (and a spreadsheet opens): Front, Back, Source, Chapter, Difficulty, Tags."""
    with db.connect(DB) as conn:
        lesson = _ready(conn, lesson_id, user, need="download", item="flashcards")
        notes = _anki_notes(conn, lesson)
    return PlainTextResponse(exports.anki_text(lesson["title"], notes), media_type="text/plain; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{_safe_name(lesson["title"])}_anki.txt"'})


@app.get("/api/lessons/{lesson_id}/study-guide.pdf")
def lesson_study_guide(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    """Brief section 13: Title, Summary, Chapters, Key concepts, Glossary, Questions, References.
    Only the parts of the lesson shared with the reader go in."""
    with db.connect(DB) as conn:
        lesson = _ready(conn, lesson_id, user, need="download", item="summary")
        g: Grant = lesson["grant"]
        quiz = db.all_(conn, """SELECT question, options, answer_index, explanation, bloom, qtype, difficulty, answer_text, loc
                                FROM quiz_questions WHERE lesson_id=? ORDER BY id""", lesson_id) if "quiz" in g.items else []
    for q in quiz:
        q["options"] = json.loads(q["options"])
    guide = {"meta": {**_source_info(lesson), "length": exports.length_label(db.loads(lesson["segments"], [])), "reader": user.name},
             "analysis": shared_analysis(db.loads(lesson["analysis"], {}), g), "quiz": quiz,
             "provenance": db.loads(lesson["provenance"], {}), "generated_at": time.time()}
    return Response(exports.study_guide_pdf(guide), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{_safe_name(lesson["title"])}_study_guide.pdf"'})


@app.get("/api/lessons/{lesson_id}/transcript.{fmt}")
def lesson_transcript(lesson_id: int, fmt: str, user: auth.User = Depends(auth.current_user)):
    if fmt not in ("srt", "txt"):
        raise HTTPException(404, "Use transcript.srt or transcript.txt")
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id, need="download", item="lecture")
    segments = db.loads(lesson["segments"], [])
    if fmt == "srt" and not any(s.get("start") is not None for s in segments):
        raise HTTPException(400, "This material has no timestamps; download transcript.txt instead")
    body = exports.transcript_srt(segments) if fmt == "srt" else exports.transcript_txt(segments)
    return PlainTextResponse(body, headers={"Content-Disposition": f'attachment; filename="{_safe_name(lesson["title"])}.{fmt}"'})


@app.get("/api/lessons/{lesson_id}/notes.md")
def download_notes(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id, need="download", item="notes")
    return PlainTextResponse(lesson["notes_md"], media_type="text/markdown",
                             headers={"Content-Disposition": f'attachment; filename="{_safe_name(lesson["title"])}.md"'})


MEDIA_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg",
               ".flac": "audio/flac", ".opus": "audio/opus", ".wma": "audio/x-ms-wma", ".mp4": "video/mp4",
               ".mkv": "video/x-matroska", ".webm": "video/webm", ".mov": "video/quicktime", ".avi": "video/x-msvideo",
               ".m4v": "video/mp4", ".wmv": "video/x-ms-wmv", ".pdf": "application/pdf"}


@app.get("/api/lessons/{lesson_id}/media")
def lesson_media(lesson_id: int, range: str | None = Header(default=None), user: auth.User = Depends(auth.current_user)):
    """The uploaded original, decrypted on the fly. Supports byte ranges so video seeking works."""
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id, item="lecture")
    if lesson["source_type"] not in ("audio", "video", "pdf"):
        raise HTTPException(404, "No media for this lesson")
    files, key = storage.store(), lesson["source_ref"]
    if not files.exists(key):
        raise HTTPException(404, "The original file is missing")
    size = files.size(key)
    media_type = MEDIA_TYPES.get(Path(key).suffix.lower(), "application/octet-stream")
    start, end, status = 0, size - 1, 200
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", range or "")
    if match and size:
        if match.group(1):
            start, end = int(match.group(1)), int(match.group(2)) if match.group(2) else size - 1
        else:  # suffix range: the last N bytes
            start, end = max(0, size - int(match.group(2) or 0)), size - 1
        if start >= size or start > end:
            raise HTTPException(416, "Range not satisfiable", headers={"Content-Range": f"bytes */{size}"})
        end, status = min(end, size - 1), 206
    headers = {"Accept-Ranges": "bytes", "Content-Length": str(max(end - start + 1, 0)), "Cache-Control": "private, no-store"}
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(files.read_range(key, start, end) if size else iter([b""]), status_code=status,
                             media_type=media_type, headers=headers)


# ================================================================ practice & review

class AttemptIn(BaseModel):
    chosen: int | None = Field(default=None, ge=0, le=10)       # choice questions: the option picked
    answer: str | None = Field(default=None, max_length=3000)   # typed questions: what was written


@app.post("/api/quiz/{question_id}/attempt")
def attempt(question_id: int, body: AttemptIn, user: auth.User = Depends(auth.require("lesson:study"))):
    with db.connect(DB) as conn:
        q = db.one(conn, "SELECT * FROM quiz_questions WHERE id=?", question_id)
        if not q:
            raise HTTPException(404, "Question not found")
        Access(conn).load(q["lesson_id"], user.id, need="interact", item="quiz")
    result = {"answer_index": q["answer_index"], "answer_text": q["answer_text"], "explanation": q["explanation"]}
    if q["qtype"] in practice.TEXT:
        if not (body.answer or "").strip():
            raise HTTPException(400, "Write an answer first")
        if q["qtype"] == "fill_blank":
            ok, score = practice.grade_blank(body.answer, q["answer_text"], json.loads(q["accept"] or "[]"))
        else:  # short answer: graded against the model answer (local model, or word coverage offline)
            graded, engine = ai.grade_answer(q["question"], q["answer_text"], body.answer)
            score = max(0, min(100, int(graded["score"])))
            ok = score >= 60
            result.update(feedback=graded.get("feedback", ""), strengths=graded.get("strengths", []),
                          gaps=graded.get("gaps", []), engine=engine)
        chosen, response = -1, crypto.encrypt_text(body.answer.strip())
    else:
        if body.chosen is None:
            raise HTTPException(400, "Choose an option first")
        chosen, response = body.chosen, ""
        ok = body.chosen == q["answer_index"]
        score = 100 if ok else 0
    with db.connect(DB, immediate=True) as conn:
        db.insert(conn, """INSERT INTO quiz_attempts (user_id, question_id, chosen, correct, created_at, response, score)
                           VALUES (?,?,?,?,?,?,?)""", user.id, question_id, chosen, int(ok), db.now(), response, score)
    return {**result, "correct": bool(ok), "score": score}


@app.get("/api/lessons/{lesson_id}/cards")
def due_cards(lesson_id: int, chapter: str | None = None, bloom: str | None = None,
              user: auth.User = Depends(auth.current_user)):
    """Cards due now: new cards plus reviews whose interval has elapsed, most overdue first.
    Optionally only one chapter's cards, or one cognitive level's."""
    with db.connect(DB) as conn:
        Access(conn).load(lesson_id, user.id, need="interact", item="flashcards")
        cards = db.all_(conn, f"""
            SELECT f.id, f.concept, f.front, f.back, f.bloom, f.chapter_id, f.loc, r.due_at, r.reps, r.interval_days
            FROM flashcards f LEFT JOIN card_reviews r ON r.card_id = f.id AND r.user_id = ?
            WHERE f.lesson_id = ? AND (r.due_at IS NULL OR r.due_at <= ?)
            {'AND f.chapter_id = ?' if chapter else ''} {'AND f.bloom = ?' if bloom else ''}
            ORDER BY COALESCE(r.due_at, 0), f.id""", user.id, lesson_id, db.now(),
                        *([chapter] if chapter else []), *([bloom] if bloom else []))
        total = db.one(conn, "SELECT COUNT(*) AS n FROM flashcards WHERE lesson_id=?", lesson_id)["n"]
        next_due = db.one(conn, """SELECT MIN(r.due_at) AS t FROM card_reviews r JOIN flashcards f ON f.id=r.card_id
                                   WHERE r.user_id=? AND f.lesson_id=? AND r.due_at > ?""", user.id, lesson_id, db.now())["t"]
    return {"due": cards, "total": total, "next_due_at": next_due}


class ConceptIn(BaseModel):
    concept: str = Field(min_length=1, max_length=120)


@app.post("/api/lessons/{lesson_id}/review-concept")
def review_concept(lesson_id: int, body: ConceptIn, user: auth.User = Depends(auth.current_user)):
    """Put a concept's flashcards back into today's reviews: what the chat's schedule_review proposal does once the
    learner confirms it. Cards never reviewed are due already; reviewed ones become due now."""
    with db.connect(DB, immediate=True) as conn:
        Access(conn).load(lesson_id, user.id, need="interact", item="flashcards")
        ids = [r["id"] for r in db.all_(conn, "SELECT id FROM flashcards WHERE lesson_id=? AND lower(concept)=lower(?)",
                                        lesson_id, body.concept.strip())]
        if not ids:
            raise HTTPException(404, f"This lesson has no flashcards on {body.concept.strip()!r}")
        conn.execute(f"UPDATE card_reviews SET due_at=? WHERE user_id=? AND card_id IN ({db.placeholders(ids)})",
                     (db.now(), user.id, *ids))
    return {"concept": body.concept.strip(), "cards_due": len(ids)}


class ReviewIn(BaseModel):
    grade: str = Field(pattern="^(again|hard|good|easy)$")


@app.post("/api/cards/{card_id}/review")
def review_card(card_id: int, body: ReviewIn, user: auth.User = Depends(auth.require("lesson:study"))):
    grade = learning.GRADES[body.grade]
    with db.connect(DB) as conn:          # the checks, which call the users service, outside the write
        card = db.one(conn, "SELECT * FROM flashcards WHERE id=?", card_id)
        if not card:
            raise HTTPException(404, "Card not found")
        Access(conn).load(card["lesson_id"], user.id, need="interact", item="flashcards")
    with db.connect(DB, immediate=True) as conn:
        state = db.one(conn, "SELECT * FROM card_reviews WHERE user_id=? AND card_id=?", user.id, card_id)
        ease, interval, reps = learning.sm2(state["ease"] if state else 2.5, state["interval_days"] if state else 0,
                                            state["reps"] if state else 0, grade)
        now = db.now()
        due = now + interval * learning.DAY
        remembered = int(grade >= srs.REMEMBERED)
        conn.execute("""INSERT INTO card_reviews (user_id, card_id, ease, interval_days, reps, last_grade, due_at, reviewed_at,
                                                  reviews, successes, failures, first_reviewed_at)
                        VALUES (?,?,?,?,?,?,?,?,1,?,?,?) ON CONFLICT(user_id, card_id) DO UPDATE SET ease=excluded.ease,
                        interval_days=excluded.interval_days, reps=excluded.reps, last_grade=excluded.last_grade,
                        due_at=excluded.due_at, reviewed_at=excluded.reviewed_at, reviews=reviews + 1,
                        successes=successes + excluded.successes, failures=failures + excluded.failures""",
                     (user.id, card_id, ease, interval, reps, grade, due, now, remembered, 1 - remembered, now))
        db.insert(conn, """INSERT INTO review_log (user_id, card_id, lesson_id, grade, ease_before, ease_after, interval_before,
                                                interval_after, due_before, reviewed_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                  user.id, card_id, card["lesson_id"], grade, state["ease"] if state else None, ease,
                  state["interval_days"] if state else None, interval, state["due_at"] if state else None, now)
    return {"interval_days": interval, "due_at": due, "state": srs.state({"interval_days": interval, "reviewed_at": now})}


def _deck(conn, user_id: int, lesson_ids: list[int]) -> tuple[list[dict], dict, list[dict]]:
    if not lesson_ids:
        return [], {}, []
    marks = db.placeholders(lesson_ids)
    cards = db.all_(conn, f"SELECT id, lesson_id FROM flashcards WHERE lesson_id IN ({marks})", *lesson_ids)
    reviews = {r["card_id"]: r for r in db.all_(conn, f"""SELECT r.* FROM card_reviews r JOIN flashcards f ON f.id = r.card_id
                                                       WHERE r.user_id=? AND f.lesson_id IN ({marks})""", user_id, *lesson_ids)}
    log = db.all_(conn, f"SELECT grade, interval_before, reviewed_at FROM review_log WHERE user_id=? AND lesson_id IN ({marks})",
                  user_id, *lesson_ids)
    return cards, reviews, log


@app.get("/api/lessons/{lesson_id}/cards/stats")
def deck_stats(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    """This lesson's deck: due, new, learning, young, mastered, retention, the week's forecast."""
    with db.connect(DB) as conn:
        Access(conn).load(lesson_id, user.id, item="flashcards")
        return srs.stats(*_deck(conn, user.id, [lesson_id]))


@app.get("/api/reviews/today")
def todays_review(limit: int = 50, user: auth.User = Depends(auth.current_user)):
    """Today's review across every lesson the learner can study: the numbers and the due cards."""
    with db.connect(DB) as conn:
        acc = Access(conn)
        ids = sorted(acc.visible_ids(user.id, item="flashcards", need="interact"))
        ready = [r["id"] for r in db.all_(conn, f"SELECT id FROM lessons WHERE status='ready' AND id IN ({db.placeholders(ids)})", *ids)] if ids else []
        stats = srs.stats(*_deck(conn, user.id, ready)) if ready else srs.stats([], {}, [])
        titles = {r["id"]: r["title"] for r in db.all_(conn, f"SELECT id, title FROM lessons WHERE id IN ({db.placeholders(ready)})", *ready)} if ready else {}
        queue = db.all_(conn, f"""
            SELECT f.id, f.lesson_id, f.concept, f.front, f.back, f.bloom, f.loc, r.due_at, r.interval_days, r.reps, r.reviewed_at
            FROM flashcards f LEFT JOIN card_reviews r ON r.card_id = f.id AND r.user_id = ?
            WHERE f.lesson_id IN ({db.placeholders(ready)}) AND (r.due_at IS NULL OR r.due_at <= ?)
            ORDER BY (r.due_at IS NULL), r.due_at, f.id LIMIT ?""", user.id, *ready, db.now(), max(1, min(limit, 200))) if ready else []
    for c in queue:
        c["lesson_title"] = titles.get(c["lesson_id"], "")
        c["state"] = srs.state(c)
    return {**stats, "queue": queue, "lessons": len(ready)}


PUBLIC_QUESTION = "id, concept, question, options, bloom, qtype, difficulty, chapter_id, loc"


def _ladder_rows(lad: dict, order: list[str]) -> list[dict]:
    rows = [{"concept": c, "levels": {lvl: cell["state"] for lvl, cell in levels.items()},
             "current": adaptive.current_level(levels), "progress": round(100 * adaptive.progress(levels))}
            for c, levels in lad.items()]
    rank = {t.lower(): i for i, t in enumerate(order)}
    return sorted(rows, key=lambda r: (rank.get(r["concept"].lower(), 999), r["concept"]))


@app.get("/api/lessons/{lesson_id}/adaptive")
def adaptive_next(lesson_id: int, last: int | None = None, user: auth.User = Depends(auth.require("lesson:study"))):
    """Adaptive practice (brief section 7): the next question up Bloom's taxonomy, why it was chosen,
    and the learner's ladder for every concept."""
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id, need="interact", item="quiz")
        questions = db.all_(conn, f"SELECT {PUBLIC_QUESTION} FROM quiz_questions WHERE lesson_id=? ORDER BY id", lesson_id)
        attempts = db.all_(conn, """SELECT a.question_id, a.correct, a.created_at FROM quiz_attempts a
                                    JOIN quiz_questions q ON q.id = a.question_id WHERE a.user_id=? AND q.lesson_id=?""",
                           user.id, lesson_id)
    analysis = db.loads(lesson["analysis"], {})
    importance = {c["term"].lower(): c.get("importance", 3) for c in analysis.get("concepts", [])}
    question, reason = adaptive.next_question(questions, attempts, importance, last)
    if question:
        question = {**question, "options": json.loads(question["options"])}
    order = [c["term"] for c in analysis.get("concepts", [])]
    return {"question": question, "reason": reason, "done": question is None,
            "ladder": _ladder_rows(adaptive.ladder(questions, attempts), order), "levels": bloom.LEVELS}


@app.get("/api/lessons/{lesson_id}/bloom")
def bloom_profile(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    """Per Bloom level: how many questions, how many answered, how many right (latest answer each)."""
    with db.connect(DB) as conn:
        Access(conn).load(lesson_id, user.id, item="quiz")
        rows = db.all_(conn, """
            SELECT q.bloom, COUNT(DISTINCT q.id) AS questions, COUNT(a.id) AS answered, COALESCE(SUM(a.correct), 0) AS correct
            FROM quiz_questions q LEFT JOIN quiz_attempts a ON a.question_id = q.id AND a.user_id = ? AND a.id IN (
                SELECT MAX(id) FROM quiz_attempts WHERE user_id = ? GROUP BY question_id)
            WHERE q.lesson_id = ? GROUP BY q.bloom""", user.id, user.id, lesson_id)
    by = {r["bloom"]: r for r in rows}
    return [{"level": lvl, "questions": by.get(lvl, {}).get("questions", 0), "answered": by.get(lvl, {}).get("answered", 0),
             "accuracy": round(100 * by[lvl]["correct"] / by[lvl]["answered"]) if by.get(lvl, {}).get("answered") else None}
            for lvl in bloom.LEVELS]


class ExplainIn(BaseModel):
    concept: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=5000)


@app.post("/api/lessons/{lesson_id}/explain")
def explain_back(lesson_id: int, body: ExplainIn, user: auth.User = Depends(auth.require("lesson:study"))):
    """Feynman technique: the learner explains a concept in their own words and gets graded."""
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id, need="interact", item="summary")
    analysis = db.loads(lesson["analysis"], {})
    concept = next((c for c in analysis.get("concepts", []) + analysis.get("glossary", [])
                    if c["term"].lower() == body.concept.lower()), None)
    if not concept:
        raise HTTPException(404, "Concept not found in this lesson")
    units = offline.build_units(db.loads(lesson["segments"], []))
    anchor = offline.definition_unit(concept["term"], units)
    context = " ".join(u["text"] for u in units[anchor["i"]: anchor["i"] + 3]) if anchor else ""
    result, engine = ai.evaluate_explanation(concept["term"], concept["definition"], context, body.text)
    result["score"] = max(0, min(100, int(result["score"])))
    with db.connect(DB, immediate=True) as conn:
        db.insert(conn, """INSERT INTO explanations (user_id, lesson_id, concept, text, score, feedback, created_at)
                           VALUES (?,?,?,?,?,?,?)""", user.id, lesson_id, concept["term"], crypto.encrypt_text(body.text),
                  result["score"], json.dumps(result), db.now())
    return {**result, "engine": engine}


# ================================================================ sharing (permission-based)

class ShareIn(BaseModel):
    group_id: int | None = None
    user_id: int | None = None
    # Either the permissions and items themselves (brief section 10), or a level as before.
    perms: list[str] | None = None
    items: list[str] | None = None
    permission: str | None = Field(default=None, pattern="^(view|reshare|edit)$")
    note: str = Field(default="", max_length=300)


def requested(perms, items, permission) -> Grant:
    perms = set(perms) if perms is not None else set(LEGACY[permission or "view"])
    items = set(items) if items is not None else set(ITEMS)
    unknown = (perms - set(PERMS)) | (items - set(ITEMS))
    if unknown:
        raise HTTPException(422, f"Unknown permission or item: {', '.join(sorted(unknown))}")
    if not items:
        raise HTTPException(422, "Share at least one item")
    return Grant(perms | {"view"}, items)


def _check_within(want: Grant, mine: Grant) -> None:
    """A sharer passes on at most what they hold themselves."""
    extra_p, extra_i = want.perms - mine.perms, want.items - mine.items
    if extra_p or extra_i:
        what = ", ".join(sorted(extra_p | extra_i))
        raise HTTPException(403, f"You can't grant {what}: it isn't yours to give (you have {mine.label} access)")


def _grant_row(g: Grant) -> tuple[str, str, str]:
    return g.label, json.dumps(sorted(g.perms, key=PERMS.index)), json.dumps(sorted(g.items, key=ITEMS.index))


@app.post("/api/lessons/{lesson_id}/share")
def share_lesson(lesson_id: int, body: ShareIn, request: Request, user: auth.User = Depends(auth.current_user)):
    if (body.group_id is None) == (body.user_id is None):
        raise HTTPException(400, "Share with exactly one group or one person")
    want = requested(body.perms, body.items, body.permission)
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id, need="reshare")
        if lesson["status"] != "ready":
            raise HTTPException(400, "Wait until the lesson has finished processing")
        _check_within(want, lesson["grant"])
        if body.group_id is not None:
            if body.group_id not in http.get_json("users", f"/internal/users/{user.id}/groups"):
                raise HTTPException(403, "Join the group first")
        elif not http.get_json("users", "/internal/connected", params={"a": user.id, "b": body.user_id})["connected"]:
            raise HTTPException(403, "Connect with this person before sharing directly")
        label, perms, items = _grant_row(want)
        existing = db.one(conn, """SELECT id FROM shares WHERE lesson_id=? AND from_user_id=? AND group_id IS ? AND to_user_id IS ?""",
                          lesson_id, user.id, body.group_id, body.user_id)
        if existing:
            conn.execute("UPDATE shares SET permission=?, perms=?, items=?, note=? WHERE id=?",
                         (label, perms, items, body.note, existing["id"]))
        else:
            db.insert(conn, """INSERT INTO shares (lesson_id, from_user_id, group_id, to_user_id, permission, perms, items, note, created_at)
                               VALUES (?,?,?,?,?,?,?,?,?)""", lesson_id, user.id, body.group_id, body.user_id,
                      label, perms, items, body.note, db.now())
    shared = "everything" if want.items == set(ITEMS) else ", ".join(sorted(want.items, key=ITEMS.index))
    note = f" — {body.note}" if body.note else ""
    announcement = f"📚 shared “{lesson['title']}” ({shared}; {', '.join(sorted(want.perms, key=PERMS.index))}){note}"
    if body.group_id is not None:
        http.notify("chat", "/internal/group-messages", {"group_id": body.group_id, "user_id": user.id, "content": announcement})
    else:
        http.notify("chat", "/internal/direct-messages", {"sender_id": user.id, "recipient_id": body.user_id,
                                                           "body": announcement + f" — open it from your Library (lesson #{lesson_id})"})
    record(request, "share.grant", user, target_type="lesson", target_id=lesson_id,
           details={"group_id": body.group_id, "user_id": body.user_id, "perms": sorted(want.perms), "items": sorted(want.items)})
    return {"ok": True, "permission": label}


@app.get("/api/lessons/{lesson_id}/access")
def lesson_access(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    """Who can open this lesson and what they may do. The owner sees every grant; others see the ones they made."""
    from .store import share_grant

    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id)
        rows = db.all_(conn, "SELECT * FROM shares WHERE lesson_id = ? ORDER BY created_at", lesson_id)
    g: Grant = lesson["grant"]
    if not g.owner:
        rows = [r for r in rows if r["from_user_id"] == user.id]
    names = {}
    try:
        ids = {r["from_user_id"] for r in rows} | {r["to_user_id"] for r in rows if r["to_user_id"]}
        for u in (http.get_json("users", "/internal/users", params={"ids": ",".join(map(str, ids))}) if ids else []):
            names[u["id"]] = u
        groups = {gr["id"]: gr["name"] for gr in http.call("users", "GET", "/api/groups", user_token=user.token).json()}
    except Exception:
        groups = {}
    grants = []
    for r in rows:
        sg = share_grant(r)
        grants.append({"id": r["id"], "permission": r["permission"], "perms": sorted(sg.perms, key=PERMS.index),
                       "items": sorted(sg.items, key=ITEMS.index), "note": r["note"], "created_at": r["created_at"],
                       "from_user_id": r["from_user_id"], "granted_by": names.get(r["from_user_id"], {}).get("display_name", "?"),
                       "group_id": r["group_id"],
                       "group_name": groups.get(r["group_id"], f"group #{r['group_id']}") if r["group_id"] else None,
                       "to_user_id": r["to_user_id"], "user_name": names.get(r["to_user_id"], {}).get("display_name"),
                       "username": names.get(r["to_user_id"], {}).get("username")})
    return {"your_access": g.label, "your_perms": sorted(g.perms, key=PERMS.index), "your_items": sorted(g.items, key=ITEMS.index),
            "perms": PERM_HELP, "items": ITEM_HELP, "grants": grants}


class PermissionIn(BaseModel):
    perms: list[str] | None = None
    items: list[str] | None = None
    permission: str | None = Field(default=None, pattern="^(view|reshare|edit)$")


def _own_share(conn, share_id: int, user_id: int) -> dict:
    share = db.one(conn, "SELECT * FROM shares WHERE id=?", share_id)
    if not share:
        raise HTTPException(404, "Share not found")
    owner = db.one(conn, "SELECT owner_id FROM lessons WHERE id=?", share["lesson_id"])["owner_id"]
    if user_id not in (owner, share["from_user_id"]):
        raise HTTPException(403, "Only the owner or the person who shared it can change this")
    share["is_owner"] = user_id == owner
    return share


@app.put("/api/shares/{share_id}")
def change_permission(share_id: int, body: PermissionIn, request: Request, user: auth.User = Depends(auth.current_user)):
    from .store import share_grant

    want = requested(body.perms, body.items, body.permission)
    with db.connect(DB) as conn:
        share = _own_share(conn, share_id, user.id)
        if not share["is_owner"]:
            raise HTTPException(403, "Only the owner can change what a share allows")
        before = share_grant(share)
        label, perms, items = _grant_row(want)
        conn.execute("UPDATE shares SET permission=?, perms=?, items=? WHERE id=?", (label, perms, items, share_id))
    record(request, "share.change", user, target_type="share", target_id=share_id,
           details={"lesson_id": share["lesson_id"], "from": sorted(before.perms | before.items), "to": sorted(want.perms | want.items)})
    return {"ok": True, "permission": label}


@app.post("/api/lessons/{lesson_id}/copy")
def copy_lesson(lesson_id: int, request: Request, user: auth.User = Depends(auth.require("lesson:create"))):
    """Copy a shared lesson into your own library: the items you were given, without anyone's progress."""
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user.id, need="copy")
        if lesson["status"] != "ready":
            raise HTTPException(400, "Wait until the lesson has finished processing")
        g: Grant = lesson["grant"]
        source_ref, source_type = lesson["source_ref"], lesson["source_type"]
        if "lecture" not in g.items:
            source_ref, source_type = "", "text"
        elif source_type not in ("youtube", "sample") and source_ref:   # its own encrypted copy, so deleting either is safe
            files = storage.store()
            new_key = re.sub(r"(\.\w+)$", f"-copy{int(time.time() * 1000)}\\1", source_ref)
            with files.decrypted_copy(source_ref, suffix=Path(source_ref).suffix) as plain:
                files.save(new_key, plain)
            source_ref = new_key
        analysis = shared_analysis(db.loads(lesson["analysis"], {}), g)
        new_id = db.insert(conn, """INSERT INTO lessons (owner_id, title, source_type, source_ref, status, status_detail, engine,
                                    segments, analysis, notes_md, provenance, source_sha256, indexed_chunks, source_meta, structure,
                                    created_at, tenant_id) VALUES (?,?,?,?, 'ready', '', ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)""",
                           user.id, f"{lesson['title']} (copy)"[:200], source_type, source_ref, lesson["engine"],
                           store.seal(lesson["segments"] if "lecture" in g.items else "[]"), store.seal(json.dumps(analysis)),
                           store.seal(lesson["notes_md"] if "notes" in g.items else ""),
                           json.dumps({**db.loads(lesson["provenance"], {}), "copied_from": lesson_id}),
                           lesson["source_sha256"], lesson["source_meta"] if "lecture" in g.items else "{}",
                           lesson["structure"], db.now(), user.tenant)
        if "quiz" in g.items:
            conn.execute("""INSERT INTO quiz_questions (lesson_id, concept, question, options, answer_index, explanation, bloom,
                            qtype, difficulty, answer_text, accept, chapter_id, loc)
                            SELECT ?, concept, question, options, answer_index, explanation, bloom, qtype, difficulty,
                                   answer_text, accept, chapter_id, loc FROM quiz_questions WHERE lesson_id=?""", (new_id, lesson_id))
        if "flashcards" in g.items:
            conn.execute("""INSERT INTO flashcards (lesson_id, concept, front, back, bloom, chapter_id, loc)
                            SELECT ?, concept, front, back, bloom, chapter_id, loc FROM flashcards WHERE lesson_id=?""",
                         (new_id, lesson_id))
    if "lecture" in g.items:   # the copy gets its own search index
        queue.enqueue("lesson.index", {"lesson_id": new_id, "then_generate": False}, dedupe_key=f"index:{new_id}")
    record(request, "lesson.copy", user, target_type="lesson", target_id=new_id,
           details={"from": lesson_id, "items": sorted(g.items)})
    return {"id": new_id}


@app.delete("/api/shares/{share_id}")
def revoke_share(share_id: int, request: Request, user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        share = _own_share(conn, share_id, user.id)
        conn.execute("DELETE FROM shares WHERE id=?", (share_id,))
    record(request, "share.revoke", user, target_type="share", target_id=share_id,
           details={"lesson_id": share["lesson_id"], "group_id": share["group_id"], "user_id": share["to_user_id"]})
    return {"ok": True}


@app.get("/api/groups/{group_id}/lessons")
def group_lessons(group_id: int, user: auth.User = Depends(auth.current_user)):
    """Material shared with a group, and each member's average mastery on it."""
    if group_id not in http.get_json("users", f"/internal/users/{user.id}/groups"):
        raise HTTPException(403, "Join the group first")
    members = http.get_json("users", f"/internal/groups/{group_id}/members")
    with db.connect(DB) as conn:
        lessons = db.all_(conn, """SELECT l.id, l.title, l.source_type, l.status, s.note, s.created_at AS shared_at, s.from_user_id
                                   FROM shares s JOIN lessons l ON l.id = s.lesson_id WHERE s.group_id = ? ORDER BY s.created_at DESC""",
                          group_id)
        names = {m["id"]: m["display_name"] for m in members}
        for l in lessons:
            l["shared_by"] = names.get(l["from_user_id"], "someone")
        progress = []
        for m in members:
            scores = [learning.lesson_mastery(learning.concept_mastery(conn, m["id"], l["id"])) for l in lessons if l["status"] == "ready"]
            scores = [s for s in scores if s is not None]
            progress.append({**m, "mastery": round(sum(scores) / len(scores)) if scores else None})
    return {"lessons": lessons, "members": progress}


# ================================================================ evaluate

def progress_stats(conn, user: auth.User) -> dict:
    acc = Access(conn)
    visible = acc.visible_ids(user.id)
    lessons, concepts = [], []
    if visible:
        for lesson in db.all_(conn, f"SELECT id, title FROM lessons WHERE status='ready' AND id IN ({db.placeholders(visible)}) "
                                    "ORDER BY created_at DESC", *visible):
            cm = learning.concept_mastery(conn, user.id, lesson["id"])
            lessons.append({"id": lesson["id"], "title": lesson["title"], "mastery": learning.lesson_mastery(cm)})
            concepts += [{"term": c["term"], "lesson": lesson["title"], "lesson_id": lesson["id"], "mastery": c["mastery"],
                          "quiz": c["quiz"], "explain": c["explain"], "cards": c["cards"]}
                         for c in cm.values() if c["mastery"] is not None]
    attempts = db.one(conn, "SELECT COUNT(*) AS n, SUM(correct) AS c FROM quiz_attempts WHERE user_id=?", user.id)
    bloom = db.all_(conn, """SELECT q.bloom, COUNT(*) AS n, SUM(a.correct) AS c FROM quiz_attempts a
                             JOIN quiz_questions q ON q.id = a.question_id WHERE a.user_id=? GROUP BY q.bloom""", user.id)
    profile = {r["bloom"]: round(100 * r["c"] / r["n"]) for r in bloom}
    expl = db.one(conn, "SELECT COUNT(*) AS n, AVG(score) AS s FROM explanations WHERE user_id=?", user.id)
    if expl["n"]:
        profile["explain"] = round(expl["s"])
    cards = db.one(conn, "SELECT COUNT(*) AS n, AVG(last_grade) AS g FROM card_reviews WHERE user_id=?", user.id)
    if cards["n"]:
        profile["recall"] = round(100 * cards["g"] / 5)
    due = sum(db.one(conn, """SELECT COUNT(*) AS n FROM flashcards f LEFT JOIN card_reviews r ON r.card_id=f.id AND r.user_id=?
                              WHERE f.lesson_id=? AND (r.due_at IS NULL OR r.due_at<=?)""", user.id, l["id"], db.now())["n"]
              for l in lessons)

    # Activity per day over the last 14 days: practice here plus questions asked in lecture chat.
    day0 = time.time() - 13 * 86400
    stamps = [r["t"] for r in db.all_(conn, """
        SELECT created_at AS t FROM quiz_attempts WHERE user_id=? AND created_at>=?
        UNION ALL SELECT created_at FROM explanations WHERE user_id=? AND created_at>=?
        UNION ALL SELECT reviewed_at FROM card_reviews WHERE user_id=? AND reviewed_at>=?""",
                                              user.id, day0, user.id, day0, user.id, day0)]
    try:
        stamps += http.get_json("chat", "/internal/activity", params={"user_id": user.id, "since": day0})
    except Exception:
        pass
    days = [time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400)) for i in range(13, -1, -1)]
    counts = {d: 0 for d in days}
    for t in stamps:
        d = time.strftime("%Y-%m-%d", time.localtime(t))
        if d in counts:
            counts[d] += 1
    streak = 0
    for d in reversed(days):
        if counts[d] == 0:
            break
        streak += 1
    return {"lessons": lessons, "concepts": sorted(concepts, key=lambda c: c["mastery"]), "quiz_attempts": attempts["n"],
            "quiz_accuracy": round(100 * attempts["c"] / attempts["n"], 1) if attempts["n"] else None,
            "explanations": expl["n"], "cognitive_profile": profile, "due_cards": due,
            "activity": [{"day": d, "count": counts[d]} for d in days], "streak": streak}


class StudyTimeIn(BaseModel):
    lesson_id: int | None = None          # None: the review page
    seconds: int = Field(ge=1, le=120)


BEAT_CAP = 120   # one heartbeat never credits more than two minutes


@app.post("/api/study-time")
def study_time(body: StudyTimeIn, user: auth.User = Depends(auth.current_user)):
    """The browser reports time spent on a lesson (or the review page) while it's open and in use.
    A beat credits at most the time since the previous one, so two open tabs don't double-count."""
    now = time.time()
    if body.lesson_id:
        with db.connect(DB) as conn:
            Access(conn).load(body.lesson_id, user.id)
    with db.connect(DB, immediate=True) as conn:
        lesson_id, day = body.lesson_id or 0, analytics.day_of(now)
        last = db.one(conn, "SELECT MAX(last_at) AS t FROM study_time WHERE user_id=?", user.id)["t"]
        credit = min(body.seconds, BEAT_CAP, max(0.0, now - last)) if last else min(body.seconds, BEAT_CAP)
        conn.execute("""INSERT INTO study_time (user_id, lesson_id, day, seconds, last_at) VALUES (?,?,?,?,?)
                        ON CONFLICT (user_id, lesson_id, day) DO UPDATE SET seconds = seconds + excluded.seconds,
                        last_at = excluded.last_at""", (user.id, lesson_id, day, credit, now))
    return {"credited": round(credit, 1)}


def dashboard_stats(conn, user: auth.User, now: float | None = None) -> dict:
    """Brief section 11: the personal dashboard and its analytics, over every lesson the learner can open."""
    now = now or time.time()
    acc = Access(conn)
    visible = sorted(acc.visible_ids(user.id))
    lessons = db.all_(conn, f"SELECT id, title, analysis, created_at, owner_id FROM lessons WHERE status='ready' "
                            f"AND id IN ({db.placeholders(visible)}) ORDER BY created_at DESC", *visible) if visible else []
    ids = [l["id"] for l in lessons]
    marks = db.placeholders(ids) if ids else "NULL"

    # Mastery and topic completion per lesson
    concepts, progress, topics_done, topics_total = [], [], 0, 0
    for l in lessons:
        cm = learning.concept_mastery(conn, user.id, l["id"])
        tc = analytics.topic_completion(db.loads(l["analysis"], {}).get("sections", []), cm)
        topics_done, topics_total = topics_done + tc["completed"], topics_total + tc["total"]
        progress.append({"id": l["id"], "title": l["title"], "mastery": learning.lesson_mastery(cm),
                         "topics_completed": tc["completed"], "topics": tc["total"]})
        concepts += [{"term": c["term"], "lesson": l["title"], "lesson_id": l["id"], "mastery": c["mastery"],
                      "quiz": c["quiz"], "explain": c["explain"], "cards": c["cards"]} for c in cm.values()]

    # Answers: all of them for accuracy and its trend; the latest per question for difficulty and level
    answers = db.all_(conn, f"""SELECT a.id, a.correct, a.created_at, q.lesson_id, q.difficulty, q.bloom, q.concept
                               FROM quiz_attempts a JOIN quiz_questions q ON q.id = a.question_id
                               WHERE a.user_id=? AND q.lesson_id IN ({marks}) ORDER BY a.id""", user.id, *ids)
    by_question = {}
    for a in db.all_(conn, f"""SELECT q.id AS qid, a.correct, q.difficulty, q.bloom FROM quiz_attempts a
                              JOIN quiz_questions q ON q.id = a.question_id WHERE a.user_id=? AND q.lesson_id IN ({marks})
                              ORDER BY a.id""", user.id, *ids):
        by_question[a["qid"]] = a
    latest = list(by_question.values())
    levels = analytics.accuracy_by(latest, "bloom", bloom.LEVELS)

    # Flashcards
    cards, reviews, log = _deck(conn, user.id, ids)
    log = db.all_(conn, f"SELECT card_id, grade, interval_before, reviewed_at FROM review_log WHERE user_id=? AND lesson_id IN ({marks})",
                  user.id, *ids) if ids else []
    deck = srs.stats(cards, reviews, log, now)

    # Time and consistency
    days30 = analytics.last_days(30, now)
    times = db.all_(conn, "SELECT lesson_id, day, seconds, last_at FROM study_time WHERE user_id=?", user.id)
    active = {analytics.day_of(t) for t in [a["created_at"] for a in answers] + [e["reviewed_at"] for e in log]}
    active |= {r["day"] for r in times if r["seconds"] >= 60}
    active |= {analytics.day_of(r["created_at"]) for r in db.all_(
        conn, "SELECT created_at FROM explanations WHERE user_id=?", user.id)}

    # When each concept was last practised: answers, explanations and reviews
    last_practised: dict[tuple[int, str], float] = {}
    def seen(lesson_id, concept, t):
        key = (lesson_id, concept.lower())
        last_practised[key] = max(last_practised.get(key, 0), t)
    for a in answers:
        seen(a["lesson_id"], a["concept"], a["created_at"])
    for e in db.all_(conn, f"SELECT lesson_id, concept, created_at FROM explanations WHERE user_id=? AND lesson_id IN ({marks})",
                     user.id, *ids):
        seen(e["lesson_id"], e["concept"], e["created_at"])
    for e in db.all_(conn, f"""SELECT f.lesson_id, f.concept, r.reviewed_at FROM review_log r JOIN flashcards f ON f.id = r.card_id
                              WHERE r.user_id=? AND f.lesson_id IN ({marks})""", user.id, *ids):
        seen(e["lesson_id"], e["concept"], e["reviewed_at"])

    rated = [c for c in concepts if c["mastery"] is not None]
    weak = analytics.weak_concepts(rated, last_practised, now)
    stale = [{**c, "days_since": int((now - last_practised[(c["lesson_id"], c["term"].lower())]) // analytics.DAY)}
             for c in rated if analytics.WEAK <= c["mastery"] < analytics.COMPLETE
             and now - last_practised.get((c["lesson_id"], c["term"].lower()), now) >= 7 * analytics.DAY]
    untouched = [p for p in progress if p["mastery"] is None]

    # Recent activity per lesson
    last_active = {}
    for lesson_id, t in [(a["lesson_id"], a["created_at"]) for a in answers] + [(k[0], v) for k, v in last_practised.items()] \
            + [(r["lesson_id"], r["last_at"]) for r in times if r["lesson_id"]]:
        last_active[lesson_id] = max(last_active.get(lesson_id, 0), t)
    titles = {l["id"]: l["title"] for l in lessons}
    mastery_of = {p["id"]: p["mastery"] for p in progress}
    recent_lectures = [{"id": l["id"], "title": l["title"], "last_active": last_active.get(l["id"]), "mastery": mastery_of[l["id"]]}
                       for l in sorted(lessons, key=lambda l: -last_active.get(l["id"], l["created_at"]))[:5]]
    quiz_sessions: dict[tuple[int, str], dict] = {}
    for a in answers:
        key = (a["lesson_id"], analytics.day_of(a["created_at"]))
        s = quiz_sessions.setdefault(key, {"lesson_id": a["lesson_id"], "title": titles.get(a["lesson_id"], ""), "day": key[1],
                                           "answered": 0, "correct": 0, "at": 0})
        s["answered"] += 1
        s["correct"] += a["correct"]
        s["at"] = max(s["at"], a["created_at"])
    recent_quizzes = [{**s, "accuracy": round(100 * s["correct"] / s["answered"])}
                      for s in sorted(quiz_sessions.values(), key=lambda s: -s["at"])[:5]]

    seconds = sum(r["seconds"] for r in times)
    right = sum(a["correct"] for a in answers)
    return {
        "tiles": {"lectures": len(lessons), "study_hours": round(seconds / 3600, 1),
                  "quiz_accuracy": round(100 * right / len(answers)) if answers else None, "quiz_answers": len(answers),
                  "flashcard_retention": deck["retention"], "topics_completed": topics_done, "topics_total": topics_total,
                  "reviews_due": deck["due"]},
        "recent_lectures": recent_lectures, "recent_quizzes": recent_quizzes,
        "upcoming_reviews": {"due_now": deck["due"], "forecast": [{"day": analytics.day_of(now + i * analytics.DAY), "count": n}
                                                                 for i, n in enumerate(deck["forecast"])]},
        "learning_progress": progress, "weak_concepts": weak,
        "recommended": analytics.recommendations(deck["due"], weak, stale, untouched, levels),
        "analytics": {
            "learning_time": analytics.learning_time(times, days30),
            "topic_completion": {"completed": topics_done, "total": topics_total},
            "quiz_accuracy": analytics.weekly_accuracy(answers, now=now),
            "difficulty": analytics.accuracy_by(latest, "difficulty", practice.DIFFICULTY),
            "retention": {"retention": deck["retention"], "success_rate": deck["success_rate"],
                          "scheduled_reviews": deck["scheduled_reviews"], "weekly": analytics.weekly_retention(log, now=now),
                          "states": {k: deck[k] for k in ("new", "learning", "young", "mastered")}},
            "revision": analytics.revision_frequency(log, days30),
            "cognitive": levels,
            "consistency": analytics.consistency(active, days30),
        },
    }


@app.get("/api/dashboard")
def dashboard(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        return dashboard_stats(conn, user)


@app.get("/api/progress")
def progress(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        return progress_stats(conn, user)


@app.post("/api/progress/report")
def progress_report(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        stats = progress_stats(conn, user)
    compact = {k: stats[k] for k in ("quiz_accuracy", "quiz_attempts", "explanations", "cognitive_profile", "due_cards", "streak")}
    compact["lessons"] = [{"title": l["title"], "mastery": l["mastery"]} for l in stats["lessons"]]
    compact["concepts"] = [{"term": c["term"], "lesson": c["lesson"], "mastery": c["mastery"]} for c in stats["concepts"][:40]]
    report, engine = ai.learning_report(compact)
    return {**report, "engine": engine}


# ================================================================ administration (RBAC: admin)

@app.get("/api/admin/queue")
def admin_queue(status: str | None = None, user: auth.User = Depends(auth.require("admin:system"))):
    return {"stats": queue.stats(), "jobs": queue.recent(status, 50)}


@app.post("/api/admin/queue/{job_id}/retry")
def admin_retry(job_id: int, request: Request, user: auth.User = Depends(auth.require("admin:system"))):
    if not queue.retry_dead(job_id):
        raise HTTPException(404, "No dead job with that id")
    record(request, "admin.job_retry", user, target_type="job", target_id=job_id)
    return {"ok": True}


# ================================================================ internal (other services only)

internal = Depends(auth.require_service)


def _ids(raw: str) -> list[int]:
    return [int(i) for i in raw.split(",") if i.strip().isdigit()]


@app.get("/internal/topics", dependencies=[internal])
def internal_topics(user_ids: str):
    """Study topics per user (owned, ready lessons) for people suggestions."""
    out = {}
    with db.connect(DB) as conn:
        for uid in _ids(user_ids):
            terms, n = set(), 0
            for row in db.all_(conn, "SELECT analysis, status FROM lessons WHERE owner_id=?", uid):
                n += 1
                if row["status"] == "ready":
                    a = db.loads(row["analysis"], {})
                    terms |= {t.lower() for t in a.get("topics", [])} | {c["term"].lower() for c in a.get("concepts", [])}
            out[uid] = {"terms": sorted(terms), "lessons": n}
    return out


@app.get("/internal/groups/share-counts", dependencies=[internal])
def internal_share_counts(ids: str = ""):
    wanted = _ids(ids)
    if not wanted:
        return {}
    with db.connect(DB) as conn:
        rows = db.all_(conn, f"SELECT group_id, COUNT(*) AS n FROM shares WHERE group_id IN ({db.placeholders(wanted)}) GROUP BY group_id", *wanted)
    return {str(r["group_id"]): r["n"] for r in rows}


@app.get("/internal/lessons/{lesson_id}/material", dependencies=[internal])
def internal_material(lesson_id: int, user_id: int):
    """A lesson's text for the chat service, after checking the user may chat with it."""
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user_id, need="interact", item="lecture")
        # the learner's own mastery, for the chat pipeline's mastery_lookup hook (guided answers and quizzes)
        mastery = learning.concept_mastery(conn, user_id, lesson_id) if lesson["status"] == "ready" else {}
    return {"lesson_id": lesson_id, "title": lesson["title"], "status": lesson["status"],
            "segments": db.loads(lesson["segments"], []), "graph": _lesson_graph(lesson), "mastery": mastery}


ORDINALS = {w: i for i, w in enumerate(["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth",
                                          "ninth", "tenth"], start=1)}
_ORDINAL = re.compile(r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d{1,2}(?:st|nd|rd|th))"
                      r"\s+(?:key\s+)?(?:concept|term|idea)\b", re.I)
_LOC = re.compile(r"^\[?\s*(?:(\d{1,2}(?::\d{2}){1,2})|p(?:age|\.)?\s*(\d{1,4}))\s*\]?$", re.I)


def ordinal_concept(text: str) -> int | None:
    """"the third concept from the lecture" → 3."""
    m = _ORDINAL.search(text or "")
    if not m:
        return None
    word = m.group(1).lower()
    return ORDINALS.get(word) or int(re.sub(r"\D", "", word))


def normal_loc(loc: str) -> str:
    """'18:42', '[18:42]', 'p. 14', 'page 14' → the locator form the browser links: '[18:42]' or '[p. 14]'."""
    if not loc.strip():
        return ""
    m = _LOC.match(loc.strip())
    if not m:
        raise HTTPException(422, "A reference points at a time like 18:42 or a page like p. 14")
    return f"[{m.group(1)}]" if m.group(1) else f"[p. {int(m.group(2))}]"


@app.get("/internal/lessons/{lesson_id}/reference", dependencies=[internal])
def internal_reference(lesson_id: int, user_id: int, loc: str = "", concept: str = "", text: str = ""):
    """What a private message points at (brief section 10.2): a lesson, and a moment or page in it, or
    one of its concepts. The sender must be able to open the lesson. Without a concept or a locator,
    "the third concept" in the message picks the lesson's third concept."""
    with db.connect(DB) as conn:
        lesson = Access(conn).load(lesson_id, user_id)
    g: Grant = lesson["grant"]
    concepts = shared_analysis(db.loads(lesson["analysis"], {}), g).get("concepts", [])
    found = None
    if concept.strip():
        found = next((c for c in concepts if c["term"].lower() == concept.strip().lower()), None)
        if not found:
            raise HTTPException(422, f"“{concept.strip()}” isn't one of this lesson's concepts")
    elif not loc.strip() and (n := ordinal_concept(text)):
        found = concepts[n - 1] if n <= len(concepts) else None
    loc = normal_loc(loc) or (found or {}).get("loc", "")
    return {"lesson_id": lesson_id, "title": lesson["title"], "loc": loc, "concept": found["term"] if found else "",
            "kind": "page" if loc.startswith("[p") else "timestamp" if loc else ""}


# ---------------------------------------------------------------- a learner's own data (brief section 12)

LEARNER_ROWS = {   # what a learner leaves on lessons that aren't theirs
    "quiz_attempts": "user_id", "card_reviews": "user_id", "review_log": "user_id", "explanations": "user_id",
    "study_time": "user_id",
}


@app.get("/internal/users/{user_id}/export", dependencies=[internal])
def internal_export(user_id: int):
    """Everything the learning service holds about one learner, readable (decrypted)."""
    with db.connect(DB) as conn:
        owned = db.all_(conn, "SELECT * FROM lessons WHERE owner_id=? ORDER BY id", user_id)
        lessons = []
        for l in owned:
            lessons.append({
                "id": l["id"], "title": l["title"], "source_type": l["source_type"], "status": l["status"],
                "created_at": l["created_at"], "source": db.loads(l["source_meta"], {}),
                "transcript": db.loads(l["segments"], []), "study_kit": db.loads(l["analysis"], {}), "notes_md": l["notes_md"],
                "quiz": [{**q, "options": db.loads(q["options"], [])} for q in db.all_(
                    conn, "SELECT concept, question, options, answer_index, explanation, bloom, qtype, difficulty, answer_text, loc "
                          "FROM quiz_questions WHERE lesson_id=? ORDER BY id", l["id"])],
                "flashcards": db.all_(conn, "SELECT concept, front, back, bloom, loc FROM flashcards WHERE lesson_id=? ORDER BY id", l["id"]),
            })
        attempts = db.all_(conn, """SELECT a.created_at, q.lesson_id, q.question, a.chosen, a.correct, a.response, a.score
                                   FROM quiz_attempts a JOIN quiz_questions q ON q.id = a.question_id WHERE a.user_id=? ORDER BY a.id""",
                           user_id)
        for a in attempts:
            a["response"] = crypto.decrypt_text(a["response"]) if a["response"] else ""
        explanations = db.all_(conn, "SELECT lesson_id, concept, text, score, feedback, created_at FROM explanations WHERE user_id=? ORDER BY id",
                               user_id)
        for e in explanations:
            e["text"] = store.explanation_text(e)
        return {
            "lessons": lessons,
            "quiz_answers": attempts,
            "flashcard_schedule": db.all_(conn, """SELECT f.lesson_id, f.front, r.ease, r.interval_days, r.due_at, r.reviewed_at, r.reviews,
                                                  r.successes, r.failures FROM card_reviews r JOIN flashcards f ON f.id = r.card_id
                                                  WHERE r.user_id=?""", user_id),
            "flashcard_reviews": db.all_(conn, "SELECT lesson_id, card_id, grade, reviewed_at FROM review_log WHERE user_id=? ORDER BY id", user_id),
            "explanations": explanations,
            "study_time": db.all_(conn, "SELECT lesson_id, day, seconds FROM study_time WHERE user_id=? ORDER BY day", user_id),
            "shares_made": db.all_(conn, "SELECT lesson_id, group_id, to_user_id, permission, perms, items, note, created_at FROM shares WHERE from_user_id=?",
                                   user_id),
            "shared_with_me": db.all_(conn, """SELECT s.lesson_id, l.title, s.from_user_id, s.permission, s.created_at FROM shares s
                                              JOIN lessons l ON l.id = s.lesson_id WHERE s.to_user_id=?""", user_id),
        }


class ForgetIn(BaseModel):
    group_ids: list[int] = Field(default_factory=list)     # groups the account owned, which go with it


@app.post("/internal/users/{user_id}/delete", dependencies=[internal])
def internal_forget(user_id: int, body: ForgetIn):
    """Erase a learner: their lessons (with everyone's progress on them), their progress on other
    lessons, and the shares they made, received, or that pointed at groups they owned."""
    with db.connect(DB) as conn:
        owned = db.all_(conn, "SELECT id, source_type, source_ref FROM lessons WHERE owner_id=?", user_id)
        for l in owned:
            purge_lesson(conn, l["id"])
        counts = {table: conn.execute(f"DELETE FROM {table} WHERE {column}=?", (user_id,)).rowcount
                  for table, column in LEARNER_ROWS.items()}
        counts["shares"] = conn.execute("DELETE FROM shares WHERE from_user_id=? OR to_user_id=?", (user_id, user_id)).rowcount
        if body.group_ids:
            counts["shares"] += conn.execute(f"DELETE FROM shares WHERE group_id IN ({db.placeholders(body.group_ids)})",
                                             body.group_ids).rowcount
    for l in owned:
        purge_lesson_elsewhere(l)
    return {"lessons": len(owned), **counts}


class MovedIn(BaseModel):
    user_id: int
    tenant_id: int


@app.post("/internal/tenant-moved", dependencies=[internal])
def internal_tenant_moved(body: MovedIn):
    """An account moved organisation: its own lessons go with it."""
    with db.connect(DB) as conn:
        n = conn.execute("UPDATE lessons SET tenant_id=? WHERE owner_id=?", (body.tenant_id, body.user_id)).rowcount
    return {"moved": n}


class BlockIn(BaseModel):
    blocker_id: int
    blocked_id: int


@app.post("/internal/blocked", dependencies=[internal])
def internal_blocked(body: BlockIn):
    """Someone blocked someone: what the blocker shared with them directly is withdrawn."""
    with db.connect(DB) as conn:
        n = conn.execute("DELETE FROM shares WHERE from_user_id=? AND to_user_id=?", (body.blocker_id, body.blocked_id)).rowcount
    return {"withdrawn": n}


@app.get("/internal/lessons/visible", dependencies=[internal])
def internal_visible(user_id: int, ids: str = ""):
    """Which of these lessons the user can open: a reference in a message only links for someone it's shared with."""
    with db.connect(DB) as conn:
        mine = Access(conn).visible_ids(user_id)
    return {"visible": sorted(set(_ids(ids)) & mine)}


def _lesson_graph(lesson: dict) -> dict:
    """The lesson's typed knowledge graph; lessons analysed before brief section 9 get one built now."""
    analysis = db.loads(lesson["analysis"], {})
    if analysis.get("graph"):
        return analysis["graph"]
    if lesson["status"] != "ready" or not analysis.get("concepts"):
        return {"nodes": [], "edges": []}
    return kg.build(analysis, db.loads(lesson["segments"], []), "offline")


@app.get("/api/graph")
def library_graph(user: auth.User = Depends(auth.current_user)):
    """One knowledge graph over every ready lesson the learner can study, concepts merged by name."""
    with db.connect(DB) as conn:
        ids = sorted(Access(conn).visible_ids(user.id, item="graph"))
        lessons = db.all_(conn, f"SELECT id, title, status, analysis, segments FROM lessons WHERE status='ready' "
                                f"AND id IN ({db.placeholders(ids)})", *ids) if ids else []
    merged = kg.merge([({"id": l["id"], "title": l["title"]}, _lesson_graph(l)) for l in lessons])
    return {**merged, "lessons": [{"id": l["id"], "title": l["title"]} for l in lessons],
            "edge_types": kg.EDGE_TYPES, "node_kinds": kg.NODE_KINDS}


@app.get("/api/graph/tree")
def graph_tree(lesson_id: int | None = None, user: auth.User = Depends(auth.current_user)):
    """The knowledge map as trees: each lesson (its main topic) → its topics → key concepts → terms,
    with the links that cross branches, and which ideas several lessons share."""
    with db.connect(DB) as conn:
        ids = sorted(Access(conn).visible_ids(user.id, item="graph"))
        if lesson_id is not None:
            if lesson_id not in ids:
                raise HTTPException(404, "Lesson not found")
            ids = [lesson_id]
        lessons = db.all_(conn, f"SELECT id, title, status, analysis, segments, created_at FROM lessons WHERE status='ready' "
                                f"AND id IN ({db.placeholders(ids)}) ORDER BY created_at DESC", *ids) if ids else []
    trees = [kg.tree(_lesson_graph(l), {"id": l["id"], "title": l["title"]}) for l in lessons]
    seen: dict[str, list[dict]] = {}

    def walk(n, tree):
        if n["kind"] not in ("lesson", "topic", "group"):
            entry = seen.setdefault(n["label"].lower(), [])
            if not any(x["id"] == tree["lesson_id"] for x in entry):
                entry.append({"id": tree["lesson_id"], "title": tree["title"]})
        for c in n["children"]:
            walk(c, tree)
    for t in trees:
        walk(t["root"], t)
    return {"lessons": trees, "shared": {k: v for k, v in seen.items() if len(v) > 1}, "edge_types": kg.EDGE_TYPES}


@app.get("/internal/groups/{group_id}/material", dependencies=[internal])
def internal_group_material(group_id: int):
    with db.connect(DB) as conn:
        lessons = db.all_(conn, """SELECT DISTINCT l.id, l.title, l.segments FROM shares s JOIN lessons l ON l.id = s.lesson_id
                                   WHERE s.group_id = ? AND l.status = 'ready'""", group_id)
    return [{"lesson_id": l["id"], "title": l["title"], "segments": db.loads(l["segments"], [])} for l in lessons]


@app.get("/internal/audit", dependencies=[internal])
def internal_audit(limit: int = 100, action: str | None = None):
    return audit.entries(DB, limit=min(limit, 1000), action=action)


@app.get("/internal/audit/verify", dependencies=[internal])
def internal_audit_verify():
    return audit.verify(DB)


@app.get("/internal/stats", dependencies=[internal])
def internal_stats():
    with db.connect(DB) as conn:
        by_status = {r["status"]: r["n"] for r in db.all_(conn, "SELECT status, COUNT(*) AS n FROM lessons GROUP BY status")}
    running = [{"id": j["id"], "type": j["type"], "worker": j["locked_by"], "progress": j["progress"], "attempts": j["attempts"]}
               for j in queue.recent("running", 10)]
    return {"lessons": by_status, "queue": queue.stats(), "running_jobs": running, "storage": storage.store().describe(),
            "engine": ai.status()}
