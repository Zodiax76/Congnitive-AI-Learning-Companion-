"""Phase 4: the real platform, end to end. launcher.py starts every service, the worker, the gateway and (when
it's built) the Next.js app as separate processes on free ports, and the test talks to it over HTTP the way a
browser does: two accounts, the sample lecture analysed by the worker, a streamed answer, a quiz attempt, a
flashcard review, and every /app page.

The in-process tests (conftest.py) route service calls without a network; this one is what caught the kinds of
bugs only a real multi-process run shows (cookies shared between users, races between processes).

It takes a minute or two, so it runs only when asked:  COMPANION_INTEGRATION=1 pytest tests/test_live_platform.py
COMPANION_WEB_DIST picks the web build to serve, as for the launcher (default web/.next).
"""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(os.environ.get("COMPANION_INTEGRATION") != "1",
                                reason="starts the whole platform; set COMPANION_INTEGRATION=1")

SERVICES = ["PORT", "USERS_PORT", "LEARNING_PORT", "CHAT_PORT", "RAG_PORT", "WORKER_METRICS_PORT", "WEB_PORT"]
APP_PAGES = ["library", "review", "graph", "dashboard", "community", "messages", "privacy", "profile", "admin/status"]
LESSON_TABS = ["", "chapters", "structure", "notes", "glossary", "graph", "chat", "quiz", "adaptive", "cards",
               "explain", "report", "share"]


def free_ports(n: int) -> list[int]:
    socks = [socket.socket() for _ in range(n)]
    for s in socks:
        s.bind(("127.0.0.1", 0))
    ports = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    return ports


def web_built() -> bool:
    return (ROOT / "web" / os.environ.get("COMPANION_WEB_DIST", ".next") / "standalone" / "server.js").exists()


@pytest.fixture(scope="module")
def platform():
    ports = dict(zip(SERVICES, free_ports(len(SERVICES))))
    data = Path(tempfile.mkdtemp(prefix="companion-live-"))
    env = {**os.environ, **{f"COMPANION_{k}": str(v) for k, v in ports.items()},
           "COMPANION_DATA_DIR": str(data / "data"), "COMPANION_LOG_DIR": str(data / "logs"),
           "COMPANION_ENGINE": "offline", "COMPANION_OLLAMA_HOST": "http://127.0.0.1:9", "COMPANION_EMBED_MODEL": "",
           "COMPANION_RERANKER": "off", "PYTHONUNBUFFERED": "1"}
    env.pop("COMPANION_WEB_URL", None)   # conftest points it nowhere for the in-process tests
    log = open(data / "launcher.log", "w", encoding="utf-8")
    windows = sys.platform == "win32"
    proc = subprocess.Popen([sys.executable, "launcher.py"], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if windows else 0)
    base = f"http://127.0.0.1:{ports['PORT']}"
    deadline = time.time() + 180
    while time.time() < deadline:
        if proc.poll() is not None:
            pytest.fail(f"the launcher exited ({proc.returncode}): {(data / 'launcher.log').read_text(encoding='utf-8')[-2000:]}")
        if "is running at" in (data / "launcher.log").read_text(encoding="utf-8"):
            break
        time.sleep(1)
    else:
        proc.kill()
        pytest.fail("the platform didn't start in 3 minutes")
    yield base
    # the launcher stops its children on Ctrl+Break (Windows) or SIGTERM, then exits
    proc.send_signal(signal.CTRL_BREAK_EVENT if windows else signal.SIGTERM)
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
    log.close()


def account(base: str, name: str) -> httpx.Client:
    client = httpx.Client(base_url=base, timeout=60)
    r = client.post("/api/auth/register", json={"username": f"{name}{int(time.time()) % 100000}", "password": "secret123",
                                               "display_name": name.title()})
    assert r.status_code == 200, r.text
    return client


def test_every_process_is_healthy(platform):
    status = httpx.get(f"{platform}/health", timeout=10)
    assert status.status_code == 200


def test_two_learners_keep_their_own_sessions(platform):
    ann, ben = account(platform, "ann"), account(platform, "ben")
    me_a, me_b = ann.get("/api/me").json(), ben.get("/api/me").json()
    assert me_a["id"] != me_b["id"]
    assert ann.get("/api/me").json()["id"] == me_a["id"]   # Ben signing in didn't take over Ann's session
    assert httpx.get(f"{platform}/api/me", timeout=10).status_code == 401   # nor anyone's without a cookie


def test_a_lesson_from_upload_to_practice(platform):
    client = account(platform, "cara")
    lesson = client.post("/api/lessons/sample").json()
    deadline = time.time() + 180
    while (got := client.get(f"/api/lessons/{lesson['id']}").json())["status"] not in ("ready", "failed"):
        assert time.time() < deadline, f"still {got['status']} after 3 minutes"
        time.sleep(2)
    assert got["status"] == "ready" and got["quiz"] and got["flashcard_count"]

    with client.stream("POST", f"/api/lessons/{lesson['id']}/chat/stream", json={"message": "What is overfitting?"}) as r:
        assert r.status_code == 200
        events = []
        for block in r.read().decode().split("\n\n"):
            lines = dict(line.split(":", 1) for line in block.splitlines() if ":" in line and not line.startswith(":"))
            if "event" in lines:
                events.append((lines["event"].strip(), json.loads(lines["data"])))
    names = [n for n, _ in events]
    assert names[0] == "status" and "token" in names and names[-1] == "final" and events[-1][1]["reply"]

    q = got["quiz"][0]
    body = {"chosen": 0} if q["options"] else {"answer": "a model"}
    assert "correct" in client.post(f"/api/quiz/{q['id']}/attempt", json=body).json()
    card = client.get(f"/api/lessons/{lesson['id']}/cards").json()["due"][0]
    assert client.post(f"/api/cards/{card['id']}/review", json={"grade": "good"}).json()["interval_days"] >= 1
    assert client.get("/api/dashboard").json()["tiles"]["quiz_answers"] >= 1


@pytest.mark.skipif(not web_built(), reason="the Next.js app isn't built (cd web && npm run build)")
def test_every_page_of_the_web_app_is_served_with_a_strict_csp(platform):
    client = account(platform, "dev")
    lesson = client.post("/api/lessons/sample").json()
    paths = [f"/app/{p}" for p in APP_PAGES] + [f"/app/lesson/{lesson['id']}/{t}".rstrip("/") for t in LESSON_TABS]
    for path in paths + ["/app/login"]:
        r = client.get(path)
        assert r.status_code == 200, f"{path}: {r.status_code}"
        csp = r.headers["content-security-policy"]
        script_src = next(d for d in csp.split(";") if d.strip().startswith("script-src"))
        assert "'nonce-" in script_src and "unsafe-inline" not in script_src and "unsafe-eval" not in script_src, path
    assert client.get("/").status_code == 200   # the classic interface is still there
