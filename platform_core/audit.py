"""Tamper-evident audit log.

Every security-relevant action is appended to the owning service's audit_log table. Each entry
stores the SHA-256 of its own content plus the previous entry's hash, forming a chain: editing or
deleting any past entry breaks every hash after it, which verify() detects and reports.
"""
import hashlib
import json
from pathlib import Path

from . import db, logs

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    service TEXT NOT NULL,
    actor_id INTEGER,
    actor TEXT,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    ip TEXT,
    request_id TEXT,
    details TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action, id);
"""
FIELDS = ("ts", "service", "actor_id", "actor", "action", "target_type", "target_id", "ip", "request_id", "details")
GENESIS = "0" * 64


def _digest(entry: dict, prev_hash: str) -> str:
    canonical = json.dumps({k: entry[k] for k in FIELDS}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev_hash + canonical).encode()).hexdigest()


def record(path: Path, action: str, *, actor_id=None, actor=None, target_type=None, target_id=None,
           details: dict | None = None, ip: str | None = None) -> None:
    entry = {"ts": round(db.now(), 6), "service": logs.service_var.get() or logs.SERVICE["name"], "actor_id": actor_id, "actor": actor,
             "action": action, "target_type": target_type, "target_id": None if target_id is None else str(target_id),
             "ip": ip, "request_id": logs.request_id_var.get(), "details": json.dumps(details or {}, sort_keys=True)}
    with db.connect(path, immediate=True) as conn:  # serialise writers so the chain has no forks
        last = db.one(conn, "SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1")
        prev = last["hash"] if last else GENESIS
        db.insert(conn, f"""INSERT INTO audit_log ({", ".join(FIELDS)}, prev_hash, hash)
                            VALUES ({db.placeholders(FIELDS)}, ?, ?)""",
                  *(entry[k] for k in FIELDS), prev, _digest(entry, prev))


def verify(path: Path) -> dict:
    with db.connect(path) as conn:
        rows = db.all_(conn, "SELECT * FROM audit_log ORDER BY id")
    prev = GENESIS
    for row in rows:
        if row["prev_hash"] != prev or _digest(row, prev) != row["hash"]:
            return {"ok": False, "entries": len(rows), "broken_at": row["id"]}
        prev = row["hash"]
    return {"ok": True, "entries": len(rows), "broken_at": None}


def entries(path: Path, limit: int = 100, action: str | None = None, actor_id: int | None = None) -> list[dict]:
    sql, args = "SELECT id, ts, service, actor_id, actor, action, target_type, target_id, ip, request_id, details FROM audit_log", []
    where = []
    if action:
        where.append("action LIKE ?")
        args.append(action.replace("*", "%"))
    if actor_id is not None:
        where.append("actor_id = ?")
        args.append(actor_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with db.connect(path) as conn:
        rows = db.all_(conn, sql, *args)
    for r in rows:
        r["details"] = db.loads(r["details"], {})
    return rows
