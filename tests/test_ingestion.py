"""Phase 3: multi-source ingestion — YouTube, local audio/video and PDF, each validated by content
and kept with its source locations (timestamps, pages, paragraphs and their positions).

Media files are generated with PyAV and PDFs with fpdf2/Pillow, so nothing is downloaded. Whisper
is replaced by a fake that checks it was given 16 kHz mono audio; OCR is the real local engine.
"""
import io
import wave
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest
from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter

from companion import ingest, media, offline, pdfdoc, youtube
from conftest import FakeTrack, ready_lesson
from platform_core import db, models
from services.learning import store as learning_store
from services.rag.app import chunks_for


# ---------------------------------------------------------------- generated sources

def _tone(seconds: float, rate: int) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return (np.sin(2 * np.pi * 440 * t) * 0.3 * 32767).astype(np.int16)


def make_media(path: Path, video=True, audio=True, vcodec="libx264", acodec="aac", seconds=2.0, abit_rate=None) -> Path:
    with av.open(str(path), "w") as out:
        vs = out.add_stream(vcodec, rate=10) if video else None
        if vs:
            vs.width, vs.height, vs.pix_fmt = 64, 48, "yuv420p"
        aus = out.add_stream(acodec, rate=44100) if audio else None
        if aus:
            aus.layout = "stereo"
            if abit_rate:   # some encoders, wmav2 among them, won't open without one
                aus.bit_rate = abit_rate
        if vs:
            for i in range(int(seconds * 10)):
                frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), i * 10 % 255, dtype=np.uint8), format="rgb24")
                out.mux(vs.encode(frame))
            out.mux(vs.encode())
        if aus:
            pcm = _tone(seconds, 44100)
            stereo = np.stack([pcm, pcm]).reshape(1, -1, order="F")
            for i in range(0, pcm.size, 1024):
                frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(stereo[:, i * 2:(i + 1024) * 2]), format="s16", layout="stereo")
                frame.sample_rate, frame.pts, frame.time_base = 44100, i, Fraction(1, 44100)
                out.mux(aus.encode(frame))
            out.mux(aus.encode())
    return path


def make_wav(path: Path, seconds=3.0, rate=22050) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(_tone(seconds, rate).tobytes())
    return path


def text_pdf(pages: list[list[str]], title="Thermodynamics notes", author="Dr. Rao") -> bytes:
    pdf = FPDF()
    pdf.set_title(title)
    pdf.set_author(author)
    pdf.set_font("Helvetica", size=12)
    for paragraphs in pages:
        pdf.add_page()
        for para in paragraphs:
            pdf.multi_cell(0, 6, para)
            pdf.ln(8)
    return bytes(pdf.output())


def _font(size):
    for name in ("arial.ttf", "DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/Library/Fonts/Arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def scanned_pdf(lines: list[str]) -> bytes:
    """An image-only page, as a scanner makes it: no text layer at all."""
    img = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(img)
    y = 150
    for line in lines:
        if line:
            draw.text((120, y), line, fill="black", font=_font(40))
        y += 70
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=150)
    return buf.getvalue()


NOTES = [["Entropy is a measure of disorder. It always increases in an isolated system according to the second law.",
          "Enthalpy is the total heat content of a system at constant pressure."],
         ["Gibbs free energy combines enthalpy and entropy. A negative change means the reaction is spontaneous."]]
SCAN = ["Chapter 3: Heat engines", "", "A heat engine converts heat into work.", "Its efficiency is limited by the Carnot cycle."]


