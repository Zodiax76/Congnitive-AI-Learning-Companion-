# Brief §13 — Export & interoperability

Every lesson's **Report & export** tab (and its header) offers:

| Download | What | Needs (§10) |
|---|---|---|
| **Study guide (PDF)** | the brief's study guide: title, summary, chapters, key concepts, glossary, questions, references | download + summaries; the quiz too for *Questions* |
| Lecture report (PDF) | the fuller report: how it was generated, and your own progress (Phase 3) | download + report |
| **Anki deck (.apkg)** | the flashcards with the brief's fields | download + flashcards |
| **Cards (.txt)** | the same cards as a tab-separated file Anki imports, and a spreadsheet opens | download + flashcards |
| Notes (.md), Subtitles (.srt), Transcript (.txt) | as before | download + notes / lecture |

Code:
- [`companion/exports.py`](../../companion/exports.py): `study_guide_pdf`, `references`, `anki_notes`,
  `anki_deck`, `anki_text`;
- [`services/learning/app.py`](../../services/learning/app.py): `/study-guide.pdf`, `/flashcards.apkg`,
  `/flashcards.txt`.

## Study guide

```
Study Guide
 ├── Title       title, source, length, difficulty, study time, who it was prepared for
 ├── Summary     the in-brief line, the summary, the key points
 ├── Chapters    each with its span, summary, points and concepts
 ├── Key concepts  most important first, each with its definition and locator
 ├── Glossary    alphabetical
 ├── Questions   every question, then an answer key with explanations
 └── References  the source's citation, then every locator the guide uses, in the lecture's order,
                 with what cites it ("[2:20] Chapter 1, loss function, Q3, Q18")
```

- **References as an index.** Every bracketed locator in the guide (`[2:20]`, `[p. 14]`) is listed
  once, in the order of the lecture or document. The list shows which chapter, concept or question
  cites that moment, so the references double as an index back into the material.
- **Links to the moment.** For a YouTube lecture each reference is a link to that moment of the
  video (`&t=140s`).
- **What a share allows.** A guide only contains what the reader was given. Someone shared the
  summaries but not the quiz gets a guide without *Questions*, and without the download permission
  there is no guide.

## Anki

The brief's fields: **Front · Back · Tags · Source · Chapter · Difficulty.**

| Field | Content |
|---|---|
| Front, Back | the card |
| Source | the lecture and the moment or page (*Intro to ML, at 2:20*), a link to that moment for YouTube |
| Chapter | the chapter the card belongs to (§5) |
| Difficulty | from the card's Bloom level: remember/understand → *easy*, apply/analyze → *medium*, evaluate/create → *hard* |
| Concept | the concept the card tests (an extra field) |
| Tags | `cognitive-companion`, `lesson::…`, `concept::…`, `bloom::…`, `difficulty::…`, `chapter::…`. Anki's `::` makes them a browsable hierarchy |

**The `.apkg` deck:**
- It uses a new note type, *Cognitive Companion card (v2)*. The card back shows concept, chapter
  and difficulty under the answer, and the source beneath.
- Note GUIDs are stable, so importing again updates the deck instead of duplicating it.

**The `.txt` file:** it uses the header Anki 2.1.55 and later read on import.

```
#separator:tab
#html:false
#deck:Cognitive Companion::Introduction to Machine Learning
#columns:Front	Back	Source	Chapter	Difficulty	Concept	Tags
#tags column:7
```

## Decisions

- **A flashcard's difficulty is derived from its Bloom level.** Cards have no difficulty of their
  own (questions do, §5). This is recorded in PROGRESS.md.
- **The old Anki note type is replaced, not changed.** A note type keeps its fields once Anki has
  seen it, so the new one has a new id. A deck imported before §13 keeps its old cards, and a new
  import adds the v2 ones.

## Tests and live check

[`tests/test_exports.py`](../../tests/test_exports.py), 6 tests:

- the notes' fields, tags and difficulty mapping;
- the `.txt` header and columns;
- the `.apkg`'s note-type fields and tags, read back from the package's own database;
- the references' order and cited-by;
- the study guide's sections, in the brief's order, read back from the PDF;
- what a share without the quiz, or without download, produces;
- the lesson's card exports end to end.

Live run on the multi-process platform (ports 8200–8205, Chromium). The three files were downloaded
by clicking the buttons. The guide was then rendered page by page and read. That caught two
problems, both fixed:
- the answer key printed each locator twice;
- the references repeated the lecture title on every line, in first-use order. They are now in the
  lecture's order, with what cites each moment.

The guide for the sample lecture is 6 pages, and there were no console errors.

**Not verified:** importing into Anki itself (Anki isn't installed on this PC). The package's
internal database was checked instead: note type, fields and tags.
