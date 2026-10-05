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
    permission TEXT NOT NULL DEFAULT 'view',   -- view | reshare | edit: the summary; perms/items are the detail
    perms TEXT,                                 -- JSON list of PERMS; NULL for shares made before section 10
    items TEXT,                                 -- JSON list of ITEMS; NULL means everything
    note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shares_lesson ON shares(lesson_id);
CREATE INDEX IF NOT EXISTS idx_shares_user ON shares(to_user_id);
CREATE INDEX IF NOT EXISTS idx_shares_group ON shares(group_id);
CREATE TABLE IF NOT EXISTS study_time (     -- brief section 11: time spent studying, per lesson and day
    user_id INTEGER NOT NULL,
    lesson_id INTEGER NOT NULL,             -- 0: the Today's Review page, across lessons
    day TEXT NOT NULL,                      -- local date, YYYY-MM-DD
    seconds REAL NOT NULL DEFAULT 0,
    last_at REAL NOT NULL,                  -- the last heartbeat, so a beat never credits more than elapsed
    PRIMARY KEY (user_id, lesson_id, day)
);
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
              ("card_reviews", "first_reviewed_at", "REAL"),
              ("shares", "perms", "TEXT"),                                     # brief section 10
              ("shares", "items", "TEXT"),
              ("lessons", "tenant_id", "INTEGER NOT NULL DEFAULT 1")]                # brief section 12


# Brief section 12: the lecture's own text and what was generated from it are encrypted at rest, like
# messages and uploads already were. Quiz and flashcard text, and the search index, are not (see
# docs/phase-12/SECURITY_AND_PRIVACY.md).
SEALED = {"segments", "analysis", "notes_md"}
LECTURE_KEY = "lecture"
db.seal_columns(DB, LECTURE_KEY, SEALED)


def seal(text: str) -> str:
    return crypto.encrypt_text(text, LECTURE_KEY)


