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


class Process:
    def __init__(self, name: str, command: list[str], env: dict | None = None, health: str | None = None):
        self.name, self.command, self.env, self.health = name, command, env or {}, health
        self.proc: subprocess.Popen | None = None
        self.restarts, self.next_start = 0, 0.0

    def start(self):
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0  # so Ctrl+C reaches only the launcher
        self.proc = subprocess.Popen(self.command, cwd=ROOT, env={**os.environ, **self.env}, creationflags=flags)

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


def main() -> int:
    from tools import migrate_phase1

    migrated = migrate_phase1.migrate_if_needed()
    if migrated:
        print(f"  Migrated Phase 1 data: {migrated}")

    workers = int(config.env("COMPANION_WORKERS", "1"))
    scheme = "https" if config.tls_enabled() else "http"
    order = [Process(n, service_command(n), health=f"http://127.0.0.1:{config.port(n)}/health")
             for n in ("users", "rag", "learning", "chat")]
    metrics_base = int(config.env("COMPANION_WORKER_METRICS_PORT", "8105"))
    order += [Process(f"worker-{i + 1}", [sys.executable, "-m", "services.worker.main"],
                      env={"COMPANION_WORKER_METRICS_PORT": str(metrics_base + i)}) for i in range(workers)]
    gateway = Process("gateway", service_command("gateway"),
                      health=f"{scheme}://127.0.0.1:{config.port('gateway')}/health")
    everything = order + [gateway]

    stopping = {"now": False}

    def request_stop(*_):
        stopping["now"] = True

    signal.signal(signal.SIGINT, request_stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    for proc in everything:
        proc.start()
        if not proc.wait_healthy():
            print(f"  {proc.name} did not become healthy — see logs/{proc.name.split('-')[0]}.jsonl")
            for p in everything:
                p.stop()
            return 1
    print(f"\n  Cognitive Companion is running at {scheme}://127.0.0.1:{config.port('gateway')}"
          f"  ({len(order) - workers} services, {workers} worker{'s' if workers > 1 else ''}, gateway)\n"
          "  Press Ctrl+C to stop.\n", flush=True)

    while not stopping["now"]:
        for proc in everything:
            if not proc.alive() and time.time() >= proc.next_start:
                proc.restarts += 1
                delay = min(60, 2 ** proc.restarts)
                print(f"  {proc.name} exited (code {proc.proc.returncode}); restarting (attempt {proc.restarts})", flush=True)
                proc.start()
                proc.next_start = time.time() + delay
        time.sleep(1)

    print("\n  Stopping…", flush=True)
    for proc in reversed(everything):
        proc.stop()
    deadline = time.time() + 15
    for proc in everything:
        while proc.alive() and time.time() < deadline:
            time.sleep(0.2)
        if proc.alive():
            proc.proc.kill()
    print("  Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
