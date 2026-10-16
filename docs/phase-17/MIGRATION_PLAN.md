# Phase 17 · Revamp: migration plan (Phase 1 of the revamp brief)

The supervisor's brief (pages 31–34 of *Cognitive AI Learning Companion.docx*) asks that the project not be "a simple
LLM wrapper", and that it gain three things: advanced RAG with citation grounding, a formal Hook API around every model
call, and a fine-tuning pipeline whose adapted model is served by Ollama. It also moves the front end to Next.js with
TypeScript and streams answers token by token over Server-Sent Events (SSE), with cancellation.

This document is the brief's Phase 1: what the code does today, what changes, the API contracts, the Next.js
structure, where the hooks attach, how fine-tuning works on this hardware, and how each phase is verified. Nothing
below has been built yet.

## 1. Positioning

Page 30–31 of the brief: present the work not as "an AI study-material generator" but as

> a privacy-preserving, locally deployed cognitive learning platform that combines multimodal content processing,
> retrieval-augmented generation, cognitive assessment, spaced repetition, knowledge graphs and collaborative learning
> within a unified architecture.

with three layers of contribution, each evaluated on its own, over one privacy layer:

| Layer | What it is in the code | How it is measured |
|---|---|---|
| AI knowledge processing | ingestion, chunking, hybrid RAG, grounded generation | retrieval P@k / recall / MRR, faithfulness, citation accuracy, hallucination rate (`companion/evaluation.py`, `tools/evaluate_rag.py`, `tools/evaluate_generation.py`) |
| Cognitive learning | Bloom-tagged questions, SM-2 flashcards, mastery, adaptive practice | Bloom classification agreement, retention and interval statistics, mastery change |
| Collaborative learning | connections, permission-scoped sharing, references, groups, direct messages | access-control tests, sharing scenarios |
| Privacy layer (under all three) | Ollama and Whisper on the same PC, encryption at rest, no external AI | network-isolation and encryption tests |

The README, `docs/DISSERTATION_OUTLINE.md` and the new architecture diagram adopt this framing.

## 2. What exists and is kept

Inspected for this plan; the function-level map is [docs/FUNCTIONS-AND-CONNECTIONS.md](../FUNCTIONS-AND-CONNECTIONS.md).

| Area | Today | Kept as |
|---|---|---|
| Services | gateway (only public entry), users, learning, chat, rag, worker; SQLite per service; durable job queue | kept: the brief's §5 asks for modular services. "Unify the backend routes" is met by one public REST surface (the gateway) and one combined OpenAPI document, not by merging the services |
| Hybrid retrieval | `retrieval.rank()` (dense + BM25, weighted 0.8), Qdrant, `chunking.analyse()` topic chunks | kept; a re-ranking stage and query transformation added (§4.1) |
| Grounded answers | `ai.answer_question()` → `rag.build_context()` → model → `rag.resolve()`, chat `ground_citations()`, `strip_general_citations()`, `rag.covered()` (abstains when nothing is close) | moved into post-execution hooks (§4.2) |
| Query transformation | `graph.expand_query()` adds a question's concept neighbours | becomes a pre-execution hook, alongside new ones |
| Study kit | `ai.study_pack()`: map-reduce condensing, four schema-constrained calls, `_repair()`, `practice.repair_questions()`, `bloom.reconcile()` | the same calls run through the hook pipeline |
| Offline fallback | `offline.py` heuristic engine; `_with_fallback()` | kept; it is the pipeline's fallback stage |
| Evaluation | retrieval and answer metrics, hallucination classes, benchmarks | extended to compare base and fine-tuned models (§4.3) |
| Domain logic | SM-2 (`srs.py`), Bloom (`bloom.py`), mastery and adaptive practice, knowledge graph, Whisper pipeline, exports | unchanged; reused by the new routes and hooks |
| Security | RS256 JWT, service tokens, CSP, encryption at rest, audit log, rate limits | kept; extended to the Next.js origin (§5) |
| Front end | `static/app.js` (2,560 lines, vanilla JS, hash routes) | replaced page by page by Next.js; the old UI stays reachable until every page has moved |

What is genuinely new: token streaming (chat answers today arrive whole), cancellation, a re-ranker, an explicit hook
pipeline, fine-tuning, and the Next.js app.

## 3. Target architecture

```mermaid
flowchart LR
    B[Browser] --> N[Next.js app<br/>App Router, TypeScript, Tailwind]
    N -->|REST + SSE, same JWT| G[Gateway<br/>one public API, /api/openapi.json]
    G --> U[users] & L[learning] & C[chat] & R[rag]
    W[worker] --> L
    C --> H[ModelHookPipeline<br/>pre → tools → model → post]
    L --> H
    H --> O[(Ollama 11435<br/>companion-tutor or base model)]
    H --> R
    R --> Q[(Qdrant + BM25)]
    F[finetune/ scripts] -.->|GGUF + Modelfile| O
```

