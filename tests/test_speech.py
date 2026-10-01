"""Phase 4: speech intelligence — transcript normalisation, speaker labels and topic sections.

The transcripts are written out here, so every expected boundary and cleaned word is known. Whisper is
the fake from the ingestion tests; YouTube's network boundaries are faked as they are there.
"""
import html

import pytest

from companion import exports, ingest, speech, youtube
from conftest import FakeTrack, ready_lesson
from services.learning.pipeline import sample_segments
from test_ingestion import fake_info, make_wav, upload, whisper  # noqa: F401  (whisper is a fixture)

# ---------------------------------------------------------------- a lecture with three known topics

NETWORKS = [
    "The OSI model divides network communication into seven layers.",
    "Each layer of the OSI model serves the layer above it and uses the layer below it.",
    "The physical layer sends raw bits over a cable as voltages or light pulses.",
    "Cables, connectors and voltages all belong to the physical layer.",
    "The data link layer groups bits into frames and adds hardware addresses.",
    "Switches read frame addresses at the data link layer to forward frames.",
    "The network layer routes packets between networks using addresses.",
    "Routers work at the network layer and choose a path for every packet.",
    "Network layer addresses identify hosts across many connected networks.",
    "Together these layers move packets, frames and bits from one host to another host.",
]
PHOTOSYNTHESIS = [
    "Photosynthesis is how plants turn sunlight into chemical energy.",
    "Chlorophyll in the leaves absorbs sunlight, mostly red and blue light.",
    "Plants take carbon dioxide from the air through tiny pores in the leaves.",
    "Water travels from the roots up the stem to the leaves.",
    "Inside the chloroplast, sunlight splits water and releases oxygen.",
    "The plant uses carbon dioxide to build glucose, a sugar that stores energy.",
    "Leaves are green because chlorophyll reflects green light.",
    "Without sunlight, photosynthesis stops and the plant uses stored glucose.",
    "Oxygen released by plants during photosynthesis is what animals breathe.",
    "Farmers grow plants in greenhouses to give them more sunlight and carbon dioxide.",
]
ASTRONOMY = [
    "A star is a huge ball of hot gas that shines by nuclear fusion.",
    "In the core of a star, hydrogen fuses into helium and releases energy.",
    "Our sun is a medium sized star in the Milky Way galaxy.",
    "A galaxy holds billions of stars bound together by gravity.",
    "Gravity pulls gas clouds together until a new star ignites.",
    "Massive stars burn their hydrogen quickly and explode as a supernova.",
    "After a supernova, the core can collapse into a neutron star or a black hole.",
    "Telescopes collect starlight so astronomers can study distant galaxies.",
    "The light from distant galaxies left them millions of years ago.",
    "Astronomers measure the distance to stars using their brightness and colour.",
]


def timed(lines: list[str], start: float = 0.0, pace: float = 2.5) -> list[dict]:
    """One caption per line at a speaking pace of `pace` words a second, with end times."""
    out, t = [], start
    for line in lines:
        seconds = len(line.split()) / pace
        out.append({"text": line, "start": round(t, 3), "end": round(t + seconds, 3), "page": None})
        t += seconds
    return out


def three_topics() -> tuple[list[dict], list[float]]:
    """Each topic said twice over (~250 words), so each is long enough to be a section."""
    segments, starts = [], []
    for topic in (NETWORKS, PHOTOSYNTHESIS, ASTRONOMY):
        start = segments[-1]["end"] if segments else 0.0
        starts.append(start)
        segments += timed(topic + topic[::-1][1:], start)
    return segments, starts


def assert_well_timed(segments: list[dict]) -> None:
    for seg, nxt in zip(segments, segments[1:] + [None]):
        assert seg["end"] >= seg["start"], seg
        if nxt:
            assert nxt["start"] >= seg["start"] and seg["end"] <= nxt["start"] + 1e-6, (seg, nxt)


# ---------------------------------------------------------------- text normalisation