class FakeWhisper(models.SpeechToText):
    """Stands in for faster-whisper; records the audio format it was handed."""
    name = "fake-whisper"

    def __init__(self):
        self.formats = []

    def available(self):
        return True

    def transcribe(self, path, on_progress=None):
        with wave.open(str(path)) as w:
            self.formats.append((w.getnchannels(), w.getframerate(), w.getsampwidth()))
            seconds = w.getnframes() / w.getframerate()
        for f in (0.5, 1.0):
            if on_progress:
                on_progress(f)
        return ([{"text": "Photosynthesis turns light energy into chemical energy.", "start": 0.0, "end": seconds / 2, "page": None},
                 {"text": "Chlorophyll is the pigment that absorbs the light.", "start": seconds / 2, "end": seconds, "page": None}],
                {"language": "en", "language_probability": 0.98, "duration": seconds, "model": self.name})


@pytest.fixture
def whisper():
    fake = FakeWhisper()
    models.use("transcriber", fake)
    yield fake
    models.reset()


@pytest.fixture
def statuses(monkeypatch):
    """Every status detail the pipeline shows on a lesson, in order."""
    seen = []
    real = learning_store.set_status

    def spy(lesson_id, status, detail=""):
        seen.append((status, detail))
        real(lesson_id, status, detail)

    monkeypatch.setattr(learning_store, "set_status", spy)
    return seen


def upload(client, name, data, title=""):
    return client.post("/api/lessons/upload", files={"file": (name, data, "application/octet-stream")}, data={"title": title})


# ---------------------------------------------------------------- 3.2 local audio / video

def test_media_is_validated_by_its_contents(tmp_path):
    mp4 = media.probe(make_media(tmp_path / "talk.mp4"))
    assert mp4["kind"] == "video" and mp4["video"] == {"codec": "h264", "width": 64, "height": 48, "fps": 10.0}
    assert mp4["audio"]["codec"] == "aac" and mp4["audio"]["channels"] == 2 and mp4["audio"]["sample_rate"] == 44100
    assert abs(mp4["duration"] - 2.0) < 0.1
    mkv = media.probe(make_media(tmp_path / "talk.mkv", vcodec="mpeg4"))
    assert mkv["kind"] == "video" and mkv["container"].startswith("matroska")
    mp3 = media.probe(make_media(tmp_path / "song.mp3", video=False, acodec="libmp3lame"))
    assert mp3["kind"] == "audio" and "video" not in mp3
    assert media.probe(make_media(tmp_path / "voice.mp4", video=False))["kind"] == "audio"   # an .mp4 of sound only
    assert media.probe(make_wav(tmp_path / "lecture.wav"))["audio"]["codec"] == "pcm_s16le"

    with pytest.raises(ingest.IngestError, match="no audio track"):
        media.probe(make_media(tmp_path / "silent.mp4", audio=False))
    (tmp_path / "virus.mp4").write_bytes(b"MZ\x90\x00" + bytes(5000))
    with pytest.raises(ingest.IngestError, match="not a playable"):
        media.probe(tmp_path / "virus.mp4")


def test_audio_is_extracted_to_16khz_mono(tmp_path):
    out = tmp_path / "out.wav"
    progress = []
    seconds = media.extract_audio(make_media(tmp_path / "talk.mkv", vcodec="mpeg4", seconds=3), out, 3.0, progress.append)
    with wave.open(str(out)) as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (1, 16000, 2)
        assert abs(w.getnframes() / 16000 - 3.0) < 0.1
    assert abs(seconds - 3.0) < 0.1 and progress[-1] > 0.9


def test_video_upload_keeps_metadata_and_timestamps(new_user, whisper, statuses, tmp_path):
    client = new_user()
    data = make_media(tmp_path / "Plant_Biology.mp4").read_bytes()
    lesson = ready_lesson(client, upload(client, "Plant_Biology.mp4", data))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert lesson["source_type"] == "video" and lesson["title"] == "Plant Biology"
    meta = lesson["source_meta"]
    assert meta["video"]["codec"] == "h264" and meta["audio"]["codec"] == "aac" and meta["filename"] == "Plant_Biology.mp4"
    assert meta["transcript_source"] == "whisper" and meta["transcription"]["language"] == "en"
    assert whisper.formats == [(1, 16000, 2)]                       # Whisper got the extracted audio, not the MP4
    assert [(s["start"], s["end"]) for s in lesson["segments"]] == [(0.0, pytest.approx(1.0, abs=0.05)),
                                                                    (pytest.approx(1.0, abs=0.05), pytest.approx(2.0, abs=0.1))]
    details = [d for status, d in statuses if status == "extracting"]
    assert any(d.startswith("Extracting the audio track") for d in details)
    assert any(d.startswith("Transcribing speech locally") for d in details)
    card = next(l for l in client.get("/api/lessons").json() if l["id"] == lesson["id"])
    assert card["source"]["kind"] == "video" and card["source"]["duration"] == pytest.approx(2.0, abs=0.1)