PostgreSQL: not introduced. Each service owns a SQLite file with a write queue; no feature needs cross-service
transactions, and the PC has no database server. The trigger for moving a service to PostgreSQL is written down
(concurrent writers beyond one process per service, or reporting joins across services), with the store layer
(`platform_core/db.py`) as the single place to change.

## 4. Core requirements

### 4.1 Advanced RAG

- **Retrieval pipeline**, each stage measurable on its own: query transformation (concept expansion, which exists;
  plus a model-written standalone rewrite of follow-up questions using the chat history, with the original kept for
  BM25) → hybrid retrieval of the top 20 → **re-ranking** to the top 6 → context building with locators.
- **Re-ranker**: a local cross-encoder scores each question–passage pair on the CPU. The small
  `ms-marco-MiniLM-L-6-v2` (22M parameters, about 90 MB) is the default, and `bge-reranker-base` (278M, about 1.1 GB)
  is the larger option to compare. If neither is installed, a lexical-overlap re-ranker is used, so nothing breaks
  offline.
  Whether it helps is measured, as the graph retrieval was in §9 (kept off by default if it doesn't).
- **Grounding**: every study-kit item and chat claim carries a `[12:30]` or `[p. 4]` locator that resolves to a
  retrieved chunk; claims that don't resolve are flagged or removed by a post-execution hook.
- **Metrics per answer** (returned with the answer and logged): retrieval scores before and after re-ranking, context
  relevance, citation coverage and resolvable-citation rate. The offline evaluation reports P@k, recall@k, MRR and nDCG
  with and without re-ranking.

### 4.2 Hook API: `ModelHookPipeline`

A small framework in `platform_core/hooks.py`. Every model call (chat, study kit, grading, explanations) goes through
it; each stage is a list of registered hooks that receive and return a typed context object.

```python
pipeline = ModelHookPipeline(name="lesson_chat")
pipeline.pre(sanitise_prompt, input_guardrails, route_intent, transform_query)
pipeline.tools(mastery_lookup, schedule_review, retrieve_passages)
pipeline.post(ground_citations, check_hallucination, repair_quiz_schema)
pipeline.stream(sse_broadcast)
result = await pipeline.run(ctx)            # or: async for event in pipeline.stream_run(ctx)
```

| Stage | Hooks | Built from |
|---|---|---|
| Pre-execution | `sanitise_prompt` (strip control and injection markers, cap length), `input_guardrails` (off-topic, abuse, personal data), `route_intent` (Socratic question / quiz request / explanation / off-topic), `transform_query` | `security.py` limits, `graph.expand_query()`; the router is rules first, model only when rules can't decide |
| Tool calls | `mastery_lookup` (the learner's weak concepts), `schedule_review` (add a concept to SM-2 review), `retrieve_passages`, `lesson_outline` | `analytics.py`, `srs.py`, rag `/internal/search`, `chapters.py`. The model may request a tool through Ollama's tool-calling; each tool is allow-listed and read-only except `schedule_review`, which needs the learner's confirmation |
| Post-execution | `ground_citations`, `check_hallucination` (unsupported numbers and named terms), `repair_quiz_schema` (validate and fix quiz JSON), `bloom_reconcile` | `rag.resolve()`, chat `ground_citations()`, `textmetrics`, `practice.repair_questions()`, `bloom.reconcile()` |
| Stream | `sse_broadcast` (status, token, sources, citations, metrics, done) | new |

Every hook run is timed and recorded in the request trace (the observability layer from §15 already carries request
IDs), so the admin Trace page shows which hooks ran and what they changed. Hooks are unit-tested on their own.

### 4.3 Fine-tuning and serving

**The constraint.** This PC has no usable GPU (a GeForce GT 710). LoRA training of gemma3:4b, or QLoRA through
Unsloth or bitsandbytes, needs an NVIDIA GPU. CPU-only training is practical only for a small model.

**The plan:**

- `finetune/` holds one pipeline with two back ends:
  - **GPU** (Unsloth QLoRA): for Qwen3-4B or Gemma-3-4B, run on Google Colab's free GPU from a provided notebook.
  - **CPU** (PEFT LoRA): for Qwen3-0.6B, which runs on this PC. It is slow but real: an estimated 20–60 minutes for a
    few hundred steps.
- **Data** (`finetune/data/`):
  - Bloom-level question generation, built from this project's own lessons, with the questions checked by
    `bloom.reconcile()` and the practice repairs, then spot-checked by hand.
  - Socratic tutoring dialogues, written from the lesson material.
  - A small openly licensed public set, for breadth, after its licence is checked.
  - Every set is split into train, validation and test.
- **Serving** (`finetune/export.py`):
  - merge the adapter;
  - convert to GGUF (llama.cpp's converter, kept beside the repo in `CognitiveCompanion-env`);
  - `ollama create companion-tutor -f Modelfile` on the project's own Ollama (port 11435), quantised to q4_K_M.
  - `COMPANION_MODEL=companion-tutor` selects it; if it is missing, the base model is used.
- **Evaluation:** `tools/evaluate_finetune.py` runs the same test sets on the base and fine-tuned models:
  - Bloom-level accuracy, quiz schema validity before repair, and faithfulness and citation accuracy on the RAG set;
  - Socratic quality: does it ask before telling, and judged against a rubric;
  - latency and tokens per second.

Results go to `docs/phase-17/FINETUNE_RESULTS.md`, including negative results.

### 4.4 Streaming and cancellation

- **Endpoint:** `POST /api/lessons/{id}/chat/stream` returns `text/event-stream`. The same pattern serves study-kit
  progress (`GET /api/lessons/{id}/events`).
- **Events:**
  - `status` (retrieving, re-ranking, generating);
  - `sources` (the numbered passages);
  - `token`;
  - `citations` (after the post hooks, with any claim they removed);
  - `metrics`;
  - `done` or `error`.
- **Cancellation:** the browser aborts with `AbortController`. The server notices the disconnect, closes the Ollama
  stream (so the model stops generating), and records `chat.cancelled`. A partial answer is kept only if the learner
  chooses "keep".
- **WebSockets:** the existing live-event socket stays for two-way notifications (direct messages, lesson status);
  SSE is used for generation.

## 5. Front end: Next.js

- **Location:** `web/`, using Next.js 16 (App Router), TypeScript and Tailwind CSS. It runs as its own process on
  port 8106 (next to the services' 8101–8105) behind the gateway, which serves it at `/app`, so the browser sees one
  origin, the cookie and JWT flow is unchanged, and the CSP uses a per-request nonce that `proxy.ts` sets (Next.js 16
  renamed middleware to proxy). *As built (part 1):* sign-in, library, lesson overview and the streamed chat; the
  other lesson tabs link to the classic UI, which stays at `/` rather than moving to `/classic`, so no existing link
  breaks. *As built (part 2, 16 Oct):* every page has moved. The classic UI is kept at `/` rather than removed,
  because the launcher runs without Node.js and then `/` is the only interface. The knowledge map and network view
  are the classic code moved unchanged into `web/lib/graph-views.js` and mounted by `components/GraphViews.tsx`,
  so the two can't drift apart.
- **Structure:**
  - `app/(auth)/login`
  - `app/(app)/library`
  - `app/(app)/lesson/[id]/{overview,chapters,notes,glossary,graph,chat,quiz,flashcards,report,share}`
  - `app/(app)/review`, `graph`, `dashboard`, `community`, `messages/[peer]`, `groups/[id]`, `admin`
  - `lib/api.ts` (typed client generated from the gateway's OpenAPI), `lib/sse.ts` (streaming with abort)
  - `components/` (player, transcript, knowledge map, flashcard, quiz, chat)
- **Order of migration:** the chat page (streaming is the headline feature), then lesson, library, quiz and
  flashcards, then the rest. The old `static/` UI stays at `/classic` until every page has moved; then it is removed.
- **Kept behaviour:** the knowledge map and network view (ported from `knowledgeMap()` and `drawGraph()`), the
  YouTube player with its fallback card, timestamp seeking, dark mode, keyboard access, and phone layouts.

## 6. Phases and how each is verified

| Phase | Delivers | Done when |
|---|---|---|
| 1 | This plan; positioning in README and outline | approved |
| 2a | `platform_core/hooks.py`; chat and study kit routed through it; hook trace in the admin UI | the existing 271 tests pass; new unit tests per hook; one trace shows every hook |
| 2b | Re-ranker, query rewrite, per-answer RAG metrics | the RAG evaluation runs with and without re-ranking; numbers reported either way |
| 2c | SSE streaming and cancellation | an integration test streams and cancels, and the Ollama request stops (seen in its log) |
| 2d | `finetune/`: data builder, CPU and Colab trainers, export to Ollama, evaluation | a CPU-trained Qwen3-0.6B adapter is served as `companion-tutor` and evaluated against its base |
| 3 | Next.js app, page by page | each page passes a Playwright walk-through on test ports, in both themes and at phone width |
| 4 | Integration tests, README (local run and fine-tuning), dissertation chapters updated | a clean `git archive` export installs and passes; a live run on spare ports |

Every phase is committed separately with its tests and pushed. `docs/PROGRESS.md` records decisions as before.

## 7. Risks and decisions

| Risk or decision | Proposed answer |
|---|---|
| No GPU here | CPU LoRA on a 0.6B model here, plus a Colab notebook for 4B; results reported for what was actually trained |
| Fine-tuning a small model may not beat a larger base model | Compared honestly. The claim is the pipeline and its evaluation, not a guaranteed win |
| A UI rewrite risks losing features | Feature list from `FUNCTIONS-AND-CONNECTIONS.md` §4.5 used as a checklist; old UI kept until parity |
| Next.js inline scripts vs the strict CSP | Nonce-based CSP from Next.js middleware; no `unsafe-inline` |
| Model downloads (Qwen3, re-ranker) | Hugging Face is reachable now; ModelScope mirror as fallback, as for Whisper |
| Time | About 2–3 weeks of work in total, delivered phase by phase, each usable on its own |
