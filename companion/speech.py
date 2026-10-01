"""Speech intelligence (Phase 4): turn a raw timed transcript into a clean, structured one.

Every timed source ends up here: Whisper output, YouTube captions and uploaded .srt/.vtt files.

    normalize(segments)   -> (segments, report)   clean text, repair timestamps, find speaker labels
    outline(segments, …)  -> [{"start", "end", "title", "method"}]   topic sections, e.g.
                             00:00–02:15 → Introduction / 02:15–08:40 → OSI Model
    process(segments, …)  -> (segments, details)  both, as the pipeline stores them

Normalisation keeps one output segment per spoken caption (a segment is only split where a speaker
change marker sits inside it, and only dropped when nothing spoken is left), so the timestamps that
notes and chat answers cite stay exact. It is idempotent: running it on its own output changes
nothing, which the pipeline's at-least-once job delivery relies on.

Speakers. faster-whisper does not identify speakers, so a Whisper transcript has none. Captions
often do mark them, and those markers are used: ">>" (a speaker change, used by broadcast and YouTube
captions), an upper-case label such as "PROFESSOR:" or "SPEAKER 2:", and WebVTT voice tags
(<v Dr Rao>, read by ingest.subtitle_segments).

Topic sections come from the video's own chapters when it has at least two; otherwise from the
transcript's vocabulary, using lexical-cohesion segmentation (Hearst's TextTiling): a topic boundary
is where the words used just before a point stop overlapping with the words used just after it.
"""
import html
import math
import re
from collections import Counter

from . import offline

# ---------------------------------------------------------------- text normalisation

# Hesitations Whisper and auto-captions write out. "mm" is left alone (millimetres), as is anything
# joined by a hyphen or apostrophe ("uh-huh" is an answer, not a hesitation).
_FILLER = re.compile(r"(?:,\s*)?(?<![\w'-])(?P<w>u+m+|u+h+|e+r+m+|e+r|h+m+)(?![\w'-])(?P<p>[,.;!?]?)", re.I)
# A word said twice or more in a row ("the the"): a stutter. Words often repeated on purpose are kept.
_REPEAT = re.compile(r"\b([A-Za-z]+(?:'[A-Za-z]+)?)(?:[\s,]+\1\b)+", re.I)
_KEEP_REPEATS = {"that", "had", "is", "no", "very", "so", "bye", "ha", "yeah", "really", "do", "now", "far", "more",
                 "many", "much", "again", "go", "on", "and", "blah", "hip", "knock", "tick", "tock", "yes", "well"}
_CUE = re.compile(r"\[[^\]]*\]|\((?:music|applause|laughter|laughs|inaudible|silence|coughs?|crosstalk|noise)[^)]*\)|♪[^♪]*♪|[♪♫]", re.I)
_TAG = re.compile(r"<[^>]{0,200}>")
# A lone lower-case "i" (auto-captions write "i think"); not "i.e." and not a list marker "i)".
_LOWER_I = re.compile(r"(?<![\w.'-])i(?=(?:'(?:m|d|ll|ve|s))?(?:[\s,!?;:]|$))")
_ABBREVIATION = re.compile(r"\b(?:e\.g|i\.e|etc|vs|cf|approx|Dr|Mr|Mrs|Ms|Prof|St|No|Fig|Eq)\.$", re.I)
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?%)])")

_TURN = re.compile(r"\s*>>+\s*")
_LABEL = re.compile(r"^(?:(SPEAKER[ _]?\d{1,2})|([A-Z][A-Z.'-]*(?: [A-Z][A-Z.'-]*){0,3})):\s+", re.I)


def _words(text: str) -> list[str]:
    return [w for w in (re.sub(r"[^\w']", "", t.lower()) for t in text.split()) if w]


def _label(text: str) -> tuple[str | None, str]:
    """("Professor", rest) for "PROFESSOR: rest". Names must be written in capitals (or be
    "Speaker 2"), so an ordinary sentence such as "Note: ..." is never read as a speaker."""
    match = _LABEL.match(text)
    if not match:
        return None, text
    numbered, name = match.groups()
    if numbered:
        number = re.sub(r"\D", "", numbered)
        return f"Speaker {int(number)}", text[match.end():]
    if not (name.isupper() and sum(c.isalpha() for c in name) >= 2):
        return None, text
    return name.title(), text[match.end():]