def test_bad_media_is_refused_at_upload(new_user, tmp_path):
    client = new_user()
    before = len(client.get("/api/lessons").json())
    renamed = upload(client, "lecture.mp4", b"MZ\x90\x00" + bytes(5000))
    assert renamed.status_code == 400 and "not a playable" in renamed.json()["detail"]
    silent = upload(client, "silent.mov", make_media(tmp_path / "silent.mov", audio=False).read_bytes())
    assert silent.status_code == 400 and "no audio track" in silent.json()["detail"]
    assert len(client.get("/api/lessons").json()) == before        # nothing was stored or queued


def test_audio_file_formats_are_accepted(new_user, whisper, tmp_path):
    client = new_user()
    for name, path in [("talk.m4a", make_media(tmp_path / "talk.m4a", video=False)),
                       ("talk.wav", make_wav(tmp_path / "talk.wav")),
                       ("talk.avi", make_media(tmp_path / "talk.avi", vcodec="mpeg4", acodec="libmp3lame"))]:
        lesson = ready_lesson(client, upload(client, name, path.read_bytes()))
        assert lesson["status"] == "ready", (name, lesson["status_detail"])
        assert lesson["source_type"] == ("video" if name.endswith(".avi") else "audio")


def test_windows_media_video_is_accepted(new_user, whisper, tmp_path):
    """A .wmv is what Webex Recorder and Player converts its .wrf recordings to."""
    client = new_user()
    path = make_media(tmp_path / "webex.wmv", vcodec="wmv2", acodec="wmav2", abit_rate=128_000)
    assert media.probe(path)["container"] == "asf"
    lesson = ready_lesson(client, upload(client, "webex.wmv", path.read_bytes()))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert lesson["source_type"] == "video"


def test_webex_recordings_are_refused_with_the_way_to_convert_them(new_user):
    client = new_user()
    before = len(client.get("/api/lessons").json())
    wrf = b"WOTF\x03\t\x00\x00" + bytes(5000)   # the first bytes of a real Webex Recorder file
    for name, steps in [("class.wrf", "Save As > Windows Video File (*.wmv)"), ("class.arf", "Convert Format > MP4")]:
        refused = upload(client, name, wrf)
        assert refused.status_code == 400 and steps in refused.json()["detail"], name
    renamed = upload(client, "class.mp4", wrf)   # the contents give it away under any name
    assert renamed.status_code == 400 and "Windows Video File" in renamed.json()["detail"]
    assert len(client.get("/api/lessons").json()) == before        # nothing was stored or queued


# ---------------------------------------------------------------- 3.3 PDF

def test_pdf_paragraphs_keep_page_and_position(tmp_path):
    path = tmp_path / "notes.pdf"
    path.write_bytes(text_pdf(NOTES))
    meta = pdfdoc.validate(path)
    assert meta["pages"] == 2 and meta["title"] == "Thermodynamics notes" and meta["author"] == "Dr. Rao"
    segments, info = pdfdoc.extract(path)
    assert [(s["page"], s["block"], s["method"]) for s in segments] == [(1, 1, "text"), (1, 2, "text"), (2, 1, "text")]
    assert segments[1]["text"] == "Enthalpy is the total heat content of a system at constant pressure."
    for s in segments:
        x0, y0, x1, y1 = s["bbox"]
        assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1
    assert segments[0]["bbox"][1] < segments[1]["bbox"][1]           # top-left origin: paragraph 1 is above 2
    assert info["text_pages"] == 2 and info["ocr_pages"] == []


