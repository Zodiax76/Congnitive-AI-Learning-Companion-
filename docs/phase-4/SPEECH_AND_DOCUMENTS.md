# Phase 4 — Speech & document intelligence

Phase 3 turned every source into segments that keep their exact location. Phase 4 turns those raw
segments into **machine-readable knowledge**: a clean transcript with its speakers and topic sections,
documents read by their structure, and chunks that carry the metadata RAG needs. The brief splits
the phase into three parts:

| Brief part | Status | Where it is implemented |
|---|---|---|
| Speech processing: speech-to-text, timestamps, segment detection, speakers where supported, transcript normalisation | ✅ built and tested (§§1–5) | [`companion/speech.py`](../../companion/speech.py), called by [`services/learning/pipeline.py`](../../services/learning/pipeline.py) |
| Document processing: headings, paragraphs, tables, lists, figures, page numbers, references | ✅ built and tested (§6) | [`companion/docstruct.py`](../../companion/docstruct.py), fed by [`companion/pdfdoc.py`](../../companion/pdfdoc.py) |
| Semantic chunking with metadata (`document_id`, `lecture_id`, `chapter_id`, `page_number`, `timestamp_start/end`, `source_type`, `topic`) | ✅ built and tested (§7) | [`companion/chunking.py`](../../companion/chunking.py), called by the RAG service ([`services/rag/app.py`](../../services/rag/app.py)) |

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
Hugging Face is blocked on the development network. It is listed under §9.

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

## 6. Document processing

Phase 3 read a PDF page into positioned paragraphs: every block of text kept its page, its number on
the page and its box, but a heading, a table row and a running footer all looked the same. Phase 4
reads each page's **layout** and gives every block a kind.

### 6.1 Where it runs

In the pipeline worker, inside `lesson.ingest`, as the last step of PDF extraction:

```
lesson.ingest ──▶ pdfdoc.extract()
                    per page: text pieces with font size and weight   (pdfium text layer)
                              image boxes                             (pdfium page objects)
                              or OCR lines                            (scanned pages, Phase 3)
                  ──▶ docstruct.analyse(pages)      status: "Finding headings, lists, tables and figures"
                        1. pieces → lines            (pdfium splits a line at every font change)
                        2. page furniture removed    (page numbers, running headers and footers)
                        3. columns                   (two-column pages read column by column)
                        4. tables                    (cells aligned in columns)
                        5. paragraphs and lists      (gaps, style changes, markers, indents)
                        6. kinds                     (heading, caption, figure, reference …)
                        7. heading levels and paths, References split into entries
              ──▶ lessons.segments ← one segment per block, with its kind
                  lessons.source_meta.structure ← counts, contents, figures, furniture removed
```

It is plain geometry and patterns: no model and no network, and the same PDF always gives the same
blocks (a test checks this). The existing fields of a segment are unchanged, so search, notes, chat
citations and the exports keep working, and lessons made before Phase 4 still display.

### 6.2 What each block is

| Kind | How it is recognised | Kept with it |
|---|---|---|
| `heading` | at most 3 lines and 20 words, and either a font at least 1.15× the body size, or bold throughout, at most 12 words, not ending in `.`, `,` or `;` | `level` (1 = largest) |
| `paragraph` | running text: everything that is nothing else | — |
| `list` | lines starting with a bullet (`•`, `▪`, `➤` …), or with `1.`, `a)`, `(iv)`, `-`, `–` where a new item can start; wrapped lines indented under their marker stay with their item | `items`, markers removed |
| `table` | two or more rows of two or more cells, close together, every cell in a column of the fullest row, and short cells (median ≤ 8 words). A short one-cell row inside (a wrapped cell) is allowed; empty cells stay empty | `rows` (a grid), `caption` |
| `figure` | an image (1–60% of the page, outside the margins) paired with the `Figure 3:` / `Fig. 2.` caption just below or above it; or a figure caption whose drawing is vector art, with no image object. Text printed on the image (axis labels, callouts) becomes its `labels` | `image_bbox`, `labels` |
| `caption` | a `Table 2: …` caption with no table next to it (one next to a table joins it) | — |
| `reference` | each entry of a section headed *References*, *Bibliography*, *Works cited* (and similar), split by `[n]` / `n.` numbering or, failing that, by hanging indent; or any paragraph starting `[12]` | — |

