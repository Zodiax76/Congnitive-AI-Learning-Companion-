"""Builds a service's FastAPI app with the cross-cutting pieces every service needs:
request IDs, access logging, metrics, /health, /ready, /metrics and safe error responses.
"""
import logging
import time
from contextlib import asynccontextmanager
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from . import logs, metrics

log = logging.getLogger("companion.service")

# name -> check() returning (ok, detail). A failing "critical" check makes /ready return 503.
Check = Callable[[], tuple[bool, str]]


def create_app(name: str, title: str, checks: dict[str, tuple[Check, bool]] | None = None,
               on_shutdown: Callable[[], None] | None = None) -> FastAPI:
    logs.setup(name)

    @asynccontextmanager
    async def lifespan(_app):
        yield
        if on_shutdown:
            on_shutdown()

    app = FastAPI(title=title, docs_url="/docs" if name != "gateway" else None, redoc_url=None, lifespan=lifespan)
    app.state.checks = checks or {}
    app.state.started = time.time()

    @app.middleware("http")
    async def observe(request: Request, call_next):
        rid = request.headers.get("x-request-id") or logs.new_request_id()
        token = logs.request_id_var.set(rid)
        service_token = logs.service_var.set(name)
        logs.user_id_var.set(None)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse({"detail": "Internal error", "request_id": rid}, status_code=500)
        finally:
            elapsed = time.perf_counter() - started
            route = getattr(request.scope.get("route"), "path", "unmatched")
            if route not in ("/health", "/metrics"):
                metrics.HTTP_REQUESTS.labels(name, request.method, route, str(status)).inc()
                metrics.HTTP_LATENCY.labels(name, route).observe(elapsed)
                log.log(logging.WARNING if status >= 500 else logging.INFO, "%s %s -> %s in %.0f ms",
                        request.method, request.url.path, status, elapsed * 1000,
                        extra={"http_method": request.method, "path": request.url.path, "status": status,
                               "duration_ms": round(elapsed * 1000, 1), "latency_ms": round(elapsed * 1000, 1),
                               "operation": f"{request.method} {route}", "outcome": "error" if status >= 500 else "ok",
                               "error": "internal error" if status >= 500 else None})
            logs.request_id_var.reset(token)
            logs.service_var.reset(service_token)
        response.headers["X-Request-ID"] = rid
        return response

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok", "service": name, "uptime_s": round(time.time() - app.state.started)}

    @app.get("/ready", include_in_schema=False)
    def ready():
        results, ok = {}, True
        for check_name, (check, critical) in app.state.checks.items():
            try:
                passed, detail = check()
            except Exception as exc:
                passed, detail = False, str(exc)
            results[check_name] = {"ok": passed, "detail": detail, "critical": critical}
            ok = ok and (passed or not critical)
        return JSONResponse({"status": "ready" if ok else "degraded", "service": name, "checks": results},
                            status_code=200 if ok else 503)

    @app.get("/metrics", include_in_schema=False)
    def prometheus():
        body, content_type = metrics.render()
        return Response(body, media_type=content_type)

    return app


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "-"
