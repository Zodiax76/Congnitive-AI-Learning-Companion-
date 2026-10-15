"""Turn a source (YouTube URL, audio/video file, PDF, text/subtitle file) into segments.

A segment is {"text": str, "start": seconds | None, "page": int | None, ...}. Every later stage
cites segments by their locator, so a note or chat answer can point back to "[12:30]" in a video
or "[p. 4]" in a PDF. Media segments also carry "end"; PDF segments carry "block" (paragraph on
the page), "bbox" (its position) and "method" ("text" or "ocr").

    validate_file(path, filename) -> (source_type, metadata)   at upload, before anything is queued
    extract_file(path, source_type, progress) -> (segments, details)   in the pipeline worker
    youtube.preview(url) / youtube.ingest(video_id, progress)          the same two steps for YouTube

The work is in youtube.py, media.py and pdfdoc.py.
"""
import re
from pathlib import Path

AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus", ".wma"}
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".wmv"}
TEXT_EXT = {".txt", ".md"}
SUBTITLE_EXT = {".srt", ".vtt"}
PDF_EXT = {".pdf"}
ALLOWED_EXT = AUDIO_EXT | VIDEO_EXT | TEXT_EXT | SUBTITLE_EXT | PDF_EXT

# Meeting recordings in formats only their maker's player can decode (FFmpeg can't read them). Saying how
# to convert one is more use than "unsupported"; static/app.js shows the same advice before uploading.
CONVERT_FIRST = {
    ".wrf": "This is a Webex Recorder recording (.wrf), which only Webex's own player can read. Open it in "
            "Webex Recorder and Player, choose File > Save As > Windows Video File (*.wmv), then upload the .wmv file.",
    ".arf": "This is a Webex network recording (.arf), which only Webex's own player can read. Open it in "
            "Webex Network Recording Player, choose File > Convert Format > MP4, then upload the .mp4 file.",
}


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
    if ext in CONVERT_FIRST:
        raise IngestError(CONVERT_FIRST[ext])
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
            meta["duration"] = segments[-1]["start"]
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
            # Keep a WebVTT voice tag (<v Anna>) at the start of a cue: it names the speaker.
            voice = re.match(r"^<v(?:\.[\w.-]+)?\s+([^>]+)>", line)
            text = re.sub(r"<[^>]+>", "", line)
            buf.append(f"<v {voice.group(1).strip()}>{text}" if voice and not buf else text)
    flush()
    return segments


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def text_segments(text: str) -> list[dict]:
    """Paragraphs; in Markdown, "# Heading" lines become headings that start sections."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text)]
    if not any(_MD_HEADING.match(line) for p in paras for line in p.splitlines()):
        return [{"text": " ".join(p.split()), "start": None, "page": None} for p in paras if p]
    out, section, n = [], None, 0
    for para in paras:
        body = []
        for line in para.splitlines():
            m = _MD_HEADING.match(line.strip())
            if m:
                if body:
                    out.append({"text": " ".join(" ".join(body).split()), "start": None, "page": None,
                                "kind": "paragraph", "section": section})
                    body = []
                n += 1
                section = f"s{n}"
                out.append({"text": m.group(2), "start": None, "page": None, "kind": "heading",
                            "level": len(m.group(1)), "section": section})
            elif line.strip():
                body.append(re.sub(r"^\s*[-*+]\s+", "", line.strip()))
        if body:
            out.append({"text": " ".join(" ".join(body).split()), "start": None, "page": None,
                        "kind": "paragraph", "section": section})
    return out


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
