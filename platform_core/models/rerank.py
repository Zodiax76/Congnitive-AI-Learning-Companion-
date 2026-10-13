"""Re-ranking: a second, closer look at the passages retrieval found.

Retrieval scores the question and each passage separately (an embedding each, plus BM25) so it can search a whole
lecture fast. A cross-encoder reads the question and one passage together, which is slower but judges relevance
far better, so it re-orders the top candidates: retrieve 20, re-rank, keep 6.

    CrossEncoderReranker  ms-marco-MiniLM-L-6-v2 (22M parameters, Apache-2.0, trained on MS MARCO), run with ONNX
                          Runtime and the `tokenizers` library, both already installed for OCR and Whisper, so
                          no PyTorch. Files in models/, downloaded once and checked against their SHA-256.
    LexicalReranker       BM25 over the candidates alone: the fallback when the model files aren't there.

COMPANION_RERANKER = cross-encoder (default; falls back to lexical if not installed) | lexical | off.
"""
from __future__ import annotations

import hashlib
import logging
import urllib.request
from pathlib import Path

import numpy as np

from .. import config
from .base import ModelError

log = logging.getLogger("companion.models")
MODELS_DIR = config.ROOT / "models"
NAME = "ms-marco-MiniLM-L-6-v2"
FOLDER = MODELS_DIR / f"rerank-{NAME}"
SOURCE = "https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/resolve/main/{path}"
FILES = {   # path in the repository: (bytes, SHA-256 from the Hugging Face file listing, or None for small text files)
    "onnx/model.onnx": (90_992_115, "c623d0bcb99f4622beb413eaef00cfbe5db20df9f1dd982da4b4f26022881870"),
    "tokenizer.json": (711_396, None),
}
MAX_TOKENS = 512


def installed() -> bool:
    return all((FOLDER / Path(p).name).exists() for p in FILES)


def download() -> Path:
    """Fetch the model into models/, checking each file's size and published SHA-256."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    for path, (size, sha) in FILES.items():
        target = FOLDER / Path(path).name
        if target.exists() and target.stat().st_size == size:
            continue
        partial = target.with_suffix(target.suffix + ".part")
        digest, got = hashlib.sha256(), 0
        with urllib.request.urlopen(SOURCE.format(path=path), timeout=60) as resp, open(partial, "wb") as out:
            while block := resp.read(1 << 20):
                digest.update(block)
                out.write(block)
                got += len(block)
        if got != size or (sha and digest.hexdigest() != sha):
            partial.unlink(missing_ok=True)
            raise ModelError(f"downloaded {path} is corrupt (size or checksum mismatch); please try again")
        partial.replace(target)
    return FOLDER


class CrossEncoderReranker:
    name = f"cross-encoder/{NAME}"

    def __init__(self, folder: Path = FOLDER):
        self.folder, self._session, self._tokenizer = folder, None, None

    def available(self) -> bool:
        return installed()

    def _load(self):
        if self._session is None:
            import onnxruntime
            from tokenizers import Tokenizer

            options = onnxruntime.SessionOptions()
            options.log_severity_level = 3
            self._session = onnxruntime.InferenceSession(str(self.folder / "model.onnx"), options,
                                                         providers=["CPUExecutionProvider"])
            self._inputs = {i.name for i in self._session.get_inputs()}
            tok = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
            tok.enable_truncation(max_length=MAX_TOKENS)
            tok.enable_padding()
            self._tokenizer = tok

    def score(self, question: str, passages: list[str], batch: int = 16) -> list[float]:
        """Relevance of each passage to the question (logits: higher is more relevant)."""
        if not passages:
            return []
        try:
            self._load()
        except Exception as exc:
            raise ModelError(f"the re-ranking model couldn't be loaded: {exc}") from exc
        out: list[float] = []
        for i in range(0, len(passages), batch):
            enc = self._tokenizer.encode_batch([(question, p) for p in passages[i:i + batch]])
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
                    "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64)}
            logits = self._session.run(None, {k: v for k, v in feed.items() if k in self._inputs})[0]
            out += [float(x) for x in np.asarray(logits).reshape(len(enc), -1)[:, 0]]
        return out


class LexicalReranker:
    """BM25 of the question over the candidates alone: words that are rare among these passages count more."""
    name = "lexical (BM25 over the candidates)"

    def available(self) -> bool:
        return True

    def score(self, question: str, passages: list[str], batch: int = 16) -> list[float]:
        from companion import offline

        if not passages:
            return []
        return [float(s) for s in offline.BM25(passages).scores(question)]


_active: dict = {}


def reranker():
    """The configured re-ranker, or None when re-ranking is off."""
    choice = (config.env("COMPANION_RERANKER", "cross-encoder") or "cross-encoder").lower()
    if choice == "off":
        return None
    if choice not in _active:
        model = CrossEncoderReranker()
        _active[choice] = model if choice == "cross-encoder" and model.available() else LexicalReranker()
        if choice == "cross-encoder" and not model.available():
            log.info("re-ranking model not installed (models/rerank-%s); using the lexical re-ranker", NAME)
    return _active[choice]
