"""Runs the whole platform on one machine, without containers.

    python launcher.py            (run.bat does this)

Starts the services in dependency order, waits until each is healthy, restarts any that crash
(with backoff), and on Ctrl+C asks every process to stop gracefully so a worker can finish its
job. Data from a Phase 1 installation is migrated automatically on first start.
"""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from platform_core import config  # noqa: E402

WINDOWS = os.name == "nt"


def service_command(name: str) -> list[str]:
    port = config.port(name)
    host = config.env("COMPANION_HOST", "127.0.0.1") if name == "gateway" else "127.0.0.1"
    cmd = [sys.executable, "-m", "uvicorn", f"services.{name}.app:app", "--host", host, "--port", str(port),
           "--no-access-log", "--timeout-graceful-shutdown", "10"]
    if name == "gateway" and config.tls_enabled():
        from tools.make_cert import ensure_certificate
        cert, key = ensure_certificate()
        cmd += ["--ssl-certfile", str(cert), "--ssl-keyfile", str(key)]
    return cmd


WEB_SERVER = ROOT / "web" / os.environ.get("COMPANION_WEB_DIST", ".next") / "standalone" / "server.js"


def web_process():
    """The Next.js front end, if it has been built (web/: npm run build) and Node.js is installed; otherwise the
    classic interface at / is the whole UI and nothing is lost."""
    import shutil

    node = shutil.which("node")
    if not node or not WEB_SERVER.exists():
        return None
    port = config.port("web")
    return Process("web", [node, str(WEB_SERVER)],
                   env={"PORT": str(port), "HOSTNAME": "127.0.0.1", "NODE_ENV": "production",
                        "NEXT_TELEMETRY_DISABLED": "1"},   # nothing leaves the machine, Next.js usage data included
                   health=f"http://127.0.0.1:{port}/app/healthz")


class Process:
    def __init__(self, name: str, command: list[str], env: dict | None = None, health: str | None = None):
        self.name, self.command, self.env, self.health = name, command, env or {}, health
        self.proc: subprocess.Popen | None = None
        self.restarts, self.next_start = 0, 0.0

    def start(self):
        # A process group of its own, so Ctrl+C (and on macOS/Linux, closing the terminal window) reaches
        # only the launcher, which then stops everything in order.
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"process_group": 0}
        self.proc = subprocess.Popen(self.command, cwd=ROOT, env={**os.environ, **self.env}, **group)

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.alive():
            try:
                self.proc.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGTERM)
            except OSError:
                pass

    def wait_healthy(self, timeout: float = 60) -> bool:
        if not self.health:
            return True
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.alive():
                return False
            try:
                if httpx.get(self.health, timeout=2, verify=False).status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        return False


def say(message: str) -> None:
    try:
        print(message, flush=True)
    except OSError:  # the terminal window was closed; keep shutting down
        pass


def main() -> int:
    from tools import migrate_phase1

    migrated = migrate_phase1.migrate_if_needed()
    if migrated:
        say(f"  Migrated Phase 1 data: {migrated}")

    workers = int(config.env("COMPANION_WORKERS", "1"))
    scheme = "https" if config.tls_enabled() else "http"
    order = [Process(n, service_command(n), health=f"http://127.0.0.1:{config.port(n)}/health")
             for n in ("users", "rag", "learning", "chat")]
    metrics_base = int(config.env("COMPANION_WORKER_METRICS_PORT", "8105"))
    order += [Process(f"worker-{i + 1}", [sys.executable, "-m", "services.worker.main"],
                      env={"COMPANION_WORKER_METRICS_PORT": str(metrics_base + i)}) for i in range(workers)]
    gateway = Process("gateway", service_command("gateway"),
                      health=f"{scheme}://127.0.0.1:{config.port('gateway')}/health")
    web = web_process()
    everything = order + ([web] if web else []) + [gateway]

    stopping = {"now": False}

    def request_stop(*_):
        stopping["now"] = True

    signal.signal(signal.SIGINT, request_stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, request_stop)  # the terminal window was closed

    for proc in everything:
        proc.start()
        if not proc.wait_healthy():
            say(f"  {proc.name} did not become healthy — see logs/{proc.name.split('-')[0]}.jsonl")
            for p in everything:
                p.stop()
            return 1
    say(f"\n  Cognitive Companion is running at {scheme}://127.0.0.1:{config.port('gateway')}"
        f"  ({len(order) - workers} services, {workers} worker{'s' if workers > 1 else ''}, gateway"
        f"{', web app at /app' if web else ''})\n"
        "  Press Ctrl+C to stop.\n")

    while not stopping["now"]:
        for proc in everything:
            if not proc.alive() and time.time() >= proc.next_start:
                proc.restarts += 1
                delay = min(60, 2 ** proc.restarts)
                say(f"  {proc.name} exited (code {proc.proc.returncode}); restarting (attempt {proc.restarts})")
                proc.start()
                proc.next_start = time.time() + delay
        time.sleep(1)

    say("\n  Stopping…")
    for proc in reversed(everything):
        proc.stop()
    deadline = time.time() + 15
    for proc in everything:
        while proc.alive() and time.time() < deadline:
            time.sleep(0.2)
        if proc.alive():
            proc.proc.kill()
    say("  Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
