"""Phase 17: answers streamed over Server-Sent Events, and cancelled when the learner stops them."""
import json
import threading
import time

import pytest

from companion import ai
from platform_core import models
from platform_core.models import ollama
from services.learning.pipeline import sample_segments

TITLE, SEGS = sample_segments()
SOURCES = [{"title": "ML", "segments": SEGS}]


class StreamingModel:
    """A model that writes its answer in pieces, checking should_stop between them like the Ollama client."""
    name, provider = "stream-model:1b", "fake"

    def __init__(self, pieces, delay=0.0):
        self.pieces, self.delay, self.given = pieces, delay, 0

    def available(self):
        return True

    def version(self):
        return "sha256:s"

    def settings(self):
        return {}

    def supports_tools(self):
        return False

    def chat(self, messages, *, schema=None, max_tokens=4096):
        return "".join(self.pieces)

    def chat_stream(self, messages, *, schema=None, max_tokens=4096, should_stop=lambda: False):
        for piece in self.pieces:
            if should_stop():
                return
            self.given += 1
            time.sleep(self.delay)
            yield piece


def test_tokens_stream_in_order_and_the_answer_is_still_checked(monkeypatch):
    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setitem(models._active, "llm", StreamingModel(["Overfitting ", "is memorising ", "the training data [S1]."]))
    events = []
    r = ai.answer_question("What is overfitting?", SOURCES, [], stream=True, listeners=[lambda e, d: events.append((e, d))])
    tokens = [d["text"] for e, d in events if e == "token"]
    assert tokens == ["Overfitting ", "is memorising ", "the training data [S1]."]
    assert [e for e, _ in events].index("sources") < [e for e, _ in events].index("token")
    assert "[S1]" not in r["reply"] and r["sources"]                     # the post hooks ran on the whole answer


def test_stopping_ends_generation_and_never_falls_back(monkeypatch):
    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    model = StreamingModel([f"word{i} " for i in range(50)])
    monkeypatch.setitem(models._active, "llm", model)
    cancel = threading.Event()

    def listener(event, data):
        if event == "token" and data["text"] == "word2 ":
            cancel.set()

    with pytest.raises(ai.GenerationCancelled):
        ai.answer_question("What is overfitting?", SOURCES, [], stream=True, cancel=cancel, listeners=[listener])
    assert model.given == 3                                              # the model was asked for nothing more


def test_the_ollama_client_closes_its_stream_when_told_to_stop(monkeypatch):
    lines = [json.dumps({"message": {"content": f"t{i} "}, "done": False}) for i in range(20)]
    closed = []

    class FakeResponse:
        def raise_for_status(self):
            pass

        def iter_lines(self):
            yield from lines

    class FakeStream:
        def __enter__(self):
            return FakeResponse()

        def __exit__(self, *exc):
            closed.append(True)       # leaving the block closes the connection: Ollama stops generating

    monkeypatch.setattr(ollama, "_guard", lambda host: None)
    monkeypatch.setattr(ollama.httpx, "stream", lambda *a, **k: FakeStream())
    llm = ollama.OllamaLLM("http://127.0.0.1:11435", "gemma3:4b")
    got = []
    for piece in llm.chat_stream([{"role": "user", "content": "q"}], should_stop=lambda: len(got) >= 4):
        got.append(piece)
    assert got == ["t0 ", "t1 ", "t2 ", "t3 "] and closed == [True]


def events_of(response) -> list[tuple[str, dict]]:
    out, name = [], None
    for line in response.iter_lines():
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            out.append((name, json.loads(line[5:])))
    return out


def test_the_stream_endpoint_sends_status_sources_tokens_and_the_final_answer(new_user):
    from conftest import ready_sample

    client = new_user()
    lesson = ready_sample(client)
    with client.stream("POST", f"/api/lessons/{lesson['id']}/chat/stream", json={"message": "What does regularisation do?"}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        events = events_of(r)
    names = [n for n, _ in events]
    assert names[0] == "status" and "sources" in names and "token" in names and names[-1] == "final"
    final = events[-1][1]
    assert final["reply"] and final["sources"] and final["hooks"] and final["metrics"]
    kept = client.get(f"/api/lessons/{lesson['id']}/chat").json()
    assert kept[-1]["content"] == final["reply"]                        # a finished stream is stored like any answer


def test_a_closed_connection_stops_the_model(monkeypatch):
    """The whole chain: the worker streams, event_stream forwards, the browser disconnects after the first
    token, the cancel event is set, and the model is asked for nothing more."""
    import asyncio
    import queue

    from services.chat import app as chat

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    model = StreamingModel([f"piece{i} " for i in range(200)], delay=0.02)
    monkeypatch.setitem(models._active, "llm", model)
    events, cancel, outcome = queue.Queue(), threading.Event(), []

    def work():
        try:
            ai.answer_question("What is overfitting?", SOURCES, [], stream=True, cancel=cancel,
                               listeners=[lambda e, d: events.put((e, d))])
            outcome.append("finished")
        except ai.GenerationCancelled:
            outcome.append("cancelled")
        finally:
            events.put(None)

    worker = threading.Thread(target=work)
    worker.start()
    sent = []

    async def disconnected():
        return any(chunk.startswith("event: token") for chunk in sent)

    async def browser():
        async for chunk in chat.event_stream(events, cancel, disconnected):
            sent.append(chunk)

    asyncio.run(browser())
    worker.join(10)
    assert cancel.is_set() and outcome == ["cancelled"] and model.given < 20


def test_quiet_streams_send_keep_alives(monkeypatch):
    import asyncio
    import queue

    from services.chat import app as chat

    monkeypatch.setattr(chat, "KEEP_ALIVE_S", 0.2)
    events, cancel = queue.Queue(), threading.Event()
    threading.Timer(0.5, lambda: events.put(None)).start()

    async def never():
        return False

    async def collect():
        return [c async for c in chat.event_stream(events, cancel, never)]

    chunks = asyncio.run(collect())
    assert chunks and all(c == ": keep-alive\n\n" for c in chunks) and cancel.is_set()
