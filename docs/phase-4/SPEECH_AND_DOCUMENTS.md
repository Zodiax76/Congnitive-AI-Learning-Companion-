# Phase 4 — Speech & document intelligence

Phase 3 turned every source into segments that keep their exact location. Phase 4 turns those raw
segments into **machine-readable knowledge**: a clean transcript with its speakers and topic sections,
documents read by their structure, and chunks that carry the metadata RAG needs. The brief splits
the phase into three parts:

| Brief part | Status | Where it is implemented |
|---|---|---|
| Speech processing: speech-to-text, timestamps, segment detection, speakers where supported, transcript normalisation | ✅ built and tested (this document, §§1–6) | [`companion/speech.py`](../../companion/speech.py), called by [`services/learning/pipeline.py`](../../services/learning/pipeline.py) |
| Document processing: headings, paragraphs, tables, lists, figures, page numbers, references | ⏳ next slice | |
| Semantic chunking with metadata (`document_id`, `lecture_id`, `chapter_id`, `page_number`, `timestamp_start/end`, `source_type`, `topic`) | ⏳ after document processing | |

## 1. Where it runs

Speech processing runs **in the pipeline worker, at the end of `lesson.ingest`**, on every timed
transcript, whatever produced it: Whisper (audio/video uploads and caption-less YouTube videos),
YouTube captions, and uploaded `.srt`/`.vtt` files. PDFs and plain text are not touched.

```
lesson.ingest ──▶ extract (Phase 3: Whisper / captions / subtitles)
              ──▶ speech.process()                     status: "Cleaning the transcript and finding its topics"
                    normalize()  → clean segments      (one per spoken caption, timestamps kept)
                    speakers()   → who speaks, turns
                    outline()    → topic sections      (chapters, else lexical cohesion)
              ──▶ lessons.segments ← cleaned segments
                  lessons.source_meta.speech ← {normalization, speakers, outline, outline_method}
              ──▶ lesson.index → lesson.generate (unchanged)
```

Because the cleaned segments replace the raw ones *before* indexing, search passages, notes, quiz
explanations and chat citations all use the clean text, and every timestamp they cite still points
at the same moment.

**Idempotent.** `normalize()` run on its own output changes nothing. The queue delivers a job at least
once, so a re-run ingest must give the same result; a test checks this on a deliberately messy
transcript.

## 2. Speech-to-text and timestamps

Speech-to-text is Phase 3's local faster-whisper `base`, unchanged: voice-activity detection,
language detection, and a `start` and `end` per segment in seconds. Phase 4 makes the timestamps
**complete and consistent for every timed source**:

- **Subtitle files keep their end times and milliseconds.** Before, `.srt`/`.vtt` parsing kept only
  each cue's start, rounded down to the second, so a caption at 65.5 s seeked to 65 s and every end
  had to be guessed. Both are now kept, and short WebVTT stamps (`00:05.5`) are read.
- **Repair.** After normalisation, every segment's `end` lies between its own start and the next
  segment's start. A missing or backwards end is estimated at 2.5 words a second (capped at the next
  start); an end that runs past the next start is cut back to it; segments out of order are sorted;
  negative starts become 0.
- **The SRT export uses the real end times.** Before, it ran each caption up to the next one, so a
  pause in the lecture showed the previous caption on screen. Lessons from before Phase 4, which have
  no end times, still export as before.

## 3. Transcript normalisation

Each rule has a guard against the false positive it would otherwise cause. Each guard has a test.

| Rule | Example | Guard |
|---|---|---|
| Caption markup removed | `<c.colorE5E5E5>really</c>` → `really` | — |
| HTML entities decoded (YouTube returns `&gt;&gt;`, `&#39;`) | `o&#39;clock` → `o'clock` | — |
| Sound cues removed | `[Music]`, `(applause)`, `♪ la la ♪` | only the listed words in round brackets, so `(see figure 2)` stays |
| Hesitations removed | `um`, `uh`, `erm`, `er`, `hmm` | not `mm` (millimetres), not `ER` in capitals, not `uh-huh` |
| Stutters collapsed | `the the` → `the` | words often repeated on purpose are kept: `that that`, `had had`, `very very`, `no no`… |
| Rolling-caption echo removed | auto-captions repeating the previous line before adding words | only when the previous caption doesn't end a sentence: a punctuated transcript that repeats a phrase (`…by the learning rate.` / `The learning rate is…`) means it |
| Exact repeats merged | the same caption twice in a row: the first one's end time is extended | not when the speaker changes (`>> Are you ready?` / `>> Are you ready?`) |
| Casing | `i think` → `I think`; the first word, and the first after a sentence or speaker change, capitalised | not `i.e.`; not after `e.g.`, `Dr.`, `Fig.` and similar abbreviations |
| Spacing | `fast , isn't it ?` → `fast, isn't it?` | — |
| Empty captions dropped | a caption that was only `[Music]` | if *nothing* spoken is left, the lesson fails with *"the transcript has no spoken words once caption cues such as [Music] are removed"* |

