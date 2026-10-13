"""Ollama providers: the project's own local instance (port 11435 by default).

Brief section 12: lecture text must not leave the machine. A host that isn't local (privacy.is_local)
counts as unavailable, so the platform falls back to its offline engine instead of sending anything,
unless COMPANION_ALLOW_REMOTE_AI=1 says a remote host is intended.
"""
import json
import logging
import time

import httpx
import numpy as np

from .. import config, logs, metrics, privacy
from .base import Embedder, LanguageModel, ModelError

SEED = 42           # fixed seed + low temperature: the same input gives the same output
TEMPERATURE = 0.2

_tags_cache: dict[str, tuple[float, dict]] = {}
_capabilities: dict[tuple[str, str], tuple[float, list]] = {}
log = logging.getLogger("companion.models")
_warned: set[str] = set()


def stats(data: dict) -> dict:
    """Model performance from Ollama's own counters (brief section 14): prompt and output tokens, time to
    first token (loading plus reading the prompt), generation speed and total time, in seconds."""
    ns = 1e9
    out_tokens, out_ns = data.get("eval_count") or 0, data.get("eval_duration") or 0
    return {"prompt_tokens": data.get("prompt_eval_count") or 0, "output_tokens": out_tokens,
            "load_s": round((data.get("load_duration") or 0) / ns, 3),
            "prompt_s": round((data.get("prompt_eval_duration") or 0) / ns, 3),
            "ttft_s": round(((data.get("load_duration") or 0) + (data.get("prompt_eval_duration") or 0)) / ns, 3),
            "generation_s": round(out_ns / ns, 3), "total_s": round((data.get("total_duration") or 0) / ns, 3),
            "tokens_per_s": round(out_tokens / (out_ns / ns), 2) if out_ns else None,
            "prompt_tokens_per_s": round((data.get("prompt_eval_count") or 0) / ((data.get("prompt_eval_duration") or 1) / ns), 1)}


def permitted(host: str) -> bool:
    if privacy.is_local(host) or privacy.remote_allowed():
        return True
    if host not in _warned:
        _warned.add(host)
        log.warning("refusing model host %s: not local (set COMPANION_ALLOW_REMOTE_AI=1 if intended)", host)
    return False


def _guard(host: str) -> None:
    if not permitted(host):
        raise ModelError(f"model host {host} is not local; lecture text is not sent off this machine")


def installed(host: str) -> dict[str, str]:
    """{model name: digest} on an Ollama instance, or {} when it isn't running or isn't local. Cached 10 s."""
    if not permitted(host):
        return {}
    cached = _tags_cache.get(host)
    if cached and time.time() - cached[0] < 10:
        return cached[1]
    try:
        r = httpx.get(f"{host}/api/tags", timeout=2)
        r.raise_for_status()
        models = {m["name"]: m.get("digest", "") for m in r.json().get("models", [])}
    except Exception:
        models = {}
    _tags_cache[host] = (time.time(), models)
    return models


