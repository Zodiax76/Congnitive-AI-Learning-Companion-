"""Speech-to-text with faster-whisper (Whisper on CTranslate2), running in-process on the CPU.

The model (~150 MB for "base") is loaded once per process. It comes from models/ if present,
otherwise from Hugging Face, otherwise from the ModelScope mirror with SHA-256 verification
(Hugging Face is blocked on some networks).
"""
import hashlib
import json
import threading
import urllib.request
from pathlib import Path

from .. import config, logs, metrics
from .base import ModelError, SpeechToText

MODELS_DIR = config.ROOT / "models"
MODEL_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
MODELSCOPE_FILES = "https://www.modelscope.cn/api/v1/models/Systran/faster-whisper-{size}/repo/files?Revision=master"
MODELSCOPE_FILE = "https://www.modelscope.cn/models/Systran/faster-whisper-{size}/resolve/master/{name}"


def _local_model(size: str) -> Path | None:
    folder = Path(size) if Path(size).is_dir() else MODELS_DIR / f"faster-whisper-{size}"
    return folder if all((folder / name).exists() for name in MODEL_FILES) else None


def download_model_from_modelscope(size: str) -> Path:
    """Fetch a faster-whisper model into models/, verifying each file's published SHA-256."""
    with urllib.request.urlopen(MODELSCOPE_FILES.format(size=size), timeout=30) as resp:
        listing = {f["Path"]: f.get("Sha256") for f in json.load(resp)["Data"]["Files"]}
    folder = MODELS_DIR / f"faster-whisper-{size}"
    folder.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        target = folder / name
        if target.exists():
            continue
        partial = folder / (name + ".part")
        digest = hashlib.sha256()
        with urllib.request.urlopen(MODELSCOPE_FILE.format(size=size, name=name), timeout=60) as resp, \
                open(partial, "wb") as out:
            while block := resp.read(1 << 20):
                digest.update(block)
                out.write(block)
        if listing.get(name) and digest.hexdigest() != listing[name]:
            partial.unlink(missing_ok=True)
            raise ModelError(f"downloaded {name} is corrupt (checksum mismatch); please try again")
        partial.replace(target)
    return folder


class FasterWhisper(SpeechToText):
    def __init__(self, size: str):
        self.size = size
        self.name = f"whisper-{Path(size).name if Path(size).is_dir() else size}"
        self._model = None
        self._lock = threading.Lock()

    @classmethod
    def from_config(cls):
        return cls(config.env("COMPANION_WHISPER_MODEL", "base"))

    def available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self):
        from faster_whisper import WhisperModel

        local = _local_model(self.size)
        if local:
            return WhisperModel(str(local), device="cpu", compute_type="int8")
        try:
            return WhisperModel(self.size, device="cpu", compute_type="int8")  # downloads from Hugging Face
        except Exception as hf_error:
            try:
                folder = download_model_from_modelscope(self.size)
            except Exception as ms_error:
                raise ModelError(
                    f"could not download the Whisper '{self.size}' model (~150 MB) from Hugging Face or ModelScope. "
                    f"Download it on another network into {MODELS_DIR / ('faster-whisper-' + self.size)} "
                    f"(Hugging Face: {str(hf_error)[:100]}; ModelScope: {str(ms_error)[:100]})") from ms_error
            return WhisperModel(str(folder), device="cpu", compute_type="int8")

    def transcribe(self, path: Path, on_progress=None) -> tuple[list[dict], dict]:
        if not self.available():
            raise ModelError("Audio/video transcription needs faster-whisper: pip install faster-whisper")
        with self._lock:  # two jobs at once must not download/load the model twice
            if self._model is None:
                self._model = self._load()
        try:
            with metrics.Timer(metrics.MODEL_SECONDS, kind="speech", model=self.name), \
                    logs.span("model.transcribe", model=self.name) as span:
                segments, info = self._model.transcribe(str(path), vad_filter=True)
                span["audio_s"] = round(info.duration or 0, 1)
                out = []
                for s in segments:  # a generator: transcription happens as we iterate
                    out.append({"text": s.text.strip(), "start": float(s.start), "end": float(s.end), "page": None})
                    if on_progress and info.duration:
                        on_progress(min(1.0, s.end / info.duration))
        except Exception as exc:
            raise ModelError(f"transcription failed: {str(exc)[:200]}") from exc
        out = [s for s in out if s["text"]]
        if not out:
            raise ModelError("no speech was detected in the file")
        return out, {"language": info.language, "language_probability": round(float(info.language_probability), 3),
                     "duration": round(float(info.duration), 2), "model": self.name}
