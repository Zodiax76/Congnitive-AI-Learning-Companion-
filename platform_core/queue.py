"""Durable job queue on SQLite, shared by the learning service (producer) and workers (consumers).

Guarantees:
- jobs survive restarts (they are rows, not memory);
- a job is leased to one worker at a time; if the worker dies, the lease expires and another
  worker picks the job up (at-least-once delivery, so handlers must be idempotent);
- failures are retried with exponential backoff; after max_attempts a job is "dead" and waits
  for an operator to retry it from the admin console;
- an optional dedupe key stops the same work from being queued twice.
"""
import json
import socket
import os
import time
from pathlib import Path

from . import config, db, logs

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,              -- queued | running | succeeded | dead
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    run_after REAL NOT NULL,
    locked_by TEXT,
    locked_until REAL,
    progress TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    dedupe_key TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_jobs_ready ON jobs(status, run_after);
CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_dedupe ON jobs(dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running');
"""
BACKOFF_BASE = 15  # seconds; attempt n waits 15 * 2^(n-1)


MIGRATIONS = [("jobs", "request_id", "TEXT")]   # brief section 15: the request that queued the job
_migrated: set[str] = set()


def path() -> Path:
    p = config.db_path("queue")
    if str(p) not in _migrated or not p.exists() or p.stat().st_size == 0:
        db.init(p, SCHEMA, MIGRATIONS)
        _migrated.add(str(p))
    return p


def init() -> None:
    db.init(config.db_path("queue"), SCHEMA, MIGRATIONS)
    _migrated.add(str(config.db_path("queue")))


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def enqueue(job_type: str, payload: dict, *, max_attempts: int = 3, delay: float = 0, dedupe_key: str | None = None) -> int | None:
    """Add a job. Returns its id, or None if an identical job (same dedupe key) is already pending."""
    now = db.now()
    with db.connect(path()) as conn:
        if dedupe_key and db.one(conn, "SELECT id FROM jobs WHERE dedupe_key=? AND status IN ('queued','running')", dedupe_key):
            return None
        rid = logs.request_id_var.get()
        return db.insert(conn, """INSERT INTO jobs (type, payload, status, max_attempts, run_after, dedupe_key, created_at, updated_at,
                                  request_id) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?)""",
                         job_type, json.dumps(payload), max_attempts, now + delay, dedupe_key, now, now,
                         rid if rid != "-" else None)


def claim(types: list[str], lease: float = 900, owner: str | None = None) -> dict | None:
    """Lease the oldest ready job of the given types, including jobs whose previous lease expired."""
    now, owner = db.now(), owner or worker_id()
    marks = db.placeholders(types)
    with db.connect(path(), immediate=True) as conn:
        job = db.one(conn, f"""SELECT * FROM jobs WHERE type IN ({marks}) AND
                               ((status='queued' AND run_after <= ?) OR (status='running' AND locked_until < ?))
                               ORDER BY run_after, id LIMIT 1""", *types, now, now)
        if not job:
            return None
        conn.execute("""UPDATE jobs SET status='running', attempts=attempts+1, locked_by=?, locked_until=?, updated_at=?
                        WHERE id=?""", (owner, now + lease, now, job["id"]))
    job.update(status="running", attempts=job["attempts"] + 1, locked_by=owner, payload=json.loads(job["payload"]))
    return job


def heartbeat(job_id: int, progress: str = "", lease: float = 900) -> None:
    with db.connect(path()) as conn:
        conn.execute("UPDATE jobs SET locked_until=?, progress=?, updated_at=? WHERE id=? AND status='running'",
                     (db.now() + lease, progress, db.now(), job_id))


def complete(job_id: int) -> None:
    with db.connect(path()) as conn:
        conn.execute("""UPDATE jobs SET status='succeeded', locked_by=NULL, locked_until=NULL, progress='',
                        finished_at=?, updated_at=? WHERE id=?""", (db.now(), db.now(), job_id))


def fail(job_id: int, error: str, retry: bool = True) -> str:
    """Record a failure. Returns the new status: "queued" (will retry) or "dead"."""
    with db.connect(path(), immediate=True) as conn:
        job = db.one(conn, "SELECT attempts, max_attempts FROM jobs WHERE id=?", job_id)
        status = "queued" if retry and job["attempts"] < job["max_attempts"] else "dead"
        delay = BACKOFF_BASE * 2 ** (job["attempts"] - 1)
        conn.execute("""UPDATE jobs SET status=?, last_error=?, locked_by=NULL, locked_until=NULL, run_after=?,
                        updated_at=?, finished_at=? WHERE id=?""",
                     (status, error[:2000], db.now() + delay, db.now(), db.now() if status == "dead" else None, job_id))
    return status


def retry_dead(job_id: int) -> bool:
    with db.connect(path()) as conn:
        cur = conn.execute("""UPDATE jobs SET status='queued', attempts=0, run_after=?, last_error='', finished_at=NULL,
                              updated_at=? WHERE id=? AND status='dead'""", (db.now(), db.now(), job_id))
        return cur.rowcount == 1


def stats() -> dict:
    with db.connect(path()) as conn:
        rows = db.all_(conn, "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")
        oldest = db.one(conn, "SELECT MIN(created_at) AS t FROM jobs WHERE status='queued'")["t"]
    counts = {s: 0 for s in ("queued", "running", "succeeded", "dead")}
    counts.update({r["status"]: r["n"] for r in rows})
    return {"counts": counts, "oldest_queued_age_s": round(db.now() - oldest) if oldest else None}


def recent(status: str | None = None, limit: int = 50) -> list[dict]:
    with db.connect(path()) as conn:
        if status:
            rows = db.all_(conn, "SELECT * FROM jobs WHERE status=? ORDER BY id DESC LIMIT ?", status, limit)
        else:
            rows = db.all_(conn, "SELECT * FROM jobs ORDER BY id DESC LIMIT ?", limit)
    for r in rows:
        r["payload"] = db.loads(r["payload"], {})
    return rows
