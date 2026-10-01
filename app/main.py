"""Cognitive AI Learning Companion — HTTP API and static front end.

Flow: add a source -> extract/transcribe -> analyse -> notes, quiz, flashcards
-> chat with the lecture -> practise & review -> connect, share, collaborate
-> evaluate progress.
"""
import hashlib
import hmac
import json
import logging
import re
import secrets
import hashlib as _hashlib
import time
from pathlib import Path

from fastapi import BackgroundTasks, Cookie, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import ai, db, exports, ingest, learning, offline, rag

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("companion")

ROOT = Path(__file__).resolve().parent
MAX_UPLOAD_BYTES = 500 * 1024 * 1024
SESSION_COOKIE = "cc_session"

app = FastAPI(title="Cognitive AI Learning Companion")
db.init()


# ================================================================ auth

def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()


def current_user(cc_session: str | None = Cookie(default=None)) -> dict:
    if not cc_session:
        raise HTTPException(401, "Please sign in")
    with db.connect() as conn:
        user = db.one(conn, """SELECT u.id, u.username, u.display_name, u.bio FROM sessions s
                               JOIN users u ON u.id = s.user_id WHERE s.token = ?""", cc_session)
    if not user:
        raise HTTPException(401, "Your session has expired, please sign in again")
    return user


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=60)


def _start_session(response: Response, user_id: int):
    token = secrets.token_urlsafe(32)
    with db.connect() as conn:
        db.insert(conn, "INSERT INTO sessions (token, user_id, created_at) VALUES (?,?,?)", token, user_id, db.now())
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", max_age=30 * 86400)


@app.post("/api/register")
def register(body: Credentials, response: Response):
    salt = secrets.token_hex(16)
    with db.connect() as conn:
        if db.one(conn, "SELECT id FROM users WHERE username = ? COLLATE NOCASE", body.username):
            raise HTTPException(409, "That username is taken")
        user_id = db.insert(conn, """INSERT INTO users (username, display_name, password_hash, salt, created_at)
                                     VALUES (?,?,?,?,?)""",
                            body.username, body.display_name.strip() or body.username,
                            _hash(body.password, salt), salt, db.now())
    _start_session(response, user_id)
    return {"ok": True}


@app.post("/api/login")
def login(body: Credentials, response: Response):
    with db.connect() as conn:
        user = db.one(conn, "SELECT * FROM users WHERE username = ? COLLATE NOCASE", body.username)
    if not user or not hmac.compare_digest(user["password_hash"], _hash(body.password, user["salt"])):
        raise HTTPException(401, "Wrong username or password")
    _start_session(response, user["id"])
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response, cc_session: str | None = Cookie(default=None)):
    if cc_session:
        with db.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token = ?", (cc_session,))
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(current_user)):
    return {**user, **ai.status()}


class Profile(BaseModel):
    display_name: str = Field(min_length=1, max_length=60)
    bio: str = Field(default="", max_length=300)


@app.put("/api/me")
def update_me(body: Profile, user=Depends(current_user)):
    with db.connect() as conn:
        conn.execute("UPDATE users SET display_name=?, bio=? WHERE id=?", (body.display_name, body.bio, user["id"]))
    return {"ok": True}


# ================================================================ lessons: ingest & analyse

def _set_status(lesson_id: int, status: str, detail: str = ""):
    with db.connect() as conn:
        conn.execute("UPDATE lessons SET status=?, status_detail=? WHERE id=?", (status, detail, lesson_id))


def process_lesson(lesson_id: int, source_type: str, source_ref: str, segments: list | None = None):
    """Background pipeline: extract/transcribe, then build the study pack."""
    try:
        if segments is None:
            _set_status(lesson_id, "extracting",
                        "Transcribing audio locally — this can take a few minutes"
                        if source_type in ("audio", "video") else "Extracting text")
            if source_type == "youtube":
                segments = ingest.youtube_segments(source_ref)
            else:
                segments = ingest.file_segments(db.UPLOAD_DIR / source_ref)
        with db.connect() as conn:
            conn.execute("UPDATE lessons SET segments=? WHERE id=?", (json.dumps(segments), lesson_id))
            title = db.one(conn, "SELECT title FROM lessons WHERE id=?", lesson_id)["title"]
        _set_status(lesson_id, "indexing", "Building the search index with the local embedding model")
        indexed = rag.index_lesson(lesson_id, segments)
        engine_now = ai.engine_name()
        _set_status(lesson_id, "analyzing", f"Analysing with {ai.status()['model']} ({engine_now}) — "
                    "a local model on CPU can take several minutes")
        pack, engine = ai.study_pack(title, segments)
        pack["provenance"].update(embedding_model=rag.EMBED_MODEL if indexed else None, indexed_chunks=indexed)
        with db.connect() as conn:
            conn.execute("DELETE FROM quiz_attempts WHERE question_id IN (SELECT id FROM quiz_questions WHERE lesson_id=?)", (lesson_id,))
            conn.execute("DELETE FROM quiz_questions WHERE lesson_id=?", (lesson_id,))
            conn.execute("DELETE FROM card_reviews WHERE card_id IN (SELECT id FROM flashcards WHERE lesson_id=?)", (lesson_id,))
            conn.execute("DELETE FROM flashcards WHERE lesson_id=?", (lesson_id,))
            for q in pack["quiz"]:
                db.insert(conn, """INSERT INTO quiz_questions (lesson_id, concept, question, options, answer_index,
                                   explanation, bloom) VALUES (?,?,?,?,?,?,?)""",
                          lesson_id, q["concept"], q["question"], json.dumps(q["options"]), q["answer_index"],
                          q["explanation"], q.get("bloom", "remember"))
            for card in pack["flashcards"]:
                db.insert(conn, "INSERT INTO flashcards (lesson_id, concept, front, back) VALUES (?,?,?,?)",
                          lesson_id, card["concept"], card["front"], card["back"])
            conn.execute("""UPDATE lessons SET analysis=?, notes_md=?, engine=?, provenance=?, status='ready',
                            status_detail='' WHERE id=?""",
                         (json.dumps(pack["analysis"]), pack["notes_md"], engine, json.dumps(pack["provenance"]), lesson_id))
        log.info("lesson %s ready (%s engine, %d segments)", lesson_id, engine, len(segments))
    except ingest.IngestError as exc:
        _set_status(lesson_id, "failed", str(exc))
    except Exception as exc:
        log.exception("lesson %s failed", lesson_id)
        _set_status(lesson_id, "failed", f"Unexpected error: {exc}")


