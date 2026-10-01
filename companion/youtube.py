"""YouTube ingestion: URL → video validation → metadata → caption check → captions, or Whisper.

Three network boundaries, each a small function so tests can replace it:
    _oembed(video_id)        YouTube's public oEmbed endpoint: exists? title, channel, thumbnail
    _ytdlp_info(video_id)    yt-dlp without downloading: duration, description, chapters, live/private
    _caption_tracks(video_id) youtube-transcript-api: the caption tracks and a fetch for each
A network failure at any of them degrades (fewer details, or Whisper instead of captions);
only a definite "this video doesn't exist / is private / is live" rejects the video.
"""
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .ingest import IngestError

ID = re.compile(r"(?:v=|youtu\.be/|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})")
MAX_MINUTES = float(os.environ.get("COMPANION_MEDIA_MAX_MINUTES", "360"))
ENGLISH = ("en", "en-US", "en-GB", "en-IN", "en-CA", "en-AU")


def video_id(url: str) -> str:
    url = url.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url):
        return url
    match = ID.search(url)
    if not match:
        raise IngestError("That doesn't look like a YouTube video URL.")
    return match.group(1)


def watch_url(vid: str) -> str:
    return f"https://www.youtube.com/watch?v={vid}"


# ---------------------------------------------------------------- network boundaries

def _oembed(vid: str) -> dict | None:
    """oEmbed data; None when YouTube can't be reached; IngestError when the video definitely isn't public."""
    query = urllib.parse.urlencode({"url": watch_url(vid), "format": "json"})
    try:
        with urllib.request.urlopen(f"https://www.youtube.com/oembed?{query}", timeout=10) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 404):
            raise IngestError("This YouTube video doesn't exist or has been removed.") from exc
        if exc.code in (401, 403):
            return {"restricted": True}   # private, or embedding disabled: yt-dlp tells which
        return None
    except Exception:
        return None


def _ytdlp_info(vid: str) -> dict | None:
    try:
        import yt_dlp
    except ImportError:
        return None
    # Short timeouts and few retries: yt-dlp's defaults can hang for minutes on a blocked network.
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noprogress": True,
            "socket_timeout": 15, "retries": 1, "extractor_retries": 1}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(watch_url(vid), download=False)
    except Exception as exc:  # yt_dlp.utils.DownloadError carries YouTube's own reason
        text = str(exc)
        for needle, reason in (("Private video", "This YouTube video is private."),
                               ("has been removed", "This YouTube video has been removed."),
                               ("Video unavailable", "This YouTube video is unavailable."),
                               ("members-only", "This YouTube video is for channel members only."),
                               ("Sign in to confirm your age", "This YouTube video is age-restricted and can't be fetched.")):
            if needle in text:
                raise IngestError(reason) from exc
        return None   # network trouble, or YouTube blocking the request: carry on with what we have


def _caption_tracks(vid: str):
    """The video's caption tracks (youtube-transcript-api Transcript objects); [] if it has none,
    None if YouTube couldn't be asked."""
    from youtube_transcript_api import NoTranscriptFound, TranscriptsDisabled, VideoUnavailable, YouTubeTranscriptApi

    try:
        return list(YouTubeTranscriptApi().list(vid))
    except (TranscriptsDisabled, NoTranscriptFound):
        return []
    except VideoUnavailable as exc:
        raise IngestError("This YouTube video is unavailable.") from exc
    except Exception:
        return None


NETWORK_TROUBLE = ("Unable to download", "Connection", "timed out", "getaddrinfo", "Network is unreachable",
                   "Temporary failure in name resolution", "HTTP Error 403", "HTTP Error 429")


def download_error(text: str) -> str:
    """yt-dlp's error text → a sentence for the user."""
    if any(s in text for s in NETWORK_TROUBLE):
        return "could not download the audio because YouTube couldn't be reached or refused the download"
    return f"could not download the audio: {re.sub(r'^(ERROR: )?(\[[^]]+\] )*', '', text.strip())[:160]}"


def _download_audio(vid: str, folder: Path) -> Path:
    try:
        import yt_dlp
    except ImportError as exc:
        raise IngestError("yt-dlp is not installed, so the audio can't be downloaded for transcription") from exc
    opts = {"format": "bestaudio/best", "outtmpl": str(folder / "audio.%(ext)s"), "quiet": True, "noprogress": True,
            "socket_timeout": 30, "retries": 3}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([watch_url(vid)])
    except Exception as exc:
        raise IngestError(download_error(str(exc))) from exc
    files = list(folder.glob("audio.*"))
    if not files:
        raise IngestError("the audio download produced no file")
    return files[0]


# ---------------------------------------------------------------- the stages

def quick_check(vid: str) -> dict:
    """The fast check when a video is added (oEmbed only, a second or so): rejects a video that
    doesn't exist and records what oEmbed knows. The worker's metadata() fills in the rest."""
    oembed = _oembed(vid) or {}
    return {"kind": "youtube", "video_id": vid, "url": watch_url(vid),
            "title": oembed.get("title") or f"YouTube video {vid}",
            "channel": oembed.get("author_name"), "channel_url": oembed.get("author_url"),
            "thumbnail": oembed.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "metadata_source": "oembed" if oembed.get("title") else "none"}


