import os
import sys
import tempfile
from pathlib import Path

# Isolated data directory and the offline engine, set before the app is imported.
os.environ["COMPANION_DATA_DIR"] = tempfile.mkdtemp(prefix="companion-test-")
os.environ["COMPANION_ENGINE"] = "offline"
# Tests never talk to a real model server: nothing listens on port 9.
os.environ["COMPANION_OLLAMA_HOST"] = "http://127.0.0.1:9"
os.environ["COMPANION_EMBED_MODEL"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app.main import app


def make_client(username: str) -> TestClient:
    client = TestClient(app)
    r = client.post("/api/register", json={"username": username, "password": "secret123", "display_name": username.title()})
    assert r.status_code == 200, r.text
    return client


@pytest.fixture
def new_user():
    counter = iter(range(10_000))

    def factory(prefix="user"):
        return make_client(f"{prefix}{next(counter)}_{os.urandom(3).hex()}")

    return factory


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


def connect(a: TestClient, b: TestClient) -> tuple[int, int]:
    """a sends a connection request, b accepts it. Returns (a_id, b_id)."""
    a_id, b_id = a.get("/api/me").json()["id"], b.get("/api/me").json()["id"]
    assert a.post(f"/api/people/{b_id}/connect").json()["status"] == "outgoing"
    request_id = b.get("/api/connections").json()["incoming"][0]["request_id"]
    assert b.post(f"/api/connections/{request_id}/accept").status_code == 200
    return a_id, b_id