@pytest.mark.parametrize("raw, clean", [
    ("um so the the OSI model has uh seven layers", "so the OSI model has seven layers"),   # casing is normalize()'s job
    ("I, uh, think that that is right.", "I think that that is right."),          # "that that" is grammar
    ("and that's it, um.", "and that's it."),
    ("uh-huh, exactly", "uh-huh, exactly"),                                      # an answer, not a hesitation
    ("the ER doctor measured 5 mm", "the ER doctor measured 5 mm"),              # not fillers
    ("[Music] welcome back ♪ la la ♪ (applause)", "welcome back"),
    ("Q&amp;A at 3 &gt; 2 o&#39;clock", "Q&A at 3 > 2 o'clock"),
    ("i think i'm right, i.e. correct", "I think I'm right, i.e. correct"),
    ("well well, very very good", "well well, very very good"),                 # repeated on purpose
    ("It is <c.colorE5E5E5>really</c> fast , isn't it ?", "It is really fast, isn't it?"),
    ("Hmm. The the The answer", "The answer"),
    ("[Applause]", ""),
])
def test_clean_text(raw, clean):
    text, _counts = speech.clean_text(html.unescape(raw))
    assert text == clean


def test_clean_text_counts_what_it_removed():
    _text, counts = speech.clean_text("um the the the cat [Music] uh sat")
    assert counts["fillers_removed"] == 2 and counts["repeats_removed"] == 2 and counts["cues_removed"] == 1


def test_rolling_auto_captions_lose_their_echo():
    rolling = [{"text": "so today we look at", "start": 0.0, "end": 3.0},
               {"text": "so today we look at the osi model", "start": 1.5, "end": 4.5},
               {"text": "the osi model and its seven layers", "start": 3.0, "end": 6.0},
               {"text": "and its seven layers", "start": 4.5, "end": 6.5}]
    out, report = speech.normalize(rolling)
    assert " ".join(s["text"] for s in out) == "So today we look at the osi model and its seven layers"
    assert report["overlaps_removed"] == 2 and report["duplicates_merged"] == 1
    assert [s["start"] for s in out] == [0.0, 1.5, 3.0]          # each kept caption keeps its own start
    assert out[-1]["end"] == 6.5                                 # the echoed caption's time is not lost
    assert_well_timed(out)


def test_punctuated_repetition_is_not_taken_for_an_echo():
    segments = timed(["The size of each step is controlled by the learning rate.",
                      "The learning rate is a setting that decides how big each update is."])
    out, report = speech.normalize(segments)
    assert [s["text"] for s in out] == [s["text"] for s in segments] and report["overlaps_removed"] == 0


def test_timestamps_are_repaired_and_ordered():
    segments = [{"text": "Third.", "start": 9.0, "end": 8.0},          # ends before it starts
                {"text": "First one here.", "start": 0.0},           # no end
                {"text": "Second runs long.", "start": 4.0, "end": 20.0},   # overlaps the next
                {"text": "Before the start.", "start": -2.0, "end": -1.0}]
    out, report = speech.normalize(segments)
    assert [s["text"] for s in out] == ["Before the start.", "First one here.", "Second runs long.", "Third."]
    assert out[0]["start"] == 0.0 and report["reordered"] == 1 and report["timestamps_repaired"] >= 3
    assert out[2]["end"] == 9.0 and out[3]["end"] > 9.0
    assert_well_timed(out)


def test_cue_only_captions_are_dropped():
    out, report = speech.normalize([{"text": "[Music]", "start": 0.0, "end": 5.0},
                                    {"text": "Hello and welcome.", "start": 5.0, "end": 7.0},
                                    {"text": "♪♪", "start": 7.0, "end": 9.0}])
    assert [s["text"] for s in out] == ["Hello and welcome."] and report["segments_dropped"] == 2


def test_nothing_spoken_leaves_nothing():
    out, report = speech.normalize([{"text": "[Music]", "start": 0.0, "end": 5.0}])
    assert out == [] and report["segments_out"] == 0


def test_untimed_text_is_left_alone():
    segments = [{"text": "um the the notes", "start": None, "page": None}]
    assert speech.normalize(segments) == (segments, {})
    assert speech.process(segments) == (segments, {})
    assert speech.normalize([]) == ([], {})


