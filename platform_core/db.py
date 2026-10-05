"""SQLite access for a service's own database. Rows come back as dicts.

WAL mode lets readers and one writer work concurrently, which matters now that the worker and
the services are separate processes.

A service can declare columns that are stored encrypted (seal_columns); rows read from that
database come back with those columns already decrypted, so the code that reads them doesn't
change. Writers encrypt with crypto.encrypt_text under the same purpose.
"""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


def _dict_row(cursor, row):
    return {d[0]: row[i] for i, d in enumerate(cursor.description)}


_SEALED: dict[str, tuple[str, frozenset[str]]] = {}   # database path → (key purpose, encrypted column names)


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
    if immediate:  # take the write lock up front: used for queue claims and audit chaining
        conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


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
