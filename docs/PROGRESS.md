# Progress against the project brief

The brief is *Cognitive AI Learning Companion.docx* (Phases 1–16 plus a dissertation structure). It
was handed over on Thursday 1 October 2026 with the instruction to work through it unattended until
Monday 5 October. This file is the place to start reviewing: one row per brief section, what was
built, the branch and commits, and what couldn't be verified.

Every section was developed on its own branch with checkpoint commits. Each was merged to `main` only
after the full test suite passed on a clean export *and* a live run of the real multi-process
platform (ports 8200–8205) went through it in a browser.

| § | Brief section | Status | Document |
|---|---|---|---|
| 1 | Requirements & system design | ✅ done before this run | [SRS](phase-1/SRS.md) |
| 2 | Enterprise architecture | ✅ done before this run | [Architecture](phase-2/ARCHITECTURE.md) |
| 3 | Multi-source ingestion | ✅ done before this run | [Ingestion](phase-3/INGESTION.md) |
| 4 | Speech & document intelligence | ✅ done on branch `cloud-weekend` (not merged to `main`): speech processing (cloud run 1), document processing (run 2), semantic chunking with metadata (run 3). Deferred: speaker diarisation of Whisper transcripts (needs a large Hugging Face model; speakers come from caption markers) | [Speech & documents](phase-4/SPEECH_AND_DOCUMENTS.md) |
| 5 | AI learning-material generation | 🔄 in progress on branch `cloud-weekend`: 5.1 summary levels and 5.2 chapter detection with links done (cloud run 4). Still to do: 5.3 glossary (first mention, related concepts), 5.4 flashcards at Bloom levels, 5.5 quiz types and difficulty | [Learning materials](phase-5/LEARNING_MATERIALS.md) |
| 6 | RAG lecture intelligence + RAG evaluation | ⏳ planned | |
| 7 | Bloom's taxonomy & adaptive learning | ⏳ planned | |
| 8 | Spaced-repetition engine (SM-2) | ⏳ planned | |
| 9 | Knowledge graph | ⏳ planned | |
| 10 | User & collaboration system | ⏳ planned | |
| 11 | Personal learning dashboard | ⏳ planned | |
| 12 | Security & privacy architecture | ⏳ planned | |
| 13 | Export & interoperability | ⏳ planned | |
| 14 | AI evaluation & research validation | ⏳ planned | |
| 15 | Enterprise observability | ⏳ planned | |
| 16 | Testing & quality assurance | ⏳ planned | |

## Decisions taken without being able to ask

Decisions that would normally have been checked with you are listed here, each with its reason, so
any of them can be reversed.

**Cloud weekend run 1 (1 Oct 2026, Phase 4 speech processing):**

- **Tests run on Python 3.12, not 3.11.** The pinned `numpy==2.5.3` has no build for 3.11, so
  `pip install -r requirements-dev.txt` fails there. The README now says 3.12+. `run.command` and
  `run.bat` still say 3.11 in their messages, and `run.command` would accept a lone `python3.11`.
  They were left alone because they are outside this slice. Either fix those messages, or pin
  numpy 2.4.x if 3.11 must be supported.
- **Speaker diarisation for Whisper is not attempted.** faster-whisper has none, and pyannote would
  be a large Hugging Face download. That breaks the "never download large models" rule here, and
  Hugging Face is blocked on your network. Speakers come from caption markers only, and a Whisper
  lesson says so.
- **Speaker names are recognised only in capitals** (`PROFESSOR:`), or from `Speaker N:` and WebVTT
  voice tags, so that `Note:` is never taken for a name.
- **Topic sections use TextTiling** (lexical cohesion), which runs offline and fast. Embedding-based
  segmentation would need the embedding model at ingest time. YouTube chapters, when there are two or
  more, always win.
- **Cleaned segments replace the raw ones** in `lessons.segments`, so notes and search use clean text.
  The raw text isn't kept separately: the original file or caption track is the record. Every
  timestamp is preserved.
- **Subtitle times now keep milliseconds and end times.** This changed two existing test assertions
  (`test_units.py::test_srt_parsing`, one line in `test_flow.py`) from whole seconds to exact times.

**Cloud weekend run 2 (1 Oct 2026, Phase 4 document processing):**

- **Rules, not a layout model.** Block kinds come from font size and weight, alignment, image boxes
  and text patterns (`companion/docstruct.py`). Layout and table-structure models are large
  downloads, which the "never download large models" rule and your network rule out.
- **Page numbers and running headers/footers are removed from the segments**, not just labelled,
  so they never reach search, notes or quizzes. What was removed is counted in
  `source_meta.structure.removed`, and the printed page number is kept as `page_label`. A running
  header must be short (≤ 12 words), not heading-sized, and not a body-size sentence ending in a full
  stop. This is so that templated text and repeated chapter titles stay.
