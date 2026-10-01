"""Interfaces every model provider implements."""
from pathlib import Path

import numpy as np


class ModelError(Exception):
    """A model call failed; callers fall back rather than fail the user's request."""


class LanguageModel:
    name = "unknown"
    provider = "unknown"

    def available(self) -> bool:
        raise NotImplementedError

    def version(self) -> str:
        """An exact identifier of the model weights (e.g. a digest), for provenance."""
        return ""

    def settings(self) -> dict:
        return {}

    def chat(self, messages: list[dict], *, schema: dict | None = None, max_tokens: int = 4096) -> str:
        """messages: [{"role": "system"|"user"|"assistant", "content": str}]. With a schema the
        reply is JSON text valid against it."""
        raise NotImplementedError


class Embedder:
    name = "unknown"
    dimensions: int | None = None

    def available(self) -> bool:
        raise NotImplementedError

    def embed(self, texts: list[str]) -> np.ndarray:
        """One L2-normalised float32 row per text."""
        raise NotImplementedError


class SpeechToText:
    name = "unknown"

    def available(self) -> bool:
        raise NotImplementedError

    def transcribe(self, path: Path) -> list[dict]:
        """[{"text": str, "start": seconds, "page": None}]"""
        raise NotImplementedError