def test_scanned_pages_are_read_with_ocr(tmp_path):
    pytest.importorskip("rapidocr")
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(scanned_pdf(SCAN))
    notes = tmp_path / "notes.pdf"
    notes.write_bytes(text_pdf(NOTES))
    mixed = tmp_path / "mixed.pdf"
    writer = PdfWriter()
    writer.append(str(notes), pages=[0])
    writer.append(str(scan))
    writer.write(str(mixed))

    segments, info = pdfdoc.extract(mixed)
    assert info["text_pages"] == 1 and info["ocr_pages"] == [2] and info["ocr_engine"] == "rapidocr"
    page2 = [s for s in segments if s["page"] == 2]
    assert page2 and all(s["method"] == "ocr" and s["confidence"] > 0.8 for s in page2)
    text = " ".join(s["text"] for s in page2).lower()
    assert "heat engine converts heat into work" in text and "carnot" in text
    assert all(s["method"] == "text" for s in segments if s["page"] == 1)


def test_bad_pdfs_are_refused_at_upload(new_user, tmp_path):
    client = new_user()
    (tmp_path / "notes.pdf").write_bytes(text_pdf(NOTES))
    writer = PdfWriter(clone_from=str(tmp_path / "notes.pdf"))
    writer.encrypt("secret")
    locked = io.BytesIO()
    writer.write(locked)
    r = upload(client, "locked.pdf", locked.getvalue())
    assert r.status_code == 400 and "password-protected" in r.json()["detail"]
    r = upload(client, "fake.pdf", b"just some text, not a pdf")
    assert r.status_code == 400 and "not a PDF" in r.json()["detail"]
    r = upload(client, "binary.txt", bytes(range(256)) * 4)
    assert r.status_code == 400 and "binary" in r.json()["detail"]


def test_pdf_lesson_end_to_end(new_user):
    client = new_user()
    lesson = ready_lesson(client, upload(client, "thermo.pdf", text_pdf(NOTES)))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert lesson["title"] == "Thermodynamics notes"                  # from the PDF's own metadata
    meta = lesson["source_meta"]
    assert meta["pages"] == 2 and meta["text_pages"] == 2 and meta["paragraphs"] == 3
    assert {s["page"] for s in lesson["segments"]} == {1, 2} and all("bbox" in s for s in lesson["segments"])


def test_chunks_never_cross_pages():
    segments = [{"text": "Entropy is a measure of disorder and it keeps", "start": None, "page": 1, "block": 1},
                {"text": "increasing on the next page.", "start": None, "page": 2, "block": 1},
                {"text": "Gibbs energy decides spontaneity", "start": None, "page": 2, "block": 2}]
    units = offline.build_units(segments)
    assert [(u["page"], u["loc"]) for u in units] == [(1, "[p. 1]"), (2, "[p. 2]"), (2, "[p. 2]")]
    chunks = chunks_for(segments)[0]
    assert [(c["page"], c["loc"], c["end_loc"]) for c in chunks] == [(1, "[p. 1]", "[p. 1]"), (2, "[p. 2]", "[p. 2]")]
    long = [{"text": f"Sentence number {i} about a topic.", "start": i * 10.0, "page": None} for i in range(60)]
    timed = chunks_for(long)[0]
    assert len(timed) > 1 and timed[0]["loc"] == "[0:00]" and timed[0]["end_loc"] != timed[0]["loc"]
    assert all(c["page"] is None for c in timed)


# ---------------------------------------------------------------- 3.1 YouTube

LINES = [("Binary search halves the search space at every step.", 0.0, 5.0),
         ("[Music]", 5.0, 2.0),
         ("It needs the list to be sorted first.", 7.0, 4.0)]


