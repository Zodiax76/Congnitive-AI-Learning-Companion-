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

    def chat_stream(self, messages: list[dict], *, schema: dict | None = None, max_tokens: int = 4096,
                    should_stop=lambda: False):
        """The reply as it is generated, piece by piece. Stops early when should_stop() turns true. A model that
        can't stream yields its whole reply once."""
        yield self.chat(messages, schema=schema, max_tokens=max_tokens)

    def supports_tools(self) -> bool:
        """Can the model ask for tools while it answers (tool calling)? Most small local models can't."""
        return False

    def chat_tools(self, messages: list[dict], tools: list[dict], *, max_tokens: int = 1500) -> dict:
        """One turn with tools offered: {"content": str, "tool_calls": [{"name": str, "arguments": dict}]}.
        Tool results go back as {"role": "tool", "tool_name": name, "content": json}."""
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

    def transcribe(self, path: Path, on_progress=None) -> tuple[list[dict], dict]:
        """(segments, info). segments: [{"text", "start": seconds, "end": seconds, "page": None}];
        info: {"language", "language_probability", "duration"}. on_progress(fraction 0-1) is called
        as transcription advances."""
        raise NotImplementedError


class TextReader:
    """OCR: an image -> text lines with pixel boxes."""
    name = "unknown"

    def available(self) -> bool:
        raise NotImplementedError

    def read(self, image) -> list[dict]:
        """[{"text", "score": 0-1, "box": [x0, y0, x1, y1] in pixels}]"""
        raise NotImplementedError
