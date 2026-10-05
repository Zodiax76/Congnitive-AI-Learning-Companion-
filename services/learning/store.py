"""The learning service's database and its permission model. Used by the API and the worker."""
import json

from fastapi import HTTPException

from platform_core import audit, config, crypto, db, http

DB = config.db_path("learning")

SCHEMA = audit.SCHEMA + """
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,          -- youtube | audio | video | pdf | text | sample
    source_ref TEXT NOT NULL,           -- video id, object key, or sample name
    status TEXT NOT NULL,               -- queued | extracting | indexing | analyzing | ready | failed
    status_detail TEXT NOT NULL DEFAULT '',
    engine TEXT NOT NULL DEFAULT '',
    segments TEXT NOT NULL DEFAULT '[]',
    analysis TEXT NOT NULL DEFAULT '{}',
    notes_md TEXT NOT NULL DEFAULT '',
    provenance TEXT NOT NULL DEFAULT '{}',
    source_sha256 TEXT NOT NULL DEFAULT '',
    indexed_chunks INTEGER NOT NULL DEFAULT 0,
    source_meta TEXT NOT NULL DEFAULT '{}',  -- what the source is: duration, codecs, pages, channel, captions...
    structure TEXT NOT NULL DEFAULT '{}',    -- sections or topics with their spans, and how the material was chunked
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS quiz_questions (
    id INTEGER PRIMARY KEY,
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    concept TEXT NOT NULL,
    question TEXT NOT NULL,
    options TEXT NOT NULL,
    answer_index INTEGER NOT NULL,
    explanation TEXT NOT NULL,
    bloom TEXT NOT NULL DEFAULT 'remember',
    qtype TEXT NOT NULL DEFAULT 'mcq',            -- mcq | true_false | fill_blank | short_answer | scenario | conceptual | application
    difficulty TEXT NOT NULL DEFAULT 'medium',    -- easy | medium | hard | expert
    answer_text TEXT NOT NULL DEFAULT '',         -- typed questions: the answer, or a model answer
    accept TEXT NOT NULL DEFAULT '[]',            -- other accepted spellings of a typed answer
    chapter_id TEXT,
    loc TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS quiz_attempts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    question_id INTEGER NOT NULL REFERENCES quiz_questions(id),
    chosen INTEGER NOT NULL,
    correct INTEGER NOT NULL,
    created_at REAL NOT NULL,
    response TEXT NOT NULL DEFAULT '',            -- a typed answer, encrypted (the learner's own words)
    score INTEGER
);
CREATE TABLE IF NOT EXISTS flashcards (
    id INTEGER PRIMARY KEY,
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    concept TEXT NOT NULL,
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    bloom TEXT NOT NULL DEFAULT 'remember',
    chapter_id TEXT,
    loc TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS card_reviews (
    user_id INTEGER NOT NULL,
    card_id INTEGER NOT NULL REFERENCES flashcards(id),
    ease REAL NOT NULL,
    interval_days REAL NOT NULL,
    reps INTEGER NOT NULL,
    last_grade INTEGER NOT NULL,
    due_at REAL NOT NULL,
    reviewed_at REAL,
    reviews INTEGER NOT NULL DEFAULT 0,       -- every review of this card by this learner
    successes INTEGER NOT NULL DEFAULT 0,     -- rated hard, good or easy (remembered)
    failures INTEGER NOT NULL DEFAULT 0,      -- rated again (forgotten)
    first_reviewed_at REAL,
    PRIMARY KEY (user_id, card_id)
);
CREATE TABLE IF NOT EXISTS review_log (     -- one row per flashcard review, for retention statistics
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    card_id INTEGER NOT NULL,
    lesson_id INTEGER NOT NULL,
    grade INTEGER NOT NULL,
    ease_before REAL, ease_after REAL NOT NULL,
    interval_before REAL, interval_after REAL NOT NULL,
    due_before REAL,
    reviewed_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_log ON review_log(user_id, reviewed_at);
CREATE TABLE IF NOT EXISTS explanations (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    concept TEXT NOT NULL,
    text TEXT NOT NULL,                  -- encrypted (learner's own words)
    score INTEGER NOT NULL,
    feedback TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS shares (
    id INTEGER PRIMARY KEY,
    lesson_id INTEGER NOT NULL REFERENCES lessons(id),
    from_user_id INTEGER NOT NULL,
    group_id INTEGER,
    to_user_id INTEGER,
    permission TEXT NOT NULL DEFAULT 'view',   -- view | reshare | edit
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shares_lesson ON shares(lesson_id);
CREATE INDEX IF NOT EXISTS idx_shares_user ON shares(to_user_id);
CREATE INDEX IF NOT EXISTS idx_shares_group ON shares(group_id);
"""