def test_caption_track_choice():
    manual_en = FakeTrack(LINES, generated=False)
    auto_en = FakeTrack(LINES, generated=True)
    manual_es = FakeTrack(LINES, code="es", language="Spanish")
    locked_fr = FakeTrack(LINES, code="fr", language="French", translatable=False)
    assert youtube.choose_track([auto_en, manual_es, manual_en]) == (manual_en, False)
    assert youtube.choose_track([manual_es, auto_en]) == (auto_en, False)
    assert youtube.choose_track([locked_fr, manual_es]) == (manual_es, True)
    assert youtube.choose_track([locked_fr]) == (locked_fr, False)
    assert youtube.choose_track([]) == (None, False)


def fake_info(**over):
    return {"title": "Binary Search in 4 Minutes", "channel": "CS Dojo", "channel_url": "https://www.youtube.com/@csdojo",
            "duration": 242, "thumbnail": "https://i.ytimg.com/vi/abc/maxres.jpg", "description": "Learn binary search.",
            "upload_date": "20240315", "view_count": 1200, "tags": ["algorithms"], "live_status": "not_live",
            "chapters": [{"title": "Intro", "start_time": 0.0}, {"title": "Example", "start_time": 60.0}], **over}


def test_youtube_preview_shows_metadata_and_captions(new_user, monkeypatch):
    client = new_user()
    monkeypatch.setattr(youtube, "_oembed", lambda vid: {"title": "Binary Search", "author_name": "CS Dojo"})
    monkeypatch.setattr(youtube, "_ytdlp_info", lambda vid: fake_info())
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [FakeTrack(LINES, generated=True),
                                                                 FakeTrack(LINES, code="de", language="German")])
    p = client.post("/api/lessons/youtube/preview", json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}).json()
    assert p["video_id"] == "dQw4w9WgXcQ" and p["title"] == "Binary Search in 4 Minutes" and p["channel"] == "CS Dojo"
    assert p["duration"] == 242 and p["upload_date"] == "2024-03-15" and p["chapters"][1] == {"title": "Example", "start": 60.0}
    assert p["thumbnail"].startswith("https://i.ytimg.com/") and p["metadata_source"] == "yt-dlp"
    caps = p["captions"]
    assert caps["available"] and len(caps["tracks"]) == 2
    assert caps["chosen"] == {"language": "English", "code": "en", "generated": True, "translatable": True, "translated_to": None}
    assert p["transcript_plan"] == "captions"


def test_youtube_videos_that_cant_be_used_are_refused(new_user, monkeypatch):
    client = new_user()

    def gone(vid):
        raise ingest.IngestError("This YouTube video doesn't exist or has been removed.")

    monkeypatch.setattr(youtube, "_oembed", gone)
    r = client.post("/api/lessons/youtube", json={"url": "https://youtu.be/dQw4w9WgXcQ"})
    assert r.status_code == 400 and "doesn't exist" in r.json()["detail"]

    monkeypatch.setattr(youtube, "_oembed", lambda vid: {"title": "Live now"})
    monkeypatch.setattr(youtube, "_ytdlp_info", lambda vid: fake_info(live_status="is_live"))
    r = client.post("/api/lessons/youtube/preview", json={"url": "dQw4w9WgXcQ"})
    assert r.status_code == 400 and "live" in r.json()["detail"]

    def private(vid):
        raise ingest.IngestError("This YouTube video is private.")

    monkeypatch.setattr(youtube, "_oembed", lambda vid: {"restricted": True})
    monkeypatch.setattr(youtube, "_ytdlp_info", private)
    r = client.post("/api/lessons/youtube/preview", json={"url": "dQw4w9WgXcQ"})
    assert r.status_code == 400 and "private" in r.json()["detail"]