def metadata(vid: str) -> dict:
    """Validate the video and collect what is known about it. Raises IngestError if it can't be used."""
    oembed = _oembed(vid)
    info = _ytdlp_info(vid)
    if oembed and oembed.get("restricted") and info is None:
        raise IngestError("This YouTube video is private or restricted, so it can't be fetched.")
    oembed = {} if not oembed or oembed.get("restricted") else oembed
    info = info or {}
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise IngestError("This is a live or upcoming stream; add it once the broadcast has finished.")
    duration = info.get("duration")
    if duration and duration > MAX_MINUTES * 60:
        raise IngestError(f"The video is {duration / 60:.0f} minutes long; the limit is {MAX_MINUTES:.0f} minutes.")
    upload = info.get("upload_date")  # YYYYMMDD
    return {
        "kind": "youtube", "video_id": vid, "url": watch_url(vid),
        "title": info.get("title") or oembed.get("title") or f"YouTube video {vid}",
        "channel": info.get("channel") or info.get("uploader") or oembed.get("author_name"),
        "channel_url": info.get("channel_url") or oembed.get("author_url"),
        "duration": duration,
        "thumbnail": info.get("thumbnail") or oembed.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        "description": (info.get("description") or "")[:5000] or None,
        "upload_date": f"{upload[:4]}-{upload[4:6]}-{upload[6:]}" if upload and len(upload) == 8 else None,
        "view_count": info.get("view_count"),
        "tags": (info.get("tags") or [])[:20],
        "chapters": [{"title": c.get("title"), "start": c.get("start_time")} for c in info.get("chapters") or []],
        "language": info.get("language"),
        "metadata_source": "yt-dlp" if info else ("oembed" if oembed else "none"),
    }


def _describe(track) -> dict:
    return {"language": track.language, "code": track.language_code, "generated": bool(track.is_generated),
            "translatable": bool(track.is_translatable)}


def choose_track(tracks: list):
    """(track, translate_to_english) — human-made English, then auto-generated English, then a
    human-made track translated to English, then an auto-generated one, then whatever exists."""
    def english(t):
        return t.language_code in ENGLISH or t.language_code.startswith("en")

    ranked = ([t for t in tracks if english(t) and not t.is_generated] + [t for t in tracks if english(t) and t.is_generated]
              + [t for t in tracks if not english(t) and not t.is_generated and t.is_translatable]
              + [t for t in tracks if not english(t) and t.is_generated and t.is_translatable])
    if ranked:
        best = ranked[0]
        return best, not english(best)
    return (tracks[0], False) if tracks else (None, False)


def caption_check(vid: str) -> tuple[list, dict]:
    """(tracks, summary) where summary says whether captions exist and which one would be used."""
    tracks = _caption_tracks(vid)
    if tracks is None:
        return [], {"checked": False, "available": None, "tracks": []}
    best, translate = choose_track(tracks)
    return tracks, {"checked": True, "available": bool(tracks), "tracks": [_describe(t) for t in tracks][:30],
                    "chosen": {**_describe(best), "translated_to": "en" if translate else None} if best else None}


def _fetch(track, translate: bool) -> list[dict]:
    fetched = (track.translate("en") if translate else track).fetch()
    segments = []
    for s in fetched.snippets:
        text = " ".join(s.text.replace("\n", " ").split())
        if text and not re.fullmatch(r"\[[^\]]*\]", text):   # drop "[Music]", "[Applause]"
            segments.append({"text": text, "start": float(s.start), "end": round(float(s.start) + float(s.duration), 3),
                             "page": None})
    return segments


def preview(url: str) -> dict:
    """What the user sees before adding a video: validated metadata and the caption check."""
    vid = video_id(url)
    meta = metadata(vid)
    _tracks, captions = caption_check(vid)
    return {**meta, "captions": captions,
            "transcript_plan": "captions" if captions["available"] else
                               "whisper" if captions["checked"] else "captions if available, otherwise Whisper"}


def ingest(vid: str, progress=lambda message: None, known: dict | None = None) -> tuple[list[dict], dict]:
    """(timestamped segments, metadata including where the transcript came from)."""
    progress("Checking the video and reading its details")
    meta = {**(known or {}), **{k: v for k, v in metadata(vid).items() if v not in (None, [], "")}}
    progress("Checking for captions")
    tracks, captions = caption_check(vid)
    meta["captions"] = captions
    segments, caption_error = [], None
    if tracks:
        best, translate = choose_track(tracks)
        progress(f"Fetching {'auto-generated' if best.is_generated else 'human-made'} {best.language} captions"
                 + (" translated to English" if translate else ""))
        try:
            segments = _fetch(best, translate)
            meta["transcript_source"] = "captions"
        except Exception as exc:
            caption_error = f"{type(exc).__name__}: {str(exc)[:160]}"
    if not segments:
        meta["caption_error"] = caption_error
        progress("No usable captions: downloading the audio to transcribe it locally")
        from . import media

        with tempfile.TemporaryDirectory(prefix="cc-yt-") as tmp:
            try:
                audio = _download_audio(vid, Path(tmp))
                segments, info = media.transcribe(audio, progress)
            except IngestError as exc:
                why = "it has no captions" if captions["available"] is False else \
                      f"its captions couldn't be fetched ({caption_error})" if caption_error else "its captions couldn't be checked"
                raise IngestError(f"This video can't be transcribed: {why}, and {exc}.") from exc
        meta["transcript_source"] = "whisper"
        meta["transcription"] = info
    if not segments:
        raise IngestError("The video's captions are empty.")
    if not meta.get("duration") and segments[-1].get("end"):
        meta["duration"] = round(segments[-1]["end"], 1)
    return segments, meta
