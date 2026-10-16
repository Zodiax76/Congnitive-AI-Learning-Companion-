# Progress against the project brief

The brief is *Cognitive AI Learning Companion.docx* (Phases 1–16 plus a dissertation structure). It
was handed over on Thursday 1 October 2026 with the instruction to work through it unattended until
Monday 5 October. This file is the place to start reviewing: one row per brief section, what was
built, the branch and commits, and what couldn't be verified.

**Status (Monday 5 October 2026, evening): all sixteen sections are done and merged**, with 257 tests
passing. The brief's dissertation structure is mapped to the evidence in
[DISSERTATION_OUTLINE.md](DISSERTATION_OUTLINE.md), which also lists what only you can supply: the
literature review, a user study, and independent evaluation sets.

Every section was developed on its own branch with checkpoint commits. Each was merged to `main` only
after the full test suite passed on a clean export *and* a live run of the real multi-process
platform (ports 8200–8205) went through it in a browser.

| § | Brief section | Status | Document |
|---|---|---|---|
| 1 | Requirements & system design | ✅ done before this run | [SRS](phase-1/SRS.md) |
| 2 | Enterprise architecture | ✅ done before this run | [Architecture](phase-2/ARCHITECTURE.md) |
| 3 | Multi-source ingestion | ✅ done before this run | [Ingestion](phase-3/INGESTION.md) |
| 4 | Speech & document intelligence | ✅ transcript normalisation, segment detection, speakers from the source; PDF headings/lists/tables/figures/page numbers/references; topic segmentation; semantic chunking with the brief's metadata | [Speech & documents](phase-4/SPEECH_AND_DOCUMENTS.md) |
| 5 | AI learning-material generation | ✅ executive/detailed/chapter summaries and key points; chapters on the detected topic boundaries, linked to concepts, questions and cards; glossary first mention and related terms; flashcards at five Bloom levels with sources; seven question types × four difficulties, typed answers graded; hardened on the real model | [Generation](phase-5/GENERATION.md) |
| 6 | RAG lecture intelligence + RAG evaluation | ✅ every answer from retrieved passages with clickable sources; out-of-scope questions declined; evaluation of retrieval (BM25 / dense / hybrid) and answers on two datasets with the real models: P@1 0.96–1.0, faithfulness 0.96 (judge 0.97–1.0), 5/5 out-of-scope declined; hybrid weight tuned to 0.8 | [RAG](phase-6/RAG.md) |
| 7 | Bloom's taxonomy & adaptive learning | ✅ six-level classifier (exact on the brief's OSPF examples); questions at all six levels incl. evaluate and create; adaptive practice up each concept's Bloom ladder | [Bloom](phase-7/BLOOM.md) |
| 8 | Spaced-repetition engine (SM-2) | ✅ review counts, successes, failures and a review log; card states; retention over scheduled reviews; Today's Review page with forecast | [Spaced repetition](phase-8/SPACED_REPETITION.md) |
| 9 | Knowledge graph | ✅ the brief's node kinds and six edge types; library graph across lessons; related concepts in chat. Graph-aided retrieval measured and left off (it hurt precision) | [Knowledge graph](phase-9/KNOWLEDGE_GRAPH.md) |
| 10 | User & collaboration system | ✅ shares name their items (lecture, summaries, notes, report, flashcards, quiz, graph) and permissions (view, interact, copy, download, reshare, edit), enforced per endpoint and bounded on reshare; copy to your own library; pending / accepted / rejected / blocked connections; profiles with institution, course, interests and visibility; lesson references (lecture + timestamp or page + concept) in private messages | [Collaboration](phase-10/COLLABORATION.md) |
| 11 | Personal learning dashboard | ✅ the brief's six tiles (lectures, study hours, quiz accuracy, flashcard retention, topics completed, reviews due), recent lectures and quizzes, upcoming reviews, learning progress, weak concepts, recommended revision; analytics for all nine tracked measures; study time now measured | [Dashboard](phase-11/DASHBOARD.md) |
| 12 | Security & privacy architecture | ✅ every brief data-protection item mapped to a control and a test; lecture transcripts and study kits now encrypted at rest; the six data classes as a checked inventory and a Privacy page; AI hosts must be local (enforced); organisations (tenants) with their own users, courses and content; download all my data; delete my account everywhere | [Security & privacy](phase-12/SECURITY_AND_PRIVACY.md) |
| 13 | Export & interoperability | ✅ study guide PDF with the brief's sections (title, summary, chapters, key concepts, glossary, questions, references as an index linking each cited moment); Anki deck and Anki-importable text with front, back, tags, source, chapter, difficulty | [Export](phase-13/EXPORT.md) |
| 14 | AI evaluation & research validation | ✅ ROUGE-1/2/L and a BERTScore-style score vs a lead-3 baseline and the offline engine; RAG context relevance, precision, recall, faithfulness and citation correctness; the brief's four hallucination classes (26 supported, 5 partial, 1 unsupported, 0 hallucinated of 32) with its dataset as CSV; latency of every stage, hardware and model metrics (Whisper RTF 0.07, WER 5.6%; 6 tok/s; TTFT 25 s cold, 0.4 s cached) | [Evaluation](phase-14/EVALUATION.md) |
| 15 | Enterprise observability | ✅ one correlation ID (REQ-yyyymmdd-…) from the API through the queue, workers, embeddings, vector DB and Ollama; every log line with timestamp, user, request, service, operation, status, latency, error; CPU, RAM, GPU, storage, database and vector-DB metrics in Prometheus; admin Monitoring and Trace (waterfall) pages | [Observability](phase-15/OBSERVABILITY.md) |
| 16 | Testing & quality assurance | ✅ 257 tests mapped to the brief's layers; a systematic security suite (every route, IDOR, uploads, injection, sessions, permission bypass) that found spoofable client IPs; load tests at 1/10/50/100 users that found SQLite lock starvation (fixed: 0 errors, write p95 19-24 s → 2-3 s, ~40 req/s); the local model's concurrency; the browser walkthroughs in tests/e2e | [Testing](phase-16/TESTING.md) |
| 17 | The professor's revamp (docx pp. 30–34) | ✅ 2a Hook API around every model call; 2b re-ranking, query transformation and per-answer RAG metrics; 2c SSE streaming with real cancellation; 2d fine-tuning (QLoRA Gemma 3 4B, on the `finetune` branch, awaiting merge); 3 every page in Next.js at `/app`; 4 a multi-process integration test, README and dissertation outline updated | [Migration plan](phase-17/MIGRATION_PLAN.md) |