def init():
    db.init(DB, SCHEMA, MIGRATIONS)
    with db.connect(DB) as conn:     # rows written before section 12 are encrypted once, in place
        for row in db.all_(conn, "SELECT id, segments, analysis, notes_md FROM lessons WHERE segments NOT LIKE 'enc1:%' "
                                 "OR analysis NOT LIKE 'enc1:%' OR notes_md NOT LIKE 'enc1:%'"):
            conn.execute("UPDATE lessons SET segments=?, analysis=?, notes_md=? WHERE id=?",
                         (seal(row["segments"]), seal(row["analysis"]), seal(row["notes_md"]), row["id"]))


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
                        WHERE id=?""", (seal(json.dumps(pack["analysis"])), seal(pack["notes_md"]), engine,
                                        json.dumps(pack["provenance"]), lesson_id))


def explanation_text(row: dict) -> str:
    return crypto.decrypt_text(row["text"])


# ---------------------------------------------------------------- permissions (brief section 10)

# What a share allows, and what it covers. The owner controls both; a sharer can pass on at most
# what they hold themselves.
PERMS = ["view", "interact", "copy", "download", "reshare", "edit"]
PERM_HELP = {"view": "open it and read what is shared", "interact": "take its quizzes, review its flashcards, chat with it",
             "copy": "copy it into their own library", "download": "download its report, notes, deck and transcript",
             "reshare": "share it on (never with more than they have)", "edit": "rename and regenerate it"}
ITEMS = ["lecture", "summary", "notes", "report", "flashcards", "quiz", "graph"]
ITEM_HELP = {"lecture": "the recording or document and its transcript", "summary": "summaries, chapters, concepts and glossary",
             "notes": "the study notes", "report": "the lecture report", "flashcards": "the flashcards",
             "quiz": "the quiz", "graph": "the knowledge graph"}
# Shares made before section 10 had one level; these are the flags each level always meant.
LEGACY = {"view": {"view", "interact", "download"}, "reshare": {"view", "interact", "download", "reshare"},
          "edit": {"view", "interact", "download", "reshare", "edit"}}
LEVELS = {"view": 1, "reshare": 2, "edit": 3, "owner": 4}          # the one-word summary of a grant


class Grant:
    """What one learner may do with one lesson: a set of permissions and a set of items."""

    def __init__(self, perms, items, owner=False):
        self.perms, self.items, self.owner = set(perms), set(items), owner

    @property
    def label(self) -> str:
        return "owner" if self.owner else "edit" if "edit" in self.perms else "reshare" if "reshare" in self.perms else "view"

    def __or__(self, other: "Grant") -> "Grant":
        return Grant(self.perms | other.perms, self.items | other.items, self.owner or other.owner)


OWNER = Grant(PERMS, ITEMS, owner=True)


def share_grant(row: dict) -> Grant:
    perms = set(json.loads(row["perms"])) if row.get("perms") else set(LEGACY.get(row["permission"], {"view"}))
    items = set(json.loads(row["items"])) if row.get("items") else set(ITEMS)
    return Grant(perms | {"view"}, items)


class Access:
    """Effective access to lessons, resolved per request.

    A grant counts only while the person who made it still holds reshare (or owns the lesson), and
    never exceeds what that person holds, so revoking or narrowing someone, or their leaving the group
    they got it through, withdraws everything they passed on. Several grants to one learner add up.
    Group memberships come from the users service and are cached for the request.
    """

    def __init__(self, conn):
        self.conn = conn
        self._groups: dict[int, list[int]] = {}
        self._tenants: dict[int, int | None] = {}

    def tenant_of(self, user_id: int) -> int | None:
        """The user's organisation, from the users service (cached for the request; None if it can't say)."""
        if user_id not in self._tenants:
            try:
                rows = http.get_json("users", "/internal/users", params={"ids": str(user_id)})
                self._tenants[user_id] = rows[0]["tenant_id"] if rows else None
            except http.ServiceUnavailable:
                self._tenants[user_id] = None     # fail closed: no shared access while users is down
        return self._tenants[user_id]

    def groups_of(self, user_id: int) -> list[int]:
        if user_id not in self._groups:
            try:
                self._groups[user_id] = http.get_json("users", f"/internal/users/{user_id}/groups")
            except http.ServiceUnavailable:
                self._groups[user_id] = []  # fail closed: no group-based access while users is down
        return self._groups[user_id]

    def grant(self, lesson: dict, user_id: int, _seen: frozenset = frozenset()) -> Grant | None:
        if lesson["owner_id"] == user_id:
            return OWNER
        if user_id in _seen:  # A shared with B who shared back with A: a cycle creates no access
            return None
        if self.tenant_of(user_id) != lesson.get("tenant_id", 1):   # brief section 12: never across organisations
            return None
        groups = self.groups_of(user_id)
        rows = db.all_(self.conn, f"""SELECT permission, perms, items, from_user_id FROM shares WHERE lesson_id = ? AND
                                     (to_user_id = ? {f'OR group_id IN ({db.placeholders(groups)})' if groups else ''})""",
                       lesson["id"], user_id, *groups)
        best = None
        for r in rows:
            grantor = self.grant(lesson, r["from_user_id"], _seen | {user_id})
            if not grantor or "reshare" not in grantor.perms:
                continue
            given = share_grant(r)
            effective = Grant(given.perms & grantor.perms, given.items & grantor.items)
            if not effective.items:          # narrowed to nothing: no access at all
                continue
            best = effective if best is None else best | effective
        return best

    def level(self, lesson: dict, user_id: int) -> str | None:
        g = self.grant(lesson, user_id)
        return g.label if g else None

    def visible_ids(self, user_id: int, item: str | None = None, need: str | None = None) -> set[int]:
        groups = self.groups_of(user_id)
        rows = db.all_(self.conn, f"""
            SELECT id FROM lessons WHERE owner_id = ?
            UNION SELECT lesson_id FROM shares WHERE to_user_id = ?
            {f'UNION SELECT lesson_id FROM shares WHERE group_id IN ({db.placeholders(groups)})' if groups else ''}""",
                       user_id, user_id, *groups)
        out = set()
        for r in rows:
            lesson = db.one(self.conn, "SELECT id, owner_id, tenant_id FROM lessons WHERE id=?", r["id"])
            g = self.grant(lesson, user_id) if lesson else None
            if g and (item is None or item in g.items) and (need is None or need in g.perms):
                out.add(r["id"])
        return out

    def load(self, lesson_id: int, user_id: int, need: str = "view", item: str | None = None) -> dict:
        lesson = db.one(self.conn, "SELECT * FROM lessons WHERE id=?", lesson_id)
        g = self.grant(lesson, user_id) if lesson else None
        if not g:
            raise HTTPException(404, "Lesson not found")
        if need == "owner" and not g.owner or need != "owner" and need not in g.perms:
            raise HTTPException(403, f"You need {need} permission for this — ask the owner")
        if item and item not in g.items:
            raise HTTPException(403, f"The {item} of this lesson isn't shared with you")
        lesson["access"], lesson["grant"] = g.label, g
        return lesson