def test_normalisation_is_idempotent():
    messy = [{"text": ">> PROFESSOR: um so today we we look at the OSI model", "start": 0, "end": 4},
             {"text": "so today we we look at the OSI model and its layers", "start": 4, "end": 8},
             {"text": "and its layers", "start": 8, "end": 9},
             {"text": "&gt;&gt; what about routers? &gt;&gt; STUDENT: i think uh they route.", "start": 10},
             {"text": "yes.", "start": 14, "end": 12}, {"text": "Yes.", "start": 15}]
    once, _ = speech.normalize(messy)
    twice, report = speech.normalize(once)
    assert twice == once
    assert all(report[k] == 0 for k in report if k not in ("segments_in", "segments_out"))


def test_clean_lecture_keeps_its_words_and_times():
    _title, segments = sample_segments()
    out, report = speech.normalize(segments)
    assert [s["text"] for s in out] == [s["text"] for s in segments]
    assert [s["start"] for s in out] == [s["start"] for s in segments]
    assert report["segments_out"] == len(segments)
    assert_well_timed(out)


# ---------------------------------------------------------------- speakers

def test_speaker_markers_split_a_caption_and_share_its_time():
    out, _ = speech.normalize([{"text": ">> PROFESSOR: What is a router? >> It forwards packets.", "start": 10.0, "end": 16.0}])
    assert [(s["text"], s.get("speaker"), s["turn"]) for s in out] == [
        ("What is a router?", "Professor", 0), ("It forwards packets.", None, 1)]
    assert out[0]["start"] == 10.0 and out[1]["start"] == 13.75 and out[1]["end"] == 16.0   # shared by word count


def test_speaker_labels_carry_forward_until_the_speaker_changes():
    out, _ = speech.normalize(timed(["PROFESSOR: Today we study routing.", "Routing chooses paths.",
                                     "SPEAKER 2: Is that like switching?", "PROFESSOR: Not quite.",
                                     "Note: switches use frames."]))
    assert [s.get("speaker") for s in out] == ["Professor", "Professor", "Speaker 2", "Professor", "Professor"]
    assert [s["turn"] for s in out] == [0, 0, 1, 2, 2]
    assert out[-1]["text"] == "Note: switches use frames."          # an ordinary word with a colon isn't a name
    info = speech.speakers(out)
    assert info["source"] == "caption labels" and info["turns"] == 3
    assert [p["name"] for p in info["people"]] == ["Professor", "Speaker 2"]


def test_a_new_speaker_repeating_the_last_words_is_kept():
    out, _ = speech.normalize(timed([">> Are you ready?", ">> Are you ready?"]))
    assert [s["text"] for s in out] == ["Are you ready?", "Are you ready?"] and [s["turn"] for s in out] == [0, 1]


def test_unmarked_transcripts_have_no_speakers():
    out, _ = speech.normalize(timed(["We start with routing.", "Then switching."]))
    assert all("speaker" not in s and "turn" not in s for s in out)
    assert speech.speakers(out, "whisper") == {
        "source": None, "turns": 0, "people": [],
        "note": "Whisper does not identify speakers, so this transcript has no speaker labels."}
    assert speech.speakers(out, "captions")["note"] == "The transcript does not mark speakers."


def test_webvtt_voice_tags_name_the_speaker():
    vtt = ("WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Dr Rao>Heat flows from hot to cold.</v>\n\n"
           "00:00:05.000 --> 00:00:09.000\n<v.loud Sam>Always?</v>\n<v Dr Rao>Always, without work.</v>\n\n"
           "00:00:10.000 --> 00:00:12.000\nNo voice here.\n")
    segments = ingest.subtitle_segments(vtt)
    assert [(s["text"], s.get("speaker"), s["start"]) for s in segments] == [
        ("Heat flows from hot to cold.", "Dr Rao", 1), ("Always?", "Sam", 5),
        ("Always, without work.", "Dr Rao", 5), ("No voice here.", None, 10)]
    out, _ = speech.normalize(segments)
    assert [s.get("speaker") for s in out] == ["Dr Rao", "Sam", "Dr Rao", "Dr Rao"]
    assert [s["turn"] for s in out] == [0, 1, 2, 2]


# ---------------------------------------------------------------- topic sections