The body size is the font size most characters on the text pages use. Heading levels come from the
distinct heading sizes, largest first (sizes within 0.75 pt are one level); a bold heading at body
size ranks below every larger one. On the bundled test notes:

```
Thermodynamics              22 pt  level 1
1 Entropy                   16 pt  level 2
1.1 Microstates             13 pt  level 3
2 Heat engines              16 pt  level 2
Key terms                   11 pt bold  level 4
References                  16 pt  level 2
```

Every block keeps the **`heading_path`** of the headings above it, for example
`["Thermodynamics", "1 Entropy", "1.1 Microstates"]`. The next slice (semantic chunking) uses it for
`chapter_id` and `topic`.

**Text representation.** A table's text is its caption, then one line per row with ` | ` between
cells (`Helium | 5.193 | 3.116`), so a search for a value finds the row it is in. A list's text is
one item per line. A figure's text is its caption, then its labels.

### 6.3 Each rule's guard

As in §3, each rule has a guard against the mistake it would otherwise make, and each guard has a
test.

| Rule | Guard |
|---|---|
| A `Figure 1: …` block is a caption | `Figure 1 shows that …` in body type is a sentence about the figure: a caption needs a separator after the number (`:`, `.`, `–`) or smaller type than the body |
| `1.`, `a)` and dashes start list items | only where a new item can start (the first line, after a gap, after a sentence ends, or inside a list), so a wrapped line that begins `- which the designer chooses -` is still the same paragraph; a single numbered line is a paragraph, not a list |
| Bold short lines are headings | a bold line that ends with a full stop (`Warning: never open the autoclave…`) is a paragraph |
| A heading set directly on top of its text | is split off by the size or weight change even with no gap |
| Aligned cells are a table | two lines side by side that do not form columns over two rows (`Name: … Date: …` followed by prose) are not |
| Two columns of text | narrow cells (a table) are never taken for columns: each column's median line must be at least a quarter of the page wide |
| Images are figures | icons and bullets (under 1% of the page), full-page backgrounds (over 60%), images in the margins (logos) are not; on a scanned page the scan itself is not a figure |

### 6.4 Page numbers, running headers and footers

These are taken out of the segments, because they would otherwise appear in search passages, notes
and quiz questions (*"PHY201 Thermodynamics – Lecture notes"* forty times in a 40-page PDF). Only lines
in the top or bottom 10% of the page are considered, and furniture must sit **at the edge**: the
check walks inwards from the edge and stops at the first line that isn't furniture, so a number in a
table at the foot of a page is kept.

- **Page numbers**: `3`, `- 3 -`, `Page 3`, `p. 3`, `Page 3 of 9`, `3/9` and roman numerals
  (`iv`; only valid numerals, so a word such as *mix* is not one).
- **Running headers and footers**: the same line, numbers aside, in the same margin on at least half
  the pages (and at least two). Guards: at most 12 words; not in heading-sized type (the same chapter
  title at the top of two pages is a heading); and a body-size line ending in a full stop is a
  sentence, while a small-type footer may end in one (*All rights reserved.*). A one-page document has
  nothing to repeat, so only its page number can be removed.

The **printed page number** is kept as `page_label` on that page's blocks (from the page number, or
from *Page 12* inside a header), so a front matter page numbered *iv* can be shown as such. The lesson
page shows it beside the PDF page when they differ. What was removed is counted in
`structure.removed`, and the page says *"Left out: 3 page numbers, 3 running headers"*.

### 6.5 Two-column pages