**Revamp (phase 17), 16 October 2026:** every page of the classic interface now exists in the Next.js app at
`/app`, checked by `tests/e2e/walk_17_nextjs.py` (two learners, both themes, phone width, no console errors). A
four-lens review (correctness, security, parity, accessibility), each lens checked by a separate verifier, found
47 defects; all were fixed before the merge. Phase 4 added `tests/test_live_platform.py`, which starts the real
platform with `launcher.py` on free ports and drives it over HTTP (`COMPANION_INTEGRATION=1`).

## Decisions taken without being able to ask

Decisions that would normally have been checked with you are listed here, each with its reason, so
any of them can be reversed.

- **§17 The Hook API keeps every existing check and gives it a name** ([phase-17/HOOKS.md](phase-17/HOOKS.md)).
  Citation resolution, locator checks, quiz repair and the unsupported-specifics test were already in the code;
  they became hooks rather than being rewritten, so their tests still hold. New: sanitising, guardrails, intent
  routing, follow-up rewriting, the learner's focus, the schema check, review proposals and the tool registry.
- **§17 Intents are routed by rules, not by the model.** A model call to classify each message would add a minute
  on this CPU; the rules cover the cases the brief names (Socratic, quiz, off-topic), and a mode the learner picks
  in the chat tab overrides them.
- **§17 Guardrails refuse; they don't rewrite.** A request to ignore or reveal the instructions gets a fixed reply
  without a model call. Unsupported specifics in an answer are flagged for the learner, not deleted, because
  deleting words can change what a sentence means.
- **§17 A model never changes a learner's data.** `schedule_review` is a proposal with a Confirm button; the
  learner's click makes the cards due.
- **§17 Re-ranking is on by default, with the small cross-encoder** ([phase-17/RAG.md](phase-17/RAG.md)): it never
  lowered a measure and brought every evidence passage into the top 3 on both datasets, for about 1–9 s a question
  on this CPU. The datasets are near the ceiling, so the gain is small; a larger, harder set would test it better.
  No PyTorch: ONNX Runtime and `tokenizers` were already installed. Model rewriting of follow-ups is opt-in
  (a minute per follow-up here); the rule-based rewrite is on.
- **§17 A stopped answer isn't saved.** The plan offered "keep"; a partial answer has unchecked citations (the
  post hooks need the whole text), so it stays on screen, marked, and is not stored. The non-streaming endpoint
  stays for scripts, the evaluation and group chat; quiz answers (JSON under a schema) arrive in one piece.
