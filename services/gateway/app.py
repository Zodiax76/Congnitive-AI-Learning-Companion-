"""API gateway: the single entry point for browsers.

- serves the web client and adds security headers (CSP, frame and content-type protections);
- routes /api/* to the owning service and streams requests and responses (500 MB uploads,
  ranged video) without buffering them;
- rate-limits by client IP (sign-in attempts much more strictly);
- proxies the /ws WebSocket to the chat service;
- aggregates health, audit trails and logs for administrators.
Services still verify every token themselves; the gateway is not trusted blindly.
"""
import asyncio
import logging
import re
import time

import httpx
from fastapi import Depends, HTTPException, Request, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from platform_core import auth, config, http, logs, metrics, security
from platform_core.models import ollama
from platform_core.service import client_ip, create_app

log = logging.getLogger("companion.gateway")

# First match wins. (pattern, service)
ROUTES = [
    (r"^/api/auth/", "users"), (r"^/api/me$", "users"), (r"^/api/me/export$", "users"), (r"^/api/users/", "users"), (r"^/api/people", "users"),
    (r"^/api/connections", "users"), (r"^/api/requests/", "users"), (r"^/api/admin/users", "users"), (r"^/api/admin/tenants", "users"),
    (r"^/api/lessons/\d+/chat(/stream)?$", "chat"), (r"^/api/groups/\d+/messages$", "chat"), (r"^/api/messages", "chat"),
    (r"^/api/groups/\d+/lessons$", "learning"),
    (r"^/api/groups", "users"),
    (r"^/api/lessons", "learning"), (r"^/api/quiz/", "learning"), (r"^/api/cards/", "learning"),
    (r"^/api/shares/", "learning"), (r"^/api/progress", "learning"), (r"^/api/system/", "learning"),
    (r"^/api/reviews/", "learning"), (r"^/api/graph(/tree)?$", "learning"),
    (r"^/api/dashboard$", "learning"), (r"^/api/study-time$", "learning"),   # brief section 11
    (r"^/api/admin/queue", "learning"),
]
COMPILED = [(re.compile(p), s) for p, s in ROUTES]
# Phase 1 paths a browser tab with an old cached page may still call.
LEGACY = {"/api/login": "/api/auth/login", "/api/register": "/api/auth/register", "/api/logout": "/api/auth/logout"}
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
              "transfer-encoding", "upgrade", "host", "content-length"}
# Headers only the platform itself may set: a client's copies are dropped before forwarding.
CLIENT_MAY_NOT_SET = {"x-gateway-token", "x-service-token", "x-forwarded-for", "x-forwarded-proto"}
SERVICES = ["users", "learning", "chat", "rag"]

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://*.ytimg.com; "
       "media-src 'self' blob:; frame-src 'self' https://www.youtube.com https://www.youtube-nocookie.com; "
       "connect-src 'self' ws: wss:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")


def route_for(path: str) -> str | None:
    return next((service for pattern, service in COMPILED if pattern.search(path)), None)


# ---------------------------------------------------------------- rate limiting

class TokenBucket:
    """`rate` requests per `per` seconds with bursts up to `rate`, per key."""

    def __init__(self, rate: int, per: float):
        self.rate, self.per, self.buckets = rate, per, {}

    def allow(self, key: str) -> tuple[bool, float]:
        now = time.monotonic()
        tokens, last = self.buckets.get(key, (self.rate, now))
        tokens = min(self.rate, tokens + (now - last) * self.rate / self.per)
        if tokens < 1:
            self.buckets[key] = (tokens, now)
            return False, (1 - tokens) * self.per / self.rate
        self.buckets[key] = (tokens - 1, now)
        if len(self.buckets) > 10_000:  # forget idle clients
            self.buckets = {k: v for k, v in self.buckets.items() if now - v[1] < self.per}
        return True, 0.0


LIMITS = {
    "auth": TokenBucket(int(config.env("COMPANION_RATE_AUTH", "10")), 60),        # sign-in/up attempts per minute
    "upload": TokenBucket(int(config.env("COMPANION_RATE_UPLOAD", "20")), 3600),  # new lessons per hour
    "api": TokenBucket(int(config.env("COMPANION_RATE_API", "600")), 60),         # everything else per minute
}