def clean_text(text: str) -> tuple[str, Counter]:
    """Clean one caption's text. Returns (text, counts of what was removed)."""
    counts = Counter()
    text = _TAG.sub(" ", text)
    text, n = _CUE.subn(" ", text)
    counts["cues_removed"] += n
    text = " ".join(text.split())
    started_upper = text[:1].isupper()

    def drop_filler(match):
        if match.group("w").isupper():          # "ER" is the emergency room, not a hesitation
            return match.group(0)
        counts["fillers_removed"] += 1
        return (match.group("p") if match.group("p") in ".!?" else "") + " "

    text = _FILLER.sub(drop_filler, text)

    def collapse(match):
        if match.group(1).lower() in _KEEP_REPEATS:
            return match.group(0)
        counts["repeats_removed"] += len(_words(match.group(0))) - 1
        return match.group(1)

    text = _REPEAT.sub(collapse, text)
    text = _LOWER_I.sub("I", text)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", " ".join(text.split()))
    text = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", text)      # ", ," left where a filler was
    text = re.sub(r"^[,;:.\s]+", "", text).strip()
    if started_upper and text[:1].islower():
        text = text[0].upper() + text[1:]
    return text, counts


# ---------------------------------------------------------------- segments

def _split_turns(segment: dict) -> list[dict]:
    """A caption containing ">>" holds several speaker turns: split it there, sharing out its time
    by word count. Each piece records whether a speaker change starts it."""
    text = segment["text"]
    if ">>" not in text:
        return [{**segment, "_change": False}]
    pieces = [(i > 0 or text.lstrip().startswith(">>"), p.strip()) for i, p in enumerate(_TURN.split(text))]
    pieces = [(change, p) for change, p in pieces if p]
    if not pieces:
        return []
    start = float(segment["start"])
    end = segment.get("end")
    span = (float(end) - start) if end is not None and float(end) > start else None
    total = sum(len(p.split()) for _, p in pieces)
    out, done = [], 0
    for change, piece in pieces:
        piece_start = start + span * done / total if span else start
        done += len(piece.split())
        part = {**segment, "text": piece, "start": round(piece_start, 3), "_change": change}
        if span:
            part["end"] = round(start + span * done / total, 3)
        out.append(part)
    return out


def _ends_sentence(text: str) -> bool:
    return text[-1:] in ".!?" and not _ABBREVIATION.search(text)


def _overlap(previous: list[str], current: list[str]) -> int:
    """How many leading words of this caption repeat the end of the previous one. Rolling
    ("karaoke") auto-captions repeat the previous line before adding new words."""
    for m in range(min(len(previous), len(current)), 0, -1):
        if previous[-m:] == current[:m] and (m >= 3 or m == len(previous) >= 2):
            return m
    return 0


def _repair_times(segments: list[dict], counts: Counter) -> None:
    """Give every segment an end inside [its start, the next segment's start]. A missing or
    backwards end is estimated at a speaking pace of 2.5 words a second."""
    for i, seg in enumerate(segments):
        nxt = segments[i + 1]["start"] if i + 1 < len(segments) else None
        start, end = seg["start"], seg.get("end")
        limit = nxt if nxt is not None and nxt >= start else None
        if end is None or end < start or (end == start and (limit is None or limit > start)):
            estimate = start + max(1.0, len(seg["text"].split()) / 2.5)
            fixed = min(estimate, limit) if limit is not None else estimate
        elif limit is not None and end > limit + 0.001:
            fixed = limit
        else:
            continue
        fixed = round(fixed, 3)
        if fixed != end:
            seg["end"] = fixed
            counts["timestamps_repaired"] += 1


