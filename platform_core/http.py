"""Service-to-service HTTP.

Services address each other by name ("users", "learning", "chat", "rag"). Every call carries a
service token and the current request ID. Tests replace the network with in-process apps through
`register_inprocess`, so the whole system can be exercised in one process.
"""
import logging
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx

from . import config, logs, security

log = logging.getLogger("companion.http")

_sync: dict[str, httpx.Client] = {}
_async: dict[str, httpx.AsyncClient] = {}
_inprocess_sync: dict[str, httpx.Client] = {}
_inprocess_async: dict[str, httpx.AsyncBaseTransport] = {}


class ServiceUnavailable(Exception):
    """Another service couldn't be reached; callers decide whether that is fatal."""


def register_inprocess(name: str, sync_client: httpx.Client, async_transport: httpx.AsyncBaseTransport) -> None:
    _inprocess_sync[name] = sync_client
    _inprocess_async[name] = async_transport


def headers(user_token: str | None = None) -> dict:
    caller = logs.service_var.get() or logs.SERVICE["name"]
    h = {"X-Service-Token": security.issue_service_token(caller), "X-Request-ID": logs.request_id_var.get()}
    if user_token:
        h["Authorization"] = f"Bearer {user_token}"
    return h


def _stateless(c):
    """Never remember cookies. These clients are shared by every request in the process: a stored
    cookie (e.g. a session set by the users service at sign-in) would be sent on behalf of every
    other user. Cookies travel only in the headers of the request being forwarded."""
    c.cookies.jar = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
    return c


def client(name: str) -> httpx.Client:
    if name in _inprocess_sync:
        return _inprocess_sync[name]
    if name not in _sync:
        _sync[name] = _stateless(httpx.Client(base_url=config.service_url(name), timeout=httpx.Timeout(60, connect=3)))
    return _sync[name]


def async_client(name: str) -> httpx.AsyncClient:
    if name not in _async:
        if name in _inprocess_async:
            c = httpx.AsyncClient(transport=_inprocess_async[name], base_url=f"http://{name}")
        else:
            c = httpx.AsyncClient(base_url=config.service_url(name), timeout=httpx.Timeout(600, connect=3))
        _async[name] = _stateless(c)
    return _async[name]


def call(name: str, method: str, path: str, *, user_token: str | None = None, json=None, params=None,
         timeout: float | None = None, check: bool = True) -> httpx.Response:
    """Call another service. Raises ServiceUnavailable if it can't be reached, and HTTPStatusError
    on an error status when check=True."""
    try:
        kwargs = {"headers": headers(user_token), "json": json, "params": params}
        if timeout is not None and name not in _inprocess_sync:  # in-process test clients don't time out
            kwargs["timeout"] = timeout
        response = client(name).request(method, path, **kwargs)
    except httpx.TransportError as exc:
        log.warning("service %s unreachable: %s", name, exc)
        raise ServiceUnavailable(f"the {name} service is not reachable") from exc
    if check:
        response.raise_for_status()
    return response


def get_json(name: str, path: str, **kwargs):
    return call(name, "GET", path, **kwargs).json()


def post_json(name: str, path: str, json=None, **kwargs):
    return call(name, "POST", path, json=json, **kwargs).json()


def notify(name: str, path: str, json=None) -> bool:
    """Best-effort call (events, cache invalidation): never raises."""
    try:
        call(name, "POST", path, json=json, timeout=5)
        return True
    except Exception as exc:
        log.warning("notify %s %s failed: %s", name, path, exc)
        return False