def test_topics_are_found_where_the_vocabulary_changes():
    segments, starts = three_topics()
    sections = speech.outline(segments)
    assert len(sections) == 3 and all(s["method"] == "lexical" for s in sections)
    for found, true_start in zip(sections[1:], starts[1:]):
        assert abs(found["start"] - true_start) <= 10, (found, true_start)      # within one caption block
    assert sections[0]["start"] == 0.0 and sections[-1]["end"] == segments[-1]["end"]
    assert all(a["end"] == b["start"] for a, b in zip(sections, sections[1:]))   # no gaps, no overlaps
    titles = [s["title"].lower() for s in sections]
    assert any(w in titles[0] for w in ("layer", "osi", "network", "frame"))
    assert any(w in titles[1] for w in ("sunlight", "photosynthesis", "carbon", "chlorophyll", "plant", "leaves"))
    assert any(w in titles[2] for w in ("star", "galax", "supernova", "gravity", "astronom"))
    assert len(set(titles)) == 3


def test_the_opening_and_the_recap_are_named():
    segments, _ = three_topics()
    segments = timed(["Hello everyone and welcome to this lecture."]) + \
        [{**s, "start": s["start"] + 3.6, "end": s["end"] + 3.6} for s in segments]
    segments += timed(["To summarise, we covered networks, plants and stars."], segments[-1]["end"])
    sections = speech.outline(segments)
    assert sections[0]["title"].startswith("Introduction") and sections[-1]["title"].startswith("Recap")


def test_youtube_chapters_take_precedence():
    segments, _ = three_topics()
    chapters = [{"title": "Networks", "start": 0.0}, {"title": " Plants ", "start": 120.0},
                {"title": "", "start": 200.0}, {"title": "Duplicate", "start": 200.0}]
    sections = speech.outline(segments, chapters=chapters, duration=400.0)
    assert [(s["start"], s["end"], s["title"]) for s in sections] == [
        (0.0, 120.0, "Networks"), (120.0, 200.0, "Plants"), (200.0, 400.0, "Duplicate")]
    assert {s["method"] for s in sections} == {"chapters"}
    one = speech.outline(segments, chapters=[{"title": "Whole video", "start": 0.0}])
    assert one[0]["method"] == "lexical"                         # a single chapter says nothing about structure


def test_short_or_uniform_transcripts_are_one_section():
    short = timed(NETWORKS[:4], start=2.0)
    sections = speech.outline(short)
    assert len(sections) == 1 and sections[0]["start"] == 2.0 and sections[0]["end"] == short[-1]["end"]
    uniform = timed(NETWORKS * 4)
    assert len(speech.outline(uniform)) <= 2                       # one topic all through: no invented chapters
    assert speech.outline([]) == [] and speech.outline([{"text": "x", "start": None}]) == []


def test_sections_respect_minimum_length():
    segments, _ = three_topics()
    for s in speech.outline(segments):
        words = sum(len(seg["text"].split()) for seg in segments if s["start"] <= seg["start"] < s["end"])
        assert words >= speech.MIN_SECTION_WORDS and s["end"] - s["start"] >= speech.MIN_SECTION_SECONDS


def test_outline_reads_like_the_brief():
    sections = [{"start": 0, "end": 135, "title": "Introduction"}, {"start": 135, "end": 520, "title": "OSI Model"},
                {"start": 3600, "end": 3723, "title": "Wrap-up"}]
    assert speech.format_outline(sections) == ["00:00–02:15 → Introduction", "02:15–08:40 → OSI Model",
                                               "1:00:00–1:02:03 → Wrap-up"]


# ---------------------------------------------------------------- through the pipeline

def test_uploaded_subtitles_are_cleaned_and_outlined(new_user):
    client = new_user()
    cues, t = [], 0.0
    segments, _ = three_topics()
    for i, seg in enumerate(segments):
        text = ("um " if i % 5 == 0 else "") + seg["text"]
        voice = "<v Dr Rao>" if i < 3 else ""
        cues.append(f"{_vtt_time(seg['start'])} --> {_vtt_time(seg['end'])}\n{voice}{text}\n")
    vtt = "WEBVTT\n\n" + "\n".join(cues)
    lesson = ready_lesson(client, upload(client, "lecture.vtt", vtt.encode()))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert not any(s["text"].lower().startswith("um ") for s in lesson["segments"])
    found = lesson["source_meta"]["speech"]
    assert found["normalization"]["fillers_removed"] == len(range(0, len(segments), 5))
    assert len(found["outline"]) == 3 and found["outline_method"] == "lexical"
    assert found["speakers"]["people"][0]["name"] == "Dr Rao"