class OllamaLLM(LanguageModel):
    provider = "ollama"

    def __init__(self, host: str, name: str):
        self.host, self.name = host, name
        self.last_stats: dict = {}

    @classmethod
    def from_config(cls):
        return cls(config.ollama_host(), config.env("COMPANION_LLM", "gemma3:4b"))

    def available(self) -> bool:
        return self.name in installed(self.host)

    def version(self) -> str:
        return installed(self.host).get(self.name, "")

    def settings(self) -> dict:
        return {"temperature": TEMPERATURE, "seed": SEED}

    def _body(self, messages, schema, max_tokens, stream: bool) -> dict:
        prompt_chars = sum(len(m["content"]) for m in messages)
        num_ctx = 8192
        while num_ctx < prompt_chars / 3 + max_tokens and num_ctx < 32768:
            num_ctx *= 2
        body = {"model": self.name, "messages": messages, "stream": stream, "think": False, "keep_alive": "30m",
                "options": {"temperature": TEMPERATURE, "seed": SEED, "num_ctx": num_ctx, "num_predict": max_tokens}}
        if schema:
            body["format"] = schema  # Ollama constrains decoding to this JSON schema
        return body

    def _record(self, data: dict, schema) -> None:
        self.last_stats = stats(data)
        metrics.MODEL_TOKENS.labels(self.name, "prompt").inc(self.last_stats["prompt_tokens"])
        metrics.MODEL_TOKENS.labels(self.name, "output").inc(self.last_stats["output_tokens"])
        metrics.MODEL_TTFT.labels(self.name).observe(self.last_stats["ttft_s"])
        logs.event("model.chat", "ok", self.last_stats["total_s"] * 1000, model=self.name, **{
            k: self.last_stats[k] for k in ("prompt_tokens", "output_tokens", "ttft_s", "tokens_per_s")}, json_schema=bool(schema))

    def chat_stream(self, messages, *, schema=None, max_tokens=4096, should_stop=lambda: False):
        """Ollama's streaming chat: each piece as it is generated. When should_stop() turns true the connection is
        closed, which makes Ollama stop generating (the learner pressed Stop, or closed the page)."""
        body = self._body(messages, schema, max_tokens, stream=True)
        _guard(self.host)
        produced = False
        try:
            with httpx.stream("POST", f"{self.host}/api/chat", json=body, timeout=httpx.Timeout(1800, connect=5)) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if should_stop():
                        logs.event("model.chat", "cancelled", None, model=self.name)
                        return
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    piece = data.get("message", {}).get("content", "")
                    if piece:
                        produced = True
                        yield piece
                    if data.get("done"):
                        self._record(data, schema)
                        if data.get("done_reason") == "length":
                            raise ModelError("the local model's answer was cut off (num_predict)")
        except httpx.HTTPError as exc:
            metrics.MODEL_ERRORS.labels("llm", self.name).inc()
            logs.event("model.chat", "error", None, str(exc)[:300], model=self.name)
            raise ModelError(f"Ollama request failed: {exc}") from exc
        if not produced:
            raise ModelError("the local model returned no text")

    def chat(self, messages, *, schema=None, max_tokens=4096) -> str:
        body = self._body(messages, schema, max_tokens, stream=False)
        _guard(self.host)
        try:
            with metrics.Timer(metrics.MODEL_SECONDS, kind="llm", model=self.name):
                r = httpx.post(f"{self.host}/api/chat", json=body, timeout=httpx.Timeout(1800, connect=5))
                r.raise_for_status()
        except httpx.HTTPError as exc:
            metrics.MODEL_ERRORS.labels("llm", self.name).inc()
            logs.event("model.chat", "error", None, str(exc)[:300], model=self.name)
            raise ModelError(f"Ollama request failed: {exc}") from exc
        data = r.json()
        self._record(data, schema)
        if data.get("done_reason") == "length":
            raise ModelError("the local model's answer was cut off (num_predict)")
        text = data.get("message", {}).get("content", "").strip()
        if not text:
            raise ModelError("the local model returned no text")
        return text

    def supports_tools(self) -> bool:
        """Ollama lists a model's capabilities ("tools" for tool calling); cached per model for 10 minutes."""
        cached = _capabilities.get((self.host, self.name))
        if cached and time.time() - cached[0] < 600:
            return "tools" in cached[1]
        caps: list = []
        if permitted(self.host):
            try:
                r = httpx.post(f"{self.host}/api/show", json={"model": self.name}, timeout=3)
                r.raise_for_status()
                caps = r.json().get("capabilities") or []
            except Exception:
                caps = []
        _capabilities[(self.host, self.name)] = (time.time(), caps)
        return "tools" in caps

    def chat_tools(self, messages, tools, *, max_tokens=1500) -> dict:
        # think=True: a reasoning model (qwen3) with tools and think=False wrote its reasoning into the answer;
        # with it, the reasoning comes back separately in message.thinking and is left out.
        body = {"model": self.name, "messages": messages, "tools": tools, "stream": False, "think": True,
                "keep_alive": "30m", "options": {"temperature": TEMPERATURE, "seed": SEED, "num_predict": max_tokens}}
        _guard(self.host)
        try:
            r = httpx.post(f"{self.host}/api/chat", json=body, timeout=httpx.Timeout(1800, connect=5))
            r.raise_for_status()
        except httpx.HTTPError as exc:
            metrics.MODEL_ERRORS.labels("llm", self.name).inc()
            raise ModelError(f"Ollama request failed: {exc}") from exc
        data = r.json()
        self.last_stats = stats(data)
        message = data.get("message", {})
        calls = [{"name": c.get("function", {}).get("name", ""), "arguments": c.get("function", {}).get("arguments") or {}}
                 for c in message.get("tool_calls") or []]
        return {"content": (message.get("content") or "").strip(), "tool_calls": calls}


class OllamaEmbedder(Embedder):
    def __init__(self, host: str, name: str):
        self.host, self.name = host, name

    @classmethod
    def from_config(cls):
        return cls(config.ollama_host(), config.env("COMPANION_EMBED_MODEL", "qwen3-embedding:0.6b"))

    def available(self) -> bool:
        return bool(self.name) and self.name in installed(self.host)

    def embed(self, texts: list[str]) -> np.ndarray:
        if not self.name:
            raise ModelError("no embedding model configured")
        _guard(self.host)
        vectors = []
        try:
            with metrics.Timer(metrics.MODEL_SECONDS, kind="embed", model=self.name), \
                    logs.span("model.embed", model=self.name, texts=len(texts)):
                for start in range(0, len(texts), 32):
                    r = httpx.post(f"{self.host}/api/embed", json={"model": self.name, "input": texts[start:start + 32],
                                                                   "keep_alive": "30m"},
                                   timeout=httpx.Timeout(600, connect=5))
                    r.raise_for_status()
                    vectors += r.json()["embeddings"]
        except httpx.HTTPError as exc:
            raise ModelError(f"embedding request failed: {exc}") from exc
        matrix = np.asarray(vectors, dtype=np.float32)
        self.dimensions = matrix.shape[1] if matrix.ndim == 2 else None
        return matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)
