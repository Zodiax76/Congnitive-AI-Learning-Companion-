"""Migrate a Phase 1 installation (one companion.db + uploads/) to the Phase 2 services.

    python -m tools.migrate_phase1       (the launcher runs this automatically when needed)

- users, connections and groups      -> users.db   (password hashes carried over, upgraded at next sign-in;
                                                    the first account becomes the administrator)
- lessons, practice, shares          -> learning.db (explanations encrypted)
- lecture chat, group chat, messages -> chat.db     (encrypted)
- uploaded files                     -> encrypted object storage
- lessons are queued for re-indexing (their study kits and everyone's progress are kept)
The original database is kept as companion.phase1.db; nothing is deleted.
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_core import config, crypto, db, queue, storage  # noqa: E402


def _needed() -> bool:
    old, users = config.data_dir() / "companion.db", config.db_path("users")
    if not old.exists():
        return False
    if not users.exists():
        return True
    with db.connect(users) as conn:
        try:
            return db.one(conn, "SELECT COUNT(*) AS n FROM users")["n"] == 0
        except Exception:
            return True


def migrate_if_needed() -> str | None:
    return migrate() if _needed() else None


def migrate() -> str:
    from services.chat import app as chat_service  # noqa: F401  (creating the schemas)
    from services.learning import store as learning_store
    from services.users import app as users_service  # noqa: F401

    data = config.data_dir()
    old_path = data / "companion.db"
    learning_store.init()
    queue.init()
    counts = {}
    with db.connect(old_path) as old, db.connect(config.db_path("users")) as users, \
            db.connect(learning_store.DB) as learning, db.connect(config.db_path("chat")) as chat:
        tables = {r["name"] for r in db.all_(old, "SELECT name FROM sqlite_master WHERE type='table'")}

        def rows(table, sql=None):
            return db.all_(old, sql or f"SELECT * FROM {table}") if table in tables else []

        # ---- users service. The first account administers the install, unless it already has users.
        empty = db.one(users, "SELECT COUNT(*) AS n FROM users")["n"] == 0
        first_id = min((u["id"] for u in rows("users")), default=None) if empty else None
        for u in rows("users"):
            stored = f"pbkdf2_sha256$200000${u['salt']}${u['password_hash']}"  # the POC's PBKDF2 parameters
            roles = ["admin"] if u["id"] == first_id else ["learner"]
            users.execute("""INSERT INTO users (id, username, display_name, bio, password_hash, roles, created_at)
                             VALUES (?,?,?,?,?,?,?)""", (u["id"], u["username"], u["display_name"], u["bio"], stored,
                                                         json.dumps(roles), u["created_at"]))
        for r in rows("connection_requests"):
            users.execute("INSERT OR IGNORE INTO connection_requests VALUES (?,?,?,?,?,?)",
                          (r["id"], r["requester_id"], r["addressee_id"], r["status"], r["created_at"], r["responded_at"]))
        for g in rows("study_groups"):
            users.execute("INSERT INTO study_groups VALUES (?,?,?,?,?)", (g["id"], g["name"], g["description"], g["owner_id"], g["created_at"]))
        for m in rows("group_members"):
            users.execute("INSERT OR IGNORE INTO group_members VALUES (?,?,?)", (m["group_id"], m["user_id"], m["joined_at"]))
        names = {u["id"]: u["display_name"] for u in rows("users")}

        # ---- learning service (and the uploaded originals)
        files = storage.store()
        requeue = []
        for l in rows("lessons"):
            ref = l["source_ref"]
            if l["source_type"] in ("audio", "video", "pdf", "text") and ref:
                original = data / "uploads" / ref
                if original.exists():
                    key = f"lessons/legacy-{l['id']}{Path(ref).suffix.lower()}"
                    copy = data / f".migrating-{ref}"
                    shutil.copyfile(original, copy)
                    files.save(key, copy)
                    copy.unlink(missing_ok=True)
                    ref = key
            status, detail = l["status"], l["status_detail"]
            if status not in ("ready", "failed"):   # Phase 1 ran jobs in-process; unfinished ones are lost
                status, detail = "queued", "Restarted after the upgrade"
                requeue.append((l["id"], bool(db.loads(l["segments"], []))))
            learning.execute("""INSERT INTO lessons (id, owner_id, title, source_type, source_ref, status, status_detail, engine,
                                segments, analysis, notes_md, provenance, source_sha256, created_at)
                                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                             (l["id"], l["owner_id"], l["title"], l["source_type"], ref, status, detail, l["engine"],
                              l["segments"], l["analysis"], l["notes_md"], l.get("provenance", "{}") or "{}",
                              l.get("source_sha256", "") or "", l["created_at"]))
            if l["status"] == "ready":
                requeue.append((l["id"], None))
        for table, columns in (("quiz_questions", "id, lesson_id, concept, question, options, answer_index, explanation, bloom"),
                               ("quiz_attempts", "id, user_id, question_id, chosen, correct, created_at"),
                               ("flashcards", "id, lesson_id, concept, front, back"),
                               ("card_reviews", "user_id, card_id, ease, interval_days, reps, last_grade, due_at")):
            for r in rows(table):
                values = [r[c.strip()] for c in columns.split(",")]
                learning.execute(f"INSERT INTO {table} ({columns}) VALUES ({db.placeholders(values)})", values)
        for e in rows("explanations"):
            learning.execute("INSERT INTO explanations VALUES (?,?,?,?,?,?,?,?)",
                             (e["id"], e["user_id"], e["lesson_id"], e["concept"], crypto.encrypt_text(e["text"]),
                              e["score"], e["feedback"], e["created_at"]))
        for s in rows("shares"):
            learning.execute("""INSERT INTO shares (id, lesson_id, from_user_id, group_id, to_user_id, permission, note, created_at)
                                VALUES (?,?,?,?,?,?,?,?)""", (s["id"], s["lesson_id"], s["from_user_id"], s["group_id"],
                                                              s["to_user_id"], s.get("permission", "view") or "view",
                                                              s["note"], s["created_at"]))

        # ---- chat service (everything encrypted)
        for c in rows("lesson_chat"):
            chat.execute("INSERT INTO lesson_chat (id, lesson_id, user_id, role, content, created_at) VALUES (?,?,?,?,?,?)", (c["id"], c["lesson_id"], c["user_id"], c["role"],
                                                                         crypto.encrypt_text(c["content"]), c["created_at"]))
        for m in rows("group_messages"):
            author = names.get(m["user_id"], "AI Companion") if m["user_id"] else "AI Companion"
            chat.execute("INSERT INTO group_messages VALUES (?,?,?,?,?,?)", (m["id"], m["group_id"], m["user_id"], author,
                                                                            crypto.encrypt_text(m["content"]), m["created_at"]))
        for c in rows("conversations"):
            chat.execute("INSERT INTO conversations VALUES (?,?,?,?)", (c["id"], c["user_low"], c["user_high"], c["created_at"]))
        for d in rows("direct_messages"):
            chat.execute("INSERT INTO direct_messages (id, conversation_id, sender_id, body, created_at, read_at) VALUES (?,?,?,?,?,?)", (d["id"], d["conversation_id"], d["sender_id"],
                                                                             crypto.encrypt_text(d["body"]), d["created_at"], d["read_at"]))
        counts = {t: len(rows(t)) for t in ("users", "lessons", "shares", "direct_messages", "group_messages", "lesson_chat")}

    for lesson_id, has_text in requeue:
        if has_text is None:      # ready: rebuild the search index only
            queue.enqueue("lesson.index", {"lesson_id": lesson_id, "then_generate": False}, dedupe_key=f"index:{lesson_id}")
        elif has_text:
            queue.enqueue("lesson.index", {"lesson_id": lesson_id}, dedupe_key=f"index:{lesson_id}")
        else:
            queue.enqueue("lesson.ingest", {"lesson_id": lesson_id}, dedupe_key=f"ingest:{lesson_id}")
    old_path.rename(data / "companion.phase1.db")
    return ", ".join(f"{n} {t.replace('_', ' ')}" for t, n in counts.items())


if __name__ == "__main__":
    print(migrate_if_needed() or "Nothing to migrate.")