Normalisation keeps **one output segment per spoken caption**. A segment is split only where a
speaker-change marker sits inside it (§4), and dropped only when nothing spoken is left, so no
citation moves. What was done is counted in `source_meta.speech.normalization`:

```json
{"segments_in": 57, "segments_out": 57, "fillers_removed": 12, "repeats_removed": 0, "cues_removed": 0,
 "overlaps_removed": 0, "duplicates_merged": 0, "segments_dropped": 0, "timestamps_repaired": 0, "reordered": 0}
```

The lesson page shows it as *"Cleaned: Removed or repaired: 12 hesitations"*.

## 4. Speaker information "where supported"

**faster-whisper does not identify speakers**, so a Whisper transcript has none. The lesson says so:
*"Whisper does not identify speakers, so this transcript has no speaker labels."* Speaker
diarisation would need a separate model (for example pyannote), which is a large download, and
Hugging Face is blocked on the development network. It is listed under §7.

Captions often *do* mark speakers, and those markers are used:

| Marker | Where it comes from | Result |
|---|---|---|
| `>>` | broadcast and YouTube captions: "the speaker changes here" | a new turn with an unnamed speaker; a caption containing `>>` is split there, its time shared out by word count |
| `PROFESSOR:`, `DR RAO:`, `SPEAKER 2:` | human-made captions (for example university lecture captions) | a named speaker, written in title case (`Professor`, `Dr Rao`, `Speaker 2`) |
| `<v Dr Rao>` | WebVTT voice tags | a named speaker. A cue where the voice changes becomes one segment per voice |

Names must be in capitals (or be `Speaker N`), so an ordinary sentence such as *"Note: switches use
frames"* is never read as a speaker. A named speaker carries forward until the next marker. Segments
get `speaker` (when known) and `turn` (a number that goes up at every change).
`source_meta.speech.speakers` holds each person's speaking time and the number of turns. The
transcript shows a small speaker heading at each change.

## 5. Segment detection: topic sections

The brief's example is an outline of the lecture:

```
00:00–02:15 → Introduction
02:15–08:40 → OSI Model
```

`outline()` produces exactly this (`speech.format_outline()` renders it in that form). The sections
cover the transcript from its first word to its end, with no gaps or overlaps.

**From the video's chapters** when a YouTube video has at least two. Their titles are used as they
are; each section ends where the next chapter starts, and the last ends at the video's duration.
A single chapter says nothing about structure and is ignored.

**Otherwise, from the transcript's vocabulary**, using lexical-cohesion segmentation (TextTiling;
Hearst, 1997):

1. The transcript is grouped into pseudo-sentences of ~20 words, each starting on a caption so a
   boundary is always a real timestamp.
2. At every gap, the stemmed content words of the ~120 words before it are compared with the ~120
   words after it (cosine similarity), and the curve is smoothed.
3. Each gap's **depth score** says how far the similarity dips there below the peaks on either side.
   A topic change is where the words in use stop overlapping.
4. The deepest gaps become boundaries if they pass Hearst's cutoff (mean − σ/2, with a floor so a
   single-topic lecture isn't cut up), and every section keeps at least 120 words and 45 seconds.
   There is at most one section per 180 words, and never more than 12.
5. Each section is named after the terms that are frequent in it and rare in the others. The offline
   engine's keyword extractor is used, preferring a phrase over a word it contains (*Supervised
   learning*, not *Learning*). The first section is called *Introduction: …* when it opens with
   *welcome*, *today we…*, *in this lecture* and the like. The last is called *Recap: …* when it
   closes with *to summarise*, *in conclusion*, *that's all for today*.

