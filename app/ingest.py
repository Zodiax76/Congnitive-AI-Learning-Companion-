"""Turn a source (YouTube URL, audio/video file, PDF, text/subtitle file) into segments.

A segment is {"text": str, "start": seconds | None, "page": int | None}. Every
later stage cites segments by their locator, so a note or chat answer can
point back to "[12:30]" in a video or "[p. 4]" in a PDF.
"""
import hashlib
import json
import os
import re
import tempfile
import threading
import urllib.parse
import urllib.request
from pathlib import Path

AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus", ".wma"}
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"}
TEXT_EXT = {".txt", ".md"}
SUBTITLE_EXT = {".srt", ".vtt"}
PDF_EXT = {".pdf"}
ALLOWED_EXT = AUDIO_EXT | VIDEO_EXT | TEXT_EXT | SUBTITLE_EXT | PDF_EXT

YOUTUBE_ID = re.compile(r"(?:v=|youtu\.be/|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})")


class IngestError(Exception):
    """A source could not be turned into text; the message is shown to the user."""


def source_type_for(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in AUDIO_EXT:
        return "audio"
    if ext in VIDEO_EXT:
        return "video"
    if ext in PDF_EXT:
        return "pdf"
    if ext in TEXT_EXT | SUBTITLE_EXT:
        return "text"
    raise IngestError(f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXT))}")


def youtube_id(url: str) -> str:
    url = url.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url):
        return url
    match = YOUTUBE_ID.search(url)
    if not match:
        raise IngestError("That doesn't look like a YouTube video URL.")
    return match.group(1)


def youtube_title(video_id: str) -> str:
    query = urllib.parse.urlencode({"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"})
    try:
        with urllib.request.urlopen(f"https://www.youtube.com/oembed?{query}", timeout=10) as resp:
            return json.load(resp).get("title") or f"YouTube video {video_id}"
    except Exception:
        return f"YouTube video {video_id}"


def youtube_segments(video_id: str) -> list[dict]:
    """Captions first (fast, free); fall back to downloading audio and running Whisper."""
    try:
        return _youtube_captions(video_id)
    except Exception as caption_error:
        try:
            return _youtube_audio_transcribe(video_id)
        except IngestError as audio_error:
            raise IngestError(
                f"No captions available ({type(caption_error).__name__}: {str(caption_error)[:160]}) "
                f"and audio transcription failed ({audio_error})."
            ) from audio_error


def _youtube_captions(video_id: str) -> list[dict]:
    from youtube_transcript_api import NoTranscriptFound, YouTubeTranscriptApi

    api = YouTubeTranscriptApi()
    try:
        fetched = api.fetch(video_id, languages=["en", "en-US", "en-GB", "en-IN"])
    except NoTranscriptFound:
        # Take whatever language exists and ask YouTube to translate it to English.
        transcript = next(iter(api.list(video_id)))
        fetched = transcript.translate("en").fetch() if transcript.is_translatable else transcript.fetch()
    segments = [{"text": s.text.replace("\n", " ").strip(), "start": float(s.start), "page": None}
                for s in fetched.snippets]
    return [s for s in segments if s["text"]]


def _youtube_audio_transcribe(video_id: str) -> list[dict]:
    try:
        import yt_dlp
    except ImportError as exc:
        raise IngestError("yt-dlp is not installed") from exc
    with tempfile.TemporaryDirectory() as tmp:
        opts = {"format": "bestaudio/best", "outtmpl": os.path.join(tmp, "audio.%(ext)s"),
                "quiet": True, "noprogress": True}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([f"https://www.youtube.com/watch?v={video_id}"])
        except Exception as exc:
            raise IngestError(f"could not download audio: {str(exc)[:160]}") from exc
        files = list(Path(tmp).glob("audio.*"))
        if not files:
            raise IngestError("audio download produced no file")
        return transcribe_media(files[0])


_whisper_model = None


