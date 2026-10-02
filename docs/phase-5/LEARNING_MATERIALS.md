# Phase 5 — AI learning-material generation

Phase 4 turned every source into structured, machine-readable knowledge. Phase 5 is the generation
layer on top of it: the summaries, chapters, glossary, flashcards and quizzes a student studies
from. The brief splits it into five parts. This document grows with the phase; parts not built yet
say so.

| Brief part | Status | Where it is implemented |
|---|---|---|
| 5.1 Summary generation: executive, detailed, chapter summaries, key points | ✅ built and tested (§§2–3) | [`companion/offline.py`](../../companion/offline.py) (offline engine), [`companion/ai.py`](../../companion/ai.py) (local model) |
| 5.2 Automatic chapter detection, each chapter linked to transcript, timestamp, summary, concepts, questions, flashcards | ✅ built and tested (§§1, 4) | [`companion/chapters.py`](../../companion/chapters.py) |
| 5.3 Glossary: terms, definitions, first mention, related concepts | ⏳ next | today's glossary is Phase 1's (term, definition, locator) |
| 5.4 Flashcards at Bloom levels, with source references | ⏳ planned | today's cards are Phase 1's (definition cards with locators) |
| 5.5 Quiz: MCQ, true/false, fill-in, short answer, scenario, conceptual, application; easy to expert | ⏳ planned | today's quiz is Phase 1's (MCQ and fill-in, remember/understand/apply/analyze) |

## 1. Chapters (5.2)

Until now the study kit's chapters were equal slices of the material by word count (the offline
engine's `split_sections`), or whatever the local model proposed. Phase 4 already knows the
material's structure, so chapters now follow it:

