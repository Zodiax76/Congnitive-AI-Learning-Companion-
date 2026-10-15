"""Audio/video ingestion: validate → metadata → extract audio → Whisper → timestamped transcript.

Validation reads the file's actual streams (PyAV/FFmpeg), so a renamed document, a video
without a soundtrack or a truncated upload is rejected with a reason before any work is queued.
"""
import os
import tempfile
import wave
from pathlib import Path

from .ingest import CONVERT_FIRST, IngestError

MAX_MINUTES = float(os.environ.get("COMPANION_MEDIA_MAX_MINUTES", "360"))
SAMPLE_RATE = 16_000  # what Whisper works at; converting once up front avoids doing it per model call


def _rate(value) -> float | None:
    try:
        return round(float(value), 3) if value else None
    except (TypeError, ZeroDivisionError):
        return None


def probe(path: Path) -> dict:
    """Validate a media file by its contents and describe it."""
    import av

    try:
        container = av.open(str(path))
    except Exception as exc:  # av.error.InvalidDataError and friends
        with open(path, "rb") as f:
            if f.read(4) == b"WOTF":   # a Webex .wrf recording under another name
                raise IngestError(CONVERT_FIRST[".wrf"]) from exc
        raise IngestError("this file is not a playable audio or video file (it could not be decoded)") from exc
    with container:
        audio = next(iter(container.streams.audio), None)
        # Cover art in an MP3/M4A shows up as a one-frame video stream; it isn't a video.
        video = next((s for s in container.streams.video if not (s.disposition & av.stream.Disposition.attached_pic)), None)
        if audio is None:
            raise IngestError("this file has no audio track, so there is no speech to transcribe")
        duration = container.duration / av.time_base if container.duration else None
        if duration is None and audio.duration and audio.time_base:
            duration = float(audio.duration * audio.time_base)
        if duration is not None and duration > MAX_MINUTES * 60:
            raise IngestError(f"the recording is {duration / 60:.0f} minutes long; the limit is {MAX_MINUTES:.0f} minutes")
        ctx = audio.codec_context
        meta = {
            "kind": "video" if video else "audio",
            "container": container.format.name,
            "container_long": container.format.long_name,
            "duration": round(duration, 2) if duration else None,
            "size_bytes": path.stat().st_size,
            "bit_rate": container.bit_rate or None,
            "audio": {"codec": ctx.name, "sample_rate": ctx.sample_rate, "channels": ctx.channels,
                      "language": audio.metadata.get("language") if audio.metadata.get("language") != "und" else None},
            "tags": {k: v for k, v in container.metadata.items()
                     if k.lower() in ("title", "artist", "album", "date", "comment", "description", "author", "creation_time")},
        }
        if video:
            vctx = video.codec_context
            meta["video"] = {"codec": vctx.name, "width": vctx.width, "height": vctx.height,
                             "fps": _rate(video.average_rate)}
    return meta


def extract_audio(path: Path, dest: Path, duration: float | None = None, on_progress=None) -> float:
    """Decode the first audio track to 16 kHz mono 16-bit WAV. Returns the seconds of audio written."""
    import av

    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    samples, last = 0, -1.0
    try:
        with av.open(str(path)) as container, wave.open(str(dest), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(SAMPLE_RATE)
            stream = container.streams.audio[0]
            for frame in container.decode(stream):
                for converted in resampler.resample(frame):
                    out.writeframes(converted.to_ndarray().tobytes())
                    samples += converted.samples
                if on_progress and duration:
                    done = min(1.0, samples / SAMPLE_RATE / duration)
                    if done - last >= 0.05:
                        on_progress(done)
                        last = done
            for converted in resampler.resample(None):  # flush what the resampler buffered
                out.writeframes(converted.to_ndarray().tobytes())
                samples += converted.samples
    except Exception as exc:
        raise IngestError(f"the audio track could not be decoded: {str(exc)[:160]}") from exc
    if samples == 0:
        raise IngestError("the audio track is empty")
    return samples / SAMPLE_RATE


def transcribe(path: Path, progress=lambda message: None, meta: dict | None = None) -> tuple[list[dict], dict]:
    """(segments with start/end seconds, transcription details) for an audio or video file."""
    from platform_core import models

    meta = meta or probe(path)
    with tempfile.TemporaryDirectory(prefix="cc-audio-") as tmp:
        wav = Path(tmp) / "audio.wav"
        progress("Extracting the audio track")
        seconds = extract_audio(path, wav, meta.get("duration"),
                                lambda f: progress(f"Extracting the audio track ({f:.0%})"))
        engine = models.transcriber()
        progress(f"Transcribing speech locally with Whisper ({engine.name})")
        try:
            segments, info = engine.transcribe(wav, on_progress=lambda f: progress(f"Transcribing speech locally ({f:.0%})"))
        except models.ModelError as exc:
            raise IngestError(str(exc)) from exc
    return segments, {**info, "audio_seconds": round(seconds, 2), "engine": engine.name}