- **§17 Tool calling is opt-in** (`COMPANION_TOOL_CALLING=1`): gemma3:4b can't call tools, and qwen3:4b took
  about 8 minutes an answer on this CPU without calling one. The retrieval and mastery hooks give the model the
  same information.

- **§4 No speaker diarisation for Whisper.** It needs pyannote's models from Hugging Face, which this
  network blocks. Speakers are taken from the source where it names them, and YouTube's `>>` marks
  become numbered turns, rather than inventing names.
- **§4 Normalised transcripts keep the original** (`raw`) so nothing said is lost.
- **§4 pdfplumber added** (MIT licence, pure Python) for ruled-table detection. Everything else in the
  layout analysis is pypdfium2 plus heuristics.
- **§4 Semantic segmentation embeds ~40-word blocks, not sentences.** That is a third of the cost: a
  one-hour lecture takes about a minute of embedding on this CPU instead of about two.

- **§5 Chapter boundaries come from the material's structure, not the language model.** The model titles and
  summarises the chapters the embedding-based segmentation found (its schema constrains the ids). This is more reliable
  on a 4B model, and every chapter's span is exact. The brief's "AI identifies topic boundaries" is met by the
  embedding model.
- **§5 Questions the repair can't make sound are dropped, not shown.** A fill-in-the-blank whose answer isn't in the
  material, options cut off mid-output, a blank that doubles a word. Missing types are topped up offline.