def _new_lesson(owner_id: int, title: str, source_type: str, source_ref: str) -> int:
    with db.connect() as conn:
        return db.insert(conn, """INSERT INTO lessons (owner_id, title, source_type, source_ref, status, created_at)
                                  VALUES (?,?,?,?, 'queued', ?)""", owner_id, title[:200], source_type, source_ref, db.now())


class YouTubeIn(BaseModel):
    url: str = Field(min_length=5, max_length=500)


@app.post("/api/lessons/youtube")
def add_youtube(body: YouTubeIn, tasks: BackgroundTasks, user=Depends(current_user)):
    try:
        video_id = ingest.youtube_id(body.url)
    except ingest.IngestError as exc:
        raise HTTPException(400, str(exc))
    lesson_id = _new_lesson(user["id"], ingest.youtube_title(video_id), "youtube", video_id)
    tasks.add_task(process_lesson, lesson_id, "youtube", video_id)
    return {"id": lesson_id}


@app.post("/api/lessons/upload")
async def add_upload(tasks: BackgroundTasks, file: UploadFile = File(...), title: str = Form(default=""),
                     user=Depends(current_user)):
    name = Path(file.filename or "upload").name
    try:
        source_type = ingest.source_type_for(name)
    except ingest.IngestError as exc:
        raise HTTPException(400, str(exc))
    lesson_id = _new_lesson(user["id"], title.strip() or Path(name).stem.replace("_", " "), source_type, "")
    stored = f"{lesson_id}{Path(name).suffix.lower()}"
    size, digest = 0, _hashlib.sha256()
    with open(db.UPLOAD_DIR / stored, "wb") as out:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            digest.update(chunk)
            if size > MAX_UPLOAD_BYTES:
                out.close()
                (db.UPLOAD_DIR / stored).unlink(missing_ok=True)
                _set_status(lesson_id, "failed", "File is larger than 500 MB")
                raise HTTPException(413, "File is larger than 500 MB")
            out.write(chunk)
    with db.connect() as conn:
        conn.execute("UPDATE lessons SET source_ref=?, source_sha256=? WHERE id=?", (stored, digest.hexdigest(), lesson_id))
    tasks.add_task(process_lesson, lesson_id, source_type, stored)
    return {"id": lesson_id}


def sample_segments() -> tuple[str, list[dict]]:
    """The bundled lecture: one caption per line, timed at a speaking pace of 2.5 words/second."""
    lines = (ROOT / "samples" / "intro_to_ml.txt").read_text(encoding="utf-8").splitlines()
    t, segments = 0.0, []
    for line in lines[1:]:
        if line.strip():
            segments.append({"text": line.strip(), "start": round(t, 1), "page": None})
            t += len(line.split()) / 2.5
    return lines[0], segments


@app.post("/api/lessons/sample")
def add_sample(tasks: BackgroundTasks, user=Depends(current_user)):
    title, segments = sample_segments()
    lesson_id = _new_lesson(user["id"], title, "sample", "intro_to_ml")
    tasks.add_task(process_lesson, lesson_id, "sample", "intro_to_ml", segments)
    return {"id": lesson_id}


# ---------------------------------------------------------------- access

def visible_lesson_ids(conn, user_id: int) -> set[int]:
    """Lessons the user owns or holds an effective grant for."""
    rows = db.all_(conn, """
        SELECT id FROM lessons WHERE owner_id = ?
        UNION SELECT lesson_id FROM shares WHERE to_user_id = ?
        UNION SELECT s.lesson_id FROM shares s JOIN group_members m ON m.group_id = s.group_id WHERE m.user_id = ?""",
                   user_id, user_id, user_id)
    lessons = {r["id"]: db.one(conn, "SELECT id, owner_id FROM lessons WHERE id=?", r["id"]) for r in rows}
    return {lid for lid, lesson in lessons.items() if lesson and access_level(conn, lesson, user_id)}


# Permission levels for shared material, weakest first. The owner can do everything.
LEVELS = {"view": 1, "reshare": 2, "edit": 3, "owner": 4}
LEVEL_HELP = {"view": "study it", "reshare": "study it and share it on", "edit": "study, share, rename and regenerate it"}


def access_level(conn, lesson: dict, user_id: int, _seen: frozenset = frozenset()) -> str | None:
    """The user's effective access to a lesson, or None.

    A grant counts only while the person who made it still holds reshare access (or owns the lesson),
    and never exceeds the grantor's own level. So revoking or downgrading someone, or their leaving the
    group they got it through, also withdraws everything they passed on.
    """
    if lesson["owner_id"] == user_id:
        return "owner"
    if user_id in _seen:  # A shared with B who shared back with A: a cycle creates no access
        return None
    rows = db.all_(conn, """SELECT permission, from_user_id FROM shares WHERE lesson_id = ? AND (to_user_id = ? OR group_id IN
                            (SELECT group_id FROM group_members WHERE user_id = ?))""", lesson["id"], user_id, user_id)
    best = None
    for r in rows:
        grantor = access_level(conn, lesson, r["from_user_id"], _seen | {user_id})
        if not grantor or LEVELS[grantor] < LEVELS["reshare"]:
            continue
        level = min(r["permission"], "edit" if grantor == "owner" else grantor, key=LEVELS.get)
        if best is None or LEVELS[level] > LEVELS[best]:
            best = level
    return best


def load_lesson(conn, lesson_id: int, user_id: int, need: str = "view") -> dict:
    lesson = db.one(conn, "SELECT * FROM lessons WHERE id=?", lesson_id)
    level = access_level(conn, lesson, user_id) if lesson else None
    if not level:
        raise HTTPException(404, "Lesson not found")
    if LEVELS[level] < LEVELS[need]:
        raise HTTPException(403, f"You need {need} permission for this — ask the owner")
    lesson["access"] = level
    return lesson


