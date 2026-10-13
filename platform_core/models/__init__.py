"""Model abstraction layer.

The rest of the code asks for capabilities, not products:
    llm()          -> LanguageModel   (chat with optional JSON-schema output)
    embedder()     -> Embedder        (texts -> normalised vectors)
    transcriber()  -> SpeechToText    (audio/video file -> timestamped segments)
    ocr()          -> TextReader      (page image -> text lines with positions)
    reranker()     -> re-ranker       (question + passages -> relevance scores), or None when off
Providers are chosen by configuration (COMPANION_LLM_PROVIDER=ollama, COMPANION_LLM=gemma3:4b, ...),
so swapping a model or a runtime is a settings change. Tests install fakes with use().
"""
from .base import Embedder, LanguageModel, ModelError, SpeechToText, TextReader
from . import ocr as _ocr, ollama, rerank, whisper
from .rerank import reranker

_active: dict[str, object] = {}


def llm() -> LanguageModel:
    if "llm" not in _active:
        _active["llm"] = ollama.OllamaLLM.from_config()
    return _active["llm"]


def embedder() -> Embedder:
    if "embedder" not in _active:
        _active["embedder"] = ollama.OllamaEmbedder.from_config()
    return _active["embedder"]


def transcriber() -> SpeechToText:
    if "transcriber" not in _active:
        _active["transcriber"] = whisper.FasterWhisper.from_config()
    return _active["transcriber"]


def ocr() -> TextReader:
    if "ocr" not in _active:
        _active["ocr"] = _ocr.RapidOCREngine.from_config()
    return _active["ocr"]


def use(kind: str, provider) -> None:
    """Install a provider explicitly (tests, or a deployment wiring its own)."""
    _active[kind] = provider


def reset() -> None:
    _active.clear()


__all__ = ["llm", "embedder", "transcriber", "ocr", "reranker", "use", "reset", "LanguageModel", "Embedder", "SpeechToText",
           "TextReader", "ModelError"]
