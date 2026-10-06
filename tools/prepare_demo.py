r"""Prepare a platform for the demo video (tools/make_demo_video.py): two learners, the sample lecture and a PDF
analysed by the local AI, some study history, a share, a message pointing at a lecture moment, a study group.

    .venv\Scripts\python tools\prepare_demo.py     (against http://127.0.0.1:8200, a fresh platform with the local AI)

Writes demo_ids.json (the lesson ids the video needs) into the current folder. Generating the two
study kits with gemma3 takes 10-30 minutes on a CPU.
"""
import json
import random
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8200"
HERE = Path.cwd()
import sys  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from sample_docs import lecture_notes_pdf  # noqa: E402


class Client(httpx.Client):
    """Signs itself back in when the 15-minute access token runs out."""
    def request(self, method, url, **kw):
        r = super().request(method, url, **kw)
        if r.status_code == 401 and not str(url).startswith("/api/auth"):
            super().request("POST", "/api/auth/refresh")
            r = super().request(method, url, **kw)
        return r


def client(username, display):
    c = Client(base_url=BASE, timeout=900)
    r = c.post("/api/auth/register", json={"username": username, "password": "demo-pass-123", "display_name": display})
    if r.status_code == 409:
        c.post("/api/auth/login", json={"username": username, "password": "demo-pass-123"}).raise_for_status()
    else:
        r.raise_for_status()
    return c


def wait_ready(c, lid, label):
    t0 = time.time()
    while True:
        l = c.get(f"/api/lessons/{lid}").json()
        if l["status"] in ("ready", "failed"):
            print(f"{label}: {l['status']} in {time.time() - t0:.0f}s, engine {l.get('engine')}", flush=True)
            return l
        time.sleep(10)


priya = client("priya", "Priya Sharma")         # first account: the administrator
rahul = client("rahul", "Rahul Mehta")
priya.put("/api/me", json={"display_name": "Priya Sharma", "bio": "MSc IT · revising machine learning and networks",
                           "institution": "University of Mumbai", "course": "MSc IT", "interests": ["machine learning", "networks"],
                           "profile_visibility": "everyone"})
existing = {l["title"]: l["id"] for l in priya.get("/api/lessons").json()}
ml = next((i for t, i in existing.items() if "Machine Learning" in t), None) or priya.post("/api/lessons/sample").json()["id"]
pdf = lecture_notes_pdf()
net = existing.get("Computer Networks: The Transport Layer") or priya.post(
    "/api/lessons/upload", files={"file": ("transport-layer.pdf", pdf, "application/pdf")},
    data={"title": "Computer Networks: The Transport Layer"}).json()["id"]
lesson = wait_ready(priya, ml, "ML lecture")
wait_ready(priya, net, "Transport PDF")

# Some study history so the dashboard, review and mastery have something to show
rnd = random.Random(7)
for q in [q for q in lesson["quiz"] if q["options"]][:8]:
    r = priya.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": 0}).json()
    if not r["correct"] and rnd.random() < 0.6:
        priya.post(f"/api/quiz/{q['id']}/attempt", json={"chosen": r["answer_index"]})
for card in priya.get(f"/api/lessons/{ml}/cards").json()["due"][:6]:
    priya.post(f"/api/cards/{card['id']}/review", json={"grade": rnd.choice(["good", "easy", "hard"])})
for _ in range(10):
    priya.post("/api/study-time", json={"lesson_id": ml, "seconds": 120}); time.sleep(0.2)
priya.post(f"/api/lessons/{ml}/explain", json={"concept": "overfitting",
           "text": "Overfitting is when a model memorises its training data, noise included, so it does badly on new data."})
t = time.time()
chat = priya.post(f"/api/lessons/{ml}/chat", json={"message": "What is overfitting, and how do we prevent it?"}).json()
print(f"chat answered in {time.time() - t:.0f}s: {chat['reply'][:120]}", flush=True)

# Collaboration: connect, share the quiz and flashcards, a message pointing at a moment
rahul_id = rahul.get("/api/me").json()["id"]
priya.post(f"/api/people/{rahul_id}/connect")
rid = rahul.get("/api/connections").json()["incoming"][0]["request_id"]
rahul.post(f"/api/connections/{rid}/accept")
priya.post(f"/api/lessons/{ml}/share", json={"user_id": rahul_id, "perms": ["view", "interact"], "items": ["quiz", "flashcards", "summary"],
                                              "note": "Good for revising chapter 2"})
priya.post(f"/api/messages/{rahul_id}", json={"content": "Can you explain the third concept from the lecture?", "ref": {"lesson_id": ml}})
rahul.post(f"/api/messages/{priya.get('/api/me').json()['id']}", json={"content": "Sure. It's in the first chapter, let's go through it after class."})
gid = priya.post("/api/groups", json={"name": "ML Revision Squad", "description": "Exam prep for Friday"}).json()["id"]
rahul.post(f"/api/groups/{gid}/join")
json.dump({"ml": ml, "net": net, "rahul_id": rahul_id}, open(HERE / "demo_ids.json", "w"))
print("prepared", flush=True)