The bundled sample lecture is outlined as:

```
00:00–00:51 → Introduction: Machine learning & Rules
00:51–02:07 → Supervised learning & Grouping similar
02:07–03:39 → Learning rate & Gradient descent
03:39–05:20 → Test set & Folds
05:20–07:02 → Simpler models & Validation
```

On the page, the outline is in **Source details** with clickable start times. Each section's title
is also a heading in the transcript. YouTube chapters already had their own row, so for those the
headings are the only addition.

## 6. Verification

**Automated: 39 new tests** in [`tests/test_speech.py`](../../tests/test_speech.py), for 132 in the
suite, all passing with no network and no language model. The transcripts are written out in the
test, so every expected word, boundary and speaker is known.

| Area | Tests |
|---|---|
| Normalisation | 12 cleaning cases including each guard (`ER`, `5 mm`, `uh-huh`, `that that`, `i.e.`); counts; rolling-caption echoes and duplicates; a punctuated repetition kept; timestamp repair and reordering; cue-only captions dropped; nothing spoken; untimed text untouched; idempotence; the clean sample lecture keeps every word and timestamp |
| Speakers | `>>` splits a caption and shares its time; `NAME:` and `SPEAKER 2:` carry forward; `Note:` isn't a speaker; a new speaker repeating the last words is kept; no markers → no speakers, with the Whisper note; WebVTT voice tags, including two voices in one cue |
| Topic sections | a lecture with three known topics (networks, photosynthesis, astronomy): 3 sections, each boundary within 10 s of the true change, titles from the right vocabulary, no gaps; *Introduction*/*Recap* naming; chapters take precedence (blank and duplicate chapters handled); short and single-topic transcripts aren't cut up; minimum section length; the brief's `00:00–02:15 → Introduction` format, including hours |
| Pipeline | an uploaded `.vtt` is cleaned, outlined and has its speaker; a YouTube lesson is outlined by its chapters and its `&gt;&gt;` turns are found; a Whisper lesson says speakers aren't identified; captions with nothing spoken fail with a reason; text files are left alone |
| Timestamps | subtitle cues keep start and end to the millisecond; a backwards end isn't kept; the SRT export keeps pauses and still exports old lessons |

Three pieces of code were broken on purpose to confirm the tests catch it: the echo-removal guard
(2 tests failed), topic boundaries (3), and the new-speaker guard (1).

Two existing assertions were updated, because they expected the old, less exact subtitle times:
`test_units.py::test_srt_parsing` now expects `3723.5` s and end times, and `test_flow.py` expects
`(65.5, 69.0)` instead of `65`.

**Live, on the real multi-process platform** (gateway :8100, four services, one worker, offline
engine, Chromium through Playwright, in a cloud container): a 4-minute `.vtt` lecture on three topics,
with two speakers and 12 hesitations, was uploaded through the API and opened in the browser at 1280
and 390 px wide. The outline found the three topics at 0:00, 1:26 and 2:55 (the true changes are at
1:30 and 2:50). Speakers showed *"Dr Rao (4:08), Sam (0:09) · 3
turns"* and cleaning showed *"12 hesitations"*. The transcript had three topic headings and three
speaker headings. There was no horizontal scrolling at phone width and no console errors. The first
run reported 57 timestamps repaired, which exposed the subtitle end-time loss described in §2. After
the fix it reported none.

## 7. Limitations

- **No speaker diarisation for Whisper transcripts**: faster-whisper has none, and a diarisation
  model (pyannote) would be a large download from Hugging Face. Speakers come only from caption
  markers.
- Speaker names must be written in capitals in the caption text (or come from a WebVTT voice tag).
  Mixed-case labels such as `Dr Rao:` inside the text are not recognised, to avoid reading
  `Note:` as a name. SRT's dash convention (`- Hi. - Hello.`) is not read.
- Topic segmentation is lexical: two topics that share most of their vocabulary may not be separated.
  Boundaries are accurate to one ~20-word block (about 8 s at a normal speaking pace).
- The outline does not yet seed the study kit's chapters, which the offline engine still splits by
  word count. That belongs to Phase 5 (learning-material generation).
- **Not run here**: real Whisper on real speech (no Whisper model in the cloud container), real
  YouTube captions (faked boundaries, as in Phase 3), a Mac, Docker.