def normalize(segments: list[dict]) -> tuple[list[dict], dict]:
    """Clean a timed transcript. Segments without a start time are returned unchanged."""
    if not segments or any(s.get("start") is None for s in segments):
        return segments, {}
    counts = Counter()
    ordered = sorted(segments, key=lambda s: float(s["start"]))
    if ordered != list(segments):
        counts["reordered"] = 1
    ordered = [{**seg, "start": max(0.0, float(seg["start"])), "text": html.unescape(seg.get("text") or ""),
                **({"end": float(seg["end"])} if seg.get("end") is not None else {})} for seg in ordered]
    _repair_times(ordered, counts)      # before splitting turns, which shares out each segment's time
    pieces = [piece for seg in ordered for piece in _split_turns(seg)]

    out, speaker, turn, labelled, previous_turn = [], None, 0, False, None
    for seg in pieces:
        text = " ".join(_TAG.sub(" ", seg["text"]).split())
        name, text = _label(text)
        change, new_turn = seg.pop("_change"), False
        if "turn" in seg:                   # already normalised once: keep the turns it found
            labelled = True
            given = seg.pop("turn")
            change = change or (previous_turn is not None and given != previous_turn)
            previous_turn = given
        if seg.get("speaker"):              # a WebVTT voice tag, or a label found by an earlier run
            name = seg["speaker"]
        if change or name:
            labelled = True
            new_speaker = name or None      # an unnamed ">>" is a new speaker we can't name
            if change or new_speaker != speaker:
                new_turn = bool(out)
                speaker = new_speaker
        text, removed = clean_text(text)
        counts.update(removed)
        if not text:
            counts["segments_dropped"] += 1
            continue
        if out and not new_turn:   # a new speaker repeating the last words ("Yes." "Yes.") is not an echo
            prev = out[-1]
            prev_words, cur_words = _words(prev["text"]), _words(text)
            if cur_words == prev_words:                       # the same caption repeated
                prev["end"] = max(prev.get("end") or prev["start"], seg.get("end") or seg["start"])
                counts["duplicates_merged"] += 1
                continue
            # Rolling captions are unpunctuated; a punctuated transcript repeating a phrase means it.
            m = 0 if _ends_sentence(prev["text"]) else _overlap(prev_words, cur_words)
            if m:
                tokens = text.split()
                kept, seen = [], 0
                for tok in tokens:                            # drop the first m spoken words
                    if seen < m and re.sub(r"[^\w']", "", tok.lower()):
                        seen += 1
                        continue
                    kept.append(tok)
                text = " ".join(kept)
                counts["overlaps_removed"] += 1
                if not text:
                    prev["end"] = max(prev.get("end") or prev["start"], seg.get("end") or seg["start"])
                    continue
        turn += new_turn
        if text[:1].islower() and (not out or new_turn or _ends_sentence(out[-1]["text"])):
            text = text[0].upper() + text[1:]                 # auto-captions are often all lower case
        seg["text"] = text
        seg.pop("speaker", None)
        if speaker:
            seg["speaker"] = speaker
        if labelled:
            seg["turn"] = turn
        out.append(seg)
    if labelled:                      # captions marked speakers: number turns from the very first
        for seg in out:
            seg.setdefault("turn", 0)
    for seg in out:
        seg.setdefault("page", None)
    _repair_times(out, counts)
    report = {"segments_in": len(segments), "segments_out": len(out),
              **{k: counts[k] for k in ("fillers_removed", "repeats_removed", "cues_removed", "overlaps_removed",
                                         "duplicates_merged", "segments_dropped", "timestamps_repaired", "reordered")}}
    return out, report


def speakers(segments: list[dict], transcript_source: str | None = None) -> dict:
    """Who speaks, for how long and how often the speaker changes."""
    turns = {s["turn"] for s in segments if "turn" in s}
    if not turns:
        note = ("Whisper does not identify speakers, so this transcript has no speaker labels."
                if transcript_source == "whisper" else "The transcript does not mark speakers.")
        return {"source": None, "turns": 0, "people": [], "note": note}
    seconds, count = Counter(), Counter()
    for s in segments:
        if s.get("speaker"):
            count[s["speaker"]] += 1
            seconds[s["speaker"]] += max(0.0, (s.get("end") or s["start"]) - s["start"])
    return {"source": "caption labels", "turns": len(turns),
            "people": [{"name": n, "segments": count[n], "seconds": round(seconds[n], 1)} for n, _ in seconds.most_common()],
            "note": None if count else "The captions mark where the speaker changes but don't name the speakers."}


# ---------------------------------------------------------------- topic sections