def bucket_for(request: Request) -> str:
    path = request.url.path
    if path.startswith("/api/auth/login") or path.startswith("/api/auth/register"):
        return "auth"
    if request.method == "POST" and re.match(r"^/api/lessons/(upload|youtube|sample)$", path):
        return "upload"
    return "api"


app = create_app("gateway", "Cognitive Companion — API gateway")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        name = bucket_for(request)
        allowed, wait = LIMITS[name].allow(f"{name}:{client_ip(request)}")
        if not allowed:
            metrics.RATE_LIMITED.labels(name).inc()
            return JSONResponse({"detail": "Too many requests — please wait a moment"}, status_code=429,
                                headers={"Retry-After": str(max(1, round(wait)))})
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        # Revalidate the web client on every load (cheap 304s via ETag) so an upgrade is never
        # masked by a stale cached script calling endpoints that have moved.
        response.headers["Cache-Control"] = "no-cache"
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if config.tls_enabled():
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


# ---------------------------------------------------------------- administration (aggregated)

def _get(service: str, path: str, timeout: float = 5):
    try:
        response = http.call(service, "GET", path, timeout=timeout, check=False)
        return response.status_code, (response.json() if "json" in response.headers.get("content-type", "") else {})
    except http.ServiceUnavailable as exc:
        return 0, {"detail": str(exc)}


@app.get("/api/admin/status")
def admin_status(user: auth.User = Depends(auth.require("admin:system"))):
    services = {}
    for name in SERVICES:
        code, body = _get(name, "/ready")
        services[name] = {"up": code in (200, 503), "ready": code == 200, "checks": body.get("checks", {}),
                          "url": config.service_url(name)}
    services["gateway"] = {"up": True, "ready": True, "checks": {}, "url": config.service_url("gateway")}
    models = ollama.installed(config.ollama_host())
    stats = {name: _get(name, "/internal/stats")[1] for name in SERVICES}
    learning = stats.get("learning", {})
    return {"services": services, "ollama": {"host": config.ollama_host(), "running": bool(models), "models": sorted(models)},
            "queue": learning.get("queue", {}), "running_jobs": learning.get("running_jobs", []),
            "stats": stats, "tls": config.tls_enabled()}


@app.get("/api/admin/audit")
def admin_audit(limit: int = 100, action: str | None = None, user: auth.User = Depends(auth.require("admin:audit"))):
    entries, integrity = [], {}
    for name in ("users", "learning", "chat"):
        code, body = _get(name, f"/internal/audit?limit={min(limit, 500)}" + (f"&action={action}" if action else ""))
        if code == 200:
            entries += body
        integrity[name] = _get(name, "/internal/audit/verify")[1]
    entries.sort(key=lambda e: e["ts"], reverse=True)
    return {"entries": entries[:limit], "integrity": integrity}


@app.get("/api/admin/logs")
def admin_logs(service: str | None = None, request_id: str | None = None, level: str | None = None, limit: int = 200,
               user: auth.User = Depends(auth.require("admin:system"))):
    return logs.read_logs(service=service, request_id=request_id, level=level, limit=min(limit, 1000))


# ---------------------------------------------------------------- observability (brief section 15)

def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q * len(values)))], 1)


@app.get("/api/admin/trace/{request_id}")
def admin_trace(request_id: str, user: auth.User = Depends(auth.require("admin:system"))):
    """One request's path through the platform: every log line with its ID, from every service, in order,
    with the operations (HTTP calls, jobs, model calls, vector searches) and their latencies."""
    entries = logs.trace(request_id)
    if not entries:
        raise HTTPException(404, "No log lines with that request ID (logs rotate at 5 MB per service)")
    t0 = entries[0]["ts"]
    steps = []
    for e in entries:
        latency = e.get("latency_ms") if e.get("latency_ms") is not None else e.get("duration_ms")
        steps.append({"t_ms": round((e["ts"] - t0) * 1000, 1), "service": e.get("service"), "level": e.get("level"),
                      "operation": e.get("operation") or e.get("msg", "")[:80],
                      "status": e["status"] if isinstance(e.get("status"), str) else e.get("outcome"),   # ok | error
                      "http_status": e["status"] if isinstance(e.get("status"), int) else None,
                      "latency_ms": latency, "error": e.get("error"), "user_id": e.get("user_id"),
                      "detail": {k: v for k, v in e.items() if k in ("model", "prompt_tokens", "output_tokens", "ttft_s", "tokens_per_s",
                                                                       "job_type", "job_id", "outcome", "mode", "hits", "passages",
                                                                       "texts", "audio_s", "path")}})
    services = sorted({s["service"] for s in steps if s["service"]})
    return {"request_id": request_id, "started": t0, "duration_ms": round((entries[-1]["ts"] - t0) * 1000, 1),
            "services": services, "steps": steps}