def _summary_row(conn, lesson: dict, user_id: int) -> dict:
    analysis = db.loads(lesson["analysis"], {})
    owner = db.one(conn, "SELECT display_name FROM users WHERE id=?", lesson["owner_id"])
    mastery = learning.lesson_mastery(learning.concept_mastery(conn, user_id, lesson["id"])) \
        if lesson["status"] == "ready" else None
    return {
        "id": lesson["id"], "title": lesson["title"], "source_type": lesson["source_type"],
        "status": lesson["status"], "status_detail": lesson["status_detail"], "engine": lesson["engine"],
        "created_at": lesson["created_at"], "owner": owner["display_name"], "mine": lesson["owner_id"] == user_id,
        "topics": analysis.get("topics", [])[:4], "difficulty": analysis.get("difficulty"),
        "study_minutes": analysis.get("study_minutes"), "mastery": mastery,
        "access": access_level(conn, lesson, user_id),
    }


@app.get("/api/lessons")
def list_lessons(user=Depends(current_user)):
    with db.connect() as conn:
        ids = visible_lesson_ids(conn, user["id"])
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        lessons = db.all_(conn, f"SELECT * FROM lessons WHERE id IN ({marks}) ORDER BY created_at DESC", *ids)
        return [_summary_row(conn, l, user["id"]) for l in lessons]