- **§7 The Bloom classifier is rule-based** (the revised taxonomy's verb tables), not a trained model: transparent and
  exact on the brief's examples, but limited to wording its tables cover.
- **§8 SM-2 relearns a forgotten card in 10 minutes**, not the next day (Anki's refinement); "hard" and "easy" scale
  the interval by 0.8 and 1.3.
- **§9 Graph-aided retrieval is off by default.** It was built and measured, and lowered top-rank precision on the
  lecture (P@1 0.96 → 0.87), so the graph serves related-concept suggestions instead. `COMPANION_GRAPH_RETRIEVAL=1`
  turns it on.
- **§10 A declined connection request now shows as *rejected* to the person who sent it** (before, it looked as if
  nothing had happened), and they can't send another; the other person can still connect. This changes Phase 1
  behaviour, and its test was updated.
- **§10 Old one-word shares keep their meaning**: view = view + interact + download, all items; reshare and edit add
  their permission. Nothing already shared changed.
- **§10 Blocking withdraws what the blocker shared directly** with the blocked person, but not what the blocked person
  shared with them (the blocker can revoke it if they want). Withdrawal is a best-effort call from the users service
  to the learning service; if learning is down at that moment, the share stays until revoked.
- **§10 A lesson reference in a message still doesn't share the lesson** (found in testing: the recipient saw "Not
  shared with you"). Sharing stays a deliberate act, but now it's one click away: the composer offers "Also share this
  lesson" when the recipient can't open it, the sender's card says so with a Share button, and the recipient's card
  has "Ask … to share it". A share made there is view-only; wider permissions are still set from the lesson's Share.
- **§9 The Network view zooms by spreading ideas apart, not by magnifying.** Dots and text keep their size, labels
  that would collide give way to the more important idea (topics, then key concepts by importance), and more appear
  as you zoom in. Each connected group is laid out separately and the groups packed, and link filters hide links
  without moving anything, so the picture stays recognisable.
- **§3 A video's length limits only Whisper.** A ten-hour course with captions was refused at 360 minutes, though its
  captions arrive in seconds; now only a caption-less video, which this computer would transcribe, has the limit.
  Long material is summarised part by part and the summaries again until they fit (a ten-hour course: ~36 parts, then
  ~5), so the final prompts stay small for a local model; the lesson shows "Summarising part n of N" meanwhile.
- **§3 YouTube never leaves its own error on screen.** When the embedded player reports an error or never answers, a
  card that opens the video on YouTube replaces it; the transcript, timestamps and kit work as usual.
- **§16 The load test leaves the language model out** (the offline engine answers) and measures it separately: on this CPU
  Ollama answers one question at a time, so 100 concurrent learners would only measure its queue.
- **§16 X-Forwarded-For is no longer believed from clients**: only from proxies in `COMPANION_TRUSTED_PROXIES` (none by
  default) or from the gateway, which signs what it forwards. A deployment behind a reverse proxy must list it.
- **§15 The Monitoring page aggregates the structured logs**, not Prometheus: each process has its own registry, so only the
  logs see the whole platform at once. Prometheus (in docker-compose) scrapes every process for dashboards.
- **§14 BERTScore is replaced by the same greedy matching over the local embedding model's sentence vectors**: BERTScore needs
  a BERT model from Hugging Face, which is blocked, and the local-only rule forbids it. Values aren't comparable with published
  BERTScore numbers; system comparisons are.
- **§14 "Hallucinated" means an unsupported claim with a new number or named term**: the first rule (any new words) called
  paraphrases hallucinations, checked by hand. The old §6 "hallucination rate" is renamed unsupported-sentence rate.
- **§14 The benchmark reports cold and cached prompts separately**: Ollama's prompt cache made a repeat run look 3× faster.
- **§14 The speech benchmark uses a synthesised recording** of the sample lecture (Windows' speech synthesiser), so the word
  error rate can be computed exactly; a real lecturer will be harder.
- **§13 A flashcard's difficulty comes from its Bloom level** (cards have none of their own): remember/understand easy,
  apply/analyze medium, evaluate/create hard. The Anki note type is a new "v2" one, since Anki fixes a note type's fields.
- **§12 Lecture text is encrypted; quiz/flashcard text and the search index are not.** Encrypting the index would stop the
  vector database searching it; the derived questions and cards are protected by access control. Documented as the main gap.
- **§12 A model host that isn't local is refused**, falling back to the offline engine, unless `COMPANION_ALLOW_REMOTE_AI=1`.
- **§12 Organisations are joined with a code at sign-up**; earlier accounts are in "Independent learners". The platform
  administrator is global; there are no organisation administrators yet.
- **§12 Deleting an account keeps its security events in the audit log** (the hash chain can't be edited) and keeps
  messages others sent to it.
- **§11 Study time is measured from now on** by a browser heartbeat (lesson or review page open, visible and in use),
  capped server-side to elapsed time. Earlier study has no time recorded.
- **§11 A topic is a chapter, and it is complete when all its key concepts reach 80% mastery.** The brief doesn't
  define "topics completed"; this uses the chapters §5 detects and the mastery the platform already computes.
- **§11 Difficulty and Bloom-level accuracy use each question's latest answer**, so corrected mistakes count as
  learnt; the headline quiz accuracy and its weekly trend use every answer.
- **§11 The Progress page became the Dashboard**; `#/progress` still opens it.
- **§10 "Download" covers every file export** (PDF report, notes, Anki deck, transcript); each also needs its item.

- **§6 Every chat question goes through retrieval**, even when a lecture would fit whole in the prompt, so answers rest
  on the evidence passages and the pipeline is the one the evaluation measures.
- **§6 The hybrid weight moved from 0.6 to 0.8** after measuring it. It was tuned on the evaluation questions themselves,
  so a held-out set should confirm it.
- **§6 The evaluation questions were written by me** against the material. For the dissertation they should be extended
  with questions written independently.

- **§17 The Next.js app lives at `/app`, beside the classic UI, not in place of it** (part 1: sign-in, library,
  overview, streamed chat). Pages move one at a time and the classic UI stays the default at `/` until every page has
  moved, so nothing a learner uses today disappears half-way. The gateway serves `/app` from the Next.js process
  (port 8106), so it is one origin: the same cookies, the same `/api`, no CORS. If the web app isn't built or Node.js
  isn't installed, the launcher skips it and `/app` explains how to build it; everything else runs as before.
- **§17 A per-request nonce CSP, so Partial Prerendering and Cache Components are off.** A nonce needs every page
  rendered per request; the Next.js docs say so for both features. The app is a signed-in tool, so static
  prerendering would gain little. `script-src` has no `unsafe-inline` and, in production, no `unsafe-eval`. Next.js
  telemetry is switched off at build and run time: nothing leaves the machine.

## Couldn't be verified on this PC

- YouTube was blocked on this network until 2026-10-07; it has since been checked live: preview (metadata, chapters,
  caption tracks), captions ingest (286 lines in 3 s), the Whisper fallback (audio download + local transcription),
  rejection of missing videos, and the embedded player, which plays without error 153 and seeks from the transcript.
  yt-dlp now has its challenge solver (yt-dlp-ejs) and uses Node.js, which this PC has. YouTube changes often: if
  downloads start failing on a new release, updating yt-dlp and yt-dlp-ejs together is the fix.
- There is no Mac, no Docker and no usable GPU (a GT 710).
