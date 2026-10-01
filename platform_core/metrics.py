"""Prometheus metrics, one registry per process, exposed at /metrics by every service."""
import time

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST

REGISTRY = CollectorRegistry()

HTTP_REQUESTS = Counter("companion_http_requests_total", "HTTP requests handled",
                        ["service", "method", "route", "status"], registry=REGISTRY)
HTTP_LATENCY = Histogram("companion_http_request_seconds", "HTTP request duration",
                         ["service", "route"], registry=REGISTRY,
                         buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15, 60, 300))
JOBS = Counter("companion_jobs_total", "Background jobs finished", ["type", "outcome"], registry=REGISTRY)
JOB_SECONDS = Histogram("companion_job_seconds", "Background job duration", ["type"], registry=REGISTRY,
                        buckets=(1, 5, 15, 60, 180, 600, 1200, 3600))
MODEL_SECONDS = Histogram("companion_model_request_seconds", "Local model request duration", ["kind", "model"],
                          registry=REGISTRY, buckets=(0.1, 0.5, 1, 5, 15, 60, 180, 600))
QUEUE_DEPTH = Gauge("companion_queue_jobs", "Jobs in the queue by status", ["status"], registry=REGISTRY)
WS_CONNECTIONS = Gauge("companion_websocket_connections", "Open WebSocket connections", registry=REGISTRY)
RATE_LIMITED = Counter("companion_rate_limited_total", "Requests refused by the rate limiter", ["bucket"],
                       registry=REGISTRY)


def render() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


class Timer:
    def __init__(self, histogram, **labels):
        self.histogram, self.labels = histogram, labels

    def __enter__(self):
        self.started = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.histogram.labels(**self.labels).observe(time.perf_counter() - self.started)
        return False