def test_youtube_lesson_keeps_full_metadata(new_user, monkeypatch, statuses):
    client = new_user()
    monkeypatch.setattr(youtube, "_oembed", lambda vid: {"title": "Binary Search", "author_name": "CS Dojo"})
    monkeypatch.setattr(youtube, "_ytdlp_info", lambda vid: fake_info())
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [FakeTrack(LINES, generated=False)])
    lesson = ready_lesson(client, client.post("/api/lessons/youtube", json={"url": "https://youtu.be/dQw4w9WgXcQ"}))
    assert lesson["status"] == "ready", lesson["status_detail"]
    meta = lesson["source_meta"]
    for key, value in {"title": "Binary Search in 4 Minutes", "channel": "CS Dojo", "duration": 242,
                       "description": "Learn binary search.", "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                       "transcript_source": "captions"}.items():
        assert meta[key] == value, key
    assert meta["captions"]["chosen"]["generated"] is False
    assert [s["text"] for s in lesson["segments"]] == [LINES[0][0], LINES[2][0]]     # "[Music]" dropped
    assert lesson["segments"][1]["start"] == 7.0 and lesson["segments"][1]["end"] == 11.0
    assert any("human-made English captions" in d for _, d in statuses)


def test_youtube_translates_foreign_captions(new_user, monkeypatch):
    client = new_user()
    english = [("Photosynthesis needs sunlight.", 0.0, 3.0), ("Plants make sugar from carbon dioxide.", 3.0, 3.0)]
    spanish = FakeTrack([("La fotosíntesis necesita luz solar.", 0.0, 3.0)], code="es", language="Spanish", translated=english)
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [spanish])
    lesson = ready_lesson(client, client.post("/api/lessons/youtube", json={"url": "dQw4w9WgXcQ"}))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert [s["text"] for s in lesson["segments"]] == [t for t, _, _ in english]
    assert lesson["source_meta"]["captions"]["chosen"]["translated_to"] == "en"


def test_youtube_without_captions_is_transcribed_with_whisper(new_user, whisper, monkeypatch, tmp_path):
    client = new_user()
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [])

    def download(vid, folder):
        return make_media(folder / "audio.m4a", video=False)

    monkeypatch.setattr(youtube, "_download_audio", download)
    lesson = ready_lesson(client, client.post("/api/lessons/youtube", json={"url": "dQw4w9WgXcQ"}))
    assert lesson["status"] == "ready", lesson["status_detail"]
    meta = lesson["source_meta"]
    assert meta["transcript_source"] == "whisper" and meta["captions"]["available"] is False
    assert meta["transcription"]["language"] == "en" and whisper.formats == [(1, 16000, 2)]
    assert all(s["end"] > s["start"] for s in lesson["segments"])


def test_download_errors_read_as_sentences(monkeypatch):
    monkeypatch.setattr(youtube, "_has_js_runtime", lambda: True)
    blocked = "ERROR: [youtube] aircAruvnKk: Unable to download API page: ('Connection aborted.', ConnectionResetError(10054))"
    assert youtube.download_error(blocked) == ("could not download the audio because YouTube couldn't be reached "
                                               "or refused the download")
    assert youtube.download_error("ERROR: [youtube] abc: Requested format is not available") == \
        "could not download the audio: abc: Requested format is not available"


def test_a_missing_javascript_runtime_is_named_as_the_fix(monkeypatch):
    monkeypatch.setattr(youtube, "_has_js_runtime", lambda: False)
    msg = youtube.download_error("ERROR: [youtube] abc: Requested format is not available")
    assert "JavaScript runtime" in msg and "Node.js" in msg


def test_youtube_uses_ytdlp_captions_when_the_caption_service_refuses(new_user, monkeypatch, statuses):
    client = new_user()
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: None)            # rate-limited / blocked
    monkeypatch.setattr(youtube, "_ytdlp_captions", lambda vid: [{"text": t, "start": s, "end": s + d, "page": None}
                                                                for t, s, d in LINES if not t.startswith("[")])
    lesson = ready_lesson(client, client.post("/api/lessons/youtube", json={"url": "dQw4w9WgXcQ"}))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert lesson["source_meta"]["transcript_source"] == "captions" and lesson["source_meta"]["captions_route"] == "yt-dlp"
    assert [s["text"] for s in lesson["segments"]] == [LINES[0][0], LINES[2][0]]
    assert any("another way" in d for _, d in statuses)


