"""Configuration from environment variables, with defaults that run everything on one machine.

Read through functions (not module constants) so tests and the launcher can set variables
before a service starts.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Service name -> default local port. The gateway is the only port meant to be opened in a browser.
PORTS = {"gateway": 8100, "users": 8101, "learning": 8102, "chat": 8103, "rag": 8104,
         "web": 8106}   # web: the Next.js front end, behind the gateway at /app (8105 is the worker's metrics)


def env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)


def flag(name: str) -> bool:
    return (env(name, "") or "").lower() in ("1", "true", "yes", "on")


def data_dir() -> Path:
    path = Path(env("COMPANION_DATA_DIR", str(ROOT / "data")))
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_dir() -> Path:
    path = Path(env("COMPANION_LOG_DIR", str(data_dir().parent / "logs" if env("COMPANION_DATA_DIR") else ROOT / "logs")))
    path.mkdir(parents=True, exist_ok=True)
    return path


def key_dir() -> Path:
    path = data_dir() / "keys"
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path(service: str) -> Path:
    """Each service owns its own database file (database-per-service)."""
    return data_dir() / f"{service}.db"


def port(name: str) -> int:
    """COMPANION_PORT moves the gateway (the browser port); COMPANION_<SERVICE>_PORT moves the others."""
    override = env("COMPANION_PORT") if name == "gateway" else env(f"COMPANION_{name.upper()}_PORT")
    return int(override) if override else PORTS[name]


def service_url(name: str) -> str:
    return env(f"COMPANION_{name.upper()}_URL", f"http://127.0.0.1:{port(name)}")


def ollama_host() -> str:
    return env("COMPANION_OLLAMA_HOST", "http://127.0.0.1:11435")


def tls_enabled() -> bool:
    return flag("COMPANION_TLS")