A page is two-column when a vertical gutter between 30% and 70% of its width leaves at least three
wide lines on each side, with at most 30% of lines crossing it. Lines that cross it (a title, an
abstract, a full-width figure caption) divide the page into bands; within each band the left column
is read before the right. A paragraph never joins lines from both columns, so its box and its text
are both right. `structure.two_column_pages` lists the pages read this way.

### 6.6 Scanned pages

OCR gives text and line boxes but no fonts. The line height (in points) stands in for the font
size, with looser thresholds because a line with descenders is taller than one without: a heading
must be 1.3× the body line height and a style change is 25%, not 12%. Bold isn't known, so bold-only
headings can't be found on a scan. Each block's OCR `confidence` is the mean of its lines' scores, as
in Phase 3.

### 6.7 What is stored

Each segment, for example the table from the test notes (first two rows shown):

```json
{"text": "Table 1: Specific heats of common gases\nGas | Cp (kJ/kg K) | Cv (kJ/kg K)\nAir | 1.005 | 0.718",
 "start": null, "page": 1, "block": 7, "bbox": [0.0526, 0.3649, 0.7459, 0.4792], "method": "text",
 "kind": "table", "rows": [["Gas", "Cp (kJ/kg K)", "Cv (kJ/kg K)"], ["Air", "1.005", "0.718"]],
 "caption": "Table 1: Specific heats of common gases",
 "heading_path": ["Thermodynamics", "1 Entropy", "1.1 Microstates"], "page_label": "1"}
```