@app.get("/api/lessons/{lesson_id}")
def get_lesson(lesson_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"])
        row = _summary_row(conn, lesson, user["id"])
        questions = db.all_(conn, "SELECT id, concept, question, options, bloom FROM quiz_questions WHERE lesson_id=?", lesson_id)
        mastery = learning.concept_mastery(conn, user["id"], lesson_id) if lesson["status"] == "ready" else {}
        cards = db.one(conn, "SELECT COUNT(*) AS n FROM flashcards WHERE lesson_id=?", lesson_id)["n"]
    for q in questions:
        q["options"] = json.loads(q["options"])
    return {
        **row,
        "source_ref": lesson["source_ref"],
        "segments": db.loads(lesson["segments"], []),
        "analysis": db.loads(lesson["analysis"], {}),
        "notes_md": lesson["notes_md"],
        "quiz": questions,
        "flashcard_count": cards,
        "concept_mastery": list(mastery.values()),
        "provenance": db.loads(lesson["provenance"], {}),
        "source_sha256": lesson["source_sha256"],
    }


@app.delete("/api/lessons/{lesson_id}")
def delete_lesson(lesson_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"])
        if lesson["owner_id"] != user["id"]:
            raise HTTPException(403, "Only the owner can delete a lesson")
        for sql in ("DELETE FROM quiz_attempts WHERE question_id IN (SELECT id FROM quiz_questions WHERE lesson_id=?)",
                    "DELETE FROM quiz_questions WHERE lesson_id=?",
                    "DELETE FROM card_reviews WHERE card_id IN (SELECT id FROM flashcards WHERE lesson_id=?)",
                    "DELETE FROM flashcards WHERE lesson_id=?", "DELETE FROM lesson_chat WHERE lesson_id=?",
                    "DELETE FROM explanations WHERE lesson_id=?", "DELETE FROM shares WHERE lesson_id=?",
                    "DELETE FROM lessons WHERE id=?"):
            conn.execute(sql, (lesson_id,))
    if lesson["source_type"] not in ("youtube", "sample") and lesson["source_ref"]:
        (db.UPLOAD_DIR / lesson["source_ref"]).unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/lessons/{lesson_id}/regenerate")
def regenerate(lesson_id: int, tasks: BackgroundTasks, user=Depends(current_user)):
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"], need="edit")
    segments = db.loads(lesson["segments"], []) or None
    _set_status(lesson_id, "queued")
    tasks.add_task(process_lesson, lesson_id, lesson["source_type"], lesson["source_ref"], segments)
    return {"ok": True}


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


@app.put("/api/lessons/{lesson_id}")
def rename_lesson(lesson_id: int, body: RenameIn, user=Depends(current_user)):
    with db.connect() as conn:
        load_lesson(conn, lesson_id, user["id"], need="edit")
        conn.execute("UPDATE lessons SET title=? WHERE id=?", (body.title.strip(), lesson_id))
    return {"ok": True}


def _safe_name(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", title).strip("_")[:60] or "lesson"


def build_report(conn, lesson: dict, user: dict) -> dict:
    """The lecture report: content, how it was generated, and this learner's results on it."""
    segments = db.loads(lesson["segments"], [])
    cm = learning.concept_mastery(conn, user["id"], lesson["id"])
    answers = db.one(conn, """SELECT COUNT(*) AS n, SUM(a.correct) AS c FROM quiz_attempts a
                              JOIN quiz_questions q ON q.id=a.question_id WHERE a.user_id=? AND q.lesson_id=?""",
                     user["id"], lesson["id"])
    reviewed = db.one(conn, """SELECT COUNT(*) AS n FROM card_reviews r JOIN flashcards f ON f.id=r.card_id
                               WHERE r.user_id=? AND f.lesson_id=?""", user["id"], lesson["id"])["n"]
    explained = db.one(conn, "SELECT COUNT(*) AS n FROM explanations WHERE user_id=? AND lesson_id=?",
                       user["id"], lesson["id"])["n"]
    quiz = db.all_(conn, "SELECT question, options, answer_index, explanation, bloom FROM quiz_questions WHERE lesson_id=?",
                   lesson["id"])
    for q in quiz:
        q["options"] = json.loads(q["options"])
    source = {"youtube": f"https://youtu.be/{lesson['source_ref']}", "sample": "bundled sample lecture"}.get(
        lesson["source_type"], lesson["source_ref"])
    return {
        "meta": {"title": lesson["title"], "source_type": lesson["source_type"], "source": source,
                 "length": exports.length_label(segments), "reader": user["display_name"],
                 "source_sha256": lesson["source_sha256"]},
        "analysis": db.loads(lesson["analysis"], {}),
        "provenance": db.loads(lesson["provenance"], {}),
        "quiz": quiz,
        "learner": {
            "mastery": learning.lesson_mastery(cm),
            "quiz_answers": answers["n"],
            "quiz_accuracy": round(100 * answers["c"] / answers["n"]) if answers["n"] else None,
            "cards_reviewed": reviewed, "explanations": explained,
            "concepts": [{"term": c["term"], "mastery": c["mastery"]} for c in cm.values()],
        },
    }


def _ready_lesson(conn, lesson_id: int, user_id: int) -> dict:
    lesson = load_lesson(conn, lesson_id, user_id)
    if lesson["status"] != "ready":
        raise HTTPException(409, "This lesson is still being processed")
    return lesson


@app.get("/api/lessons/{lesson_id}/report")
def lesson_report(lesson_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        return build_report(conn, _ready_lesson(conn, lesson_id, user["id"]), user)


@app.get("/api/lessons/{lesson_id}/report.pdf")
def lesson_report_pdf(lesson_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        lesson = _ready_lesson(conn, lesson_id, user["id"])
        report = build_report(conn, lesson, user)
    return Response(exports.report_pdf(report), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{_safe_name(lesson["title"])}_report.pdf"'})


@app.get("/api/lessons/{lesson_id}/flashcards.apkg")
def lesson_anki(lesson_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        lesson = _ready_lesson(conn, lesson_id, user["id"])
        cards = db.all_(conn, "SELECT id, concept, front, back FROM flashcards WHERE lesson_id=? ORDER BY id", lesson_id)
    return Response(exports.anki_deck(lesson_id, lesson["title"], cards), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{_safe_name(lesson["title"])}.apkg"'})


@app.get("/api/lessons/{lesson_id}/transcript.{fmt}")
def lesson_transcript(lesson_id: int, fmt: str, user=Depends(current_user)):
    if fmt not in ("srt", "txt"):
        raise HTTPException(404, "Use transcript.srt or transcript.txt")
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"])
    segments = db.loads(lesson["segments"], [])
    if fmt == "srt" and not any(s.get("start") is not None for s in segments):
        raise HTTPException(400, "This material has no timestamps; download transcript.txt instead")
    body = exports.transcript_srt(segments) if fmt == "srt" else exports.transcript_txt(segments)
    return PlainTextResponse(body, headers={"Content-Disposition": f'attachment; filename="{_safe_name(lesson["title"])}.{fmt}"'})


@app.get("/api/lessons/{lesson_id}/notes.md")
def download_notes(lesson_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"])
    safe = _safe_name(lesson["title"])
    return PlainTextResponse(lesson["notes_md"], media_type="text/markdown",
                             headers={"Content-Disposition": f'attachment; filename="{safe}.md"'})


@app.get("/api/lessons/{lesson_id}/media")
def lesson_media(lesson_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"])
    if lesson["source_type"] not in ("audio", "video", "pdf"):
        raise HTTPException(404, "No media for this lesson")
    return FileResponse(db.UPLOAD_DIR / lesson["source_ref"])


# ================================================================ chat with the lecture

class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


@app.get("/api/lessons/{lesson_id}/chat")
def get_chat(lesson_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        load_lesson(conn, lesson_id, user["id"])
        return db.all_(conn, """SELECT role, content, created_at FROM lesson_chat
                                WHERE lesson_id=? AND user_id=? ORDER BY id""", lesson_id, user["id"])


@app.post("/api/lessons/{lesson_id}/chat")
def post_chat(lesson_id: int, body: ChatIn, user=Depends(current_user)):
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"])
        history = db.all_(conn, "SELECT role, content FROM lesson_chat WHERE lesson_id=? AND user_id=? ORDER BY id",
                          lesson_id, user["id"])
    source = {"title": lesson["title"], "segments": db.loads(lesson["segments"], []), "lesson_id": lesson_id}
    reply, engine = ai.chat(body.message, [source], history)
    with db.connect() as conn:
        for role, content in (("user", body.message), ("assistant", reply)):
            db.insert(conn, "INSERT INTO lesson_chat (lesson_id, user_id, role, content, created_at) VALUES (?,?,?,?,?)",
                      lesson_id, user["id"], role, content, db.now())
    return {"reply": reply, "engine": engine}


@app.delete("/api/lessons/{lesson_id}/chat")
def clear_chat(lesson_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        load_lesson(conn, lesson_id, user["id"])
        conn.execute("DELETE FROM lesson_chat WHERE lesson_id=? AND user_id=?", (lesson_id, user["id"]))
    return {"ok": True}


# ================================================================ practice & review

class AttemptIn(BaseModel):
    chosen: int = Field(ge=0, le=10)


@app.post("/api/quiz/{question_id}/attempt")
def attempt(question_id: int, body: AttemptIn, user=Depends(current_user)):
    with db.connect() as conn:
        q = db.one(conn, "SELECT * FROM quiz_questions WHERE id=?", question_id)
        if not q:
            raise HTTPException(404, "Question not found")
        load_lesson(conn, q["lesson_id"], user["id"])
        correct = int(body.chosen == q["answer_index"])
        db.insert(conn, "INSERT INTO quiz_attempts (user_id, question_id, chosen, correct, created_at) VALUES (?,?,?,?,?)",
                  user["id"], question_id, body.chosen, correct, db.now())
    return {"correct": bool(correct), "answer_index": q["answer_index"], "explanation": q["explanation"]}


@app.get("/api/lessons/{lesson_id}/cards")
def due_cards(lesson_id: int, user=Depends(current_user)):
    """Cards due now: new cards plus reviews whose interval has elapsed, most overdue first."""
    with db.connect() as conn:
        load_lesson(conn, lesson_id, user["id"])
        cards = db.all_(conn, """
            SELECT f.id, f.concept, f.front, f.back, r.due_at, r.reps, r.interval_days FROM flashcards f
            LEFT JOIN card_reviews r ON r.card_id = f.id AND r.user_id = ?
            WHERE f.lesson_id = ? AND (r.due_at IS NULL OR r.due_at <= ?)
            ORDER BY COALESCE(r.due_at, 0), f.id""", user["id"], lesson_id, db.now())
        total = db.one(conn, "SELECT COUNT(*) AS n FROM flashcards WHERE lesson_id=?", lesson_id)["n"]
        next_due = db.one(conn, """SELECT MIN(r.due_at) AS t FROM card_reviews r JOIN flashcards f ON f.id=r.card_id
                                   WHERE r.user_id=? AND f.lesson_id=? AND r.due_at > ?""", user["id"], lesson_id, db.now())["t"]
    return {"due": cards, "total": total, "next_due_at": next_due}


class ReviewIn(BaseModel):
    grade: str = Field(pattern="^(again|hard|good|easy)$")


@app.post("/api/cards/{card_id}/review")
def review_card(card_id: int, body: ReviewIn, user=Depends(current_user)):
    grade = learning.GRADES[body.grade]
    with db.connect() as conn:
        card = db.one(conn, "SELECT * FROM flashcards WHERE id=?", card_id)
        if not card:
            raise HTTPException(404, "Card not found")
        load_lesson(conn, card["lesson_id"], user["id"])
        state = db.one(conn, "SELECT * FROM card_reviews WHERE user_id=? AND card_id=?", user["id"], card_id)
        ease, interval, reps = learning.sm2(state["ease"] if state else 2.5, state["interval_days"] if state else 0,
                                            state["reps"] if state else 0, grade)
        due = db.now() + interval * learning.DAY
        conn.execute("""INSERT INTO card_reviews (user_id, card_id, ease, interval_days, reps, last_grade, due_at)
                        VALUES (?,?,?,?,?,?,?) ON CONFLICT(user_id, card_id) DO UPDATE SET ease=excluded.ease,
                        interval_days=excluded.interval_days, reps=excluded.reps, last_grade=excluded.last_grade,
                        due_at=excluded.due_at""", (user["id"], card_id, ease, interval, reps, grade, due))
    return {"interval_days": interval, "due_at": due}


class ExplainIn(BaseModel):
    concept: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=5000)


@app.post("/api/lessons/{lesson_id}/explain")
def explain_back(lesson_id: int, body: ExplainIn, user=Depends(current_user)):
    """Feynman technique: the learner explains a concept in their own words and gets graded."""
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"])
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
    with db.connect() as conn:
        db.insert(conn, """INSERT INTO explanations (user_id, lesson_id, concept, text, score, feedback, created_at)
                           VALUES (?,?,?,?,?,?,?)""", user["id"], lesson_id, concept["term"], body.text,
                  result["score"], json.dumps(result), db.now())
    return {**result, "engine": engine}


# ================================================================ connect with users

def _user_terms(conn, user_id: int) -> set[str]:
    terms = set()
    for row in db.all_(conn, "SELECT analysis FROM lessons WHERE owner_id=? AND status='ready'", user_id):
        a = db.loads(row["analysis"], {})
        terms |= {t.lower() for t in a.get("topics", [])}
        terms |= {c["term"].lower() for c in a.get("concepts", [])}
    return terms


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


def connection_status(conn, me: int, other: int) -> str:
    """none | outgoing | incoming | connected"""
    row = db.one(conn, """SELECT requester_id, status FROM connection_requests
                          WHERE (requester_id=? AND addressee_id=?) OR (requester_id=? AND addressee_id=?)
                          ORDER BY status = 'accepted' DESC LIMIT 1""", me, other, other, me)
    if not row or row["status"] == "declined":
        return "none"
    if row["status"] == "accepted":
        return "connected"
    return "outgoing" if row["requester_id"] == me else "incoming"


def connected(conn, a: int, b: int) -> bool:
    return connection_status(conn, a, b) == "connected"


def _person(conn, me: dict, other: dict, mine: set[str]) -> dict:
    theirs = _user_terms(conn, other["id"])
    shared = sorted(mine & theirs)
    union = mine | theirs
    lessons = db.one(conn, "SELECT COUNT(*) AS n FROM lessons WHERE owner_id=?", other["id"])["n"]
    status = connection_status(conn, me["id"], other["id"])
    return {"id": other["id"], "username": other["username"], "display_name": other["display_name"], "bio": other["bio"],
            "shared_topics": shared[:8], "match": round(100 * len(shared) / len(union)) if union else 0,
            "status": status, "connected": status == "connected", "lessons": lessons}


@app.get("/api/people")
def people(user=Depends(current_user)):
    """Suggested learners, ranked by how much their study topics overlap with yours."""
    with db.connect() as conn:
        mine = _user_terms(conn, user["id"])
        others = db.all_(conn, "SELECT id, username, display_name, bio FROM users WHERE id != ?", user["id"])
        out = [_person(conn, user, o, mine) for o in others]
    return sorted(out, key=lambda p: (-p["match"], p["display_name"].lower()))


@app.get("/api/users/search")
def search_users(q: str, user=Depends(current_user)):
    """Find people by unique username (an exact @username match comes first) or display name."""
    term = q.strip().lstrip("@")
    if len(term) < 2:
        raise HTTPException(400, "Type at least 2 characters")
    like = "%" + term.replace("%", r"\%").replace("_", r"\_") + "%"
    with db.connect() as conn:
        mine = _user_terms(conn, user["id"])
        rows = db.all_(conn, r"""SELECT id, username, display_name, bio FROM users WHERE id != ? AND
                                (username LIKE ? ESCAPE '\' OR display_name LIKE ? ESCAPE '\')
                                ORDER BY username = ? COLLATE NOCASE DESC, username LIMIT 20""",
                       user["id"], like, like, term)
        return [_person(conn, user, r, mine) for r in rows]


@app.get("/api/users/by-username/{username}")
def user_by_username(username: str, user=Depends(current_user)):
    with db.connect() as conn:
        row = db.one(conn, "SELECT id, username, display_name, bio FROM users WHERE username = ? COLLATE NOCASE",
                     username.lstrip("@"))
        if not row:
            raise HTTPException(404, f"No user called @{username.lstrip('@')}")
        return _person(conn, user, row, _user_terms(conn, user["id"]))


@app.post("/api/people/{peer_id}/connect")
def request_connection(peer_id: int, user=Depends(current_user)):
    """Send a connection request, or accept theirs if they already asked you."""
    if peer_id == user["id"]:
        raise HTTPException(400, "You can't connect with yourself")
    with db.connect() as conn:
        if not db.one(conn, "SELECT id FROM users WHERE id=?", peer_id):
            raise HTTPException(404, "User not found")
        status = connection_status(conn, user["id"], peer_id)
        if status == "incoming":
            conn.execute("""UPDATE connection_requests SET status='accepted', responded_at=?
                            WHERE requester_id=? AND addressee_id=?""", (db.now(), peer_id, user["id"]))
            return {"status": "connected"}
        if status == "none":
            conn.execute("DELETE FROM connection_requests WHERE requester_id=? AND addressee_id=?", (user["id"], peer_id))
            db.insert(conn, """INSERT INTO connection_requests (requester_id, addressee_id, status, created_at)
                               VALUES (?,?, 'pending', ?)""", user["id"], peer_id, db.now())
            return {"status": "outgoing"}
        return {"status": status}


@app.delete("/api/people/{peer_id}/connect")
def remove_connection(peer_id: int, user=Depends(current_user)):
    """Cancel a request you sent, or remove an existing connection."""
    with db.connect() as conn:
        conn.execute("""DELETE FROM connection_requests WHERE (requester_id=? AND addressee_id=?)
                        OR (requester_id=? AND addressee_id=?)""", (user["id"], peer_id, peer_id, user["id"]))
    return {"ok": True}


@app.get("/api/connections")
def my_connections(user=Depends(current_user)):
    with db.connect() as conn:
        rows = db.all_(conn, """
            SELECT r.id, r.status, r.requester_id, r.created_at, u.id AS peer_id, u.username, u.display_name
            FROM connection_requests r JOIN users u
              ON u.id = CASE WHEN r.requester_id = ? THEN r.addressee_id ELSE r.requester_id END
            WHERE (r.requester_id = ? OR r.addressee_id = ?) AND r.status != 'declined'
            ORDER BY r.created_at DESC""", user["id"], user["id"], user["id"])
    out = {"connected": [], "incoming": [], "outgoing": []}
    for r in rows:
        kind = "connected" if r["status"] == "accepted" else "outgoing" if r["requester_id"] == user["id"] else "incoming"
        out[kind].append({"request_id": r["id"], "id": r["peer_id"], "username": r["username"],
                          "display_name": r["display_name"], "since": r["created_at"]})
    return out


@app.post("/api/connections/{request_id}/{decision}")
def answer_request(request_id: int, decision: str, user=Depends(current_user)):
    if decision not in ("accept", "decline"):
        raise HTTPException(404, "Use accept or decline")
    with db.connect() as conn:
        req = db.one(conn, "SELECT * FROM connection_requests WHERE id=?", request_id)
        if not req or req["addressee_id"] != user["id"] or req["status"] != "pending":
            raise HTTPException(404, "No pending request")
        conn.execute("UPDATE connection_requests SET status=?, responded_at=? WHERE id=?",
                     ("accepted" if decision == "accept" else "declined", db.now(), request_id))
    return {"ok": True}


# ---------------------------------------------------------------- private messages

def _conversation(conn, a: int, b: int, create: bool = False) -> int | None:
    low, high = sorted((a, b))
    row = db.one(conn, "SELECT id FROM conversations WHERE user_low=? AND user_high=?", low, high)
    if row:
        return row["id"]
    if create:
        return db.insert(conn, "INSERT INTO conversations (user_low, user_high, created_at) VALUES (?,?,?)", low, high, db.now())
    return None


def send_direct(conn, sender: int, recipient: int, body: str) -> int:
    conv = _conversation(conn, sender, recipient, create=True)
    return db.insert(conn, "INSERT INTO direct_messages (conversation_id, sender_id, body, created_at) VALUES (?,?,?,?)",
                     conv, sender, body, db.now())


@app.get("/api/messages")
def conversations(user=Depends(current_user)):
    """Your private conversations, most recent first, with unread counts."""
    with db.connect() as conn:
        return db.all_(conn, """
            SELECT u.id AS peer_id, u.username, u.display_name,
                   (SELECT body FROM direct_messages WHERE conversation_id = c.id ORDER BY id DESC LIMIT 1) AS last_body,
                   (SELECT MAX(created_at) FROM direct_messages WHERE conversation_id = c.id) AS last_at,
                   (SELECT COUNT(*) FROM direct_messages WHERE conversation_id = c.id AND sender_id != ? AND read_at IS NULL) AS unread
            FROM conversations c JOIN users u ON u.id = CASE WHEN c.user_low = ? THEN c.user_high ELSE c.user_low END
            WHERE c.user_low = ? OR c.user_high = ?
            ORDER BY last_at DESC""", user["id"], user["id"], user["id"], user["id"])


@app.get("/api/messages/unread")
def unread_count(user=Depends(current_user)):
    with db.connect() as conn:
        n = db.one(conn, """SELECT COUNT(*) AS n FROM direct_messages m JOIN conversations c ON c.id = m.conversation_id
                            WHERE (c.user_low = ? OR c.user_high = ?) AND m.sender_id != ? AND m.read_at IS NULL""",
                   user["id"], user["id"], user["id"])["n"]
        pending = db.one(conn, "SELECT COUNT(*) AS n FROM connection_requests WHERE addressee_id=? AND status='pending'",
                         user["id"])["n"]
    return {"messages": n, "requests": pending}


@app.get("/api/messages/{peer_id}")
def direct_thread(peer_id: int, after: int = 0, user=Depends(current_user)):
    with db.connect() as conn:
        peer = db.one(conn, "SELECT id, username, display_name FROM users WHERE id=?", peer_id)
        if not peer:
            raise HTTPException(404, "User not found")
        conv = _conversation(conn, user["id"], peer_id)
        messages = db.all_(conn, """SELECT id, sender_id, body, created_at, read_at FROM direct_messages
                                    WHERE conversation_id=? AND id > ? ORDER BY id LIMIT 500""", conv, after) if conv else []
        if conv:
            conn.execute("UPDATE direct_messages SET read_at=? WHERE conversation_id=? AND sender_id=? AND read_at IS NULL",
                         (db.now(), conv, peer_id))
        return {"peer": peer, "can_send": connected(conn, user["id"], peer_id), "messages": messages}


@app.post("/api/messages/{peer_id}")
def send_message(peer_id: int, body: MessageIn, user=Depends(current_user)):
    with db.connect() as conn:
        if not connected(conn, user["id"], peer_id):
            raise HTTPException(403, "You can only message people you're connected with")
        return {"id": send_direct(conn, user["id"], peer_id, body.content)}


# ================================================================ study groups, sharing, group chat

class GroupIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)


def _require_member(conn, group_id: int, user_id: int):
    if not db.one(conn, "SELECT 1 AS x FROM study_groups WHERE id=?", group_id):
        raise HTTPException(404, "Group not found")
    if not db.one(conn, "SELECT 1 AS x FROM group_members WHERE group_id=? AND user_id=?", group_id, user_id):
        raise HTTPException(403, "Join the group first")


@app.get("/api/groups")
def list_groups(user=Depends(current_user)):
    with db.connect() as conn:
        return db.all_(conn, """
            SELECT g.id, g.name, g.description, g.created_at,
                   (SELECT COUNT(*) FROM group_members m WHERE m.group_id = g.id) AS members,
                   (SELECT COUNT(*) FROM shares s WHERE s.group_id = g.id) AS shared,
                   EXISTS(SELECT 1 FROM group_members m WHERE m.group_id = g.id AND m.user_id = ?) AS joined
            FROM study_groups g ORDER BY joined DESC, g.created_at DESC""", user["id"])


@app.post("/api/groups")
def create_group(body: GroupIn, user=Depends(current_user)):
    with db.connect() as conn:
        group_id = db.insert(conn, "INSERT INTO study_groups (name, description, owner_id, created_at) VALUES (?,?,?,?)",
                             body.name.strip(), body.description.strip(), user["id"], db.now())
        db.insert(conn, "INSERT INTO group_members (group_id, user_id, joined_at) VALUES (?,?,?)", group_id, user["id"], db.now())
    return {"id": group_id}


@app.post("/api/groups/{group_id}/join")
def join_group(group_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        if not db.one(conn, "SELECT 1 AS x FROM study_groups WHERE id=?", group_id):
            raise HTTPException(404, "Group not found")
        conn.execute("INSERT OR IGNORE INTO group_members (group_id, user_id, joined_at) VALUES (?,?,?)",
                     (group_id, user["id"], db.now()))
    return {"ok": True}


@app.post("/api/groups/{group_id}/leave")
def leave_group(group_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        conn.execute("DELETE FROM group_members WHERE group_id=? AND user_id=?", (group_id, user["id"]))
    return {"ok": True}


def _group_lessons(conn, group_id: int) -> list[dict]:
    return db.all_(conn, """
        SELECT l.id, l.title, l.source_type, l.status, l.segments, s.note, s.created_at AS shared_at,
               u.display_name AS shared_by FROM shares s
        JOIN lessons l ON l.id = s.lesson_id JOIN users u ON u.id = s.from_user_id
        WHERE s.group_id = ? ORDER BY s.created_at DESC""", group_id)


@app.get("/api/groups/{group_id}")
def get_group(group_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        _require_member(conn, group_id, user["id"])
        group = db.one(conn, "SELECT id, name, description, owner_id FROM study_groups WHERE id=?", group_id)
        members = db.all_(conn, """SELECT u.id, u.display_name, u.username FROM group_members m
                                   JOIN users u ON u.id = m.user_id WHERE m.group_id=? ORDER BY m.joined_at""", group_id)
        lessons = _group_lessons(conn, group_id)
        # Collaborative evaluation: each member's mastery on the material shared here.
        for m in members:
            scores = [learning.lesson_mastery(learning.concept_mastery(conn, m["id"], l["id"]))
                      for l in lessons if l["status"] == "ready"]
            scores = [s for s in scores if s is not None]
            m["mastery"] = round(sum(scores) / len(scores)) if scores else None
    for l in lessons:
        l.pop("segments")
    return {**group, "members": members, "lessons": lessons}


class ShareIn(BaseModel):
    group_id: int | None = None
    user_id: int | None = None
    permission: str = Field(default="view", pattern="^(view|reshare|edit)$")
    note: str = Field(default="", max_length=300)


@app.post("/api/lessons/{lesson_id}/share")
def share_lesson(lesson_id: int, body: ShareIn, user=Depends(current_user)):
    if (body.group_id is None) == (body.user_id is None):
        raise HTTPException(400, "Share with exactly one group or one person")
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"], need="reshare")
        if lesson["status"] != "ready":
            raise HTTPException(400, "Wait until the lesson has finished processing")
        # You can pass on at most the access you have yourself.
        if LEVELS[body.permission] > min(LEVELS[lesson["access"]], LEVELS["edit"]):
            raise HTTPException(403, f"You can't grant {body.permission} access; you have {lesson['access']} access")
        if body.group_id is not None:
            _require_member(conn, body.group_id, user["id"])
        elif not connected(conn, user["id"], body.user_id):
            raise HTTPException(403, "Connect with this person before sharing directly")
        existing = db.one(conn, """SELECT id FROM shares WHERE lesson_id=? AND from_user_id=? AND
                                   group_id IS ? AND to_user_id IS ?""", lesson_id, user["id"], body.group_id, body.user_id)
        if existing:
            conn.execute("UPDATE shares SET permission=?, note=? WHERE id=?", (body.permission, body.note, existing["id"]))
        else:
            db.insert(conn, """INSERT INTO shares (lesson_id, from_user_id, group_id, to_user_id, permission, note, created_at)
                               VALUES (?,?,?,?,?,?,?)""", lesson_id, user["id"], body.group_id, body.user_id,
                      body.permission, body.note, db.now())
        note = f" — {body.note}" if body.note else ""
        announcement = f"📚 shared “{lesson['title']}” ({body.permission} access){note}"
        if body.group_id is not None:
            db.insert(conn, "INSERT INTO group_messages (group_id, user_id, content, created_at) VALUES (?,?,?,?)",
                      body.group_id, user["id"], announcement, db.now())
        else:
            send_direct(conn, user["id"], body.user_id, announcement + f" — open it from your Library (lesson #{lesson_id})")
    return {"ok": True}


@app.get("/api/lessons/{lesson_id}/access")
def lesson_access(lesson_id: int, user=Depends(current_user)):
    """Who can open this lesson and how. The owner sees every grant; others see the ones they made."""
    with db.connect() as conn:
        lesson = load_lesson(conn, lesson_id, user["id"])
        rows = db.all_(conn, """
            SELECT s.id, s.permission, s.note, s.created_at, s.from_user_id, fu.display_name AS granted_by,
                   s.group_id, g.name AS group_name, s.to_user_id, tu.display_name AS user_name, tu.username
            FROM shares s JOIN users fu ON fu.id = s.from_user_id
            LEFT JOIN study_groups g ON g.id = s.group_id LEFT JOIN users tu ON tu.id = s.to_user_id
            WHERE s.lesson_id = ? ORDER BY s.created_at""", lesson_id)
    if lesson["access"] != "owner":
        rows = [r for r in rows if r["from_user_id"] == user["id"]]
    return {"your_access": lesson["access"], "levels": LEVEL_HELP, "grants": rows}


class PermissionIn(BaseModel):
    permission: str = Field(pattern="^(view|reshare|edit)$")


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
def change_permission(share_id: int, body: PermissionIn, user=Depends(current_user)):
    with db.connect() as conn:
        share = _own_share(conn, share_id, user["id"])
        if not share["is_owner"]:
            raise HTTPException(403, "Only the owner can change permission levels")
        conn.execute("UPDATE shares SET permission=? WHERE id=?", (body.permission, share_id))
    return {"ok": True}


@app.delete("/api/shares/{share_id}")
def revoke_share(share_id: int, user=Depends(current_user)):
    with db.connect() as conn:
        _own_share(conn, share_id, user["id"])
        conn.execute("DELETE FROM shares WHERE id=?", (share_id,))
    return {"ok": True}


@app.get("/api/groups/{group_id}/messages")
def group_messages(group_id: int, after: int = 0, user=Depends(current_user)):
    with db.connect() as conn:
        _require_member(conn, group_id, user["id"])
        return db.all_(conn, """
            SELECT gm.id, gm.content, gm.created_at, gm.user_id,
                   COALESCE(u.display_name, 'AI Companion') AS author
            FROM group_messages gm LEFT JOIN users u ON u.id = gm.user_id
            WHERE gm.group_id = ? AND gm.id > ? ORDER BY gm.id LIMIT 200""", group_id, after)


@app.post("/api/groups/{group_id}/messages")
def post_group_message(group_id: int, body: MessageIn, user=Depends(current_user)):
    """Messages starting with /ask are answered by the AI from the group's shared material."""
    with db.connect() as conn:
        _require_member(conn, group_id, user["id"])
        db.insert(conn, "INSERT INTO group_messages (group_id, user_id, content, created_at) VALUES (?,?,?,?)",
                  group_id, user["id"], body.content, db.now())
        lessons = _group_lessons(conn, group_id)
    question = body.content.strip()
    if question.lower().startswith("/ask"):
        question = question[4:].strip()
        sources = [{"title": l["title"], "segments": db.loads(l["segments"], []), "lesson_id": l["id"]}
                   for l in lessons if l["status"] == "ready"]
        if not question:
            reply = "Ask me something after /ask, e.g. `/ask what is overfitting?`"
        elif not sources:
            reply = "Nobody has shared any material in this group yet — share a lesson and ask again."
        else:
            reply, _engine = ai.chat(question, sources, [])
        with db.connect() as conn:
            db.insert(conn, "INSERT INTO group_messages (group_id, user_id, content, created_at) VALUES (?,NULL,?,?)",
                      group_id, reply, db.now())
    return {"ok": True}


# ================================================================ evaluate

def progress_stats(conn, user_id: int) -> dict:
    lessons = []
    concepts = []
    for lesson in db.all_(conn, "SELECT id, title FROM lessons WHERE status='ready' ORDER BY created_at DESC"):
        if lesson["id"] not in visible_lesson_ids(conn, user_id):
            continue
        cm = learning.concept_mastery(conn, user_id, lesson["id"])
        lessons.append({"id": lesson["id"], "title": lesson["title"], "mastery": learning.lesson_mastery(cm)})
        concepts += [{"term": c["term"], "lesson": lesson["title"], "lesson_id": lesson["id"], "mastery": c["mastery"],
                      "quiz": c["quiz"], "explain": c["explain"], "cards": c["cards"]}
                     for c in cm.values() if c["mastery"] is not None]

    attempts = db.one(conn, "SELECT COUNT(*) AS n, SUM(correct) AS c FROM quiz_attempts WHERE user_id=?", user_id)
    bloom = db.all_(conn, """SELECT q.bloom, COUNT(*) AS n, SUM(a.correct) AS c FROM quiz_attempts a
                             JOIN quiz_questions q ON q.id = a.question_id WHERE a.user_id=? GROUP BY q.bloom""", user_id)
    profile = {r["bloom"]: round(100 * r["c"] / r["n"]) for r in bloom}
    expl = db.one(conn, "SELECT COUNT(*) AS n, AVG(score) AS s FROM explanations WHERE user_id=?", user_id)
    if expl["n"]:
        profile["explain"] = round(expl["s"])
    cards = db.one(conn, "SELECT COUNT(*) AS n, AVG(last_grade) AS g FROM card_reviews WHERE user_id=?", user_id)
    if cards["n"]:
        profile["recall"] = round(100 * cards["g"] / 5)
    due = 0
    for l in lessons:
        due += db.one(conn, """SELECT COUNT(*) AS n FROM flashcards f LEFT JOIN card_reviews r
                               ON r.card_id=f.id AND r.user_id=? WHERE f.lesson_id=? AND (r.due_at IS NULL OR r.due_at<=?)""",
                      user_id, l["id"], db.now())["n"]

    # Activity per day over the last 14 days, from every kind of practice.
    day0 = time.time() - 13 * 86400
    stamps = [r["t"] for r in db.all_(conn, """
        SELECT created_at AS t FROM quiz_attempts WHERE user_id=? AND created_at>=?
        UNION ALL SELECT created_at FROM explanations WHERE user_id=? AND created_at>=?
        UNION ALL SELECT created_at FROM lesson_chat WHERE user_id=? AND role='user' AND created_at>=?""",
                                              user_id, day0, user_id, day0, user_id, day0)]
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

    return {
        "lessons": lessons,
        "concepts": sorted(concepts, key=lambda c: c["mastery"]),
        "quiz_attempts": attempts["n"],
        "quiz_accuracy": round(100 * attempts["c"] / attempts["n"], 1) if attempts["n"] else None,
        "explanations": expl["n"],
        "cognitive_profile": profile,
        "due_cards": due,
        "activity": [{"day": d, "count": counts[d]} for d in days],
        "streak": streak,
    }


@app.get("/api/progress")
def progress(user=Depends(current_user)):
    with db.connect() as conn:
        return progress_stats(conn, user["id"])


@app.post("/api/progress/report")
def progress_report(user=Depends(current_user)):
    with db.connect() as conn:
        stats = progress_stats(conn, user["id"])
    compact = {k: stats[k] for k in ("quiz_accuracy", "quiz_attempts", "explanations", "cognitive_profile", "due_cards", "streak")}
    compact["lessons"] = [{"title": l["title"], "mastery": l["mastery"]} for l in stats["lessons"]]
    compact["concepts"] = [{"term": c["term"], "lesson": c["lesson"], "mastery": c["mastery"]} for c in stats["concepts"][:40]]
    report, engine = ai.learning_report(compact)
    return {**report, "engine": engine}


# ================================================================ front end

app.mount("/", StaticFiles(directory=ROOT.parent / "static", html=True), name="static")
