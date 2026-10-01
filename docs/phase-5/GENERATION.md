# Brief §5 — AI learning-material generation

The generation layer turns one lecture into summaries at three levels, chapters linked to everything
that belongs to them, a glossary, flashcards at five cognitive levels, and a quiz of seven question
types at four difficulties. Both engines produce exactly the same shapes:

- **local AI**: `gemma3:4b` through Ollama, with schema-constrained output and repair;
- **offline**: the extractive heuristics in `offline.py`/`practice.py`, used when no model runs.

| Brief item | Where |
|---|---|
| 5.1 executive, detailed and chapter summaries, key points | `ai.OUTLINE_PROMPT` / `outline_schema`; `offline.study_pack` |
| 5.2 chapter detection, with links to transcript, timestamp, summary, concepts, questions, flashcards | [`companion/chapters.py`](../../companion/chapters.py) |
| 5.3 glossary with first mention and related concepts | `chapters.link` |
| 5.4 flashcards at Bloom levels, with source references | `ai.CARDS_PROMPT`, [`companion/practice.py`](../../companion/practice.py) |
| 5.5 seven question types × four difficulties | `ai.QUIZ_PROMPT`, `practice.py`; grading in the learning service |

## 1. Summaries (5.1)

| Level | Field | What it is |
|---|---|---|
| Executive | `executive_summary` | 2–3 sentences: what the material covers and why it matters |
| Overview | `summary` | one paragraph of 4–6 sentences (the Phase 1 summary) |
| Detailed | `detailed_summary` | 3–6 entries, one per major concept: what it is, how it works, why it matters, with the locator where it's explained |
| Chapter | `sections[].summary` | 2–3 sentences per chapter |
| Key points | `key_takeaways`, `sections[].points` | each ends with exactly one locator |

The offline engine builds the executive summary from the opening statement plus the chapter names.
Its detailed summary takes the five most important concepts, each with its definition, the sentence
that continues it and the locator.

## 2. Chapters (5.2)

**Boundaries come from the material, not from the model.** §4 found where the content changes:
topics found by embedding similarity in a lecture, or the document's own headings in a PDF.
`chapters.skeleton` turns those into chapters:

- a lecture's chapters are its topics;
- a document's chapters are its headings at the shallowest level that gives at least two (one H1
  title over many H2s gives chapters at H2). Subsections fold into their chapter, and References
  isn't a chapter;
- material without usable structure is divided into equal parts, as before.

The local model is then told the chapters, with each one's id and span. Its schema *constrains*
the chapter ids to exactly those ids, and exactly that many, so it can title and summarise chapters
but can't invent, drop or misplace one. A chapter the model didn't write soundly (an echoed prompt,
an empty title) is filled in from the offline engine, and that is recorded in the provenance
(`topped_up: "chapters: 1 of 3"`). The brief's "AI identifies topic boundaries" is met by the
embedding model (§4); the language model names and explains what lies between the boundaries.

**Links.** `chapters.link` gives every concept, glossary term, quiz question and flashcard a
`chapter_id`. It uses the item's locator, plus the text it came from: on a PDF page that holds two
chapters, the passage itself decides. Each chapter carries:

- its span (`loc`/`end_loc`, `start`/`end` in seconds, `page_start`/`page_end`), which links to the
  transcript and the timestamp;
- its `summary` and `points`;
- the `concepts` it introduces;
- `question_count` and `card_count`.

The Chapters tab shows all of this. Its *✍️ N questions* and *🃏 N flashcards* buttons open the
quiz or the deck filtered to that chapter. Chunk metadata (§4) uses the same chapter rule, so a
search passage's `chapter_id` names a real chapter.

## 3. Glossary (5.3)

Each term has:

- its definition and the locator where it is *defined*;
- `first_mention`: the earliest locator where the material *uses* it, which can come before the
  definition;
- `related`: its neighbours in the knowledge graph;
- its chapter.

The brief's example, *"OSPF … First Mention: 12:42 · Related Concepts: OSPF Area, LSA, SPF"*, is
exactly this shape.

## 4. Flashcards (5.4)

| Level | Model prompt asks for | Offline engine writes |
|---|---|---|
| remember | a term or a fact | *What is X?* / *Define: X* |
| understand | explain why or how | *Explain X in your own words*, answered by its definition and the sentence that continues it |
| apply | use a concept in a small example | *Give an example of X from the material*, answered by a passage that uses X |
| analyze | how two concepts relate or differ | *How is X related to Y?*, answered by the graph edge and both definitions |
| evaluate | when one approach is better | *Compare X and Y*, from a sentence that contrasts them (*unlike*, *whereas*, *versus*…) |

Every card's back ends with the locator it comes from (an invented locator is replaced by the
passage's real one). Cards store their level, chapter and locator, and the deck filters by both.
Model cards with a duplicate front are dropped. A level the model left out is topped up from the
offline engine.

## 5. Quiz (5.5)

| Type | Format | Graded by |
|---|---|---|
| `mcq` | 4 options | the option chosen |
| `true_false` | True / False | the option chosen |
| `fill_blank` | type the missing term | the typed term, normalised (case, articles, punctuation, plurals); a spelling slip of up to about 15 % passes |
| `short_answer` | 1–2 sentences | compared with a model answer, scored 0–100 by the local model (or by word coverage offline); 60 or more counts as correct |
| `scenario` | 4 options | the option chosen |
| `conceptual` | 4 options | the option chosen |
| `application` | 4 options | the option chosen |

Every question has a Bloom level and a difficulty: easy, medium, hard or expert. The model sets
both, and the repair checks them against their allowed values. The offline engine's difficulty
rises with the Bloom level, one step lower for true/false and one higher for short answer.

