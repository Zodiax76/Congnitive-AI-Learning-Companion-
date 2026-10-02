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

## Run 3 — Thursday 1 October 2026, 22:51–23:10 UTC

**Slice:** Phase 4, part 3 of 3: **semantic chunking with metadata**. With this, **Phase 4 is done**.

**Done:**
- `companion/chunking.py`, new. It runs the brief's four steps. Structural segmentation: a PDF's
  headings (a chapter is the first level that varies) or a recording's speech-outline sections.
  Semantic segmentation: a section over 200 words is cut at the gap of lowest lexical cohesion near
  the 120-word target, tables, lists, figures and reference entries are kept whole, and a passage
  never spans two pages. Chunk creation keeps every word once and in order, and each heading stays
  with its text. Metadata: `document_id`, `lecture_id`, `chapter_id`, `chapter`, `page_number`,
  `page_label`, `timestamp_start/end`, `source_type`, `topic`, `section_path`, `kinds`, `speakers`,
  `words`.
- The RAG service chunks with it, embeds each passage under its section path, and stores the
  metadata in Qdrant payloads and in a new SQLite `meta` column (migration). Search hits return it.
  Chat passages name their topic, and the keyword fallbacks use the same chunks.
- The pipeline sends `document_id`, `source_type` and the speech outline, and records
  `source_meta.chunking`. `pipeline.reindex_stale()` runs at worker start and rebuilds lessons
  indexed by an older chunker without changing their status or study kit.
- Lesson page, Source details: a new row, *"5 passages in 3 chapters · about 40 words each"*.
- Phase document §7 (semantic chunking), §8.3 (verification) and §9 limitations. README features
  and PROGRESS are updated, with Phase 4 marked done, plus decisions and unverified items.

**Tests:** 195 passed, 0 failed (157 before, plus 38 in `tests/test_chunking.py`). Six mutation
checks were run. Five failed tests at once. The sixth (ignoring cohesion) broke nothing at first, so
a test with the topic change far from the target size was added; with it, that mutation fails 1 test.
A guard that could never be reached was removed.

**Live check:** the real multi-process platform (offline engine, no embedding model). An uploaded
PDF gave 5 passages in 3 chapters. Both lessons' chunking records were then deleted and the platform
restarted. The worker queued and rebuilt both, and they stayed *ready*. The new row was checked in
headless Chromium at 1280 and 390 px: no horizontal scroll, no console errors.

**Next (run 4):** Phase 5, **AI learning-material generation**. Read the brief's Phase 5 first
(summary levels: executive, detailed, chapter; then the rest of 5.x). A good first slice is
**chapter summaries built from Phase 4's structure**: the speech outline and PDF chapters should
seed the study kit's chapters in place of the offline engine's word-count split (`offline.split_sections`).
Reference entries should be kept out of flashcards and quizzes. Both are noted in §9 of the phase 4
document.

**Couldn't be verified:** chunking with a real embedding model (toy embedder only), the rebuild on
a real Phase 3 Qdrant folder, and still no real Whisper, real YouTube, real lecture PDFs, Mac,
Docker or the owner's Windows PC.

## Run 4 — Friday 2 October 2026, 04:51–05:20 UTC

**Slice:** Phase 5, part 1: **5.1 summary generation and 5.2 automatic chapter detection** (with each
chapter linked to its transcript, timestamps, summary, concepts, questions and flashcards).

**Done:**
- `companion/chapters.py`, new. Chapters follow Phase 4's structure: PDF headings (the same numbers
  as the search passages' `chapter_id`), the video's chapters or speech outline, else lexical
  cohesion on untimed text (cuts snapped to a nearby subheading, which then names the chapter), else
  one chapter. They partition the segments exactly. `link()` gives every concept, glossary term and
  detailed-summary entry its chapter, and every chapter its concepts, terms, question and flashcard counts.
- Offline engine: chapter summaries (1–3 central statements from that chapter) and points, a new
  `executive_summary` and a concept-by-concept `detailed_summary`. Headings, references, tables,
  figures and captions are no longer summarised or turned into concepts, questions or cards.
  Repeated sentences and the lecturer's questions are skipped.
- Local model: it is given the known chapters (`## Chapter` lines plus a list in the prompt), and
  repair keeps the structure's titles, ranges and pages, fills skipped chapters, and checks the new
  summary levels and their inline locators. Prompt version `2026-10-02.1`.
- The pipeline passes the speech outline to generation. Notes, the PDF report, the Overview tab
  (*In brief*, *Detailed summary*) and the Chapters tab (method, time range or pages, concepts,
  *Read it in the transcript*, *Practice: N questions · M flashcards*) show it.
- `docs/phase-5/LEARNING_MATERIALS.md`, new. Updated: README, PROGRESS, Phase 4 §9.

**Tests:** 240 passed, 0 failed (195 before, plus 45 in `tests/test_generation.py`). No existing test
changed. Ten mutation checks: six failed tests at once; four didn't, which led to a real fix (cuts
landing a line from a subheading), two new assertions and one redundant step removed.

**Live check:** the real multi-process platform (offline engine) in headless Chromium at 1280 and
390 px, with the sample lecture (5 lexical chapters) and the Phase 4 notes PDF (3 heading chapters).
Chapter links scrolled the transcript; the PDF report downloaded; no horizontal scroll, no console errors.

**Next (run 5):** Phase 5.3, **glossary**: each term with its definition, **first mention**
(the first locator where the term is used, not where it is defined) and **related concepts** (from
the knowledge-graph relations and co-occurrence), plus better term choice when a source defines few
terms (keyword pairs such as "turns part" fill the list today, see Phase 5 §7). The local model's
`CONCEPTS_SCHEMA` glossary would need `related` too. Then 5.4 (flashcards at Remember to Evaluate,
with source references) and 5.5 (the seven question types and four difficulty levels). Only then
mark Phase 5 done.

**Couldn't be verified:** the real local model writing chapter summaries (faked here), real lecture
PDFs and YouTube chapters, real Whisper, a Mac, Docker, the owner's Windows PC.
