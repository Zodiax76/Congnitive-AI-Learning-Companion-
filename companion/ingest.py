"""Turn a source (YouTube URL, audio/video file, PDF, text/subtitle file) into segments.

A segment is {"text": str, "start": seconds | None, "page": int | None, ...}. Every later stage
cites segments by their locator, so a note or chat answer can point back to "[12:30]" in a video
or "[p. 4]" in a PDF. Media segments also carry "end"; PDF segments carry "block" (its number on
the page), "bbox" (its position), "method" ("text" or "ocr") and, since Phase 4, "kind" (heading,
paragraph, list, table, figure, caption or reference) and "heading_path" (see docstruct.py).

    validate_file(path, filename) -> (source_type, metadata)   at upload, before anything is queued
    extract_file(path, source_type, progress) -> (segments, details)   in the pipeline worker
    youtube.preview(url) / youtube.ingest(video_id, progress)          the same two steps for YouTube

The work is in youtube.py, media.py and pdfdoc.py.
"""
import re
from pathlib import Path

AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus", ".wma"}
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"}
TEXT_EXT = {".txt", ".md"}
SUBTITLE_EXT = {".srt", ".vtt"}
PDF_EXT = {".pdf"}
ALLOWED_EXT = AUDIO_EXT | VIDEO_EXT | TEXT_EXT | SUBTITLE_EXT | PDF_EXT


class IngestError(Exception):
    """A source could not be turned into text; the message is shown to the user."""


def source_type_for(filename: str) -> str:
    """The type a file claims by its extension; validate_file then checks its contents agree."""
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
    from . import youtube

    return youtube.video_id(url)


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    if b"\x00" in raw[:4096]:
        raise IngestError("this file isn't plain text (it contains binary data)")
    return raw.decode("utf-8", errors="replace")


def validate_file(path: Path, filename: str) -> tuple[str, dict]:
    """Check an upload by its contents. Returns (source_type, metadata) or raises IngestError."""
    claimed = source_type_for(filename)
    ext = Path(filename).suffix.lower()
    if claimed == "pdf":
        from . import pdfdoc

        meta = pdfdoc.validate(path)
    elif claimed in ("audio", "video"):
        from . import media

        meta = media.probe(path)
        claimed = meta["kind"]   # an .mp4 holding only sound is audio; cover art isn't video
    else:
        text = _read_text(path)
        segments = subtitle_segments(text) if ext in SUBTITLE_EXT else text_segments(text)
        if not segments:
            raise IngestError("the file is empty" if not text.strip() else "the subtitle file has no timed captions")
        meta = {"kind": "subtitles" if ext in SUBTITLE_EXT else "text", "characters": len(text),
                "words": len(text.split()), "segments": len(segments), "size_bytes": path.stat().st_size}
        if ext in SUBTITLE_EXT and segments:
            meta["duration"] = segments[-1].get("end") or segments[-1]["start"]
    return claimed, {**meta, "filename": filename, "extension": ext}


def extract_file(path: Path, source_type: str, progress=lambda message: None, meta: dict | None = None) -> tuple[list[dict], dict]:
    """(segments, details) for an uploaded file that validate_file accepted."""
    if source_type == "pdf":
        from . import pdfdoc

        return pdfdoc.extract(path, progress)
    if source_type in ("audio", "video"):
        from . import media

        segments, info = media.transcribe(path, progress, meta if meta and meta.get("audio") else None)
        return segments, {"transcript_source": "whisper", "transcription": info}
    progress("Reading the text")
    text = _read_text(path)
    segments = subtitle_segments(text) if path.suffix.lower() in SUBTITLE_EXT else text_segments(text)
    if not segments:
        raise IngestError("the file is empty")
    return segments, {}


_STAMP = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
_CUE_TIME = re.compile(_STAMP + r"\s*-->\s*(?:" + _STAMP + r")?")


def _seconds(h, m, s, ms) -> float:
    return round(int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000, 3)


_VOICE = re.compile(r"<v(?:\.[^\s>]*)?\s+([^>]+)>")


def subtitle_segments(text: str) -> list[dict]:
    """Timed captions from an .srt or .vtt file, with each cue's start and end to the millisecond.
    A WebVTT voice tag (<v Dr Rao>) names the speaker;
    a cue where the voice changes becomes one segment per voice, all at the cue's start."""
    segments, start, end, buf, voice = [], None, None, [], None

    def flush():
        if start is not None and buf:
            segments.append({"text": " ".join(buf), "start": start, "page": None,
                             **({"end": end} if end is not None and end > start else {}),
                             **({"speaker": voice} if voice else {})})

    for line in text.splitlines():
        line = line.strip()
        cue = _CUE_TIME.search(line)
        if cue:
            flush()
            groups = cue.groups()
            start, buf, voice = _seconds(*groups[:4]), [], None
            end = _seconds(*groups[4:]) if groups[5] is not None else None
        elif line and not line.isdigit() and line != "WEBVTT" and start is not None:
            tagged = _VOICE.search(line)
            if tagged:
                name = " ".join(tagged.group(1).split())
                if buf and name != voice:
                    flush()
                    buf = []
                voice = name
            buf.append(re.sub(r"<[^>]+>", "", line))
    flush()
    return segments


def text_segments(text: str) -> list[dict]:
    paras = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text)]
    return [{"text": p, "start": None, "page": None} for p in paras if p]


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
