# Dissertation outline: what each chapter can draw on

The brief ends with a ten-chapter structure for the MSc dissertation and a positioning. This page
maps every chapter to what the project now provides:

- documents, to cite or adapt;
- measured results, with the file each number comes from;
- figures that can be regenerated.

It also lists what only you can supply. It is an outline and a source map, not the dissertation.
The argument, the literature review and the writing are yours.

**Positioning (the brief's):** *a privacy-preserving, locally deployed cognitive learning platform
that combines multimodal content processing, retrieval-augmented generation, cognitive assessment,
spaced repetition, knowledge graphs and collaborative learning within a unified architecture.*

The brief's three contribution layers, each evaluated on its own:

| Layer | What it is here | Evaluated by |
|---|---|---|
| **AI knowledge processing** | ingestion (YouTube, audio/video, PDF), transcription, chunking, RAG with citations, generated study kits | retrieval P@1/MRR, faithfulness, citation correctness, hallucination classes, ROUGE / semantic scores, latency ([§6](phase-6/RAG.md), [§14](phase-14/EVALUATION.md)) |
| **Cognitive learning** | Bloom classification and adaptive practice, SM-2 scheduling, mastery, knowledge graph, dashboard | classifier exactness on the brief's examples, scheduling and retention tests, graph-aided retrieval ablation ([§7](phase-7/BLOOM.md), [§8](phase-8/SPACED_REPETITION.md), [§9](phase-9/KNOWLEDGE_GRAPH.md), [§11](phase-11/DASHBOARD.md)). **A learning-outcome study with users is still needed** |
| **Collaborative learning** | connections, permission- and item-scoped sharing, groups and courses, messages with lesson references | access-control and isolation tests, three-user live walkthrough ([§10](phase-10/COLLABORATION.md), [§16](phase-16/TESTING.md)) |
| *Privacy layer underneath* | local models only (enforced), encryption at rest, six data classes, tenants, export and deletion | the inventory check, ciphertext-on-disk and remote-host refusal tests, the security suite ([§12](phase-12/SECURITY_AND_PRIVACY.md), [§16](phase-16/TESTING.md)) |

## Chapter 1 — Introduction

- **Background and motivation.** Students' lectures and documents carry personal and institutional
  data. Cloud AI study tools send that material to third parties. This project shows that the full
  pipeline can run on one ordinary PC: an i7-7700K, no usable GPU.
- **Problem statement and research gap.** Existing tools typically do one of generation,
  flashcards or chat. Few combine retrieval grounding, cognitive scaffolding and collaboration,
  and fewer do it locally with measured quality. Support this with the literature (chapter 2).
- **Objectives and scope.** Use the brief's Phase 1 requirements ([SRS](phase-1/SRS.md)).
  Out of scope: mobile apps, multi-machine scaling.
- **Contributions.** The three layers above, plus the evaluation tooling (`tools/`), which itself
  is reusable.

## Chapter 2 — Literature review (yours to write)

These are well-known works these parts of the system implement or measure against. Check each
reference before citing it.

- **Retrieval-augmented generation:** Lewis et al. (2020), *Retrieval-Augmented Generation for
  Knowledge-Intensive NLP Tasks*.
- **Ranking:** Robertson and Zaragoza (2009) on BM25.
- **RAG evaluation:** Es et al. (2023), *RAGAS*: context precision and recall, faithfulness.
- **Speech recognition:** Radford et al. (2022), *Robust Speech Recognition via Large-Scale Weak
  Supervision* (Whisper).
- **Summarisation metrics:**
  - Lin (2004), *ROUGE*;
  - Zhang et al. (2020), *BERTScore*.
- **Bloom's taxonomy:** Anderson and Krathwohl (2001), the revised taxonomy.
- **Spaced repetition:**
  - Woźniak's SM-2 algorithm (SuperMemo, 1990);
  - Ebbinghaus's forgetting curve.
- **Further topics to cover:**
  - knowledge graphs in education;
  - privacy-preserving and on-device AI;
  - existing platforms (Anki, Quizlet, NotebookLM-style tools) for comparison.

## Chapter 3 — Requirements & system analysis

- **Requirements:** [SRS](phase-1/SRS.md) (functional and non-functional requirements, use cases).
- **Feasibility:** the hardware constraints measured in §14, and the network limits that shaped
  the design (YouTube and Hugging Face blocked).

## Chapter 4 — System architecture

- **Overall and component architecture, data flow, database architecture:**
  [ARCHITECTURE](phase-2/ARCHITECTURE.md) and its diagrams:
  - five services and workers;
  - a durable queue;
  - one database per service.
- **AI pipeline:** [§3 Ingestion](phase-3/INGESTION.md), [§4](phase-4/SPEECH_AND_DOCUMENTS.md),
  [§5](phase-5/GENERATION.md).
- **RAG architecture:** [§6](phase-6/RAG.md).
- **Security architecture:** [§12](phase-12/SECURITY_AND_PRIVACY.md).
- **Observability:** [§15](phase-15/OBSERVABILITY.md). The trace waterfall is a good figure for the
  end-to-end flow: one request ID through every service.
- **The revamp (phase 17):** [migration plan](phase-17/MIGRATION_PLAN.md) §3 has the target architecture.
  Every model call goes through one hook pipeline ([Hooks](phase-17/HOOKS.md)): a good figure for "where
  grounding is enforced". Answers stream over SSE with real cancellation ([Streaming](phase-17/STREAMING.md),
  its sequence diagram). The Next.js front end sits behind the gateway on the same origin, with a per-request
  nonce CSP.