- **Table captions are merged into their table** (the segment's text starts with the caption), so
  a search for "Table 1" finds the table itself. Figure captions become the figure's text.
- **Images with no caption and no text on them get no segment** (they have no text to search). They
  are still listed in `structure.figure_list`.
- **`source_meta.paragraphs` still counts all blocks**, as in Phase 3, so older code and tests
  keep working. The worker's progress line now says "blocks" instead.

**Cloud weekend run 3 (1–2 Oct 2026, Phase 4 semantic chunking):**

- **Chunking lives in the RAG service**, which owns the vector database; the worker sends it the
  lesson's context (`document_id`, `source_type`, speech outline). Search of unindexed lessons and
  chat's keyword fallback use the same chunker.
- **`document_id` names the content, `lecture_id` the lesson.** An upload's id is `sha256:` + 16
  hex digits of the file, a video's is `youtube:<id>`, so the same file in two lessons shares it.
  `chapter_id` is `<lecture_id>:<n>` so that it is unique on its own.
- **The chapter of a PDF is the first heading level that varies.** A title that opens every page's
  headings is not a chapter. For media, a chapter is an outline section.
- **Passages still never span two pages** (kept from Phase 3, so a citation names one page), and
  short subsections are not merged into their neighbours, so each passage's topic stays exact.
- **Sizes: 120-word target, 40–200 words, cut by lexical cohesion.** Embedding-based cuts would
  make passages depend on the installed embedding model.
- **The section path is embedded with the passage** (*Thermodynamics › 1 Entropy* + text) when the
  passage doesn't already open with its heading. The stored and quoted text is unchanged.
- **Old indexes are rebuilt automatically when a worker starts** (`CHUNKER_VERSION` 2). A
  rebuild-only `lesson.index` job no longer sets the lesson to *indexing* and back, so learners never
  see a ready lesson go busy. Before this, nothing called that path.
- **Metadata filtering in retrieval is left to Phase 6.** The fields are stored and returned, but
  search doesn't filter on them yet.

**Cloud weekend run 4 (2 Oct 2026, Phase 5 summaries and chapters):**

- **Chapters follow the source's structure; the model only summarises them.** When the structure
  gives two or more chapters (PDF headings, video chapters, the speech outline), the local model is
  given them and cannot move them. Its titles are used only for lexical chapters, whose own titles
  are keyword pairs.
- **Short plain text is one chapter** in the offline engine (it used to be forced into at least three
  slices). With the local model, its own sections are still used when they start at real locators.
- **Tables, figures, captions, headings and reference entries are left out of summaries, concepts,
  quizzes and flashcards** (they are still searchable and shown in the transcript). This also does the
  "keep references out of flashcards and quizzes" item run 3 left for Phase 5.
- **Chapters store counts of questions and flashcards, not copies**, so no database change was needed.
- **The existing `summary` field keeps its meaning** (the overall paragraph); `executive_summary` and
  `detailed_summary` are new fields, so lessons generated before this phase still display. They get
  the new fields when regenerated; nothing regenerates them automatically, because that would replace
  learners' quiz answers and card reviews (`store_pack` deletes them).
- **Prompt version `2026-10-02.1`**: the outline schema gained two required fields.

## Couldn't be verified on this PC

**From the cloud weekend runs** (a Linux container: no Whisper model, no Ollama, no GPU, YouTube not
used):

- Phase 4 speech processing on **real Whisper output**: tested with a fake Whisper and with
  hand-written transcripts only.
- Phase 4 on **real YouTube auto-captions** (rolling echoes, `&gt;&gt;` markers): the shapes are
  reproduced in tests from the youtube-transcript-api format; no real video was fetched.
- Phase 4 document processing on **real lecture PDFs** (slides, papers, scanned handouts): tested
  only on PDFs generated with fpdf2 and on hand-placed lines. Real documents will have layouts the
  rules don't cover; the limitations are in §9 of the phase document.
- Phase 4 semantic chunking with a **real embedding model** (`nomic-embed-text` through Ollama):
  tested with a toy embedder only. Whether embedding the section path improves retrieval on real
  lectures is untested; Phase 6's RAG evaluation should measure it.
- The background rebuild of old indexes on **your existing library** (lessons indexed by Phase 3 on
  your PC): checked on a fresh platform with two lessons made to look old, not on a real Qdrant
  folder from Phase 3.
- Phase 5 summaries and chapters from the **real local model** (gemma3:4b): tested with a faked
  model only. Whether it follows the given chapter list, and how often `repairs.chapters_filled` is
  needed, should be checked on your PC with a real lecture.
- Phase 5 chapter detection on **real lecture PDFs and real YouTube chapters**: tested on the
  generated Phase 4 notes, the bundled sample and written transcripts only.
- The browser check used the offline engine on the real multi-process platform in headless
  Chromium, not your Windows PC, a Mac or Docker.

- YouTube and Hugging Face are blocked on this network.
- There is no Mac, no Docker and no usable GPU (a GT 710).
