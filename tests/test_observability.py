"""Brief §15: correlation IDs across services and the queue, the log fields, model and vector-DB
operations, system metrics, the trace view and the monitoring summary."""
import json
import logging
import re

import httpx
import pytest

from conftest import ready_sample
from platform_core import config, logs, metrics, queue, sysmetrics


def test_request_ids_are_readable_and_travel_back():
    rid = logs.new_request_id()
    assert re.fullmatch(r"REQ-\d{8}-[0-9a-f]{10}", rid)
    from conftest import gateway_app
    from fastapi.testclient import TestClient
    client = TestClient(gateway_app)
    r = client.get("/api/me")
    assert re.fullmatch(r"REQ-\d{8}-[0-9a-f]{10}", r.headers["x-request-id"])
    assert client.get("/api/me", headers={"X-Request-ID": "REQ-test-given"}).headers["x-request-id"] == "REQ-test-given"


def test_operation_events_carry_the_brief_fields(caplog):
    caplog.set_level(logging.INFO, logger="companion.ops")
    token = logs.request_id_var.set("REQ-test-span")
    try:
        with logs.span("demo.work", lesson_id=7) as extra:
            extra["items"] = 3
        with pytest.raises(ValueError):
            with logs.span("demo.fail"):
                raise ValueError("bad input")
        ok, failed = [r for r in caplog.records if r.name == "companion.ops"][-2:]
        line = json.loads(logs.JsonFormatter().format(ok))       # lines are formatted as they're logged
    finally:
        logs.request_id_var.reset(token)
    assert (ok.operation, ok.status, ok.items, ok.lesson_id, ok.error) == ("demo.work", "ok", 3, 7, None)
    assert ok.latency_ms is not None and ok.levelname == "INFO"
    assert (failed.operation, failed.status, failed.levelname) == ("demo.fail", "error", "WARNING")
    assert failed.error == "ValueError: bad input"
    assert {"ts", "service", "request_id", "user_id", "operation", "status", "latency_ms", "error"} <= set(line)
    assert line["request_id"] == "REQ-test-span"


def test_one_id_follows_an_upload_through_the_queue_and_workers(new_user, admin):
    client = new_user("trace")
    r = client.post("/api/lessons/sample")
    rid = r.headers["x-request-id"]
    from conftest import ready_lesson
    from platform_core import db
    with db.connect(queue.path()) as conn:
        jobs = [j for j in conn.execute("SELECT type, payload, request_id FROM jobs").fetchall()
                if json.loads(j["payload"]).get("lesson_id") == r.json()["id"]]
    assert [j["request_id"] for j in jobs] == [rid]                         # the queued job remembers the request
    lesson = ready_lesson(client, r)
    assert lesson["status"] == "ready"

    trace = admin.get(f"/api/admin/trace/{rid}").json()
    assert {"gateway", "learning", "worker"} <= set(trace["services"])
    started = [s["detail"].get("job_type") for s in trace["steps"] if s["operation"] == "job.start"]
    assert started == ["lesson.ingest", "lesson.index", "lesson.generate"]   # jobs queued by jobs keep the ID
    finished = [s for s in trace["steps"] if s["operation"] == "job.finish"]
    assert all(s["status"] == "ok" and s["latency_ms"] is not None for s in finished)
    assert trace["steps"] == sorted(trace["steps"], key=lambda s: s["t_ms"])
    assert any(s["request_id"] == rid for s in admin.get("/api/admin/requests?limit=200").json())
    assert admin.get("/api/admin/trace/REQ-nothing-here").status_code == 404
    assert client.get(f"/api/admin/trace/{rid}").status_code == 403           # administrators only


def test_model_calls_are_logged_and_counted(monkeypatch, caplog):
    from platform_core.models import ollama
    caplog.set_level(logging.INFO, logger="companion.ops")
    reply = {"message": {"content": "An answer."}, "done_reason": "stop", "prompt_eval_count": 900,
             "prompt_eval_duration": 15e9, "eval_count": 30, "eval_duration": 5e9, "load_duration": 0, "total_duration": 21e9}

    class Fake:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return reply
    monkeypatch.setattr(ollama.httpx, "post", lambda *a, **k: Fake())
    before = metrics.MODEL_TOKENS.labels("gemma-test", "output")._value.get()
    llm = ollama.OllamaLLM("http://127.0.0.1:11435", "gemma-test")
    assert llm.chat([{"role": "user", "content": "hi"}]) == "An answer."
    event = [r for r in caplog.records if getattr(r, "operation", "") == "model.chat"][-1]
    assert (event.model, event.prompt_tokens, event.output_tokens, event.tokens_per_s, event.ttft_s) == ("gemma-test", 900, 30, 6.0, 15.0)
    assert event.latency_ms == 21000.0
    assert metrics.MODEL_TOKENS.labels("gemma-test", "output")._value.get() == before + 30

    def down(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(ollama.httpx, "post", down)
    with pytest.raises(Exception):
        llm.chat([{"role": "user", "content": "hi"}])
    failed = [r for r in caplog.records if getattr(r, "operation", "") == "model.chat"][-1]
    assert failed.status == "error" and "refused" in failed.error


def test_system_metrics_and_monitoring(new_user, admin):
    snap = sysmetrics.snapshot()
    assert {"cpu_percent", "ram_used_mb", "ram_total_mb", "process_mb", "ollama_mb", "gpu", "disk_free_gb",
            "databases_mb", "vector_db_mb", "uploads_mb"} <= set(snap)
    assert {"users", "learning", "chat"} <= set(snap["databases_mb"])
    body = metrics.render()[0].decode()
    for name in ("companion_cpu_percent", "companion_ram_used_bytes", "companion_disk_free_bytes", "companion_database_bytes",
                 "companion_vector_db_bytes", "companion_model_tokens_total", "companion_rag_queries_total"):
        assert name in body, name                                             # exported to Prometheus

    client = new_user("mon")
    lesson = ready_sample(client)
    client.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "What is overfitting?"})
    m = admin.get("/api/admin/monitoring").json()
    assert m["api_requests"]["count"] > 0 and m["api_requests"]["p50_ms"] is not None
    assert m["jobs"]["finished"] >= 3 and {"lesson.ingest", "lesson.index", "lesson.generate"} <= set(m["jobs"]["by_type"])
    assert m["rag_queries"]["count"] >= 1                                     # the chat searched the lecture
    assert set(m) >= {"queue", "llm", "embeddings", "vector_db", "errors", "system"}
    assert client.get("/api/admin/monitoring").status_code == 403
