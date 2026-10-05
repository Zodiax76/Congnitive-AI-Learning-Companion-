"""Centralised logging: every service writes JSON lines to logs/<service>.jsonl.

A request ID is taken from the X-Request-ID header (the gateway sets one) or generated, kept in a
context variable for the whole request, sent on to other services and written into every log line,
so one user action can be followed across all services. Brief section 15: it also travels through the
job queue, so an upload's ID follows it into the workers, the embedding model, the vector database and
the language model:

    REQ-20261005-3f9a1c0b2e    gateway → learning → queue → worker → rag → embeddings → vector DB → Ollama

Every line carries timestamp, service, request ID and user ID. Operations (an HTTP request, a job, a
model call, a vector search) are logged by event() or span() with the brief's fields: operation,
status (ok | error), latency_ms, and error when it failed.
"""
import json
import logging
import logging.handlers
import sys
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar

from . import config

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
user_id_var: ContextVar[int | None] = ContextVar("user_id", default=None)
# The service handling the current request (several apps share one process in tests and tools).
service_var: ContextVar[str | None] = ContextVar("service", default=None)

SERVICE = {"name": "unknown"}
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": round(record.created, 3), "level": record.levelname, "service": service_var.get() or SERVICE["name"],
            "logger": record.name, "msg": record.getMessage(),
            "request_id": request_id_var.get(), "user_id": user_id_var.get(),
        }
        entry.update({k: v for k, v in vars(record).items() if k not in _STANDARD and not k.startswith("_")})
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        rid = request_id_var.get()
        base = f"{time.strftime('%H:%M:%S')} {record.levelname[:4]} [{service_var.get() or SERVICE['name']}] {record.getMessage()}"
        if rid != "-":
            base += f"  ({rid})"
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


def setup(service: str, level: str | None = None) -> None:
    """Configure root logging for a service process. Safe to call more than once."""
    SERVICE["name"] = service
    root = logging.getLogger()
    if getattr(root, "_companion_service", None) == service:
        return
    for handler in list(root.handlers):
        root.removeHandler(handler)
    root.setLevel(level or config.env("COMPANION_LOG_LEVEL", "INFO"))
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(ConsoleFormatter())
    root.addHandler(console)
    file = logging.handlers.RotatingFileHandler(config.log_dir() / f"{service}.jsonl", maxBytes=5_000_000,
                                                backupCount=3, encoding="utf-8")
    file.setFormatter(JsonFormatter())
    root.addHandler(file)
    for noisy in ("httpx", "httpcore", "uvicorn.access", "multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._companion_service = service


def new_request_id() -> str:
    """REQ-<date>-<random>: readable, sortable by day, and unique."""
    return f"REQ-{time.strftime('%Y%m%d')}-{uuid.uuid4().hex[:10]}"


_ops = logging.getLogger("companion.ops")


def event(operation: str, status: str = "ok", latency_ms: float | None = None, error: str | None = None, **fields) -> None:
    """One operation, with the brief's log fields. Failures are logged as warnings."""
    level = logging.WARNING if status != "ok" else logging.INFO
    text = f"{operation} {status}" + (f" in {latency_ms:.0f} ms" if latency_ms is not None else "") + (f": {error}" if error else "")
    _ops.log(level, text, extra={"operation": operation, "status": status,
                                 "latency_ms": round(latency_ms, 1) if latency_ms is not None else None,
                                 "error": error, **fields})


@contextmanager
def span(operation: str, **fields):
    """Time a block and log it as an operation; an exception is logged with its message and re-raised.
    The block can add fields by updating the yielded dict."""
    started, extra = time.perf_counter(), dict(fields)
    try:
        yield extra
    except Exception as exc:
        event(operation, "error", (time.perf_counter() - started) * 1000, f"{type(exc).__name__}: {exc}"[:300], **extra)
        raise
    event(operation, "ok", (time.perf_counter() - started) * 1000, **extra)


def trace(request_id: str) -> list[dict]:
    """Every log line of one request ID across all services, oldest first: the request's path through
    the platform."""
    return sorted(read_logs(request_id=request_id, limit=5000), key=lambda e: e.get("ts", 0))


def recent_requests(limit: int = 30) -> list[dict]:
    """The latest request IDs seen at the gateway, with what they were."""
    out, seen = [], set()
    for e in read_logs(limit=5000):
        rid = e.get("request_id")
        if e.get("service") == "gateway" and rid and rid != "-" and rid not in seen and e.get("path"):
            seen.add(rid)
            out.append({"request_id": rid, "ts": e["ts"], "method": e.get("http_method"), "path": e["path"],
                        "status": e.get("status"), "latency_ms": e.get("duration_ms")})
        if len(out) >= limit:
            break
    return out


def read_logs(service: str | None = None, request_id: str | None = None, level: str | None = None,
              limit: int = 200) -> list[dict]:
    """Recent log entries across services, newest first, optionally filtered."""
    entries = []
    order = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    floor = order.index(level.upper()) if level and level.upper() in order else 0
    for path in sorted(config.log_dir().glob("*.jsonl")):
        if service and path.stem != service:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-5000:]
        except OSError:
            continue
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if request_id and entry.get("request_id") != request_id:
                continue
            if entry.get("level") in order and order.index(entry["level"]) < floor:
                continue
            entries.append(entry)
    entries.sort(key=lambda e: e.get("ts", 0), reverse=True)
    return entries[:limit]