## Chapter 5 — Implementation

| Topic | Source |
|---|---|
| Frontend | `web/`: Next.js 16 App Router, TypeScript, Tailwind, nonce CSP (`web/proxy.ts`), served at `/app`; the classic `static/` client (vanilla JS) kept at `/` for machines without Node.js. Screenshots from `tests/e2e/shots-p17/` |
| Hook API | `platform_core/hooks.py`, `companion/hooks.py`; [Hooks](phase-17/HOOKS.md) |
| Streaming | `services/chat/app.py` `event_stream`, `web/lib/api.ts` `streamApi`; [Streaming](phase-17/STREAMING.md) |
| Fine-tuning | the `finetune` branch: `finetune/companion_finetune.ipynb`, `tools/finetune/` (dataset builder, scorer, installer) |
| Backend | `services/*/app.py` (FastAPI), `platform_core/` |
| Database | per-service SQLite (WAL), `services/learning/store.py`; the §16 write-queue fix |
| Whisper | `platform_core/models/whisper.py`; [§4](phase-4/SPEECH_AND_DOCUMENTS.md) |
| Ollama | `platform_core/models/ollama.py`: schemas, fallback, the local-only rule |
| Embeddings, vector database | qwen3-embedding:0.6b; `platform_core/vectors.py` (Qdrant) |
| RAG | `companion/rag.py`, `retrieval.py`, `ai.answer_question` |
| Knowledge graph | `companion/graph.py` |
| SM-2 | `companion/learning.py`, `srs.py` |
| Collaboration | `services/learning/store.py` (Access, Grant), `services/users`, `services/chat` |

## Chapter 6 — AI methodology

These come from §4–§9:

- **Chunking:** semantic segmentation into ~120-word passages that keep their timestamps and pages.
- **Embedding strategy.**
- **Retrieval:** hybrid ranking, 0.8 × cosine + 0.2 × BM25, with the weight chosen by a sweep; then
  query transformation for follow-ups and re-ranking of the top 20 down to 6 ([phase-17 RAG](phase-17/RAG.md)).
- **Fine-tuning:** QLoRA on Gemma 3 4B for citing or declining, marking, Socratic tutoring and quizzes, with
  held-out subjects; only the answer tokens are learnt (the `finetune` branch, `finetune/README.md`).
- **Prompt engineering:** schema-constrained JSON, grounding rules.
- **Context construction:** numbered sources [S1…], read in reading order.
- **Generation and repair:** the repair passes in §5.
- **Hallucination mitigation:**
  - an abstention threshold;
  - removal of invalid citations;
  - removal of citations from general answers;
  - classification ([§14](phase-14/EVALUATION.md)).

## Chapter 7 — Evaluation methodology

- **Datasets:**
  - `evaluation/datasets/ml_intro.json`: 23 in-scope and 3 out-of-scope questions with evidence
    locators;
  - `transport_notes.json`: 9 and 2;
  - `summaries.json`: reference summaries.
- **Experimental setup and hardware:** [§14 setup](phase-14/EVALUATION.md); the benchmark's machine
  block.
- **Models:** gemma3:4b Q4_K_M, qwen3-embedding:0.6b, faster-whisper base int8.
- **Metrics:** §14 §1–5, each with its definition.
- **Baselines:**
  - lead-3 and the offline engine (summaries);
  - BM25 and dense retrieval (against hybrid);
  - graph-aided retrieval (an ablation).