@app.get("/api/admin/requests")
def admin_requests(limit: int = 30, user: auth.User = Depends(auth.require("admin:system"))):
    return logs.recent_requests(min(limit, 200))


@app.get("/api/admin/monitoring")
def admin_monitoring(minutes: int = 60, user: auth.User = Depends(auth.require("admin:system"))):
    """The brief's monitored items over the last hour, from every service's structured logs (each process
    has its own Prometheus registry; the logs see them all), plus the machine right now."""
    from platform_core import sysmetrics

    since = time.time() - minutes * 60
    entries = [e for e in logs.read_logs(limit=20000) if e.get("ts", 0) >= since]
    reqs = [e for e in entries if e.get("service") == "gateway" and e.get("path") and e.get("duration_ms") is not None]
    ops = lambda name: [e for e in entries if e.get("operation") == name]  # noqa: E731
    chats, jobs = ops("model.chat"), ops("job.finish")
    ok_chats = [c for c in chats if c.get("status") == "ok"]
    learning = _get("learning", "/internal/stats")[1]
    return {
        "window_minutes": minutes,
        "api_requests": {"count": len(reqs), "errors_5xx": sum(1 for e in reqs if (e.get("status") or 0) >= 500),
                         "refused_4xx": sum(1 for e in reqs if 400 <= (e.get("status") or 0) < 500),
                         "p50_ms": _pct([e["duration_ms"] for e in reqs], 0.5), "p95_ms": _pct([e["duration_ms"] for e in reqs], 0.95)},
        "jobs": {"finished": len(jobs), "failed": sum(1 for j in jobs if j.get("status") != "ok"),
                 "by_type": {t: sum(1 for j in jobs if j.get("job_type") == t) for t in sorted({j.get("job_type") for j in jobs} - {None})},
                 "p50_s": _pct([j["latency_ms"] / 1000 for j in jobs if j.get("latency_ms")], 0.5)},
        "queue": learning.get("queue", {}),
        "rag_queries": {"count": len(ops("rag.search")), "p50_ms": _pct([e["latency_ms"] for e in ops("rag.search") if e.get("latency_ms")], 0.5)},
        "llm": {"requests": len(chats), "errors": len(chats) - len(ok_chats),
                "p50_s": _pct([c["latency_ms"] / 1000 for c in ok_chats if c.get("latency_ms")], 0.5),
                "p95_s": _pct([c["latency_ms"] / 1000 for c in ok_chats if c.get("latency_ms")], 0.95),
                "tokens_per_s": _pct([c["tokens_per_s"] for c in ok_chats if c.get("tokens_per_s")], 0.5),
                "ttft_p50_s": _pct([c["ttft_s"] for c in ok_chats if c.get("ttft_s") is not None], 0.5),
                "output_tokens": sum(c.get("output_tokens") or 0 for c in ok_chats)},
        "embeddings": {"requests": len(ops("model.embed")),
                       "p50_ms": _pct([e["latency_ms"] for e in ops("model.embed") if e.get("latency_ms")], 0.5)},
        "vector_db": {"upserts": len(ops("vector.upsert")), "searches": len(ops("rag.search")),
                      "passages": _get("rag", "/internal/stats")[1].get("passages")},
        "errors": [{"ts": e["ts"], "service": e.get("service"), "msg": e.get("msg", "")[:200], "request_id": e.get("request_id")}
                   for e in entries if e.get("level") in ("WARNING", "ERROR")][:20],
        "system": sysmetrics.snapshot(),
    }


# ---------------------------------------------------------------- WebSocket proxy

