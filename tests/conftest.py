"""Runs the whole platform in one process: every service app is real, but service-to-service HTTP is
routed in-process instead of over the network, and queued jobs run when a test calls drain()."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="companion-test-"))
os.environ.update({
    "COMPANION_DATA_DIR": str(_TMP / "data"), "COMPANION_LOG_DIR": str(_TMP / "logs"),
    "COMPANION_ENGINE": "offline",
    "COMPANION_OLLAMA_HOST": "http://127.0.0.1:9",   # nothing listens there: tests never reach a real model
    "COMPANION_EMBED_MODEL": "",
    "COMPANION_RERANKER": "off",   # tests don't depend on a downloaded model; re-ranking tests choose their own
    "COMPANION_WEB_URL": "http://127.0.0.1:9",   # the Next.js front end is never reached from tests
    "COMPANION_RATE_AUTH": "100000", "COMPANION_RATE_API": "1000000", "COMPANION_RATE_UPLOAD": "100000",
})
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from platform_core import http as service_http  # noqa: E402
from services.users.app import app as users_app  # noqa: E402  (first: it creates the signing keys)
from services.learning.app import app as learning_app  # noqa: E402
from services.chat.app import app as chat_app  # noqa: E402
from services.rag.app import app as rag_app  # noqa: E402

SERVICE_APPS = {"users": users_app, "learning": learning_app, "chat": chat_app, "rag": rag_app}
for _name, _app in SERVICE_APPS.items():
    service_http.register_inprocess(_name, TestClient(_app), httpx.ASGITransport(app=_app))

from services.gateway.app import app as gateway_app  # noqa: E402
from services.worker.main import drain  # noqa: E402

DATA_DIR = _TMP / "data"


def make_client(username: str, password: str = "secret123") -> TestClient:
    client = TestClient(gateway_app)
    r = client.post("/api/auth/register", json={"username": username, "password": password, "display_name": username.title()})
    assert r.status_code == 200, r.text
    return client


@pytest.fixture
def new_user():
    counter = iter(range(10_000))

    def factory(prefix="user"):
        return make_client(f"{prefix}{next(counter)}_{os.urandom(3).hex()}")

    return factory


# The first account registered on an installation becomes its administrator.
ADMIN = make_client("admin_root")


@pytest.fixture
def admin():
    return ADMIN


@pytest.fixture(scope="session", autouse=True)
def _close_vector_store():
    yield
    from platform_core import vectors
    vectors.reset()   # embedded Qdrant must be closed before the interpreter shuts down


def ready_lesson(client, response) -> dict:
    """Run the queued pipeline for a just-created lesson and return it."""
    lesson_id = response.json()["id"]
    drain()
    return client.get(f"/api/lessons/{lesson_id}").json()


def ready_sample(client) -> dict:
    lesson = ready_lesson(client, client.post("/api/lessons/sample"))
    assert lesson["status"] == "ready", lesson["status_detail"]
    return lesson


def connect(a: TestClient, b: TestClient) -> tuple[int, int]:
    """a sends a connection request, b accepts it. Returns (a_id, b_id)."""
    a_id, b_id = a.get("/api/me").json()["id"], b.get("/api/me").json()["id"]
    assert a.post(f"/api/people/{b_id}/connect").json()["status"] == "outgoing"
    request_id = b.get("/api/connections").json()["incoming"][0]["request_id"]
    assert b.post(f"/api/connections/{request_id}/accept").status_code == 200
    return a_id, b_id


def minimal_pdf(pages: list[str]) -> bytes:
    """A valid, tiny PDF with one line of Helvetica text per page (enough for pypdf to extract)."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 40 700 Td ({text}) Tj ET"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        content_no = len(objects)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_no} 0 R "
                       f"/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


class FakeTrack:
    """A YouTube caption track as youtube-transcript-api returns it."""

    def __init__(self, lines, code="en", language="English", generated=False, translatable=True, translated=None):
        self.language, self.language_code, self.is_generated, self.is_translatable = language, code, generated, translatable
        self.lines, self.translated, self.fetches = lines, translated, []

    def fetch(self):
        self.fetches.append(self.language_code)
        snippets = [SimpleNamespace(text=t, start=s, duration=d) for t, s, d in self.lines]
        return SimpleNamespace(snippets=snippets)

    def translate(self, code):
        assert self.is_translatable and self.translated is not None
        return FakeTrack(self.translated, code=code, language="English (translated)")


@pytest.fixture(autouse=True)
def youtube_offline(monkeypatch):
    """No test reaches YouTube: by default it is unreachable, and a test that needs it fakes the
    boundary it cares about (companion.youtube._oembed, _ytdlp_info, _caption_tracks, _ytdlp_captions, _download_audio)."""
    from companion import ingest, youtube

    def no_download(vid, folder):
        raise ingest.IngestError("could not download the audio: network unreachable (test)")

    monkeypatch.setattr(youtube, "_oembed", lambda vid: None)
    monkeypatch.setattr(youtube, "_ytdlp_info", lambda vid: None)
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: None)
    monkeypatch.setattr(youtube, "_ytdlp_captions", lambda vid: None)
    monkeypatch.setattr(youtube, "_download_audio", no_download)


class FakeLLM:
    """A stand-in local model: `respond(messages, schema=..., max_tokens=...)` returns the reply text."""
    provider = "fake"

    def __init__(self, respond, name="fake-llm:1b", version="sha256:abc", available=True):
        self.respond, self.name, self._version, self._available = respond, name, version, available

    def available(self):
        return self._available

    def version(self):
        return self._version

    def settings(self):
        return {"temperature": 0.2, "seed": 42}

    def chat(self, messages, *, schema=None, max_tokens=4096):
        return self.respond(messages, schema=schema, max_tokens=max_tokens)


@pytest.fixture
def fake_llm(monkeypatch):
    """Install a fake local model for one test; the engine becomes "ollama"."""
    from platform_core import models

    def install(respond, **kwargs):
        monkeypatch.setenv("COMPANION_ENGINE", "ollama")
        llm = FakeLLM(respond, **kwargs)
        models.use("llm", llm)
        return llm

    yield install
    models.reset()