| Source | Chapters | `method` |
|---|---|---|
| PDF with headings | one per chapter-level heading: the first heading level that varies (a title opening every page's headings is not a chapter), exactly as the search passages' `chapter_id` | `headings` |
| Timed transcript | one per section of the speech outline: the video's own chapters when it has two or more | `chapters` |
| | otherwise the outline's lexical-cohesion topics (TextTiling) | `lexical` |
| Plain text, or a PDF with fewer than two chapters | topic boundaries by lexical cohesion, run on the text with each word's position as its time | `lexical` |
| Too short to divide (under about 360 words) | the whole material is one chapter | `whole` |
| Short material, local model | the model's own sections, placed where their locators start | `model` |

```
segments ─▶ chunking.sections()  (PDF headings / speech outline)   ≥ 2 chapters? ──yes──▶ chapters
                     │ no
                     ▼
            speech.outline() on word positions (TextTiling)      ≥ 2 topics? ──yes──▶ chapters (snapped to headings)
                     │ no
                     ▼
            one chapter ("whole")
```

**One partition.** Chapters are contiguous, in reading order, and together cover every segment
exactly once. Blank segments and text before the first heading go to the chapter before them (or
the first). A test checks this for documents, transcripts, plain text and short text.

**The same numbers as search.** A chapter found from the structure records `chunk_chapter`, the
number chunking gives the passages inside it, so `chapter_id` `12:2` in a search hit is chapter 2 of
lesson 12's study kit. Phase 6 can narrow retrieval to a chapter with it.

**Subheadings win over block boundaries.** TextTiling cuts at its ~20-word blocks, so on a document
with one heading but subheadings, a cut landed a line or two away from the subheading where the topic
really changes. A cut within three segments of a heading now moves to it, a heading directly above
goes with it, and the chapter is named by its innermost heading. A heading never ends a chapter.

**What each chapter carries** (in `analysis.sections`, which keeps every field older code reads):

| Field | Meaning | Example |
|---|---|---|
| `no`, `title`, `method` | number, title, how it was found | `2`, `2 Heat engines`, `headings` |
| `segments` | the transcript range, half-open segment indices: the **transcript link** | `[7, 13]` |
| `start`, `end` | seconds (media): the **timestamp link** | `51.2`, `127.6` |
| `page`, `end_page` | pages (PDF) | `2`, `2` |
| `loc`, `end_loc` | the locators, as before | `[0:51]`, `[2:01]` |
| `summary`, `points` | the chapter summary and its key points (§2) | |
| `concepts`, `terms` | the concepts and other glossary terms introduced in it | `["label", "feature"]` |
| `questions`, `flashcards` | how many quiz questions and cards test those concepts | `3`, `8` |
| `references`, `words` | whether it is a references list; its words | `false`, `191` |

`analysis.chapter_method` records how the kit's chapters were found, and the provenance records it
with the chapter count.

## 2. Summaries (5.1)

The brief asks for four levels. The study kit now has five fields; the old ones keep their meaning,
so lessons generated before this phase still display.

| Level | Field | Offline engine | Local model |
|---|---|---|---|
| Executive summary: short overview | `executive_summary` (new) | the material's opening statement, then *"It covers Entropy and Heat engines."* (chapter titles without their numbering, when the source named them) or *"Its key concepts are …"* (when chapters were found by vocabulary) | 1–2 sentences, at most 50 words |
| Overall summary | `summary` | the opening statement plus the definitions of the three most important concepts (unchanged) | one paragraph of 4–6 sentences (unchanged) |
| Detailed summary: concept-oriented explanation | `detailed_summary` (new) | for each of up to 6 main concepts: its definition and up to two sentences connecting it to another concept, in reading order, each with its locator | 2–4 sentences per main concept, each ending with a locator |
| Chapter summary | `sections[].summary`, `sections[].points` | the chapter's 1–3 most central sentences (at most ~70 words); then up to 3 points, each with its locator | 2–3 sentences and 2–4 points per **given** chapter |
| Key points | `key_takeaways` | the most central sentence of each chapter not already in the summary (unchanged) | 3–6 (unchanged) |

Rules each extractive summary follows, each with a test:

- **From its own chapter.** A chapter's summary and points are drawn only from its segments.
- **Statements, not questions.** A lecturer's *"So how does a model learn?"* is never a summary
  sentence or a key point.
- **No repeats.** Material that restates a sentence word for word gives it once; no point repeats
  its chapter's summary; no sentence appears in two detailed-summary entries, and two concepts
  defined by the same sentence give one entry.
- **Not summarised:** headings (they name chapters), reference entries, tables, figures and
  captions. A table's cells run together read as a fragment (*"Gas | Cp (kJ/kg K) | …"*). A
  references chapter is kept, with *"The 3 works this material cites."* and no points. These blocks
  are also left out of the concepts, glossary, quiz and flashcards, which closes the Phase 4 note that
  *"a reference entry can in principle become a flashcard"*.
- **A document opens with its subject.** For a PDF the opening statement is its first sentence. For
  a talk the first sentence is tried last, since lectures usually open with a greeting.

## 3. The local model

The local model (gemma3:4b through Ollama) still writes the summaries; what changed is what it is
told and what is kept.

**Chapters are given, not asked for.** When the structure gives two or more chapters, the material
sent to the model has a `## Chapter n: title` line where each begins, and the system prompt lists
them with their locators and asks for exactly these chapters in this order
(`CHAPTERS_NOTE`). For headings and video chapters it is told to keep the titles; for lexical
chapters, whose titles are only keywords (*"Test set & Folds"*), it is asked for a descriptive title.
Long material is still condensed part by part first; the chapter lines are kept through that step.

**Repair** (`_merge_chapters` in `ai.py`): the chapters' structure always wins.

| Model output | What is kept |
|---|---|
| one section per chapter | matched by position; its summary and points; its title only for lexical chapters (at most 10 words) |
| fewer or more sections | matched by title (numbering and case ignored) |
| a chapter left out, or its summary empty or an echo of the prompt | the extractive summary and points; counted in `repairs.chapters_filled` |
| a point whose locator is invented and can't be traced | the chapter's own locator, so every point still points somewhere real |
| a references chapter | always the extractive *"The N works this material cites."* |
| `executive_summary` missing, an echo, or not 5–80 words | the extractive one (`topped_up: executive_summary`) |
| `detailed_summary` empty or too short | the extractive one (`topped_up: detailed_summary`) |
| an invented locator inside a detailed-summary paragraph | replaced by the passage the 200 characters before it come from, else removed |

When the structure gives only one chapter (short plain text), the model's own sections are used if
two or more of them start at real locators; they become chapters with transcript ranges like any
other (`method: model`). Otherwise the extractive chapter is used, as before.

The prompt version is now `2026-10-02.1`. The model's output schema gained `executive_summary` and
`detailed_summary`; the schema test still checks every schema is strict.

## 4. Links (5.2)

`chapters.link()` runs in `finish_pack`, which both engines share, after the quiz and flashcards are
made:

1. **Concept → chapter.** A concept belongs to the chapter holding its locator. When several
   chapters hold it (two chapters on one PDF page) or none does, it belongs to the chapter that uses
   the term most. A concept the material never uses has no chapter. Each concept gets `chapter`.
2. **Glossary terms** not already concepts are placed the same way (`terms`).
3. **Questions and flashcards** belong to the chapter of the concept they test; each chapter counts
   them. Per-chapter practice is on the Chapters tab.
4. **Detailed-summary entries** get the chapter of their concept.

**On the lesson page:**

- **Chapters tab**: says how the chapters were found (*"Chapters follow the document's headings."*).
  Each chapter shows its clickable time range (*0:51–2:07*) or pages, its summary and points, its
  concepts as chips, **Read it in the transcript** (scrolls the transcript, or the document view, to
  the chapter's first segment), and **Practice: 3 questions · 8 flashcards**, linking to the Quiz and
  Flashcards tabs.
- **Overview**: *In brief* (the executive summary) above the summary; a collapsible *Detailed
  summary · concept by concept*, each entry naming its chapter.
- **Notes** (`notes_md`) and the **PDF report**: *In brief*, *Summary*, *Key concepts*, *Detailed
  summary*, *Chapters* (each with its concepts), *Key points*, in that order.

## 5. Verification

**Automated: 45 new tests** in [`tests/test_generation.py`](../../tests/test_generation.py), for
240 in the suite, all passing with no network and no language model (the local model is faked by
replacing `ai._generate`).

| Area | Tests |
|---|---|
| Detection | the Phase 4 test notes give *1 Entropy*, *2 Heat engines*, *References* on pages 1, 2, 3, the title going with the first; chapter numbers match the search passages' `chapter_id`; text before the first heading joins the first chapter; YouTube chapters become the chapters with their start and end times; a transcript's chapters are its outline sections, each boundary within 10 s of the true topic change; untimed text with three topics is cut within one line of each change and named from its own words; a document with one heading is divided by topic, the cut moved to the subheading and named by it, stacked headings kept together; short text is one chapter; blank segments are owned; no text gives no chapters; `plain_title` (9 cases); a model's sections become chapters from their locators, invented and backwards ones merged |
| Summaries | chapter summaries are 1–3 sentences from their own chapter with no repeats, points have their chapter's locator and don't repeat the summary; references, table cells and figure captions appear in no summary, question or card; the executive summary names a document's chapters and a talk's concepts; the detailed summary has each main concept's definition, a real locator per sentence, no sentence twice, reading order, the right chapter; a concept defined by a repeated sentence gets one entry; summaries and key points never end in a question; material of only headings and references still gives a kit |
| Links | every term belongs to one chapter, each concept to the chapter holding its locator; question and card counts per chapter match; a concept on a shared page goes where it is used; a concept never used has no chapter; the notes show every level in order with the chapter links; the kit is deterministic |
| Local model (faked) | the prompt lists the chapters and the material marks them; titles, ranges and pages stay the structure's while summaries come from the model, with an invented point locator traced to its chapter; model summary levels kept with invented inline locators replaced; echoed or missing levels topped up from the extractive engine; a skipped chapter keeps the extractive summary and is counted; lexical chapters take the model's titles but not its boundaries; short material takes the model's own chapters; long material keeps its chapter lines through condensing |
| Platform | the sample lecture's chapters are its speech outline, with provenance; an uploaded PDF's chapters are its headings, its notes say *"It covers Entropy and Heat engines."*, and its PDF report renders; a report of a lesson from before this phase still renders |

**Mutation checks.** Ten pieces of code were broken on purpose. Six made tests fail at once
(chapter titles in the executive summary for lexical chapters, tables kept in summaries, the model's
titles taken for headings, a concept's locator ignored, heading snapping, heading names). Four did
not, and each led to a change: the "a heading never ends a chapter" rule had no test that reached it,
and writing one exposed the off-by-a-line cut now snapped to the subheading; duplicate sentences in
chapter summaries and the stacked-headings rule each got an assertion, after which both mutations
fail; and the step joining text before the first heading to the first chapter turned out to be
redundant (`_fill` already does it) and was removed.

**Live check.** The real multi-process platform (`launcher.py`, offline engine, a fresh data folder)
with the sample lecture and the Phase 4 test notes uploaded as a PDF, in headless Chromium at 1280
and 390 px. The sample gave 5 lexical chapters matching its outline, each with its time range,
concepts and *Practice: 2 questions · 2 flashcards*-style links; the PDF gave its 3 heading
chapters. *Read it in the transcript* scrolled the transcript to the chapter's first segment. The
Overview showed *In brief* and the detailed summary opened. The PDF report downloaded. There was no
horizontal scroll and no console error. No existing test needed changing.

## 6. Decisions

- **Structure first, model second.** Chapter boundaries come from the source's own structure
  whenever it has one; the model only summarises them. A small model invents locators (which is
  why `_repair` replaces them), so its chapter boundaries can't be trusted either, and the structure is what search uses, so a
  chapter and its passages now agree.
- **Lexical chapters may take the model's titles**, because TextTiling's titles are keyword pairs.
  Headings and video chapters keep their own: they are the author's names.
- **Short material is one chapter** (offline) rather than three forced slices of a few sentences.
  The old engine always made at least three.
- **Counts, not copies, on chapters.** Chapters record how many questions and flashcards test their
  concepts; the questions and cards stay in their own tables (and can be filtered by concept). This
  needed no database change.
- **Tables and figures are not summarised**: the extractive engine can only copy sentences, and a
  table is not one. Their content is still searchable and in the transcript.

## 7. Limitations

- **Extractive offline summaries.** Without the local model, every summary is copied sentences, not
  written prose; the executive summary's second sentence is the only generated text. Quality depends
  on the material defining its terms in full sentences.
- **Concept choice is unchanged** from Phase 1: when a source defines few terms, keyword pairs fill
  the list, and some are poor (*"turns part"* in the test notes). This belongs to 5.3 (glossary).
- **Lexical chapters** inherit TextTiling's limits (Phase 4 §9): two topics that share most of their
  vocabulary may stay in one chapter.
- **A concept has one chapter**: the one that defines it. A concept discussed across chapters is
  linked only to the first.
- **The model's summaries were not run here.** The cloud container has no Ollama; the local-model
  path is tested with a faked model only. Whether gemma3:4b follows the chapter list reliably, and
  how often `chapters_filled` is needed, should be measured on the owner's PC.