BLOCK_WORDS = 20          # TextTiling "pseudo-sentence" size
WINDOW_BLOCKS = 6         # blocks compared on each side of a candidate boundary (~120 words)
MIN_SECTION_WORDS = 120
MIN_SECTION_SECONDS = 45.0
WORDS_PER_SECTION = 180   # at most one section per this many words …
MAX_SECTIONS = 12         # … and never more than this
_INTRO = re.compile(r"\b(?:welcome|hello|hi (?:everyone|everybody|all|there)|good (?:morning|afternoon|evening)|"
                    r"today,? we(?:'re| are| will|'ll)?|in this (?:lecture|video|lesson|session|talk|class|course)|"
                    r"let's (?:get started|begin|start))\b", re.I)
_RECAP = re.compile(r"\b(?:to (?:summari[sz]e|sum up|recap|conclude)|in (?:summary|conclusion)|let's recap|"
                    r"to wrap up|that's (?:all|it) for (?:today|now)|see you next)\b", re.I)


def clock(seconds: float) -> str:
    """00:00, 08:40, 1:02:03 — the outline's time format."""
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def format_outline(sections: list[dict]) -> list[str]:
    return [f"{clock(s['start'])}–{clock(s['end'])} → {s['title']}" for s in sections]


def _end(segments: list[dict], duration: float | None) -> float:
    last = segments[-1]
    return float(max(duration or 0.0, last.get("end") or last["start"]))


def _from_chapters(chapters: list[dict], end: float) -> list[dict]:
    marks = sorted((float(c["start"]), " ".join(str(c.get("title") or "").split())) for c in chapters
                   if c.get("start") is not None)
    sections = []
    for i, (start, title) in enumerate(marks):
        stop = marks[i + 1][0] if i + 1 < len(marks) else max(end, start)
        if stop > start or i + 1 == len(marks):
            sections.append({"start": round(start, 3), "end": round(stop, 3), "title": title or f"Part {i + 1}",
                             "method": "chapters"})
    return sections


def _blocks(segments: list[dict]) -> list[dict]:
    """Group the transcript into ~BLOCK_WORDS pseudo-sentences, each starting on a segment."""
    blocks, current = [], None
    for seg in segments:
        if current is None:
            current = {"start": seg["start"], "segments": [], "words": 0}
        current["segments"].append(seg)
        current["words"] += len(seg["text"].split())
        if current["words"] >= BLOCK_WORDS:
            blocks.append(current)
            current = None
    if current:
        blocks.append(current)
    for b in blocks:
        b["stems"] = Counter(offline.stem(w) for s in b["segments"] for w in offline.content_words(s["text"]))
    return blocks


def _cosine(a: Counter, b: Counter) -> float:
    dot = sum(v * b[k] for k, v in a.items() if k in b)
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return dot / norm if norm else 0.0


def _depths(blocks: list[dict]) -> list[float]:
    """Depth score at each gap between blocks: how far cohesion dips there below the peaks either side."""
    sims = []
    for g in range(1, len(blocks)):
        left, right = Counter(), Counter()
        for b in blocks[max(0, g - WINDOW_BLOCKS):g]:
            left.update(b["stems"])
        for b in blocks[g:g + WINDOW_BLOCKS]:
            right.update(b["stems"])
        sims.append(_cosine(left, right))
    smooth = [sum(sims[max(0, i - 1):i + 2]) / len(sims[max(0, i - 1):i + 2]) for i in range(len(sims))]
    depths = []
    for i, s in enumerate(smooth):
        lpeak = s
        for v in reversed(smooth[:i]):
            if v < lpeak:
                break
            lpeak = v
        rpeak = s
        for v in smooth[i + 1:]:
            if v < rpeak:
                break
            rpeak = v
        depths.append((lpeak - s) + (rpeak - s))
    return depths


