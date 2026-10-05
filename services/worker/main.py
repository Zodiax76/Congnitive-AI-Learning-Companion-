"""Pipeline worker: takes jobs from the durable queue and runs them.

    python -m services.worker.main            (one worker; run several to process in parallel)

While a job runs, a heartbeat thread extends its lease, so a long transcription isn't handed to
another worker; if this process dies, the lease expires and another worker retries the job.
Ctrl+C / SIGTERM finishes the current job, then exits.
"""
import logging
import signal
import threading
import time

from platform_core import config, logs, metrics, queue
from services.learning import pipeline, store

log = logging.getLogger("companion.worker")
LEASE = 900
_stop = threading.Event()


def run_job(job: dict) -> str:
    """Run one claimed job to completion. Returns its outcome: succeeded | retrying | dead."""
    handler = pipeline.HANDLERS[job["type"]]
    beat_stop = threading.Event()

    def progress(message: str = ""):
        queue.heartbeat(job["id"], message, LEASE)

    def beat():
        while not beat_stop.wait(LEASE / 3):
            queue.heartbeat(job["id"], "", LEASE)

    pulse = threading.Thread(target=beat, daemon=True)
    pulse.start()
    started = time.time()
    # Brief section 15: the job continues the request that queued it, so one ID covers the whole upload.
    rid = logs.request_id_var.set(job.get("request_id") or f"job-{job['id']}")
    service = logs.service_var.set("worker")
    logs.event("job.start", job_id=job["id"], job_type=job["type"], attempt=job["attempts"],
               waited_s=round(time.time() - job["created_at"], 1))
    try:
        handler(job["payload"], progress)
        queue.complete(job["id"])
        outcome = "succeeded"
    except pipeline.Permanent as exc:
        queue.fail(job["id"], str(exc), retry=False)
        pipeline.on_dead(job, str(exc))
        outcome = "dead"
    except Exception as exc:
        log.exception("job %s (%s) failed on attempt %s", job["id"], job["type"], job["attempts"])
        status = queue.fail(job["id"], f"{type(exc).__name__}: {exc}")
        if status == "dead":
            pipeline.on_dead(job, f"Failed after {job['attempts']} attempts: {exc}")
        outcome = "retrying" if status == "queued" else "dead"
    finally:
        beat_stop.set()
        logs.request_id_var.reset(rid)
        logs.service_var.reset(service)
    metrics.JOBS.labels(job["type"], outcome).inc()
    metrics.JOB_SECONDS.labels(job["type"]).observe(time.time() - started)
    rid = logs.request_id_var.set(job.get("request_id") or f"job-{job['id']}")
    service = logs.service_var.set("worker")
    logs.event("job.finish", "ok" if outcome == "succeeded" else "error", (time.time() - started) * 1000,
               None if outcome == "succeeded" else (job.get("last_error") or outcome), job_id=job["id"], job_type=job["type"],
               outcome=outcome, attempt=job["attempts"])
    logs.request_id_var.reset(rid)
    logs.service_var.reset(service)
    return outcome


def drain(limit: int = 100) -> int:
    """Run every job that is ready now (tests and one-off processing). Returns how many ran."""
    ran = 0
    while ran < limit:
        job = queue.claim(pipeline.JOB_TYPES, lease=LEASE)
        if not job:
            return ran
        run_job(job)
        ran += 1
    return ran


def main() -> None:
    logs.setup("worker")
    store.init()
    queue.init()
    port = int(config.env("COMPANION_WORKER_METRICS_PORT", "8105"))
    try:
        from prometheus_client import start_http_server
        start_http_server(port, addr=config.env("COMPANION_WORKER_METRICS_ADDR", "127.0.0.1"), registry=metrics.REGISTRY)
    except OSError:
        log.warning("metrics port %s busy (another worker?); metrics not exposed by this worker", port)
    for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)):  # SIGBREAK: the launcher on Windows
        if sig is not None:
            signal.signal(sig, lambda *_: _stop.set())
    log.info("worker %s ready for %s", queue.worker_id(), ", ".join(pipeline.JOB_TYPES))
    idle = 0.5
    while not _stop.is_set():
        job = queue.claim(pipeline.JOB_TYPES, lease=LEASE)
        if job:
            run_job(job)
            idle = 0.5
        else:
            _stop.wait(idle)
            idle = min(idle * 2, 5)  # back off while the queue is empty
        stats = queue.stats()["counts"]
        for status, n in stats.items():
            metrics.QUEUE_DEPTH.labels(status).set(n)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
