"""The privacy model (brief §12): what the platform stores, in which class, where, and how it's protected.

The brief separates six classes of data:

    user        who a learner is: account, profile, connections, sessions
    lecture     what a learner brought: the recording or document, its transcript, its search index
    generated   what the AI and the learner's study produced: study kits, quizzes, cards, answers, progress
    shared      what learners exchange: shares, groups, messages, lecture chats
    system      what runs the platform: the job queue, keys, logs, metrics
    audit       the tamper-evident record of security events

INVENTORY lists every table of every service and every other store. A test opens each database
after a full run and fails if a table is missing here, so nothing new is stored unclassified.

AI processing stays on this machine (or the deployment's private network). ai_locations() reports
where each stage runs, and is_local() is the rule model providers enforce: a model host must be
loopback, a private address or a single-label container name, unless COMPANION_ALLOW_REMOTE_AI=1.
"""
import ipaddress
from urllib.parse import urlparse

from . import config

CLASSES = {
    "user": "User data: who a learner is",
    "lecture": "Lecture data: the material a learner brought",
    "generated": "Generated data: what AI and study produced from it",
    "shared": "Shared data: what learners exchange",
    "system": "System data: what runs the platform",
    "audit": "Audit data: the record of security events",
}

ENCRYPTED, HASHED, PLAIN = "encrypted (AES-256-GCM)", "hashed", "plain"


def _t(store, table, cls, holds, protection, personal=True, deleted_with="the account"):
    return {"store": store, "table": table, "class": cls, "holds": holds, "protection": protection,
            "personal": personal, "deleted_with": deleted_with}


INVENTORY = [
    # users service
    _t("users.db", "tenants", "system", "organisations (universities) and their join codes", "join code hashed",
       personal=False, deleted_with="never (an administrator removes it)"),
    _t("users.db", "users", "user", "username, display name, profile, roles, organisation", "password hashed (PBKDF2)"),
    _t("users.db", "sessions", "user", "sign-in sessions: refresh token hash, IP, browser", HASHED),
    _t("users.db", "retired_refresh", "system", "used refresh-token hashes, for reuse detection", HASHED),
    _t("users.db", "connection_requests", "user", "who asked whom to connect, and the answer", PLAIN),
    _t("users.db", "user_blocks", "user", "who blocked whom", PLAIN),
    _t("users.db", "study_groups", "shared", "study groups and courses: name, description, owner", PLAIN,
       deleted_with="the owner's account"),
    _t("users.db", "group_members", "shared", "group and course membership", PLAIN),
    # learning service
    _t("learning.db", "lessons", "lecture", "title, source, transcript (segments); with the study kit (analysis, notes)",
       "transcript, study kit and notes encrypted; title and metadata plain", deleted_with="the lesson or the account"),
    _t("learning.db", "quiz_questions", "generated", "questions, options, answers, explanations", PLAIN,
       deleted_with="the lesson"),
    _t("learning.db", "flashcards", "generated", "card fronts and backs", PLAIN, deleted_with="the lesson"),
    _t("learning.db", "quiz_attempts", "generated", "the learner's answers; typed answers", "typed answers encrypted"),
    _t("learning.db", "card_reviews", "generated", "each learner's schedule per card", PLAIN),
    _t("learning.db", "review_log", "generated", "every flashcard review", PLAIN),
    _t("learning.db", "explanations", "generated", "the learner's own explanations and their grades", "text encrypted"),
    _t("learning.db", "study_time", "generated", "time studied per lesson and day", PLAIN),
    _t("learning.db", "shares", "shared", "who shared which lesson with whom, and what it allows", PLAIN),
    # chat service
    _t("chat.db", "lesson_chat", "shared", "questions to a lecture and the answers", "content encrypted"),
    _t("chat.db", "group_messages", "shared", "study-group chat", "content encrypted"),
    _t("chat.db", "conversations", "shared", "who has a private conversation with whom", PLAIN),
    _t("chat.db", "direct_messages", "shared", "private messages and their lesson references", "body and reference encrypted"),
    # every service
    _t("<service>.db", "audit_log", "audit", "security events: actor, action, target, IP, request ID; never content",
       "hash-chained (tamper-evident)",
       deleted_with="never: the chain must stay intact, so a deleted account's id and username stay in its security events"),
    _t("queue.db", "jobs", "system", "processing jobs: type, lesson id, progress, errors", PLAIN, personal=False,
       deleted_with="the lesson (pending jobs)"),
]

STORES = [
    {"store": "uploads/ (or S3)", "class": "lecture", "holds": "the uploaded recordings and documents", "protection": ENCRYPTED,
     "deleted_with": "the lesson or the account"},
    {"store": "vectors/ (Qdrant)", "class": "lecture", "holds": "search passages of each lesson and their embeddings", "protection": PLAIN,
     "deleted_with": "the lesson or the account"},
    {"store": "keys/", "class": "system", "holds": "token signing keys, the internal secret, the master key", "protection": "file permissions",
     "deleted_with": "never"},
    {"store": "logs/*.jsonl", "class": "system", "holds": "request logs: path, status, timing, user id, request id; never bodies",
     "protection": PLAIN, "deleted_with": "rotation (5 MB × 3 files per service)"},
]


def tables_by_store() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for t in INVENTORY:
        out.setdefault(t["store"], set()).add(t["table"])
    return out


def is_local(url: str | None) -> bool:
    """Loopback, a private or link-local address, or a single-label name (a container on the private network)."""
    if not url:
        return True
    host = urlparse(url if "//" in url else f"//{url}").hostname or ""
    if host == "localhost" or "." not in host and ":" not in host:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False          # a dotted DNS name: assume it leaves the machine
    return ip.is_loopback or ip.is_private or ip.is_link_local


def remote_allowed() -> bool:
    return config.flag("COMPANION_ALLOW_REMOTE_AI")


def ai_locations() -> list[dict]:
    """Where each processing stage of the brief's privacy chain runs, and whether that is local."""
    ollama = config.ollama_host()
    qdrant = config.env("COMPANION_QDRANT_URL")
    rows = [
        ("Speech to text", "faster-whisper, in the worker process", None),
        ("Document text (OCR)", "RapidOCR, in the worker process", None),
        ("Embeddings", f"{config.env('COMPANION_EMBED_MODEL', 'qwen3-embedding:0.6b')} on Ollama at {ollama}", ollama),
        ("Vector database", f"Qdrant server at {qdrant}" if qdrant else "embedded Qdrant in the data folder", qdrant),
        ("Language model", f"{config.env('COMPANION_LLM', 'gemma3:4b')} on Ollama at {ollama}", ollama),
    ]
    return [{"stage": stage, "where": where, "local": is_local(url)} for stage, where, url in rows]