`block` numbers run 1, 2, 3 … on each page after furniture is removed. `source_meta.structure`
holds the counts per kind, `removed`, `two_column_pages`, `figure_list` (every figure with its page,
image box and caption, including figures with no caption, which have no text and so no segment),
`outline` (each heading's title, level and page), `body_font_size` and `page_labels`.
`source_meta.paragraphs` still counts all blocks, as it did in Phase 3.

On the lesson page, **Source details** shows the structure (*"6 headings · 5 paragraphs · 1 list ·
1 table · 1 figure · 3 references"*), a **Contents** list of headings to level 3 whose page numbers
open that page, and what was left out. The text view draws each block as what it is: headings by
level, bulleted lists, tables (scrolling sideways on a phone rather than widening the page), figures
with a badge, and references in smaller type with a hanging indent.

## 7. Semantic chunking

The brief asks for passages made *"instead of blindly splitting every 500 tokens"*, in four steps:
document → structural segmentation → semantic segmentation → chunk creation → metadata attachment.
Until this slice, the RAG service cut every lesson into ~120-word passages, whatever they said; a
passage could start halfway through a table and end in the next section. Each step is now a stage of
[`chunking.chunk()`](../../companion/chunking.py).

### 7.1 Where it runs

Chunking belongs to the RAG service, which is the only owner of the vector database. The pipeline
worker sends it the lesson's segments together with the lesson's context:

```
lesson.index ──▶ POST rag /internal/index {lesson_id, segments,
                                           context: {document_id, source_type, outline}}
                   chunking.chunk()        → passages with metadata
                   embedding_text()        → each passage under its section path, embedded
                   vector DB               ← passage, metadata and vector
             ──▶ lessons.source_meta.chunking ← {version, chunks, chapters, topics, median_words, …}
```

`outline` is the speech outline (§5) of a timed transcript; PDFs bring their structure in their
segments (`kind`, `heading_path`, §6). The same chunker serves keyword search on a lesson that has
no stored vectors, and the chat service's own keyword fallback, so all three see the same passages.

### 7.2 Structural segmentation

| Source | A section is | Its chapter | Its topic |
|---|---|---|---|
| PDF read by §6 | the blocks under one heading | the first heading level that varies across the document | the nearest heading |
| Timed transcript with an outline | one outline section (YouTube chapters, else TextTiling) | that section | that section's title |
| Anything else (plain text, a PDF from before Phase 4) | the whole text | none | none |

For a PDF, a document title that opens every heading path (*Thermodynamics* in the test notes) is
not a chapter; the chapters are the level below it (*1 Entropy*, *2 Heat engines*, *References*). A
heading followed straight by a subheading has no text of its own, so it joins its subsection; every
heading is therefore the first line of the passage that holds its text. Text before the first
heading belongs to no chapter.

Two rules from Phase 3 are kept. A passage **never spans two pages**, so a PDF citation names one
page. A section running over a page break is cut there. The exception is a heading left alone at the
foot of a page, which goes with its text on the next page; the passage then cites the page its text
is on. For transcripts, a caption before the first outline section (speech starting before the
first chapter mark) joins the first section.

### 7.3 Semantic segmentation

A section of up to 200 words (`MAX_WORDS`) is one passage. A longer one is cut at the gap where its
vocabulary changes most:

1. The section is broken into candidate units: each sentence (or caption, or ≤ 35 words of an
   unpunctuated caption run), and each **table, list, figure or reference entry whole**.
   An atomic block is split only if it is itself longer than 200 words, and then without losing a word.
2. For each gap that would leave both sides at least 40 words (`MIN_WORDS`) and the first piece at
   most 200, the stemmed content words of the ~60 words before the gap are compared with the ~60
   after it (cosine similarity, as in TextTiling, §5).
3. A small size term (0.25 × distance from the 120-word target, as a fraction of it) and a penalty
   for a gap in the middle of a sentence are added. The lowest-scoring gap wins, and the rest of the
   section is cut the same way.

So the cut falls where one topic ends. In the tests, 74 words on networks followed by 157 on
photosynthesis are cut between the two. A size-only cut would land inside the photosynthesis text
(near word 120). Because no piece may be shorter than 40 words, a heading (which opens its
section) is never cut off from its text.

### 7.4 Chunk creation and metadata

Each passage keeps Phase 3's fields (`idx`, `text`, `loc`, `end_loc`, `page`) and gains:

| Field | Meaning | Example |
|---|---|---|
| `document_id` | the source content: `sha256:` + 16 hex digits of an uploaded file, `youtube:<video id>`, `sample:<name>`, else `lesson:<id>`. The same file read into two lessons shares it | `sha256:18942710bc284854` |
| `lecture_id` | the lesson | `12` |
| `chapter_id` | `<lecture_id>:<chapter number>`, unique across lessons, so it can be filtered on alone | `12:2` |
| `chapter` | the chapter's title | `2 Heat engines` |
| `page_number`, `page_label` | the PDF page the passage's text starts on, and its printed number (§6.4) | `2`, `"ii"` |
| `timestamp_start`, `timestamp_end` | seconds, from the passage's first caption to the end of its last. A caption without an end time ends where the next one starts | `51.2`, `127.6` |
| `source_type` | `pdf`, `youtube`, `audio`, `video`, `text`, `sample` | `pdf` |
| `topic` | the nearest heading, or the outline section's title | `1.1 Microstates` |
| `section_path`, `kinds`, `speakers`, `words` | the headings above it, the block kinds it holds, who speaks in it, its length | `["Thermodynamics", "1 Entropy"]`, `["heading", "list", "table"]` |

A PDF passage keeps each block on its own line (tables keep their `|` rows). A transcript passage
runs its captions together as prose. Every word of the source appears in exactly one passage, in
order; a test checks this.

**What is embedded.** Retrieval embeds each passage under its section path (*Thermodynamics › 1
Entropy* + text), so a passage that never names its subject (*"It is measured in joules per
kelvin"*) is still found by it. A passage that already opens with its own heading is embedded as it
is. The stored text is always the source's own, so quotations and citations are exact.

**Where the metadata goes.** Both vector stores keep it: in Qdrant as point payload, and in the
SQLite fallback as a JSON `meta` column, added by migration, so passages stored before this slice
still load. Search hits carry every field, so chat material now tells the model the topic of each
retrieved passage (`<passage title="…" topic="2 Heat engines">`). Filtering by chapter or page in
retrieval is part of Phase 6 (RAG lecture intelligence).

**Existing lessons.** `CHUNKER_VERSION` is 2 (Phase 3's fixed-size passages count as 1).
When a worker starts, it queues a rebuild for every ready lesson whose `source_meta.chunking.version`
differs (`pipeline.reindex_stale()`). The rebuild is `lesson.index` with `then_generate: false`,
which no longer changes the lesson's status: the lesson stays *ready* and keeps its study kit and
learners' progress throughout. Duplicate jobs are not queued, so several workers starting together
are safe. If the RAG service cannot be reached, no chunking record is written and the next start
tries again.

On the lesson page, **Source details** shows *"5 passages in 3 chapters · about 40 words each"*.

## 8. Verification

### 8.1 Speech processing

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

### 8.2 Document processing

**Automated: 25 new tests** in [`tests/test_documents.py`](../../tests/test_documents.py), for 157 in
the suite, all passing with no network and no language model. Every PDF is generated in the test with
fpdf2, so each expected block, kind and level is known; layouts that are awkward to produce exactly
with a PDF library (two columns, OCR lines, hanging-indent references, text on an image) drive
`docstruct.analyse` with hand-placed lines.

| Area | Tests |
|---|---|
| A full set of notes (3 pages, header, `Page n of 3` footer) | the exact sequence of 17 blocks and kinds; heading levels 1–4 and heading paths; list items with a wrapped item and markers removed; table rows, columns and its caption above it; figure paired with its caption and the box covering both; *Figure 1 shows…* stays a paragraph; page numbers and headers removed, labels kept, blocks renumbered; `[1]`–`[3]` references split, each with its own box; the blocks feed search units and passages with no furniture |
| Page furniture | a footer with text and `- n -` numbers; bare numbers; roman numerals (`i`–`iii`); a small-type copyright footer ending in a full stop; one page (nothing removed); the same heading atop two pages is kept; a templated sentence opening every page is kept; a number above a footer is content |
| Lists, paragraphs, headings | numbered and dash lists; a wrapped line starting with `-` mid-sentence stays in its paragraph; a single numbered line is a paragraph; a bold heading with no gap before its text is split off; a bold full sentence is a paragraph; Phase 3's plain PDF is all paragraphs |
| Figures | a full-page background, an icon and an uncaptioned image (listed, no segment); a vector drawing's `Fig. 2.` caption is still a figure; text on an image becomes its labels, with and without a caption, in reading order |
| Columns and tables | two columns read left then right under a full-width title; a short table on a one-column page is not two columns; an empty cell; side-by-side form fields are not a table |
| References | by hanging indent under *Bibliography*; a numbered list under *References* keeps its numbers, and a following heading ends the section |
| Scanned pages | a real OCR page (RapidOCR) gets valid kinds with confidences; OCR lines use line height for heading levels, and an OCR-only document has no body font size |
| Pipeline | an uploaded PDF lesson stores every kind and `source_meta.structure`, no working fields leak into the stored segments, and the transcript export has no page numbers |
| Robustness | empty documents and blank lines; the same PDF twice gives identical output |

Four guards were broken on purpose to confirm the tests catch it: the caption separator (2 tests
failed), the list-marker context (1), the minimum column width (7) and the small-type rule for
footers (1).

Writing the tests found a real false positive, which was fixed before the slice was committed: a
templated first line repeated on every page (numbers aside) was removed as a running header. Running
headers must now be short and, in body-size type, must not be a sentence ending in a full stop.

**Live, on the real multi-process platform** (gateway :8100, four services, one worker, offline
engine, Chromium through Playwright, in a cloud container): the 3-page test notes were uploaded
through the API. The lesson became ready with 17 blocks of six kinds, and the page was opened at 1280 and 390 px
wide. Source details showed the structure,
the five headings to level 3 as contents and *"Left out: 3 page numbers, 3 running headers"*. The
text view drew 6 headings, the table's 4 rows, the list's 3 items, 1 figure and 3 references. There
was no horizontal scrolling at phone width. The only console errors were two 401 responses from
loading the page before the test account existed, which is how the page checks for a session.

### 8.3 Semantic chunking

**Automated: 38 new tests** in [`tests/test_chunking.py`](../../tests/test_chunking.py), for 195 in
the suite, all passing with no network and no language model. The PDFs are the §8.2 test notes, and
the transcripts are the §8.1 three-topic lecture, so every expected section and cut is known.

| Area | Tests |
|---|---|
| Structure (PDF) | the test notes give exactly 5 passages with their chapter ids, chapters, topics and pages; the document title is not a chapter; a heading with no text of its own joins its subsection; every heading opens its passage; a heading at the foot of a page goes with its text and cites that page; a section over a page break is cut there; a lone title is a chapter; text before the first heading has no chapter |
| Semantic cuts | two topics in one text are cut exactly between them; with the change at word 74 and the target at 120, the change still wins; sizes stay within 40–200 words over a long text; a short section is one passage; an oversized table is split without losing a word; a heading is never cut off |
| Atomic blocks | each table, list, figure and reference entry is inside exactly one passage; page furniture never reaches a passage; every word is kept once and in order |
| Transcripts | passages follow the speech outline and never cross a topic; `timestamp_start/end` stay inside their section and the last ends at the last caption's end; a caption without an end time ends at the next one; no outline gives one section with no chapter; captions before the first chapter join it; speakers are listed |
| Metadata | `document_id` for uploads, YouTube, the sample and others; every brief field on every passage; the section path is added to the embedded text only when the passage doesn't open with its heading; empty and blank input; identical output twice |
| RAG and stores | indexing reports the chunking and stores every field; hybrid search hits carry `document_id`, `lecture_id`, `chapter_id`, `source_type`, `page_number` and `topic`; indexing without an embedding model still reports the chunking; keyword search of an unindexed lesson has the metadata; the SQLite store round-trips it, and passages stored before the `meta` column still load; the vector store's field list matches the chunker's |
| Chat | retrieved passages name their topic in the model's material, with quotes made safe; the keyword fallback uses the same passages |
| Pipeline | an uploaded PDF records its chunking with its `sha256:` document id; the sample lecture is chunked into its 5 outline sections; a stale lesson is rebuilt by `reindex_stale()` without its status changing and with its study kit kept, and is not queued twice; failed lessons are not rebuilt |

Six pieces of code were broken on purpose to see whether the tests catch it: ignoring cohesion when
choosing a cut (1 test failed), the heading-joins-subsection rule (5), cutting at page breaks (1),
the chapter depth (4), keeping atomic blocks whole (1) and the foot-of-page heading rule (1). The first
time, ignoring cohesion broke nothing: the two topics in the first test happen to change near the
120-word target. The test with the change at word 74 was added for that. A guard against cutting
straight after a heading was also found unreachable, because the 40-word minimum already prevents
it, and was removed.

**Live, on the real multi-process platform** (gateway :8100, four services, one worker, offline
engine, no embedding model, Chromium through Playwright, in a cloud container): the 3-page test notes
were uploaded through the API. The lesson became ready with `source_meta.chunking` = 5 passages,
3 chapters, 5 topics, document id `sha256:18942710bc284854`. The sample lecture gave 8 passages in
its 5 outline sections. Both lessons' chunking records were then deleted to make them look like
Phase 3 lessons, and the platform was restarted. The worker logged *"queued 2 lesson(s) for
re-indexing with chunker version 2"*, both records came back, and both lessons stayed *ready*. The
lesson page at 1280 and 390 px showed *"5 passages in 3 chapters · about 40 words each"* in Source
details, with no horizontal scrolling and no console errors.

## 9. Limitations

**Speech processing**


- **No speaker diarisation for Whisper transcripts**: faster-whisper has none, and a diarisation
  model (pyannote) would be a large download from Hugging Face. Speakers come only from caption
  markers.
- Speaker names must be written in capitals in the caption text (or come from a WebVTT voice tag).
  Mixed-case labels such as `Dr Rao:` inside the text are not recognised, to avoid reading
  `Note:` as a name. SRT's dash convention (`- Hi. - Hello.`) is not read.
- Topic segmentation is lexical: two topics that share most of their vocabulary may not be separated.
  Boundaries are accurate to one ~20-word block (about 8 s at a normal speaking pace).
- ~~The outline does not yet seed the study kit's chapters.~~ Done in Phase 5: the study kit's
  chapters now follow the outline ([Phase 5 §1](../phase-5/LEARNING_MATERIALS.md#1-chapters-52)).
- **Not run here**: real Whisper on real speech (no Whisper model in the cloud container), real
  YouTube captions (faked boundaries, as in Phase 3), a Mac, Docker.

**Document processing**

- **Rules, not a layout model.** The kinds come from font size and weight, alignment, image
  positions and text patterns. Layout models (for example LayoutLM or a table-structure model) would
  handle unusual layouts better, but they are large downloads, which this project's offline rules
  and the development network rule out. The rules were tested on generated PDFs only; real lecture
  slides and papers are likely to expose layouts the rules don't cover.
- **Tables are found from text alignment.** Ruling lines aren't read, so a table whose cells are
  long sentences (median over 8 words) is read as paragraphs, and a cell spanning columns is put in
  the first column it reaches. A table inside one column of a two-column page may be split between
  the columns.
- **Figures drawn as vector art** (most charts exported from Office or matplotlib as PDF) are found
  only through their caption; with no caption they are not found at all. Images are not described:
  a figure's text is its caption and any text printed on it.
- **Only two columns.** Three-column layouts (some posters and newsletters) are not recognised as
  such, so their reading order may be wrong. This was not tested.
- **Scanned pages** have no font information: bold-only headings, and lists without visible bullet
  characters, can't be recognised there.
- **References inside text** (`as shown in [3]`) are not linked to their entries yet.
- **Words hyphenated across a line end** are not rejoined: doing it safely needs a dictionary to
  tell a broken word from a hyphenated one such as `well-known`. Soft hyphens are removed.
- **Used by search and generation.** Semantic chunking (§7) uses the kinds and heading paths, and
  since Phase 5 so does the study kit: chapters follow the headings, and headings, reference
  entries, tables, figures and captions are kept out of summaries, concepts, quizzes and flashcards
  ([Phase 5 §2](../phase-5/LEARNING_MATERIALS.md#2-summaries-51)).

**Semantic chunking**

- **Lexical, not embedding-based, cuts.** Where a long section is cut is decided from shared
  vocabulary, which needs no model and gives the same passages with or without an embedding model.
  Two sub-topics that use the same words may stay in one passage. Embedding-based segmentation would
  make the passages depend on which embedding model is installed and change whenever it does.
- **Short sections are not merged.** A subsection of a dozen words (*Key terms* in the test notes)
  is a passage of its own, so its topic stays exact. Many tiny subsections make many tiny passages,
  which rank less well in BM25.
- **A cut may still fall inside a paragraph** when a section is one long paragraph with no better
  gap; a gap at the end of a sentence is preferred.
- **Media chapters are the outline's sections**: a transcript has no levels of heading, so
  `chapter` and `topic` are the same there.
- **Retrieval does not filter on the metadata yet** (by chapter, page or time range); the fields are
  stored and returned so that Phase 6 can.
- Existing lessons are rebuilt when a worker starts. This was checked on the real platform with two
  lessons (§8.3); a library of thousands of lessons would queue that many jobs, run one at a time per
  worker.