def _vtt_time(seconds: float) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}.{int(round(seconds % 1 * 1000)) % 1000:03d}"


def test_youtube_lesson_is_outlined_by_its_chapters(new_user, monkeypatch):
    client = new_user()
    monkeypatch.setattr(youtube, "_oembed", lambda vid: {"title": "Binary Search", "author_name": "CS Dojo"})
    monkeypatch.setattr(youtube, "_ytdlp_info", lambda vid: fake_info())
    monkeypatch.setattr(youtube, "_caption_tracks", lambda vid: [FakeTrack([
        ("so binary search halves the the list", 0.0, 4.0), ("&gt;&gt; why sorted?", 61.0, 3.0),
        ("because it compares with the middle", 64.0, 4.0)], generated=True)])
    lesson = ready_lesson(client, client.post("/api/lessons/youtube", json={"url": "dQw4w9WgXcQ"}))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert [s["text"] for s in lesson["segments"]] == ["So binary search halves the list", "Why sorted?",
                                                       "Because it compares with the middle"]
    found = lesson["source_meta"]["speech"]
    assert [(s["start"], s["end"], s["title"]) for s in found["outline"]] == [(0.0, 60.0, "Intro"), (60.0, 242.0, "Example")]
    assert found["speakers"]["turns"] == 2 and found["speakers"]["people"] == []


def test_whisper_transcripts_say_speakers_are_not_identified(new_user, whisper):
    client = new_user()
    lesson = ready_lesson(client, upload(client, "talk.wav", make_wav_bytes()))
    assert lesson["status"] == "ready", lesson["status_detail"]
    found = lesson["source_meta"]["speech"]
    assert found["speakers"]["source"] is None and "Whisper does not identify speakers" in found["speakers"]["note"]
    assert len(found["outline"]) == 1 and found["outline"][0]["start"] == 0.0


def make_wav_bytes() -> bytes:
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        return make_wav(Path(tmp) / "talk.wav").read_bytes()


def test_captions_with_nothing_spoken_fail_with_a_reason(new_user):
    client = new_user()
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n[Music]\n\n00:00:05.000 --> 00:00:09.000\n♪♪\n"
    lesson = ready_lesson(client, upload(client, "music.vtt", vtt.encode()))
    assert lesson["status"] == "failed" and "no spoken words" in lesson["status_detail"]


def test_pdf_and_plain_text_are_not_touched(new_user):
    client = new_user()
    lesson = ready_lesson(client, upload(client, "notes.txt", b"um the the notes about routing.\n\nSecond paragraph."))
    assert lesson["status"] == "ready", lesson["status_detail"]
    assert lesson["segments"][0]["text"] == "um the the notes about routing."
    assert "speech" not in lesson["source_meta"]


def test_srt_export_keeps_the_pauses_between_captions():
    out, _ = speech.normalize([{"text": "First.", "start": 1.0, "end": 2.5}, {"text": "After a pause.", "start": 10.0, "end": 12.0},
                               {"text": "Last.", "start": 12.0}])
    srt = exports.transcript_srt(out)
    assert "00:00:01,000 --> 00:00:02,500\nFirst." in srt and "00:00:10,000 --> 00:00:12,000\nAfter a pause." in srt
    assert "00:00:12,000 --> 00:00:13,000\nLast." in srt
    legacy = exports.transcript_srt([{"text": "Old lesson.", "start": 0, "page": None}, {"text": "No ends.", "start": 4, "page": None}])
    assert legacy.startswith("1\n00:00:00,000 --> 00:00:04,000\nOld lesson.")


def test_subtitle_cues_keep_start_and_end_to_the_millisecond():
    vtt = "WEBVTT\n\n00:05.5 --> 00:07.25 align:start\nShort stamps.\n\n00:00:09.000 --> 00:00:08.000\nBackwards.\n"
    assert ingest.subtitle_segments(vtt) == [{"text": "Short stamps.", "start": 5.5, "end": 7.25, "page": None},
                                             {"text": "Backwards.", "start": 9.0, "page": None}]   # a bad end isn't kept