_whisper_lock = threading.Lock()
MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
MODEL_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
# ModelScope mirrors Systran's faster-whisper repos; used when huggingface.co is unreachable.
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
            raise IngestError(f"downloaded {name} is corrupt (checksum mismatch); please try again")
        partial.replace(target)
    return folder


def _load_whisper():
    from faster_whisper import WhisperModel

    size = os.environ.get("COMPANION_WHISPER_MODEL", "base")
    local = _local_model(size)
    if local:
        return WhisperModel(str(local), device="cpu", compute_type="int8")
    try:
        return WhisperModel(size, device="cpu", compute_type="int8")  # downloads from Hugging Face
    except Exception as hf_error:
        try:
            folder = download_model_from_modelscope(size)
        except Exception as ms_error:
            raise IngestError(
                f"could not download the Whisper '{size}' model (~150 MB) from Hugging Face or ModelScope. "
                f"Download it on another network into {MODELS_DIR / ('faster-whisper-' + size)} "
                f"(Hugging Face: {str(hf_error)[:100]}; ModelScope: {str(ms_error)[:100]})") from ms_error
        return WhisperModel(str(folder), device="cpu", compute_type="int8")


def transcribe_media(path: Path) -> list[dict]:
    """Local speech-to-text with faster-whisper (decodes audio and video via PyAV)."""
    global _whisper_model
    try:
        import faster_whisper  # noqa: F401
    except ImportError as exc:
        raise IngestError("Audio/video transcription needs faster-whisper: pip install faster-whisper") from exc
    with _whisper_lock:  # two uploads at once must not download/load the model twice
        if _whisper_model is None:
            _whisper_model = _load_whisper()
    try:
        segments, _info = _whisper_model.transcribe(str(path), vad_filter=True)
        out = [{"text": s.text.strip(), "start": float(s.start), "page": None} for s in segments]
    except Exception as exc:
        raise IngestError(f"transcription failed: {str(exc)[:200]}") from exc
    out = [s for s in out if s["text"]]
    if not out:
        raise IngestError("no speech was detected in the file")
    return out


def pdf_segments(path: Path) -> list[dict]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
    except Exception as exc:
        raise IngestError(f"could not open PDF: {str(exc)[:160]}") from exc
    segments = []
    for number, page in enumerate(reader.pages, start=1):
        text = re.sub(r"[ \t]+", " ", page.extract_text() or "")
        for para in re.split(r"\n\s*\n", text):
            para = " ".join(para.split())
            if para:
                segments.append({"text": para, "start": None, "page": number})
    if not segments:
        raise IngestError("the PDF has no extractable text (it may be a scanned image)")
    return segments


_CUE_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->")


def subtitle_segments(text: str) -> list[dict]:
    segments, start, buf = [], None, []

    def flush():
        if start is not None and buf:
            segments.append({"text": " ".join(buf), "start": start, "page": None})

    for line in text.splitlines():
        line = line.strip()
        cue = _CUE_TIME.search(line)
        if cue:
            flush()
            h, m, s, _ms = cue.groups()
            start, buf = int(h or 0) * 3600 + int(m) * 60 + int(s), []
        elif line and not line.isdigit() and line != "WEBVTT" and start is not None:
            buf.append(re.sub(r"<[^>]+>", "", line))
    flush()
    return segments


def text_segments(text: str) -> list[dict]:
    paras = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text)]
    return [{"text": p, "start": None, "page": None} for p in paras if p]


def file_segments(path: Path) -> list[dict]:
    ext = path.suffix.lower()
    if ext in PDF_EXT:
        return pdf_segments(path)
    if ext in AUDIO_EXT | VIDEO_EXT:
        return transcribe_media(path)
    raw = path.read_text(encoding="utf-8", errors="replace")
    segments = subtitle_segments(raw) if ext in SUBTITLE_EXT else text_segments(raw)
    if not segments:
        raise IngestError("the file is empty")
    return segments


def fmt_time(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def locator(segment: dict) -> str:
    if segment.get("start") is not None:
        return f"[{fmt_time(segment['start'])}]"
    if segment.get("page") is not None:
        return f"[p. {segment['page']}]"
    return ""
