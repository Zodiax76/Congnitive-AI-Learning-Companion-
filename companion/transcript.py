"""Speech processing after transcription: normalisation, segment detection and speakers.

    process(segments, source) -> (segments, info)

Captions and Whisper both produce fragments: a caption line is whatever fits on screen, often half
a sentence, and Whisper cuts where the audio pauses. Downstream work (citations, chapters, search)
is better with one segment per sentence or utterance, so fragments are merged here. A new segment
starts at a sentence end, after a pause, at a speaker change, or once it gets long.

Speakers are taken from the source when the source has them: WebVTT voice tags (<v Anna>) and
"NAME:" prefixes name the speaker; YouTube's ">>" marks only say that the speaker changed, so those
become numbered turns ("turn": 3) without a name. Local Whisper has no speaker diarisation, so
Whisper transcripts carry neither.
"""
import html
import re

FILLERS = re.compile(r"(?<![\w'])(?:um+|uh+|erm+|er|hmm+|mm+)(?![\w'])[,.]?\s*", re.I)
REPEAT = re.compile(r"\b((?:\w+\s+){0,2}\w+)(?:\s+\1\b)+", re.I)   # "the the", "we will we will"
SPEAKER_PREFIX = re.compile(r"^([A-Z][A-Z .'-]{1,30}|[A-Z][a-z]+(?: [A-Z][a-z]+)?):\s+(?=\S)")
PAUSE = 1.5            # seconds of silence that end a segment
MAX_WORDS = 45         # a segment never grows past this
SENTENCE_END = (".", "!", "?", "…")


def normalize(text: str) -> str:
    """Clean one piece of transcript without changing what was said."""
    text = html.unescape(text).replace("​", "")
    text = re.sub(r"\[(?:music|applause|laughter|inaudible|silence)\]|♪+", " ", text, flags=re.I)
    text = FILLERS.sub("", text)
    text = REPEAT.sub(lambda m: m.group(1), text)
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)
    text = re.sub(r"([,.!?;:])(?=[A-Za-z])", r"\1 ", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,")
    return text


def _speaker(seg: dict, current: str | None) -> tuple[str, str | None]:
    """(text without the speaker mark, the speaker) for one raw segment."""
    text = seg["text"]
    voice = re.match(r"^<v(?:\.[\w.-]+)?\s+([^>]+)>\s*", text)
    if voice:
        return text[voice.end():], voice.group(1).strip()
    if text.lstrip().startswith(">>"):
        return text.lstrip()[2:].lstrip(), "__turn__"            # someone else speaks; YouTube doesn't say who
    named = SPEAKER_PREFIX.match(text)
    if named and len(named.group(1).split()) <= 3:
        return text[named.end():], named.group(1).strip().title()
    return text, seg.get("speaker") or current


def process(segments: list[dict], source: str) -> tuple[list[dict], dict]:
    """Normalise, attach speakers and merge fragments. source: captions | whisper | subtitles | sample."""
    if not segments or segments[0].get("start") is None:
        return segments, {}
    speakers, turns, current = [], 0, None
    tagged = []
    for seg in segments:
        text, who = _speaker(seg, current)
        if who == "__turn__":
            turns, who = turns + 1, None
        elif who and who not in speakers:
            speakers.append(who)
        current = who
        clean = normalize(text)
        if clean:
            tagged.append({**seg, "text": clean, "raw": seg["text"], "speaker": who, "turn": turns})

    merged, buf = [], []

    def flush():
        if buf:
            text = " ".join(s["text"] for s in buf)
            seg = {"text": text[0].upper() + text[1:], "start": buf[0]["start"],
                   "end": buf[-1].get("end") or buf[-1]["start"], "page": None}
            if buf[0]["speaker"]:
                seg["speaker"] = buf[0]["speaker"]
            if turns:
                seg["turn"] = buf[0]["turn"]
            raw = " ".join(s["raw"] for s in buf)
            if raw != text:
                seg["raw"] = raw
            merged.append(seg)
            buf.clear()

    for seg in tagged:
        if buf:
            prev = buf[-1]
            gap = seg["start"] - (prev.get("end") or prev["start"])
            words = sum(len(s["text"].split()) for s in buf)
            if (prev["text"].endswith(SENTENCE_END) or gap > PAUSE or seg["speaker"] != prev["speaker"]
                    or seg["turn"] != prev["turn"]
                    or words + len(seg["text"].split()) > MAX_WORDS):
                flush()
        buf.append(seg)
    flush()
    # Without an "end", a segment ends where the next begins.
    for a, b in zip(merged, merged[1:]):
        if a["end"] <= a["start"]:
            a["end"] = b["start"]
    if merged and merged[-1]["end"] <= merged[-1]["start"]:
        merged[-1]["end"] = merged[-1]["start"] + max(2.0, len(merged[-1]["text"].split()) / 2.5)

    info = {"raw_segments": len(segments), "segments": len(merged),
            "normalized": sum(1 for s in merged if "raw" in s),
            "speakers": speakers, "speaker_turns": turns,
            "speaker_source": ("named in the source (voice tags or NAME: prefixes)" if speakers else
                               "speaker changes marked in the captions (no names)" if turns else
                               "not available: local Whisper does not identify speakers" if source == "whisper" else
                               "none marked in the source")}
    return merged, info
