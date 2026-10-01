# Software Requirements Specification
## Cognitive AI Learning Companion
### A privacy-preserving, RAG-based, local-AI learning and collaboration platform

| | |
|---|---|
| Document | Phase 1 — Requirement Analysis & System Design |
| Version | 1.0 |
| Date | 30 September 2026 |
| Author | Dhruv Parmar (MSc IT) |
| Status | Baseline for Phases 2–12 |
| Structure | Adapted from ISO/IEC/IEEE 29148:2018 (software requirements specification) |

---

## Contents

1. [Introduction](#1-introduction)
2. [Overall description](#2-overall-description)
3. [External interface requirements](#3-external-interface-requirements)
4. [Functional requirements](#4-functional-requirements)
5. [Non-functional requirements](#5-non-functional-requirements)
6. [Use cases](#6-use-cases)
7. [User stories](#7-user-stories)
8. [System constraints](#8-system-constraints)
9. [Risk analysis](#9-risk-analysis)
10. [Initial system design](#10-initial-system-design)
11. [Traceability matrix](#11-traceability-matrix)
- [Appendix A — Glossary](#appendix-a--glossary)
- [Appendix B — Implementation status summary](#appendix-b--implementation-status-summary)

---

## 1. Introduction

### 1.1 Purpose

This document specifies the requirements of the Cognitive AI Learning Companion. It is the baseline that
the later phases (architecture, AI generation, RAG, assessment, knowledge graph, collaboration, analytics,
security and evaluation) build on and are verified against. It is written for the project supervisor
and examiners, and for the developer as the reference for design and testing.

### 1.2 Scope

The system turns unstructured educational content (YouTube lectures, local audio/video recordings and PDF
study material) into structured, interactive learning resources. It then helps learners understand,
practise, retain and discuss that content.

The system shall:

- **ingest** YouTube URLs, audio/video files and PDFs, and produce a transcript or page-referenced text;
- **generate** a summary, chapters, key points, a glossary, a knowledge graph, flashcards, a quiz and a
  lecture report, all traceable to timestamps or pages in the source;
- **converse** about each lecture through retrieval-augmented generation (RAG) grounded in the source;
- **assess** understanding with Bloom's-taxonomy questions, spaced repetition and explanation grading,
  and report learning analytics;
- **connect** learners through unique usernames, permission-based sharing, study groups and private chat;
- **export** reports as PDF and flashcards as Anki decks.

Three objectives govern every design decision:

1. **Intelligent learning.** Convert content into meaningful learning resources.
2. **Cognitive learning.** Evaluate understanding with Bloom's taxonomy and spaced repetition.
3. **Privacy-preserving AI.** Do the core AI processing on the user's machine (Ollama, Whisper, local
   embeddings) without commercial AI APIs.

**Out of scope for this release:** mobile apps, live-streamed lectures, OCR of scanned PDFs (planned),
video content understanding beyond speech, payment or licensing, and institution-wide LMS integration.

### 1.3 Definitions, acronyms and abbreviations

| Term | Meaning |
|---|---|
| ASR | Automatic speech recognition (speech-to-text) — here, OpenAI Whisper run locally via faster-whisper |
| Bloom's taxonomy | Hierarchy of cognitive skills: remember, understand, apply, analyze, evaluate, create |
| Chunk | A ~120-word passage of a transcript, the unit of retrieval |
| Embedding | A vector representing the meaning of a text, used for semantic search |
| Feynman technique | Learning by explaining a concept in plain words; gaps in the explanation reveal gaps in understanding |
| Knowledge graph | Nodes (concepts/terms) connected by typed relations (is a, causes, part of …) |
| LLM | Large language model; here a small open model served locally by Ollama |
| Locator | A reference into the source: a timestamp `[12:30]` or a page `[p. 4]` |
| Mastery | 0–100 estimate of how well a learner knows a concept, combining quiz, explanation and flashcard evidence |
| Provenance | Record of what produced a result: engine, model and version, settings, prompt version, input hash |
| RAG | Retrieval-augmented generation: retrieve relevant passages, then generate an answer grounded in them |
| SM-2 | The SuperMemo-2 spaced-repetition scheduling algorithm |
| Study kit | Everything generated for one lesson: analysis, notes, glossary, graph, quiz, flashcards |
| Lesson | One ingested source together with its study kit |

A fuller glossary is in [Appendix A](#appendix-a--glossary).

### 1.4 References

1. ISO/IEC/IEEE 29148:2018 — *Systems and software engineering — Life cycle processes — Requirements engineering.*
2. ISO/IEC 25010:2023 — *Systems and software quality models* (used for the non-functional categories).
3. Anderson, L. W. & Krathwohl, D. R. (2001). *A Taxonomy for Learning, Teaching, and Assessing* (revised Bloom's taxonomy).
4. Wozniak, P. A. (1990). *Optimization of learning* — the SM-2 algorithm.
5. Lewis, P. et al. (2020). *Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks.* NeurIPS.
6. Radford, A. et al. (2022). *Robust Speech Recognition via Large-Scale Weak Supervision* (Whisper).
7. OWASP Top 10 (2021) and OWASP ASVS 4.0 — security verification.
8. Digital Personal Data Protection Act, 2023 (India) and EU GDPR — personal-data handling principles.

### 1.5 Document overview

Section 2 describes the product's context, users and environment. Sections 3–5 state the requirements.
Section 6 gives use-case diagrams and specifications, and Section 7 the user stories. Sections 8 and 9
record constraints and risks. Section 10 gives the initial design, and Section 11 traces every requirement
to use cases, stories, code and tests.

Every requirement has a unique ID (FR-xx, NFR-xx), a MoSCoW priority (Must / Should / Could / Won't
this release), acceptance criteria, and an implementation status as of this baseline:
**✅ Implemented** · **🟡 Partial** · **⏳ Planned (phase n)**.

---

## 2. Overall description

### 2.1 Product perspective

The platform is a new, self-contained web application. It is not part of a larger system and replaces no
existing one. It depends on three external capabilities, two of which run on the learner's own machine:

![System context](diagrams/context.svg)

*Figure 1 — System context. Only YouTube is reached over the internet, and only for public captions or
audio of a URL the learner supplied. All AI processing (speech-to-text, the language model and
embeddings) runs locally.*

A proof of concept (POC) was built before this specification. It validated the end-to-end flow and is the
starting implementation that later phases refactor into the target architecture (Phase 2).

### 2.2 Product functions (summary)

| Area | Functions |
|---|---|
| Accounts & discovery | Register, sign in, profile, find people by unique username |
| Content ingestion | YouTube URL; audio/video upload; PDF upload; text/subtitle upload |
| Processing | Captions or local speech-to-text; PDF text by page; chunking and semantic indexing |
| AI study kit | Summary, chapters, key points, glossary, knowledge graph, flashcards, quiz, notes, lecture report |
| Lecture intelligence | Chat grounded in the lecture with clickable timestamp/page citations |
| Cognitive assessment | Bloom-tagged quiz; SM-2 flashcards; Feynman explanation grading; mastery per concept |
| Analytics & export | Progress dashboard, cognitive profile, AI learning report; PDF, Anki, SRT, TXT, Markdown exports |
| Collaboration | Connection requests; permission-based sharing; study groups with group chat and AI `/ask`; private chat |

### 2.3 User classes and characteristics

| User class | Description | Frequency | Technical skill | Key needs |
|---|---|---|---|---|
| **Learner** (primary) | Student studying from lectures and PDFs | Daily, 20–90 min sessions | Basic web use | Fast, trustworthy notes; practice; knowing what to revise |
| **Peer learner** | Another learner who receives shared material or messages | Weekly | Basic | Easy access to what friends share; private conversation |
| **Group member** | Member of a study group | Around exams | Basic | Shared material, discussion, asking the AI together |
| **Administrator** | Runs the installation (at first, the learner themself) | Setup and occasionally | Moderate (installs Ollama, runs scripts) | Simple setup, health visibility, audit trail |
| *Instructor* (future) | Teacher sharing curated lectures with a class | — | Basic | Deferred to a later release; the permission model already supports it |

### 2.4 Operating environment

| Item | Baseline (development and reference machine) | Supported |
|---|---|---|
| OS | Windows 11 Pro | Windows 10/11; Linux and macOS (Phase 2 containerisation) |
| CPU / RAM | Intel Core i7-7700K (4 cores / 8 threads), 48 GB RAM | 4+ cores, 16 GB+ RAM recommended |
| GPU | GeForce GT 710 (2 GB) — slower than the CPU, so disabled | Optional; used when capable (≥ 6 GB VRAM) |
| Runtime | Python 3.14, Ollama 0.34, faster-whisper 1.2 | Python 3.11+ |
| Browser | Current Chrome / Edge / Firefox | Any evergreen browser; responsive down to 360 px width |
| Network | Local only, except YouTube and one-time model downloads | Works fully offline for uploaded files once models are installed |

### 2.5 Design and implementation constraints

The full list is in [Section 8](#8-system-constraints). The most influential are:

- **Local AI only.** No commercial AI API receives user content; the code contains no cloud AI client (C-01).
- **CPU-only inference** on the reference machine limits practical models to about 4B parameters (C-05).
- **Restricted network.** YouTube and Hugging Face are blocked on the development network, so model
  downloads use alternative mirrors (C-08).

### 2.6 Assumptions and dependencies

| ID | Assumption / dependency | Impact if false |
|---|---|---|
| A-01 | Ollama is installed and the project's models are downloaded once | AI features fall back to the offline heuristic engine (lower quality) |
| A-02 | Lecture audio is mostly speech in a language Whisper supports | Transcripts of music-only or silent videos will be empty |
| A-03 | PDFs contain a text layer | Scanned PDFs need OCR (planned) |
| A-04 | Users have the right to study the material they upload | Copyright risk (R-11) |
| A-05 | One installation serves one person or a small group on a LAN | Larger use needs Phase 2's scalable architecture |
| A-06 | YouTube keeps publishing captions through its public endpoints | Falls back to audio download + Whisper |

---

## 3. External interface requirements

### 3.1 User interface

- **UI-01** A single-page web application with Library, Community, Messages and Progress areas, and a
  lesson workspace with tabs: Overview, Chapters, Notes, Glossary, Knowledge graph, Chat, Quiz,
  Flashcards, Explain it back, Report & export, Share.
- **UI-02** The source (video, audio or PDF) and its transcript are shown beside the study tools. Every
  locator is clickable and seeks the player or opens the PDF page.
- **UI-03** Light and dark themes follow the operating-system setting. Layouts work from 360 px phone
  width without horizontal scrolling.
- **UI-04** Long-running work shows its stage (queued → extracting → indexing → analysing → ready/failed)
  with a human-readable detail message.
- **UI-05** The active AI engine is always visible (Local AI · model, or Offline), so the learner knows
  what produced each result.

### 3.2 Hardware interfaces

No special hardware. Microphone and camera are not used. A GPU is used only when explicitly enabled (C-05).

### 3.3 Software interfaces

| ID | Interface | Purpose | Protocol / format |
|---|---|---|---|
| SI-01 | Ollama (local, port 11435) | Language model `/api/chat` with JSON-schema-constrained output; embeddings `/api/embed` | HTTP/JSON |
| SI-02 | faster-whisper (in-process) | Speech-to-text with segment timestamps | Python API; CTranslate2 model files |
| SI-03 | YouTube | Public captions (`youtube-transcript-api`), title (oEmbed), audio (`yt-dlp`) when no captions | HTTPS |
| SI-04 | SQLite | Relational storage and stored embeddings | SQL |
| SI-05 | File system | Uploaded files, model files | Local paths |
| SI-06 | Anki | Flashcard export | `.apkg` package (SQLite inside a zip) |

### 3.4 Communications interfaces

- **CI-01** The browser talks to the server over HTTP on `127.0.0.1:8100` (REST/JSON). Serving on a LAN
  or the internet requires TLS (Phase 11).
- **CI-02** Near-real-time updates (group chat, private messages, processing status) use short polling
  (2.5–3 s) in this baseline. Phase 2 introduces WebSockets.

---

## 4. Functional requirements

Each requirement lists its acceptance criteria and how it is verified. "Test:" names an automated test
in `tests/`.

### 4.1 Accounts and discovery

| ID | Requirement | Priority | Acceptance criteria | Status |
|---|---|---|---|---|
| **FR-01** | The system shall let a person register with a unique username and password, sign in, sign out, and edit a display name and bio. | Must | Usernames are 3–32 characters `[A-Za-z0-9_.-]` and unique case-insensitively. Passwords are ≥ 6 characters and stored only as salted PBKDF2-SHA256 hashes (200,000 iterations). A wrong password gets a generic error. The session is an HttpOnly, SameSite=Lax cookie. Test: `test_register_login_and_duplicate` | ✅ |
| **FR-02** | The system shall let a user find other users by their unique username or display name. | Must | `@username` or a name fragment (≥ 2 characters) returns up to 20 matches, exact username first, with connection status. SQL wildcards in queries are escaped. An exact lookup is case-insensitive and gives 404 when absent. Test: `test_username_discovery` | ✅ |

### 4.2 Content ingestion

| ID | Requirement | Priority | Acceptance criteria | Status |
|---|---|---|---|---|
| **FR-03** | The system shall create a lesson from a YouTube URL. | Must | Accepts watch, youtu.be, shorts, embed and live URLs, and bare 11-character IDs. Rejects other URLs with a message. A preview shows the title, channel, length, chapters and caption availability before adding; removed, private and live videos are refused with the reason (Phase 3). Test: `test_youtube_id`, `test_youtube_uses_captions`, `test_youtube_preview_shows_metadata_and_captions`, `test_youtube_videos_that_cant_be_used_are_refused` | ✅ |
| **FR-04** | The system shall accept local audio (mp3, wav, m4a, aac, ogg, flac, opus, wma) and video (mp4, mkv, webm, mov, avi, m4v) uploads up to 500 MB. | Must | Other types get 400. Oversized uploads get 413 and leave no file behind. The stored file is named by lesson ID, never by the client's filename. Files are checked by their contents: a file that doesn't decode, or has no audio track, gets 400 (Phase 3). Test: `test_bad_media_is_refused_at_upload`, `test_audio_file_formats_are_accepted` | ✅ |
| **FR-05** | The system shall accept PDF uploads and extract text per page. | Must | Each passage carries its page number, its paragraph and that paragraph's position on the page. Pages without a text layer are read with OCR. Locked or invalid PDFs are refused at upload. Test: `test_pdf_and_subtitle_uploads`, `test_pdf_paragraphs_keep_page_and_position`, `test_scanned_pages_are_read_with_ocr` | ✅ (OCR added in Phase 3) |
| **FR-06** | The system shall generate a transcript automatically. | Must | YouTube: captions (any language, translated to English when needed), otherwise audio + local Whisper. Uploads: local Whisper with voice-activity detection. Every segment has a start time. Subtitle files (.srt/.vtt) keep their cue times. Failures state the reason. Test: `test_youtube_without_captions_or_audio_fails_cleanly`, `test_srt_parsing` | ✅ |

### 4.3 AI study-kit generation

| ID | Requirement | Priority | Acceptance criteria | Status |
|---|---|---|---|---|
| **FR-07** | The system shall generate a summary of each lesson. | Must | One paragraph of 4–6 sentences, plus topics, difficulty with a reason, and an estimated study time. | ✅ |
| **FR-08** | The system shall detect chapters. | Must | 3–8 ordered chapters, each with a title, start and end locator, one-sentence summary and 2–4 points. Test: `test_reports_and_exports` | ✅ |
| **FR-09** | The system shall extract key points. | Must | 3–6 key points, each ending with a locator. | ✅ |
| **FR-10** | The system shall generate a glossary. | Must | Every term the material explains (up to 40), A–Z, each with a definition and locator. Searchable in the UI. Test: `test_reports_and_exports` | ✅ |
| **FR-11** | The system shall generate flashcards. | Must | One card per concept and per other glossary term. Front is a question, back the answer with a locator. | ✅ |
| **FR-12** | The system shall generate a multiple-choice quiz. | Must | ≥ 6 questions with exactly 4 unique options and one correct answer. The answer is kept on the server until the learner answers, then an explanation with a locator is shown. The model names the correct option by letter (small models confuse 0- and 1-based indexes); option labels it adds are stripped; when the explanation clearly describes a different option, the answer is corrected; options are shuffled with a seed from the question, so the right answer isn't always in the same position; malformed questions are discarded. Every correction is counted in the provenance record. Test: `test_ollama_study_pack_is_used_and_repaired` | ✅ |
| **FR-13** | The system shall produce a lecture report. | Must | Contains metadata (source, length, difficulty, study time, generated by/on, reader), summary, chapters, key points, concepts, glossary, concept map, this learner's progress, a self-test with an answer key, and a provenance statement. Viewable in the UI and exportable as PDF (FR-20). | ✅ |
| **FR-16** | The system shall generate a knowledge graph. | Must | Nodes are concepts and glossary terms. Edges are typed (is a, part of, causes, involves, example of, contrasts with, related to), and only link existing nodes. Rendered interactively: selecting a node shows its definition and links. Test: `test_reports_and_exports` | ✅ (cross-lesson graph ⏳ Phase 8) |

### 4.4 Lecture intelligence

| ID | Requirement | Priority | Acceptance criteria | Status |
|---|---|---|---|---|
| **FR-14** | The system shall answer questions about a lecture conversationally, grounded in that lecture (RAG). | Must | Answers use only the lecture unless they state they go beyond it, and cite locators. Small lectures are sent whole; larger ones through hybrid retrieval (local embeddings + BM25). Conversation history is kept per user and lesson and can be cleared. Test: `test_chat_with_lecture_cites_timestamps`, `test_hybrid_search_finds_paraphrases` | ✅ (evaluation of grounding ⏳ Phase 6/12) |
| **FR-15** | The system shall reference sources by timestamp or page. | Must | Locators in notes, chapters, glossary, quiz explanations and chat answers are clickable. A locator the model invents that isn't in the source is replaced by the real passage's locator before storage. Test: `test_ollama_study_pack_is_used_and_repaired` | ✅ |

### 4.5 Cognitive assessment and adaptive learning

| ID | Requirement | Priority | Acceptance criteria | Status |
|---|---|---|---|---|
| **FR-17** | The system shall assess learners with Bloom's-taxonomy questions. | Must | Every question is tagged remember, understand, apply or analyze. A quiz covers at least three levels. Accuracy per level is shown as a cognitive profile. Test: `test_reports_and_exports` | ✅ (evaluate/create levels, adaptive difficulty ⏳ Phase 7) |
| **FR-18** | The system shall schedule flashcard reviews with spaced repetition. | Must | SM-2 with grades again/hard/good/easy. Intervals 1 → 6 → ×ease days. "Again" resets to ~10 minutes. Ease ≥ 1.3. Schedules are per user. Test: `test_sm2_schedule` | ✅ |
| **FR-27** | The system shall grade a learner's own explanation of a concept (Feynman technique). | Should | Score 0–100, what was covered, what is missing, feedback and a model answer. Feeds mastery. Test: `test_practice_updates_mastery_and_progress` | ✅ |

### 4.6 Analytics and export

| ID | Requirement | Priority | Acceptance criteria | Status |
|---|---|---|---|---|
| **FR-19** | The system shall provide learning analytics. | Must | Per-concept mastery (quiz 40%, explanations 40%, flashcards 20%, latest attempt counts), lesson mastery, quiz accuracy, cognitive profile, flashcards due, 14-day activity and streak, and an AI learning report with recommendations. | ✅ (longitudinal analytics ⏳ Phase 10) |
| **FR-20** | The system shall export the lecture report as PDF. | Must | A valid PDF with Unicode text (a TrueType font when available), an answer key on a separate page, and provenance. Test: `test_reports_and_exports`, `test_exports` | ✅ |
| **FR-21** | The system shall export flashcards as an Anki deck. | Must | A valid `.apkg` that Anki can import. Stable deck and note IDs, so re-importing updates rather than duplicates. Test: `test_exports` | ✅ |
| **FR-28** | The system should export notes (Markdown) and the transcript (SRT for timed sources, TXT for all). | Should | SRT cues are sequential and well-formed. SRT for untimed material gets 400. | ✅ |

### 4.7 Collaboration

| ID | Requirement | Priority | Acceptance criteria | Status |
|---|---|---|---|---|
| **FR-22** | The system shall let users connect through requests that the other person accepts or declines. | Must | States: none → pending → accepted/declined. Only the addressee answers. Asking someone who already asked you connects both. Either side can remove the connection. Pending requests are counted in the navigation. Test: `test_connection_requests` | ✅ |
| **FR-23** | The system shall let users share a lesson with a connection or a study group. | Must | Sharing a lesson still being processed is refused. Direct sharing needs an accepted connection. Group sharing needs membership. The recipient is notified in private or group chat. Test: `test_connect_share_collaborate_and_access_control` | ✅ |
| **FR-24** | The system shall enforce permission levels on shared material. | Must | Levels: **view** (study, practise, export) < **reshare** (also share on) < **edit** (also rename, regenerate) < **owner** (also delete, change or revoke any grant). No one can grant more than they hold. A grant stays valid only while its grantor still holds at least reshare access, so revoking, downgrading or a grantor leaving the group also withdraws what they passed on. The owner sees every grant; a resharer sees only their own. Revoking takes effect on the next request. Test: `test_permission_levels`, `test_access_passed_on_is_withdrawn_with_the_grantor` | ✅ |
| **FR-25** | The system shall provide private one-to-one chat between connected users. | Must | Only connected users can send. Conversations list the last message and unread count. Opening a thread marks it read. Nobody else can read it. Test: `test_private_messages` | ✅ (encryption at rest ⏳ Phase 11; WebSocket delivery ⏳ Phase 2) |
| **FR-26** | The system should support study groups with group chat and an AI assistant (`/ask`) answering from the group's shared material. | Should | Only members can read or post. Group progress shows each member's mastery on shared lessons. | ✅ |

### 4.8 Platform

| ID | Requirement | Priority | Acceptance criteria | Status |
|---|---|---|---|---|
| **FR-29** | The system shall run its AI on local models and remain usable when they are unavailable. | Must | The engine is the project's own Ollama instance. If it isn't reachable, every AI feature uses the offline engine. The code contains no cloud AI client. Test: `test_engine_selection_is_always_local`, `test_no_cloud_ai_code_remains`, `test_model_failure_falls_back_to_offline` | ✅ |
| **FR-30** | The system shall record provenance for every generated study kit. | Must | Engine, model, model digest, settings (temperature, seed), prompt version, embedding model, SHA-256 of the input, generation time. Shown in the Report tab and PDF. | ✅ |
| **FR-31** | The system shall let the owner delete a lesson and everything derived from it. | Must | Removes the study kit, attempts, reviews, chat, explanations, shares, embeddings and the uploaded file. | ✅ |

---

## 5. Non-functional requirements

Categories follow ISO/IEC 25010 and the eleven qualities named in the Phase 1 brief. Each requirement is
measurable and says how it is verified.

### 5.1 Privacy

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-PRV-01 | No lecture content, transcript, question or answer is ever sent to a third-party AI service. The engine is local (Ollama) or offline, and no cloud AI client exists in the code. | Tests `test_engine_selection_is_always_local`, `test_no_cloud_ai_code_remains` | ✅ |
| NFR-PRV-02 | The UI shows at all times which engine is active (local model or offline). | UI inspection (engine badge) | ✅ |
| NFR-PRV-03 | Private messages and lessons are visible only to their participants or grantees. | Tests `test_private_messages`, `test_permission_levels` | ✅ |
| NFR-PRV-04 | A user can delete their content, and all derived data is removed. | FR-31 | ✅ (account deletion and data export ⏳ Phase 11) |
| NFR-PRV-05 | Data minimisation: only a username, display name, optional bio and password hash are collected. | Schema review | ✅ |

### 5.2 Security

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-SEC-01 | Passwords are stored only as salted PBKDF2-SHA256 hashes (≥ 200,000 iterations), compared in constant time. | Code review | ✅ |
| NFR-SEC-02 | Every API endpoint except register/login requires a valid session. Authorisation is checked on the server for every lesson, share, group and message. | Tests (401/403/404 cases) | ✅ |
| NFR-SEC-03 | All user- and AI-generated text is HTML-escaped before rendering (no XSS). Markdown is rendered only after escaping. | Code review of `esc()`/`md()` | ✅ |
| NFR-SEC-04 | Uploads are type-checked, size-limited (500 MB) and stored under server-generated names. | Tests | ✅ |
| NFR-SEC-05 | SQL is always parameterised. LIKE wildcards in search input are escaped. | Code review; `test_username_discovery` | ✅ |
| NFR-SEC-06 | Rate limiting, CSRF tokens, TLS, RBAC, encryption at rest and audit logging. | Phase 11 security review | ⏳ Phase 2/11 |

### 5.3 Reliability

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-REL-01 | A failing model call never fails the request. The feature degrades to the offline engine and the reason is logged. | `test_model_failure_falls_back_to_offline` | ✅ |
| NFR-REL-02 | A failed ingestion marks the lesson `failed` with a reason, and it can be retried with Regenerate without uploading again. | `test_youtube_without_captions_or_audio_fails_cleanly` | ✅ |
| NFR-REL-03 | Model output is validated against a JSON schema at decode time (Ollama `format`), and again after decoding. Invalid parts are repaired or replaced, not stored. | `test_ollama_study_pack_is_used_and_repaired` | ✅ |
| NFR-REL-04 | Background jobs survive a server restart (durable queue with retries). | Phase 2 | ⏳ Phase 2 |

### 5.4 Scalability

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-SCA-01 | Lectures of any length are processed: material over 3,000 words is summarised part by part (map-reduce) before generation, and chat retrieves passages instead of sending everything. | `test_long_material_is_condensed_part_by_part` | ✅ |
| NFR-SCA-02 | The baseline supports ≥ 20 concurrent users on one machine. | Load test | ⏳ Phase 12 |
| NFR-SCA-03 | Services can scale independently (separate processing workers, vector store, database). | Architecture review | ⏳ Phase 2 |

### 5.5 Maintainability

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-MNT-01 | AI access goes through one abstraction (`ai.py`) with interchangeable engines. Changing the model is a configuration change (`COMPANION_LLM`). | Code review | ✅ |
| NFR-MNT-02 | Every functional requirement has at least one automated test. The suite runs in under 2 minutes without network or models. | `pytest` (41 tests, ~45 s) | ✅ |
| NFR-MNT-03 | Dependencies are pinned. Known incompatibilities are documented next to the pin (e.g. PyAV < 19 for faster-whisper 1.2.1). | `requirements.txt` | ✅ |

### 5.6 Performance

Measured on the reference machine (Section 2.4), CPU only.

| ID | Requirement | Target | Measured | Status |
|---|---|---|---|---|
| NFR-PRF-01 | Speech-to-text speed (Whisper `base`, int8) | ≥ 3× real time | 49 s clip in 5.4 s ≈ **9× real time** | ✅ |
| NFR-PRF-02 | Local LLM prompt processing | ≥ 30 tokens/s | **50–55 tokens/s** (after disabling the GT 710 Vulkan backend, which gave 6.5) | ✅ |
| NFR-PRF-03 | Study kit for a 7-minute lecture with the local LLM | ≤ 15 min, in the background | `gemma3:4b`: **14 min 10 s** (15 min 48 s on a re-run) | 🟡 at the limit; faster generation ⏳ Phase 5 |
| NFR-PRF-04 | Offline-engine study kit for a 7-minute lecture | ≤ 2 s | < 1 s | ✅ |
| NFR-PRF-05 | Page navigation and non-AI API calls | p95 ≤ 300 ms | Not yet measured formally | ⏳ Phase 12 |
| NFR-PRF-06 | Chat answer from the local LLM | first answer ≤ 60 s | **52 s** for a grounded 3-paragraph answer | 🟡 meets the target; streaming ⏳ Phase 6 |

### 5.7 Availability

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-AVL-01 | Core studying (notes, quiz, flashcards, exports) works when the AI model or the internet is unavailable. | Offline-engine tests | ✅ |
| NFR-AVL-02 | Health endpoints and service monitoring. | Phase 2 | ⏳ Phase 2 |

### 5.8 Auditability

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-AUD-01 | Sharing actions are recorded with who, what, whom, permission and when, and are visible to the owner. | `GET /api/lessons/{id}/access` | ✅ |
| NFR-AUD-02 | A tamper-evident (hash-chained) audit log of security-relevant events: sign-in, sharing, permission changes, deletions. | Phase 11 | ⏳ Phase 2/11 |

### 5.9 Model reproducibility

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-REP-01 | Generation uses fixed settings (temperature 0.2, seed 42) and a versioned prompt set (`PROMPT_VERSION`). | Code review; provenance record | ✅ |
| NFR-REP-02 | Each study kit stores the model name and digest, settings, prompt version and SHA-256 of its input, so it can be regenerated and compared. | `test_ollama_study_pack_is_used_and_repaired` | ✅ |
| NFR-REP-03 | Model files are stored in a project-specific folder and never shared with other projects. | `start_ollama.bat` | ✅ |

### 5.10 Explainability

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-EXP-01 | Every generated statement that summarises the source carries a locator that resolves to a real timestamp or page. | Locator repair; FR-15 | ✅ |
| NFR-EXP-02 | Quiz answers come with an explanation. Explanation grades list what was covered and missed. | FR-12, FR-27 | ✅ |
| NFR-EXP-03 | Mastery scores are decomposable: the learner can see the quiz, explanation and flashcard components. | Progress page | ✅ |
| NFR-EXP-04 | The Report tab states how the kit was produced (engine, model, settings, input fingerprint). | FR-30 | ✅ |

### 5.11 Data integrity

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-INT-01 | Uploaded files are fingerprinted (SHA-256) on arrival. | `test_upload_is_fingerprinted_and_pdf_has_no_srt` | ✅ |
| NFR-INT-02 | Downloaded model files are verified against published SHA-256 checksums. | `ingest.download_model_from_modelscope` | ✅ |
| NFR-INT-03 | Referential integrity is enforced (SQLite foreign keys on). Deleting a lesson removes all dependants in one transaction. | FR-31 | ✅ |
| NFR-INT-04 | Regenerating a lesson replaces its study kit atomically. Stale quiz attempts and reviews for removed items are deleted. | Code review | ✅ |

### 5.12 Usability and accessibility

| ID | Requirement | Verification | Status |
|---|---|---|---|
| NFR-USE-01 | A new user can go from sign-up to a study kit of the sample lecture in ≤ 3 clicks after registering. | Walkthrough | ✅ |
| NFR-USE-02 | Keyboard operable: flashcards flip with Space/Enter, graph nodes are focusable, forms have labels. | Manual check | 🟡 formal WCAG 2.2 AA audit ⏳ Phase 12 |

---

## 6. Use cases

### 6.1 Use-case diagrams

![UC-01 overview](diagrams/uc-01-overview.svg)

*Figure 2 — UC-01 System overview.*

![UC-02 content and AI](diagrams/uc-02-content-ai.svg)

*Figure 3 — UC-02 Content ingestion and study-kit generation. «include» marks steps that always happen.*

![UC-03 learning](diagrams/uc-03-learning.svg)

*Figure 4 — UC-03 Learning, assessment and analytics. «extend» marks optional behaviour.*

![UC-04 collaboration](diagrams/uc-04-collaboration.svg)

*Figure 5 — UC-04 Connections, sharing and collaboration.*

The diagrams are generated from `diagrams/make_diagrams.py`.

### 6.2 Use-case catalogue

| ID | Use case | Primary actor | FRs |
|---|---|---|---|
| UC-A1 | Register / sign in | Learner | FR-01 |
| UC-C1 | Ingest YouTube URL | Learner | FR-03, FR-06 |
| UC-C2 | Upload audio / video | Learner | FR-04, FR-06 |
| UC-C4 | Upload PDF | Learner | FR-05 |
| UC-C5 | Upload text / subtitles | Learner | FR-06 |
| UC-C3 | Generate study kit (includes C8–C12) | System (Ollama) | FR-07–FR-13, FR-16, FR-30 |
| UC-L1 | Chat with lecture | Learner | FR-14, FR-15 |
| UC-L2 | Take Bloom's quiz | Learner | FR-12, FR-17 |
| UC-L3 | Review flashcards | Learner | FR-11, FR-18 |
| UC-L5 | Explain it back | Learner | FR-27 |
| UC-E1 | View learning analytics | Learner | FR-19 |
| UC-E2 | Export report / Anki / transcript | Learner | FR-20, FR-21, FR-28 |
| UC-S1 | Search users by username | Learner | FR-02 |
| UC-S2 / S3 | Send / answer connection request | Learner, Peer | FR-22 |
| UC-S4 / S5 | Share lesson with permission; change or revoke | Learner | FR-23, FR-24 |
| UC-S6 | Private chat | Learner, Peer | FR-25 |
| UC-S7–S9 | Study group, group chat, `/ask` | Group member | FR-26 |

### 6.3 Use-case specifications

#### UC-C1 — Ingest a YouTube lecture

| | |
|---|---|
| Primary actor | Learner |
| Supporting actors | YouTube; Whisper (local); Ollama (local) |
| Preconditions | Learner is signed in. |
| Trigger | Learner pastes a URL and chooses **Create lesson**. |
| Main flow | 1. System validates the URL and extracts the video ID. 2. System fetches the title (oEmbed) and creates the lesson in state *queued*. 3. System fetches captions (English preferred; otherwise another language translated to English). 4. System stores timestamped segments and indexes chunks with the local embedding model (*indexing*). 5. System runs UC-C3 (*analysing*). 6. Lesson becomes *ready*; the library card shows topics, difficulty and study time. |
| Alternative flows | 3a. No captions → download audio with yt-dlp → transcribe with Whisper → continue at 4. 4a. Embedding model unavailable → keyword search only; continue. 5a. Local LLM unavailable or fails → offline engine produces the kit; provenance records `offline`. |
| Exceptions | E1. Invalid URL → 400 with a message; no lesson created. E2. No captions and audio download fails → lesson *failed* with both reasons; the learner may Regenerate later. |
| Postconditions | Lesson with transcript, study kit and provenance exists and is visible only to its owner. |

#### UC-C2 — Upload a recording

As UC-C1, except: the learner selects a file (optionally a title). The system checks its type and size,
stores it under a server-generated name, and records its SHA-256. It then transcribes locally with
Whisper, downloading the model once on first use (from Hugging Face, or ModelScope with checksum
verification). **Exceptions:** unsupported type → 400; > 500 MB → 413; no speech detected → *failed*.

#### UC-C3 — Generate study kit

| | |
|---|---|
| Primary actor | System (processing pipeline), using Ollama |
| Preconditions | The lesson has segments with locators. |
| Main flow | 1. If the material has > 3,000 words, summarise it in ~2,500-word parts (map step). 2. Request an **outline** (summary, topics, chapters, key points, prerequisites, difficulty, study time) with schema-constrained JSON. 3. Request **concepts, glossary and relations**. 4. Request a **quiz** of 8 questions across Bloom levels for those concepts. 5. **Repair**: replace invented locators with the real locator of the best-matching passage; clamp importance; drop relations to unknown terms and malformed questions; top up sparse output from the offline engine. 6. Derive notes, flashcards and graph-based *analyze* questions. 7. Store the kit and provenance atomically. |
| Alternative flows | 2–4a. Any model call fails → offline engine for the whole kit. |
| Postconditions | Analysis, notes, quiz, flashcards and provenance stored; previous attempts and reviews for this lesson are replaced. |

#### UC-L1 — Chat with the lecture

| | |
|---|---|
| Primary actor | Learner (owner or grantee) |
| Preconditions | Lesson is ready; the learner has at least view access. |
| Main flow | 1. Learner asks a question (or picks a suggested one). 2. System selects context: the whole lecture if small (≤ 24,000 characters); otherwise the top 8 passages by hybrid score (0.6 × cosine similarity of local embeddings + 0.4 × BM25). 3. The local LLM answers with locators, using the last 10 turns as history. 4. The answer is stored and rendered; locators are clickable and seek the player. |
| Alternative flows | 3a. Model unavailable → the offline engine quotes the most relevant sentences with locators. |
| Postconditions | The turn is appended to this learner's private history for the lesson. |

#### UC-L3 — Review flashcards

Main flow: 1. System lists due cards (new, or with a due time in the past, most overdue first).
2. Learner flips the card (click/Space). 3. Learner grades it: again / hard / good / easy. 4. System
updates ease, interval and repetitions with SM-2 and schedules the next review; "again" re-queues the
card in this session. 5. When none are due, the system shows the next review time.

#### UC-S2 / UC-S3 — Connect with a user

Main flow: 1. Learner finds a person by `@username` (UC-S1) or in suggestions. 2. Learner chooses
**Connect**; a pending request is created. 3. The peer sees a badge and the request, and accepts it.
4. Both are connected and can message and share directly. **Alternatives:** 3a. Peer declines → no
connection; the learner may ask again later. 2a. The peer had already asked → connected immediately.
2b. Learner cancels the pending request.

#### UC-S4 / UC-S5 — Share material with a permission level

| | |
|---|---|
| Preconditions | Lesson ready; the sharer holds reshare, edit or owner access; the recipient is a connection or the target is a group the sharer belongs to. |
| Main flow | 1. Sharer opens **Share**, picks a group or connection and a permission level (limited to their own). 2. System records the grant (updating an existing one from the same sharer). 3. System announces it in the group chat or the recipient's private chat. 4. The recipient finds the lesson in their Library, with a badge showing their access. |
| Exceptions | Granting above one's own level → 403. Not connected → 403. Lesson still processing → 400. |
| UC-S5 | The owner changes any grant's level or revokes it; a sharer can revoke their own grants. Access changes take effect on the next request. |

#### UC-S6 — Private chat

Main flow: 1. Learner opens **Messages** and picks a connection. 2. System shows the thread and marks
received messages read. 3. Learner sends a message; the peer's unread badge increments (polling every
15 s; the thread polls every 3 s). **Exception:** not connected → sending is disabled (403).

#### UC-E2 — Export

Main flow: learner opens **Report & export** and downloads the PDF report, Anki deck, notes (.md),
subtitles (.srt, timed sources only) or transcript (.txt). Exports are available at view level, because
exporting is part of studying.

---

## 7. User stories

Format: *As a [role], I want [goal], so that [benefit].* Acceptance criteria are written as
Given/When/Then. MoSCoW priority in brackets.

### Epic E1 — Getting content in

- **US-01** [Must] As a learner, I want to paste a YouTube lecture link, so that I get notes without
  watching it twice.
  *Given* a valid link with captions *when* I create a lesson *then* it becomes ready with a summary,
  chapters and timestamps that open the video at that moment. → FR-03, FR-06–FR-09, FR-15
- **US-02** [Must] As a learner, I want to upload my recorded class, so that my own lectures become
  study material. *Given* an mp4 under 500 MB *when* I upload it *then* it is transcribed on my computer
  and I can see progress until it is ready. → FR-04, FR-06
- **US-03** [Must] As a learner, I want to upload lecture slides or notes as PDF, so that I can study
  them the same way. *Given* a text PDF *then* every note links to its page. → FR-05, FR-15
- **US-04** [Should] As a learner, I want a failed upload to tell me why and let me retry, so that I
  don't have to guess. → NFR-REL-02

### Epic E2 — Understanding

- **US-05** [Must] As a learner, I want a short summary and chapter list, so that I can decide what to
  focus on. → FR-07, FR-08
- **US-06** [Must] As a learner, I want a glossary of every term the lecture explains, so that I can
  look up jargon quickly. *When* I filter the glossary *then* matching terms appear A–Z with where they
  were explained. → FR-10
- **US-07** [Must] As a learner, I want to see how concepts connect, so that I understand the big
  picture. *When* I select a node *then* I see its definition and its links. → FR-16
- **US-08** [Must] As a learner, I want to ask questions about the lecture and see where each answer
  comes from, so that I can trust the answer. *Given* a question the lecture covers *then* the answer
  cites timestamps I can click. → FR-14, FR-15
- **US-09** [Must] As a privacy-conscious learner, I want AI to run on my own computer, so that my
  material and questions are never sent to a company. *Then* the badge reads "Local AI" and no
  commercial API is called. → FR-29, NFR-PRV-01

### Epic E3 — Practising and remembering

- **US-10** [Must] As a learner, I want a quiz that tests more than memorisation, so that I know whether
  I really understand. *Then* questions are labelled remember, understand, apply or analyze, and each
  answer is explained. → FR-12, FR-17
- **US-11** [Must] As a learner, I want flashcards scheduled just before I would forget them, so that I
  remember with the least effort. → FR-11, FR-18
- **US-12** [Should] As a learner, I want to explain a concept in my own words and get feedback, so
  that I find gaps in my understanding. → FR-27
- **US-13** [Must] As a learner, I want to see which concepts I'm weak on, so that I revise the right
  things. *Then* the progress page lists concepts weakest first with their mastery. → FR-19

### Epic E4 — Taking it with me

- **US-14** [Must] As a learner, I want a PDF lecture report, so that I can print it or revise
  offline. → FR-13, FR-20
- **US-15** [Must] As an Anki user, I want to export flashcards as a deck, so that I can review them in
  the app I already use. *When* I import the file into Anki *then* the cards appear in a deck named
  after the lecture, and importing again doesn't duplicate them. → FR-21
- **US-16** [Could] As a learner, I want the transcript as subtitles, so that I can use it with a video
  player. → FR-28

### Epic E5 — Studying together

- **US-17** [Must] As a learner, I want to find my classmate by their username, so that I can connect
  with the right person. → FR-02
- **US-18** [Must] As a learner, I want people to ask before connecting with me, so that strangers can't
  message me. → FR-22
- **US-19** [Must] As a learner, I want to share a lecture with a friend as view-only, so that they can
  study it but not share it further. *Given* view access *then* my friend's Share tab is disabled.
  → FR-23, FR-24
- **US-20** [Must] As a lesson owner, I want to see who has access and revoke it, so that I stay in
  control of my material. → FR-24, NFR-AUD-01
- **US-21** [Must] As a learner, I want to message a connection privately, so that we can discuss a
  lecture one-to-one. → FR-25
- **US-22** [Should] As a group member, I want to ask the AI a question in the group chat, so that the
  whole group gets the same grounded answer. → FR-26

### Epic E6 — Trust and operations

- **US-23** [Must] As a researcher evaluating the system, I want to know exactly which model and
  settings produced each study kit, so that results can be reproduced. → FR-30, NFR-REP-01/02
- **US-24** [Should] As the administrator, I want AI features to keep working (in reduced form) when
  the model is down, so that studying is never blocked. → NFR-REL-01, NFR-AVL-01
- **US-25** [Should] As the administrator, I want the project's models kept separate from my other
  projects, so that updating one never breaks another. → NFR-REP-03

---

## 8. System constraints

### 8.1 Technical constraints

| ID | Constraint | Consequence for design |
|---|---|---|
| C-01 | Core AI must run locally without commercial AI APIs. | Ollama (LLM + embeddings) and faster-whisper; the cloud engine used during prototyping was removed. |
| C-02 | Single developer, commodity hardware, no cloud budget. | Open-source stack; SQLite; runs on one PC. |
| C-03 | Windows 11 development machine without Docker or WSL. | Baseline runs natively with `.bat` launchers; containers are added in Phase 2 but can't be exercised on this machine until Docker is installed. |
| C-04 | Python 3.14. | Dependencies chosen for 3.14 wheels (e.g. faster-whisper/CTranslate2, PyAV 18). |
| C-05 | CPU-only inference: i7-7700K, 4 cores. The GT 710 (2 GB, Vulkan) is ~8× *slower* than the CPU for prompt processing. | Models ≤ ~4B parameters with 4-bit quantisation; the GPU is disabled by default (`OLLAMA_LLM_LIBRARY=cpu`); generation is a background job; prompts are split into small, schema-constrained requests. |
| C-06 | Small models make formatting and grounding mistakes. | JSON-schema-constrained decoding, locator repair, validation, and top-up from the extractive engine. |
| C-07 | Separate model storage per project (NetSentry already uses Ollama). | The project runs its own Ollama instance on port 11435, with models in `CognitiveCompanion-env/ollama-models`. |
| C-08 | The development network blocks YouTube and Hugging Face (connection reset). | Whisper models are fetched from ModelScope with checksum verification; YouTube ingestion is tested with mocks on this network. |
| C-09 | Browser-only client, no build tooling. | Plain HTML/CSS/JS, no CDN, so it works offline. |

### 8.2 Academic constraints

| ID | Constraint |
|---|---|
| C-10 | Delivered in 12 phases within the MSc schedule; each phase must leave a working, tested system. |
| C-11 | Claims about performance and quality must be backed by measurement (Phase 12 evaluation). |
| C-12 | All third-party components must have licences compatible with academic use and publication: Qwen3 and Qwen3-Embedding (Apache 2.0), Gemma 3 (Gemma Terms of Use), Whisper (MIT), FastAPI (MIT), fpdf2 (LGPL-3.0), genanki (MIT). |

### 8.3 Legal and ethical constraints

| ID | Constraint |
|---|---|
| C-13 | Personal data handling follows DPDP Act 2023 / GDPR principles: purpose limitation, minimisation, the right to delete. |
| C-14 | Users may only process content they have the right to study. Downloading YouTube audio is used only when no captions exist, for the user's own study. |
| C-15 | AI output is study support, not authoritative. The UI cites sources so learners can check. |

---

## 9. Risk analysis

Likelihood (L) and impact (I) are rated 1 (low) to 5 (high); score = L × I.
**High ≥ 15 · Medium 8–14 · Low ≤ 7.** "Observed" means the risk occurred during Phase 1 and the
mitigation is already in place.

| ID | Risk | L | I | Score | Mitigation | Contingency | Status |
|---|---|---|---|---|---|---|---|
| R-01 | The local LLM hallucinates facts or citations | 4 | 5 | **20 High** | Grounding prompts; schema-constrained output; locator validation and repair; citations visible to the learner | Offline extractive engine; faithfulness evaluation in Phase 12 | Mitigated, monitoring |
| R-02 | CPU inference too slow for a good experience | 4 | 4 | **16 High** | ~4B models; split prompts; background jobs; long material condensed first | Smaller model (e.g. 1–2B) for chat; streaming answers (Phase 6); GPU machine for the demo | Mitigated |
| R-03 | GPU auto-detection picks a weak GPU and slows everything | 3 | 4 | 12 Med | CPU backend by default; documented override | — | **Observed**, fixed (6.5 → 50 tokens/s) |
| R-04 | Network blocks required downloads (YouTube, Hugging Face) | 4 | 3 | 12 Med | ModelScope mirror with checksums; captions → audio fallback; clear error messages | Install models from a USB copy; ingest via subtitle/audio files | **Observed**, mitigated |
| R-05 | A dependency update breaks the pipeline | 3 | 4 | 12 Med | Pinned versions; tests; documented pins | Roll back the pin | **Observed** (PyAV 19 vs faster-whisper), fixed |
| R-06 | Content sent to a cloud AI by mistake (privacy breach) | 1 | 5 | 5 Low | Cloud engine removed from the code; a test fails if a cloud AI SDK is ever imported | — | Closed |
| R-07 | Poor ASR accuracy (accents, Hinglish, noise) | 3 | 4 | 12 Med | Whisper with VAD; larger model selectable (`COMPANION_WHISPER_MODEL=small/medium`) | Upload captions/subtitle files | Open |
| R-08 | Security vulnerability (XSS, broken access control, weak auth) | 3 | 5 | **15 High** | Escaping; server-side authorisation on every object; PBKDF2; parameterised SQL; permission tests | Phase 11 security review (OWASP ASVS), rate limiting, TLS | Partly mitigated |
| R-09 | Data loss (single SQLite file, local disk) | 2 | 4 | 8 Med | Foreign keys; atomic writes | Backups and export (Phase 10/11) | Open |
| R-10 | Scope creep across 12 phases | 4 | 3 | 12 Med | This SRS as the baseline; MoSCoW priorities; traceability matrix | Defer Could items | Open |
| R-11 | Copyright / platform terms for downloaded lectures | 2 | 4 | 8 Med | Prefer captions; process only what the user supplies; no redistribution beyond explicit sharing | Disable audio download | Open |
| R-12 | Small model returns invalid or empty JSON | 3 | 3 | 9 Med | Ollama `format` JSON schema; validation; offline top-up | Retry with a lower temperature | Mitigated |
| R-13 | Single-process design doesn't scale beyond a class | 3 | 3 | 9 Med | Keep module boundaries clean (ai, rag, ingest, exports, learning) | Phase 2 service split, queue and workers | Planned |
| R-14 | Evaluation results aren't valid or reproducible | 2 | 4 | 8 Med | Provenance per kit; fixed seed/temperature; versioned prompts | Phase 12 protocol with held-out lectures and human ratings | Planned |
| R-15 | Model licence restricts use or publication | 1 | 4 | 4 Low | Licences reviewed (C-12); models swappable by configuration | Use an Apache-2.0 model only | Mitigated |
| R-16 | Learners over-trust AI answers | 3 | 3 | 9 Med | Citations on every answer; "goes beyond the material" labelling; explanation feedback | Add confidence indicators (Phase 6) | Partly mitigated |
| R-17 | Small-model output is well-formed but wrong: prompt echoed as content, wrong answer keys, the right answer always at B | 4 | 4 | **16 High** | Echo detection; letter answers checked against the explanation; seeded option shuffle; repair counts in provenance | Human spot-checks; Phase 12 answer-key audit | **Observed** in the benchmark, mitigated |

**Top risks:** R-01 (hallucination), R-17 (plausible-but-wrong small-model output), R-02 (CPU latency) and
R-08 (security). These drive Phases 5–6, 2 and 11.

---

## 10. Initial system design

### 10.1 Current component structure

```
Browser (static/)  ──HTTP/JSON──▶  FastAPI application (app/main.py)
                                      ├── ingest.py    YouTube captions · yt-dlp · faster-whisper · PDF · SRT/VTT
                                      ├── ai.py        engine abstraction: local Ollama · offline (no cloud AI)
                                      ├── rag.py       chunking · local embeddings · hybrid (cosine + BM25) retrieval
                                      ├── offline.py   extractive engine (no model, no network)
                                      ├── learning.py  SM-2 scheduling · mastery model
                                      ├── exports.py   PDF report · Anki deck · SRT/TXT
                                      └── db.py        SQLite schema and migrations
                                               │
                  Ollama :11435 (qwen3/gemma3 LLM + qwen3-embedding)   ·   Whisper model files (models/)
```

Phase 2 refactors this into the target architecture: API gateway, user, learning and chat services,
a processing pipeline with a durable queue, vector DB, relational DB and object storage.

### 10.2 Data model (entities)

| Entity | Key attributes | Relationships |
|---|---|---|
| User | username (unique), display name, bio, password hash + salt | owns Lessons; has Sessions |
| Lesson | title, source type/ref, status, segments, analysis, notes, provenance, source SHA-256 | has Quiz questions, Flashcards, Chunk embeddings, Chat turns, Shares |
| Chunk embedding | lesson, index, locator, text, vector (float32) | belongs to Lesson |
| Quiz question / attempt | concept, Bloom level, options, answer / chosen, correct | attempts per User |
| Flashcard / review | front, back, concept / ease, interval, due | reviews per User (SM-2 state) |
| Explanation | concept, text, score, feedback | per User and Lesson |
| Connection request | requester, addressee, status | between Users |
| Share | lesson, from user, to user **or** group, permission, note | grants access |
| Study group / member / group message | name, description / joined / content | Users ↔ Groups |
| Conversation / direct message | user pair / sender, body, read time | private chat between two Users |

### 10.3 Local AI model selection

| Role | Model | Size | Licence | Why |
|---|---|---|---|---|
| Language model | **`gemma3:4b`** (benchmarked against `qwen3:4b`, kept as a tested alternative) | 3.3 GB | Gemma Terms of Use | 38% faster than qwen3:4b on this CPU, followed the output brief, 0 invented timestamps; see [model-benchmark.md](model-benchmark.md) |
| Embeddings | `qwen3-embedding:0.6b` | 0.6 GB | Apache 2.0 | Multilingual (English, Hindi and others), small enough for CPU indexing |
| Speech-to-text | Whisper `base` (faster-whisper, int8) | 0.15 GB | MIT | ~9× real time on CPU; larger sizes selectable |

These are new models dedicated to this project, stored separately from the models other projects on
the machine use.

---

## 11. Traceability matrix

| Requirement | Use case | User story | Implementation | Automated test |
|---|---|---|---|---|
| FR-01 | UC-A1 | — | `main.register/login` | test_register_login_and_duplicate |
| FR-02 | UC-S1 | US-17 | `main.search_users`, `user_by_username` | test_username_discovery |
| FR-03 | UC-C1 | US-01 | `youtube.video_id/preview/ingest` | test_youtube_id, test_youtube_uses_captions, test_youtube_preview_shows_metadata_and_captions |
| FR-04 | UC-C2 | US-02 | `learning.add_upload`, `ingest.validate_file`, `media.probe` | test_pdf_and_subtitle_uploads, test_bad_media_is_refused_at_upload |
| FR-05 | UC-C4 | US-03 | `pdfdoc.validate/extract` | test_pdf_and_subtitle_uploads, test_scanned_pages_are_read_with_ocr |
| FR-06 | UC-C1/C2/C5 | US-01/02 | `media.transcribe`, `youtube.ingest`, `subtitle_segments` | test_srt_parsing, test_video_upload_keeps_metadata_and_timestamps, test_youtube_without_captions_is_transcribed_with_whisper |
| FR-07–09 | UC-C3 | US-05 | `ai.study_pack` (outline) | test_sample_lesson_is_analysed_into_a_study_kit |
| FR-10 | UC-C3 | US-06 | `ai._repair`, `offline.glossary_entries` | test_reports_and_exports |
| FR-11 | UC-C3, UC-L3 | US-11 | `offline.make_flashcards` | test_practice_updates_mastery_and_progress |
| FR-12 | UC-C3, UC-L2 | US-10 | `ai.study_pack` (quiz), `_repair` | test_ollama_study_pack_is_used_and_repaired |
| FR-13 | UC-E2 | US-14 | `main.build_report` | test_reports_and_exports |
| FR-14 | UC-L1 | US-08 | `ai.chat`, `rag.search` | test_chat_with_lecture_cites_timestamps, test_hybrid_search_finds_paraphrases |
| FR-15 | UC-L1 | US-01/08 | `ai._repair.fix_loc`, `app.js linkLocators` | test_ollama_study_pack_is_used_and_repaired |
| FR-16 | UC-C3 | US-07 | `offline.find_relations`, `ai._repair`, `app.js tabGraph` | test_reports_and_exports |
| FR-17 | UC-L2 | US-10 | Bloom tags, `offline.analyze_questions` | test_reports_and_exports |
| FR-18 | UC-L3 | US-11 | `learning.sm2` | test_sm2_schedule |
| FR-19 | UC-E1 | US-13 | `main.progress_stats`, `learning.concept_mastery` | test_practice_updates_mastery_and_progress |
| FR-20 | UC-E2 | US-14 | `exports.report_pdf` | test_exports, test_reports_and_exports |
| FR-21 | UC-E2 | US-15 | `exports.anki_deck` | test_exports |
| FR-22 | UC-S2/S3 | US-18 | `main.request_connection`, `answer_request` | test_connection_requests |
| FR-23 | UC-S4 | US-19 | `main.share_lesson` | test_connect_share_collaborate_and_access_control |
| FR-24 | UC-S4/S5 | US-19/20 | `main.access_level`, `load_lesson`, `lesson_access` | test_permission_levels, test_access_passed_on_is_withdrawn_with_the_grantor |
| FR-25 | UC-S6 | US-21 | `main.send_message`, `direct_thread` | test_private_messages |
| FR-26 | UC-S7–S9 | US-22 | `main.post_group_message` | test_connect_share_collaborate_and_access_control |
| FR-27 | UC-L5 | US-12 | `ai.evaluate_explanation` | test_practice_updates_mastery_and_progress |
| FR-28 | UC-E2 | US-16 | `exports.transcript_srt/txt` | test_exports |
| FR-29 | all AI | US-09/24 | `ai.engine_name`, `_with_fallback` | test_engine_selection_is_always_local, test_no_cloud_ai_code_remains, test_model_failure_falls_back_to_offline |
| FR-30 | UC-C3 | US-23 | `ai.provenance` | test_ollama_study_pack_is_used_and_repaired |
| FR-31 | — | — | `main.delete_lesson` | — (manual) |

---

## Appendix A — Glossary

| Term | Definition |
|---|---|
| Access level | view, reshare, edit or owner; see FR-24 |
| BM25 | Keyword-ranking function used for lexical retrieval |
| Cognitive profile | Accuracy per Bloom level plus explanation and recall scores |
| Condense (map step) | Summarising long material in parts before generation |
| Digest | Content hash identifying an exact model version in Ollama |
| Engine | The component producing AI output: `ollama` (local LLM) or `offline` |
| Hybrid retrieval | Ranking passages by a weighted sum of semantic (embedding) and lexical (BM25) scores |
| Locator repair | Replacing a model-written locator that isn't in the source with the real locator of the best-matching passage |
| Map-reduce | Processing parts independently (map), then combining the results (reduce) |
| Offline engine | The heuristic, extractive engine that needs no model or network |
| Schema-constrained decoding | The model is only allowed to produce tokens that keep the output valid against a JSON schema |
| VAD | Voice-activity detection: skips silence during transcription |

## Appendix B — Implementation status summary

As of this baseline:

- **31 functional requirements:** 31 implemented (✅), 6 of them with a stated extension planned in a
  later phase.
- **Non-functional requirements:** implemented where they concern the application itself. Those that
  depend on the target architecture (queue durability, monitoring, audit log, RBAC, encryption at
  rest, TLS, load testing) are assigned to Phases 2, 11 and 12.
- **Automated tests:** 41, all passing, no network or model needed.

**Local LLM benchmark** (bundled 7-minute lecture, CPU only, full study-kit pipeline, details in
[model-benchmark.md](model-benchmark.md)):

| Model | Total time | Invented timestamps | Outline | Quiz keys |
|---|---|---|---|---|
| **gemma3:4b** (chosen) | 14 min 10 s | 0 of 41 | usable | 8/8 correct with letter answers |
| qwen3:4b | 22 min 44 s | 0 of 31 | echoed the prompt | 11/11 correct |
