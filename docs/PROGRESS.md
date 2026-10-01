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
| 4 | Speech & document intelligence | ⏳ in progress | |
| 5 | AI learning-material generation | ⏳ planned | |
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

## Couldn't be verified on this PC

- YouTube and Hugging Face are blocked on this network.
- There is no Mac, no Docker and no usable GPU (a GT 710).
