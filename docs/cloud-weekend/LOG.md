# Cloud weekend log

One entry per unattended run on branch `cloud-weekend`. The newest is at the bottom.

## Run 1 — Thursday 1 October 2026, 11:50–12:15 UTC

**Slice:** Phase 4, part 1 of 3: **speech processing** (speech-to-text, timestamps, segment
detection, speaker information where supported, transcript normalisation).

**Done:**
- `companion/speech.py`, new. It normalises transcripts (markup, entities, sound cues, hesitations,
  stutters, rolling-caption echoes, duplicates, casing, spacing, timestamp repair) and is idempotent.
  It reads speakers from caption markers (`>>`, `NAME:`, `Speaker N:`, WebVTT voices). It outlines
  topics from YouTube chapters, otherwise by TextTiling, naming each section and marking
  Introduction and Recap.
- The pipeline runs it at the end of `lesson.ingest` for every timed transcript and stores the
  result in `source_meta.speech`. A transcript with nothing spoken fails with a reason.
- `.srt`/`.vtt` parsing keeps end times, milliseconds and WebVTT voice tags. The SRT export uses
  the real end times.
- Lesson page: the outline, speakers and a cleaning summary in Source details, plus topic and
  speaker headings in the transcript.
- `docs/phase-4/SPEECH_AND_DOCUMENTS.md`. Updated: README, PROGRESS.

**Tests:** 132 passed, 0 failed (93 before, plus 39 in `tests/test_speech.py`). Three mutation
checks were run, and each one made tests fail. Two existing assertions were updated to the more exact
subtitle times (see PROGRESS, decisions).

**Live check:** the real multi-process platform (offline engine) in headless Chromium at 1280 and
390 px. A 3-topic, 2-speaker `.vtt` came out outlined, cleaned and with its speakers, with no console
errors and no horizontal scroll. This check found the subtitle end-time loss, which was then fixed
and re-checked.

**Next (run 2):** Phase 4 part 2, **document processing**: in `companion/pdfdoc.py`, classify
PDF blocks as heading, paragraph, list, table, figure (caption), page number/header/footer, or
reference. Use font size and weight from pypdfium2, positions repeated across pages, and list and
reference patterns. Test it with fpdf2-generated PDFs. Then part 3, **semantic chunking with the
brief's metadata** (`document_id`, `lecture_id`, `chapter_id`, `page_number`, `timestamp_start/end`,
`source_type`, `topic`), using this run's outline for `topic`/`chapter_id` on media. Only then mark
Phase 4 done.

**Couldn't be verified:** real Whisper output, real YouTube captions, a Mac, Docker, the owner's
Windows PC. The tests ran on Python 3.12 because the pinned numpy needs it (see PROGRESS).