MIGRATIONS = [("lessons", "source_meta", "TEXT NOT NULL DEFAULT '{}'"),   # Phase 3
              ("lessons", "structure", "TEXT NOT NULL DEFAULT '{}'"),     # Phase 4
              ("quiz_questions", "qtype", "TEXT NOT NULL DEFAULT 'mcq'"),  # brief §5 from here
              ("quiz_questions", "difficulty", "TEXT NOT NULL DEFAULT 'medium'"),
              ("quiz_questions", "answer_text", "TEXT NOT NULL DEFAULT ''"),
              ("quiz_questions", "accept", "TEXT NOT NULL DEFAULT '[]'"),
              ("quiz_questions", "chapter_id", "TEXT"),
              ("quiz_questions", "loc", "TEXT NOT NULL DEFAULT ''"),
              ("quiz_attempts", "response", "TEXT NOT NULL DEFAULT ''"),
              ("quiz_attempts", "score", "INTEGER"),
              ("flashcards", "bloom", "TEXT NOT NULL DEFAULT 'remember'"),
              ("flashcards", "chapter_id", "TEXT"),
              ("flashcards", "loc", "TEXT NOT NULL DEFAULT ''"),
              ("card_reviews", "reviews", "INTEGER NOT NULL DEFAULT 0"),      # brief section 8
              ("card_reviews", "successes", "INTEGER NOT NULL DEFAULT 0"),
              ("card_reviews", "failures", "INTEGER NOT NULL DEFAULT 0"),
              ("card_reviews", "first_reviewed_at", "REAL")]


def init():
    db.init(DB, SCHEMA, MIGRATIONS)


def merge_meta(lesson_id: int, details: dict) -> None:
    with db.connect(DB, immediate=True) as conn:
        row = db.one(conn, "SELECT source_meta FROM lessons WHERE id=?", lesson_id)
        if row:
            meta = {**db.loads(row["source_meta"], {}), **details}
            conn.execute("UPDATE lessons SET source_meta=? WHERE id=?", (json.dumps(meta), lesson_id))


def set_status(lesson_id: int, status: str, detail: str = "") -> None:
    with db.connect(DB) as conn:
        conn.execute("UPDATE lessons SET status=?, status_detail=? WHERE id=?", (status, detail, lesson_id))
        owner = db.one(conn, "SELECT owner_id FROM lessons WHERE id=?", lesson_id)
    if owner:  # tell the owner's open browser tabs straight away
        http.notify("chat", "/internal/events", {"user_ids": [owner["owner_id"]],
                                                  "event": {"type": "lesson", "lesson_id": lesson_id, "status": status}})