**Repair, per type:**
- 4-option questions need four distinct options and an answer letter (or the option's text). An
  answer that the explanation clearly contradicts is corrected, and option order is shuffled with a
  seed so the right answer isn't always B.
- True/false accepts True/False/T/F/A/B.
- **A fill-in-the-blank whose answer doesn't appear in the material is dropped**: it isn't grounded.
  A missing blank is added by masking the answer.
- A short answer needs a model answer of at least five words.
- Any type the model left out is topped up from the offline engine. In the offline engine, scenario
  questions use a sentence where the material *uses* a concept, and application questions use one
  of its *examples* ("for example…", "such as…").

**Attempts.** `POST /api/quiz/{id}/attempt` takes `{"chosen": n}` for choice questions or
`{"answer": "…"}` for typed ones, and refuses the wrong kind with a 400. A typed answer is the
learner's own words, so it is stored encrypted (`enc1:`), like explain-it-back. The response gives
the right answer, the explanation, the score, and for short answers the feedback, strengths and gaps.

## 6. What the real model taught us

The first live run of the new prompts on `gemma3:4b` failed. After 130 s, Ollama aborted with
**"prediction aborted, token repeat limit reached"**. Streaming the output showed the model writing a
detailed-summary entry ending in a list of locators (*"[0:00, 0:22, 0:44]"*). It then lost its
place and repeated a broken character until the server stopped it. Three changes fixed it:

1. **Bounded schemas.** Every array has `minItems`/`maxItems`; `chapters` is exactly the number
   detected; every long string has a `maxLength`. The decoder enforces these, so a loop can't run on.
2. **Locators as separate fields** where the model writes prose (`detailed_summary[].loc`), and
   prompts asking for *exactly one* locator. Listed locators are collapsed, and a locator written at
   the start of a point moves to the end.
3. **Each model call can fail on its own.** Before, one failed call threw away everything the model
   had written. Now that part comes from the offline engine, the model's other parts are kept, and
   the provenance names what failed and why (`repairs.model_failures`).

With these, the same request completes.

**Real-model runs on the sample lecture** (`gemma3:4b`, CPU only, `qwen3-embedding:0.6b` for the topics):

| Run | Outcome |
|---|---|
| 1. First version of the prompts | the outline call aborted after 130 s with *token repeat limit reached*, and the whole kit fell back to the offline engine |
| 2. Bounded schemas, per-call fallback | all four calls succeeded in **18.1 min**; 35 locators added by the repair; **7 of 12 questions dropped**; conceptual, MCQ and scenario topped up offline |
| 3. "Exactly one locator" prompts | all four calls succeeded in **18.3 min**; card backs now carry one locator each; but **8 of 12 questions** were still dropped |
| 4. Diagnosis of run 3 | the raw quiz showed gemma3 **packing all four options into one string**, separated by typographic quotes (*"A) …”, “B) …"*). Unpacking them in the repair keeps **9 of 12** of the same output (was 4). The 3 still dropped: 2 whose output was cut off mid-option, and 1 blank whose answer doubled a word |

What the model produced in the final run:
- chapter titles of its own on the detected topic boundaries: *Introduction to Machine Learning*
  (0:00–3:39) and *Model Evaluation and Generalization* (3:44–6:54);
- a six-concept detailed summary;
- 12 flashcards across all five levels, for example the evaluate card *"Why is accuracy a
  potentially misleading metric?"* citing 6:12;
- quiz questions of six types, including the scenario *"A model consistently underperforms on both
  the training and test data…"* answered by *bias*.

**Throughput on this PC** (from Ollama's own timings for the quiz call): the 1,812-token prompt was
processed at **55 tokens/s**, and 1,901 tokens were generated at **5.3 tokens/s**. Generation
dominates. A full kit is four calls, about 18 minutes, which is why it runs in the background
worker.

## 7. Verification

**Automated: 127 tests.** [`tests/test_generation.py`](../../tests/test_generation.py) adds 15, and
`tests/test_units.py` gains 2 and updates its fake model to the new schemas, and 3 more regression tests come from the real-model runs (locator punctuation, a misplaced blank, packed options):

- summary levels;
- chapters following the detected topics, and taken from headings (subsections folded in, references
  excluded, one-H1 documents);
- every concept, question and card linked to a chapter;
- glossary first mention and related terms;
- flashcards across levels, every back citing its source;
- all question types with their formats and difficulties;
- true/false statements judged correctly;
- application questions built from the material's examples;
- fill-in-the-blank grading (plurals, case, spelling slips);
- attempts of every kind through the API, with encrypted typed answers;
- chapter practice counts and card filters;
- a PDF lesson's chapters and report;
- the database migration;
- the fake model's repairs (an ungrounded blank dropped, answer letter corrected, duplicate card
  dropped, an invented locator replaced);
- one failed model call keeping the rest;
- leading and listed locators fixed.

**Live** (real platform, Chromium, real CSP, offline engine): the Overview shows *In brief* and a
5-entry detailed summary. Chapter 2's practice button opens the quiz filtered to its 4 questions.
Every question type was answered in the browser: a wrong fill-in-the-blank shows the answer, a short
answer was graded 84/100 with feedback, and true/false, MCQ and scenario work. The flashcard filter
showed analyze cards citing 3:32. The glossary shows first mentions and related terms. No console
errors, and no horizontal scrolling at 390 px on any of the four tabs.

## 8. Limitations

- Offline question quality is extractive: options come from the material's own terms, and scenario
  questions are the material's own sentences with the term masked, rather than new situations. The
  local model writes genuinely new scenarios.
- Short-answer grading offline is word coverage, not understanding. With the local model running,
  it's a rubric score.
- The brief's *create* level is generated by the model when it chooses to. §7 makes all six levels,
  including *create*, deliberate.
