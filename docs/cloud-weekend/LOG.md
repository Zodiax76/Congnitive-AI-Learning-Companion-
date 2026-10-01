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

## Run 2 — Thursday 1 October 2026, 16:51–17:25 UTC

**Slice:** Phase 4, part 2 of 3: **document processing** (headings, paragraphs, tables, lists,
figures, page numbers, references).

**Done:**
- `companion/docstruct.py`, new. It classifies every PDF block as heading (with a level), paragraph,
  list (items), table (rows and caption), figure (image box, caption, labels), caption or reference,
  using font size and weight, alignment, image positions and text patterns. It removes page numbers
  and running headers/footers and keeps the printed page number as `page_label`. Two-column pages are
  read column by column. Every block gets its `heading_path`, and References sections are split into
  entries.
- `companion/pdfdoc.py` now samples each line's font size and weight from pdfium and reads image
  boxes, then hands the pages to `docstruct.analyse`. Segments keep every Phase 3 field and add
  `kind` and the fields listed above. `source_meta.structure` holds counts, contents, figures and
  what was removed.
- Lesson page: blocks drawn by kind (headings, lists, tables, figures, references). Source details
  shows the structure, a contents list with page links, and what was left out.
- Phase document §6 (document processing), §7.2 (verification) and §8 (limitations). Updated: README,
  PROGRESS (decisions and unverified items).

**Tests:** 157 passed, 0 failed (132 before, plus 25 in `tests/test_documents.py`). Four mutation
checks (caption separator, list-marker context, column width, small-type footer rule): each one made
tests fail (2, 1, 7 and 1). The tests found one real false positive, which is now fixed: templated
text opening every page was being removed as a running header.

**Live check:** the real multi-process platform (offline engine) in headless Chromium at 1280 and
390 px. A 3-page generated PDF became ready with all six kinds, and the page drew them with
structure, contents and "Left out" rows. There was no horizontal scroll. The only console errors
were two 401s from loading the page before the account existed.

**Next (run 3):** Phase 4 part 3, **semantic chunking with the brief's metadata**: structural, then
semantic segmentation, then chunks with `document_id`, `lecture_id`, `chapter_id`, `page_number`,
`timestamp_start/end`, `source_type`, `topic`. The chunker is `offline.build_units`/`build_chunks`,
and the RAG service's `chunks_for` and `platform_core/vectors.py` store passages. For PDFs, use
`kind` (keep a table or list whole, keep a heading with the text under it, never cross a top-level
heading) and `heading_path` for `chapter_id`/`topic`. For media, use `source_meta.speech.outline`.
Existing indexes need a re-index path (`index_lesson` with `then_generate: False` exists). Only then
mark Phase 4 done.

**Couldn't be verified:** real lecture PDFs (slides, papers, scans from a real scanner), only
generated ones; still no real Whisper, real YouTube, Mac, Docker or the owner's Windows PC.