def store_pack(lesson_id: int, pack: dict, engine: str) -> None:
    """Replace a lesson's study kit atomically; old answers and reviews of removed items go too."""
    with db.connect(DB) as conn:
        conn.execute("DELETE FROM quiz_attempts WHERE question_id IN (SELECT id FROM quiz_questions WHERE lesson_id=?)", (lesson_id,))
        conn.execute("DELETE FROM quiz_questions WHERE lesson_id=?", (lesson_id,))
        conn.execute("DELETE FROM card_reviews WHERE card_id IN (SELECT id FROM flashcards WHERE lesson_id=?)", (lesson_id,))
        conn.execute("DELETE FROM flashcards WHERE lesson_id=?", (lesson_id,))
        for q in pack["quiz"]:
            db.insert(conn, """INSERT INTO quiz_questions (lesson_id, concept, question, options, answer_index, explanation, bloom,
                                 qtype, difficulty, answer_text, accept, chapter_id, loc) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      lesson_id, q["concept"], q["question"], json.dumps(q["options"]), q["answer_index"], q["explanation"],
                      q.get("bloom", "remember"), q.get("qtype", "mcq"), q.get("difficulty", "medium"), q.get("answer_text", ""),
                      json.dumps(q.get("accept", [])), q.get("chapter_id"), q.get("loc", ""))
        for card in pack["flashcards"]:
            db.insert(conn, "INSERT INTO flashcards (lesson_id, concept, front, back, bloom, chapter_id, loc) VALUES (?,?,?,?,?,?,?)",
                      lesson_id, card["concept"], card["front"], card["back"], card.get("bloom", "remember"),
                      card.get("chapter_id"), card.get("loc", ""))
        conn.execute("""UPDATE lessons SET analysis=?, notes_md=?, engine=?, provenance=?, status='ready', status_detail=''
                        WHERE id=?""", (json.dumps(pack["analysis"]), pack["notes_md"], engine,
                                        json.dumps(pack["provenance"]), lesson_id))


def explanation_text(row: dict) -> str:
    return crypto.decrypt_text(row["text"])


# ---------------------------------------------------------------- permissions

LEVELS = {"view": 1, "reshare": 2, "edit": 3, "owner": 4}
LEVEL_HELP = {"view": "study it", "reshare": "study it and share it on", "edit": "study, share, rename and regenerate it"}


class Access:
    """Effective access to lessons, resolved per request.

    A grant counts only while the person who made it still holds reshare access (or owns the
    lesson), and never exceeds the grantor's own level, so revoking or downgrading someone, or
    their leaving the group they got it through, withdraws everything they passed on. Group
    memberships come from the users service and are cached for the request.
    """

    def __init__(self, conn):
        self.conn = conn
        self._groups: dict[int, list[int]] = {}

    def groups_of(self, user_id: int) -> list[int]:
        if user_id not in self._groups:
            try:
                self._groups[user_id] = http.get_json("users", f"/internal/users/{user_id}/groups")
            except http.ServiceUnavailable:
                self._groups[user_id] = []  # fail closed: no group-based access while users is down
        return self._groups[user_id]

    def level(self, lesson: dict, user_id: int, _seen: frozenset = frozenset()) -> str | None:
        if lesson["owner_id"] == user_id:
            return "owner"
        if user_id in _seen:  # A shared with B who shared back with A: a cycle creates no access
            return None
        groups = self.groups_of(user_id)
        rows = db.all_(self.conn, f"""SELECT permission, from_user_id FROM shares WHERE lesson_id = ? AND
                                     (to_user_id = ? {f'OR group_id IN ({db.placeholders(groups)})' if groups else ''})""",
                       lesson["id"], user_id, *groups)
        best = None
        for r in rows:
            grantor = self.level(lesson, r["from_user_id"], _seen | {user_id})
            if not grantor or LEVELS[grantor] < LEVELS["reshare"]:
                continue
            level = min(r["permission"], "edit" if grantor == "owner" else grantor, key=LEVELS.get)
            if best is None or LEVELS[level] > LEVELS[best]:
                best = level
        return best

    def visible_ids(self, user_id: int) -> set[int]:
        groups = self.groups_of(user_id)
        rows = db.all_(self.conn, f"""
            SELECT id FROM lessons WHERE owner_id = ?
            UNION SELECT lesson_id FROM shares WHERE to_user_id = ?
            {f'UNION SELECT lesson_id FROM shares WHERE group_id IN ({db.placeholders(groups)})' if groups else ''}""",
                       user_id, user_id, *groups)
        out = set()
        for r in rows:
            lesson = db.one(self.conn, "SELECT id, owner_id FROM lessons WHERE id=?", r["id"])
            if lesson and self.level(lesson, user_id):
                out.add(r["id"])
        return out

    def load(self, lesson_id: int, user_id: int, need: str = "view") -> dict:
        lesson = db.one(self.conn, "SELECT * FROM lessons WHERE id=?", lesson_id)
        level = self.level(lesson, user_id) if lesson else None
        if not level:
            raise HTTPException(404, "Lesson not found")
        if LEVELS[level] < LEVELS[need]:
            raise HTTPException(403, f"You need {need} permission for this — ask the owner")
        lesson["access"] = level
        return lesson