def _boundaries(blocks: list[dict], end: float) -> list[int]:
    """Indices of the blocks that start a new topic."""
    total = sum(b["words"] for b in blocks)
    limit = min(MAX_SECTIONS, total // WORDS_PER_SECTION)
    if limit < 2 or len(blocks) < 4:
        return []
    depths = _depths(blocks)
    mean = sum(depths) / len(depths)
    std = math.sqrt(sum((d - mean) ** 2 for d in depths) / len(depths))
    cutoff = max(mean - std / 2, 0.05)       # Hearst's liberal cutoff, with a floor for flat transcripts
    words_before = [0]
    for b in blocks:
        words_before.append(words_before[-1] + b["words"])

    def fits(chosen: list[int], k: int) -> bool:
        edges = sorted(chosen + [k])
        cuts = [0] + edges + [len(blocks)]
        times = [blocks[c]["start"] for c in cuts[:-1]] + [end]
        return all(words_before[b] - words_before[a] >= MIN_SECTION_WORDS for a, b in zip(cuts, cuts[1:])) and \
            all(t2 - t1 >= MIN_SECTION_SECONDS for t1, t2 in zip(times, times[1:]))

    chosen: list[int] = []
    for gap in sorted(range(len(depths)), key=lambda g: (-depths[g], g)):
        if depths[gap] < cutoff or len(chosen) >= limit - 1:
            break
        if fits(chosen, gap + 1):
            chosen.append(gap + 1)
    return sorted(chosen)


def _titles(groups: list[list[dict]]) -> list[str]:
    """Name each section after the terms that are frequent in it and rare in the others."""
    tops = [offline.keywords([{"text": s["text"]} for s in g], n=8) for g in groups]
    spread = Counter(offline.stem(t) for top in tops for t in {t for t, _ in top})
    titles = []
    for i, top in enumerate(tops):
        # A word that one of this section's own phrases contains ("learning" in "supervised learning")
        # gives way to the phrase.
        terms_here = [t for t, _ in top if not (" " not in t and any(t in p.split() for p, _ in top if " " in p))]
        distinct = [t for t in terms_here if spread[offline.stem(t)] == 1] or terms_here
        terms = []
        for term in distinct:
            if not any(term in t or t in term for t in terms):
                terms.append(term)
            if len(terms) == 2:
                break
        name = " & ".join(t[0].upper() + t[1:] for t in terms) or f"Part {i + 1}"
        opening = " ".join(s["text"] for s in groups[i][:6])
        closing = " ".join(s["text"] for s in groups[i][-6:])
        if i == 0 and _INTRO.search(opening):
            name = f"Introduction: {name}" if terms else "Introduction"
        elif i == len(groups) - 1 and i > 0 and _RECAP.search(closing):
            name = f"Recap: {name}" if terms else "Recap"
        titles.append(name)
    return titles


def outline(segments: list[dict], chapters: list[dict] | None = None, duration: float | None = None) -> list[dict]:
    """Topic sections of a timed transcript, in order, covering it from its first word to its end."""
    timed = [s for s in segments if s.get("start") is not None and s.get("text")]
    if not timed:
        return []
    end = _end(timed, duration)
    if chapters and len([c for c in chapters if c.get("start") is not None]) >= 2:
        return _from_chapters(chapters, end)
    blocks = _blocks(timed)
    cuts = [0] + _boundaries(blocks, end) + [len(blocks)]
    groups = [[s for b in blocks[a:b] for s in b["segments"]] for a, b in zip(cuts, cuts[1:])]
    titles = _titles(groups)
    sections = []
    for i, group in enumerate(groups):
        stop = groups[i + 1][0]["start"] if i + 1 < len(groups) else end
        sections.append({"start": round(float(group[0]["start"]), 3), "end": round(float(stop), 3),
                         "title": titles[i], "method": "lexical"})
    if sections[0]["start"] < 1.0:      # speech starting within the first second: the outline starts at 00:00
        sections[0]["start"] = 0.0
    return sections


def process(segments: list[dict], chapters: list[dict] | None = None, duration: float | None = None,
            transcript_source: str | None = None) -> tuple[list[dict], dict]:
    """Normalise a timed transcript and describe its structure. Untimed text is returned unchanged
    with no details."""
    cleaned, report = normalize(segments)
    if not report:
        return segments, {}
    if not cleaned:
        return cleaned, {"normalization": report}
    sections = outline(cleaned, chapters, duration)
    return cleaned, {"normalization": report, "speakers": speakers(cleaned, transcript_source),
                     "outline": sections, "outline_method": sections[0]["method"] if sections else None}