def test_ytdlp_captions_are_not_tried_when_the_video_has_none(monkeypatch):
    tried = []
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [])
    monkeypatch.setattr(youtube, "_ytdlp_captions", lambda vid: tried.append(vid))
    with pytest.raises(ingest.IngestError, match="no captions"):
        youtube.ingest("dQw4w9WgXcQ")
    assert tried == []


def test_json3_captions_become_segments():
    data = {"events": [{"tStartMs": 0, "dDurationMs": 1500, "segs": [{"utf8": "Binary search "}, {"utf8": "halves it."}]},
                       {"tStartMs": 1500, "dDurationMs": 500, "segs": [{"utf8": "[Music]"}]},
                       {"tStartMs": 2000, "aAppend": 1, "segs": [{"utf8": "\n"}]},
                       {"tStartMs": 2500, "dDurationMs": 2000, "segs": [{"utf8": "Sorted first."}]}, {"id": 1}]}
    assert youtube._json3_segments(data) == [{"text": "Binary search halves it.", "start": 0.0, "end": 1.5, "page": None},
                                             {"text": "Sorted first.", "start": 2.5, "end": 4.5, "page": None}]


def test_preview_says_whether_the_video_can_play_inside_the_app(new_user, monkeypatch):
    client = new_user()
    monkeypatch.setattr(youtube, "_ytdlp_info", lambda vid: fake_info(playable_in_embed=False))
    p = client.post("/api/lessons/youtube/preview", json={"url": "dQw4w9WgXcQ"}).json()
    assert p["embeddable"] is False


def test_ytdlp_may_use_any_javascript_runtime_the_machine_has():
    assert set(youtube._ytdlp_opts()["js_runtimes"]) == {"deno", "node", "bun", "quickjs"}


def test_long_videos_need_captions_not_a_length_limit(new_user, monkeypatch):
    client = new_user()
    monkeypatch.setattr(youtube, "_ytdlp_info", lambda vid: fake_info(duration=612 * 60))     # a ten-hour course
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [FakeTrack(LINES, generated=True)])
    r = client.post("/api/lessons/youtube/preview", json={"url": "dQw4w9WgXcQ"})
    assert r.status_code == 200 and r.json()["transcript_plan"] == "captions"
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [])                           # same length, no captions
    r = client.post("/api/lessons/youtube/preview", json={"url": "dQw4w9WgXcQ"})
    assert r.status_code == 400 and "no captions" in r.json()["detail"] and "612 minutes" in r.json()["detail"]


def test_youtube_unreachable_fails_with_reason(new_user):
    client = new_user()   # the autouse fixture makes YouTube unreachable
    r = client.post("/api/lessons/youtube", json={"url": "dQw4w9WgXcQ"})
    assert r.status_code == 200                                       # can't tell yet: the worker tries
    lesson = ready_lesson(client, r)
    assert lesson["status"] == "failed" and "couldn't be checked" in lesson["status_detail"]


# ---------------------------------------------------------------- upgrade

def test_phase2_database_gets_source_meta(tmp_path):
    path = tmp_path / "learning.db"
    db.init(path, """CREATE TABLE lessons (id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, title TEXT NOT NULL,
                     source_type TEXT NOT NULL, source_ref TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL);
                     INSERT INTO lessons VALUES (1, 1, 'Old', 'pdf', 'lessons/x.pdf', 'ready', 0);""")
    db.init(path, learning_store.SCHEMA, learning_store.MIGRATIONS)
    with db.connect(path) as conn:
        assert db.one(conn, "SELECT source_meta FROM lessons WHERE id=1")["source_meta"] == "{}"