- **Test cases:** §16; plus `tests/test_live_platform.py`, the whole multi-process platform driven over HTTP,
  and the browser walkthroughs in `tests/e2e/` (`walk_17_nextjs.py`: every page, two learners, both themes,
  phone width).

## Chapter 8 — Results & analysis

Every number is in `evaluation/results/`:

| Result | Value | File |
|---|---|---|
| ROUGE-L F (lecture): lead-3 / offline / gemma3 | 0.151 / 0.198 / 0.210 | `gen-20261005-1732.md` |
| Semantic F (lecture) | 0.593 / 0.615 / 0.628 | same |
| Retrieval P@1 (hybrid), lecture / notes | 0.957 / 1.0 | `rag-ollama-embed-20261005-1742.md` |
| Faithfulness (embedding) / model judge | 0.964 / 0.967 (lecture) | same |
| Hallucination classes (32 answers) | 26 supported · 5 partial · 1 unsupported · 0 hallucinated | same + `-hallucination.csv` |
| Out-of-scope declined | 5 / 5 | same |
| Whisper real-time factor, word error rate | 0.072, 5.6% (synthesised speech) | `bench-20261005-1752.md` |
| Tokens/s, first token (cold / cached) | 6.0; 25.2 s / 0.41 s | same |
| Total answer time (cold / cached) | 37.2 s / 12.2 s | same |
| Memory (Ollama with models) | 8.4–10.8 GB | same |
| 100 concurrent users, before / after the write fix | 9 errors, write p95 19–24 s / 0 errors, 1.8–2.7 s, ~40 req/s | `load-…-before-fix.md`, `load-20261005-1922.md` |
| Model concurrency | the n-th of n waits ≈ n × 29 s | `load-20261005-1926-llm.md` |
| Re-ranking (keyword retrieval): R@3 lecture / notes, without → with cross-encoder | 0.957 → 1.000 / 0.944 → 1.000 | [phase-17 RAG](phase-17/RAG.md) |
| Fine-tuned v2 vs stock (held-out): cited / right sources / declined when not covered | 100% / 97.1% / 100% vs 85.3% / 67.6% / 70.6% | `docs/finetune/RESULTS.md` (`finetune` branch) |
| Socratic turn passes all five checks, stock → v2 | 29.4% → 52.9% | same |
| Stop during a streamed answer | the model stops (`model.chat cancelled` in the log); nothing stored | [Streaming](phase-17/STREAMING.md) |

**User evaluation: not done.** It needs participants. For example:
- a small within-subjects study of learners using the platform against plain notes;
- pre- and post-quiz scores;
- a SUS usability questionnaire;
- retention after a week, which is where SM-2 should show.

Ethics approval comes first.

## Chapter 9 — Security & privacy

- **Threat model:** build it from [§12](phase-12/SECURITY_AND_PRIVACY.md) (assets: the six data
  classes) and [ARCHITECTURE §5](phase-2/ARCHITECTURE.md).
- **Authentication and authorisation:** RS256 tokens, refresh rotation, RBAC, per-lesson grants.
- **Data protection:** encryption at rest, including lecture text since §12.
- **Local AI architecture:** enforced, with tests.
- **Access control and sharing security:** item and permission scoping, re-sharing bounded by the
  sharer's own grant, tenant isolation.
- **Evidence:** the §16 security suite and its two findings, spoofed client IPs and lock
  starvation.

## Chapter 10 — Conclusion & future work

- **Findings:**
  - A 4B local model on a 2017 CPU gives grounded, cited answers with no hallucinated specifics on
    the test set.
  - It answers one learner at a time, in about 37 s cold. Streaming shows the first words as soon as the
    model writes them, and Stop frees the model at once.
  - A fine-tuned 4B model cites the right sources far more often (67.6% → 97.1%) and declines every question
    the material doesn't cover, so fine-tuning helps grounding even where prompting already worked.
  - The platform around it serves 100 concurrent learners without errors.
- **Limitations** (each section's document lists its own):
  - the datasets were written by the developer;
  - the semantic score is BERTScore-style, not BERTScore;
  - synthetic speech;
  - one machine;
  - no user study;
  - quiz and card text and the search index aren't encrypted;
  - no key rotation;
  - no organisation administrators.
- **Future work:**
  - fine-tuning the study-pack generation (outline, concepts, quiz, flashcards), the one model job not yet trained;
  - GPU or parallel serving;
  - a server database and several workers per service;
  - independent evaluation sets;
  - the user study;
  - key rotation;
  - organisation administrators.
