"""SQLite access for a service's own database. Rows come back as dicts.

WAL mode lets readers and one writer work concurrently, which matters now that the worker and
the services are separate processes.

Writes (brief section 16's load test): SQLite lets one writer at a time in, and its busy wait isn't
fair. Under 50-100 users, writers that kept losing the race waited out the 30 s timeout and failed
with "database is locked". Write transactions (immediate=True) therefore queue on a lock per database
in each process before taking SQLite's, and connections use synchronous=NORMAL, which in WAL mode is
safe against corruption and skips an fsync on every commit. Write transactions must be short: do
checks and slow work (HTTP calls, password hashing) before opening one.

A service can declare columns that are stored encrypted (seal_columns); rows read from that
database come back with those columns already decrypted, so the code that reads them doesn't
change. Writers encrypt with crypto.encrypt_text under the same purpose.
"""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path


def _dict_row(cursor, row):
    return {d[0]: row[i] for i, d in enumerate(cursor.description)}


_SEALED: dict[str, tuple[str, frozenset[str]]] = {}   # database path → (key purpose, encrypted column names)
_WRITERS: dict[str, threading.RLock] = {}               # database path → this process's queue of writers
_WRITERS_GUARD = threading.Lock()


def _writer_lock(path) -> threading.RLock:
    key = str(Path(path).resolve())
    with _WRITERS_GUARD:
        return _WRITERS.setdefault(key, threading.RLock())


def seal_columns(path: Path, purpose: str, columns: set[str]) -> None:
    _SEALED[str(Path(path).resolve())] = (purpose, frozenset(columns))


def _sealed_row(purpose: str, columns: frozenset[str]):
    from . import crypto

    def factory(cursor, row):
        out = {}
        for i, d in enumerate(cursor.description):
            value = row[i]
            if d[0] in columns and isinstance(value, str) and value.startswith(crypto.PREFIX):
                value = crypto.decrypt_text(value, purpose)
            out[d[0]] = value
        return out
    return factory


@contextmanager
def connect(path: Path, immediate: bool = False):
    conn = sqlite3.connect(path, timeout=30)
    sealed = _SEALED.get(str(Path(path).resolve()))
    conn.row_factory = _sealed_row(*sealed) if sealed else _dict_row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA synchronous = NORMAL")
    lock = _writer_lock(path) if immediate else None
    try:
        if lock:   # a write transaction: wait in line in this process, then take SQLite's write lock up front
            lock.acquire()
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
        if lock:
            lock.release()


def init(path: Path, schema: str, migrations: list[tuple[str, str, str]] = ()) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(schema)
        for table, column, ddl in migrations:
            if column not in {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def now() -> float:
    return time.time()


def one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()


def all_(conn, sql, *args):
    return conn.execute(sql, args).fetchall()


def insert(conn, sql, *args) -> int:
    return conn.execute(sql, args).lastrowid


def loads(value, default=None):
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def placeholders(values) -> str:
    return ",".join("?" * len(values))
