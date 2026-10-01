"""Ollama providers: the project's own local instance (port 11435 by default)."""
import time

import httpx
import numpy as np

from .. import config, metrics
from .base import Embedder, LanguageModel, ModelError

SEED = 42           # fixed seed + low temperature: the same input gives the same output
TEMPERATURE = 0.2

_tags_cache: dict[str, tuple[float, dict]] = {}


def installed(host: str) -> dict[str, str]:
    """{model name: digest} on an Ollama instance, or {} when it isn't running. Cached 10 s."""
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

    @classmethod
    def from_config(cls):
        return cls(config.ollama_host(), config.env("COMPANION_LLM", "gemma3:4b"))

    def available(self) -> bool:
        return self.name in installed(self.host)

    def version(self) -> str:
        return installed(self.host).get(self.name, "")

    def settings(self) -> dict:
        return {"temperature": TEMPERATURE, "seed": SEED}

    def chat(self, messages, *, schema=None, max_tokens=4096) -> str:
        prompt_chars = sum(len(m["content"]) for m in messages)
        num_ctx = 8192
        while num_ctx < prompt_chars / 3 + max_tokens and num_ctx < 32768:
            num_ctx *= 2
        body = {"model": self.name, "messages": messages, "stream": False, "think": False, "keep_alive": "30m",
                "options": {"temperature": TEMPERATURE, "seed": SEED, "num_ctx": num_ctx, "num_predict": max_tokens}}
        if schema:
            body["format"] = schema  # Ollama constrains decoding to this JSON schema
        try:
            with metrics.Timer(metrics.MODEL_SECONDS, kind="llm", model=self.name):
                r = httpx.post(f"{self.host}/api/chat", json=body, timeout=httpx.Timeout(1800, connect=5))
                r.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelError(f"Ollama request failed: {exc}") from exc
        data = r.json()
        if data.get("done_reason") == "length":
            raise ModelError("the local model's answer was cut off (num_predict)")
        text = data.get("message", {}).get("content", "").strip()
        if not text:
            raise ModelError("the local model returned no text")
        return text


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
        vectors = []
        try:
            with metrics.Timer(metrics.MODEL_SECONDS, kind="embed", model=self.name):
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