@app.websocket("/ws")
async def websocket_proxy(ws: WebSocket):
    import websockets

    token = ws.cookies.get("cc_access")
    if not token:
        await ws.close(code=4401)
        return
    upstream_url = config.service_url("chat").replace("http", "ws", 1) + "/ws"
    try:
        upstream = await websockets.connect(upstream_url, additional_headers={"Authorization": f"Bearer {token}"},
                                            open_timeout=5)
    except Exception as exc:
        log.warning("chat WebSocket unavailable: %s", exc)
        await ws.close(code=1013)
        return
    await ws.accept()

    async def client_to_upstream():
        try:
            while True:
                await upstream.send(await ws.receive_text())
        except Exception:
            pass

    async def upstream_to_client():
        try:
            async for message in upstream:
                await ws.send_text(message if isinstance(message, str) else message.decode())
        except Exception:
            pass

    tasks = [asyncio.create_task(client_to_upstream()), asyncio.create_task(upstream_to_client())]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in tasks:
        t.cancel()
    await upstream.close()
    try:
        await ws.close()
    except Exception:
        pass


# ---------------------------------------------------------------- HTTP proxy

@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
async def proxy(path: str, request: Request):
    upstream_path = LEGACY.get(request.url.path, request.url.path)
    service = route_for(upstream_path)
    if not service:
        raise HTTPException(404, "Unknown API path")
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP | CLIENT_MAY_NOT_SET}
    headers["x-request-id"] = logs.request_id_var.get()
    headers["x-forwarded-for"] = client_ip(request)
    headers["x-gateway-token"] = security.issue_service_token("gateway")   # vouches for the client IP above
    headers["x-forwarded-proto"] = request.url.scheme
    upstream = http.async_client(service)
    target = httpx.URL(path=upstream_path, query=request.url.query.encode())
    try:
        req = upstream.build_request(request.method, target, headers=headers, content=request.stream())
        response = await upstream.send(req, stream=True)
    except httpx.TransportError as exc:
        log.warning("%s service unreachable: %s", service, exc)
        return JSONResponse({"detail": f"The {service} service is unavailable — try again shortly"}, status_code=503)
    return _streamed(response)


WEB_DOWN = """<!doctype html><meta charset="utf-8"><title>Cognitive Companion</title>
<body style="font:16px system-ui;max-width:36rem;margin:4rem auto;padding:0 1rem">
<h1>The new interface isn't running</h1>
<p>It needs Node.js and a build (<code>cd web</code>, <code>npm install</code>, <code>npm run build</code>).
Everything works in the <a href="/">classic interface</a> meanwhile.</p></body>"""


@app.api_route("/app", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/app/{path:path}", methods=["GET", "HEAD", "POST"], include_in_schema=False)
async def web_app(request: Request, path: str = ""):
    """The Next.js front end (web/), on its own process, behind this gateway so the browser sees one origin: the
    session cookies and /api work unchanged. Its pages carry their own nonce-based CSP, which the security
    middleware keeps (it only sets headers that are missing)."""
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP | CLIENT_MAY_NOT_SET}
    headers["x-forwarded-for"] = client_ip(request)
    headers["x-forwarded-proto"] = request.url.scheme
    upstream = http.async_client("web")
    target = httpx.URL(path=request.url.path, query=request.url.query.encode())
    try:
        response = await upstream.send(upstream.build_request(request.method, target, headers=headers,
                                                              content=request.stream()), stream=True)
    except httpx.TransportError:
        return HTMLResponse(WEB_DOWN, status_code=503)
    return _streamed(response)


def _streamed(response: httpx.Response) -> StreamingResponse:
    """An upstream response passed through chunk by chunk (so SSE streams), headers and all."""
    out_headers = [(k, v) for k, v in response.headers.multi_items() if k.lower() not in HOP_BY_HOP]

    async def body():
        try:
            async for chunk in response.aiter_raw():
                yield chunk
        finally:
            await response.aclose()

    streaming = StreamingResponse(body(), status_code=response.status_code)
    streaming.raw_headers = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in out_headers]
    if "content-length" in response.headers:
        streaming.raw_headers.append((b"content-length", response.headers["content-length"].encode()))
    return streaming


# ---------------------------------------------------------------- web client

app.mount("/", StaticFiles(directory=config.ROOT / "static", html=True), name="static")
