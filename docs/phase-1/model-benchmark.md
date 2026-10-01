# Local model selection — benchmark

**Question.** Which local language model should generate study kits on the reference machine, given
that all AI must run locally (SRS C-01) on a CPU (C-05)?

**Result.** `gemma3:4b`. It was 38% faster than `qwen3:4b`, followed the output brief, and invented no
timestamps. Its answer-key mistakes are caught by the pipeline (below).

## Setup

| | |
|---|---|
| Machine | Intel Core i7-7700K (4 cores / 8 threads), 48 GB RAM, Windows 11 |
| Runtime | Ollama 0.34.3, a project-only instance on port 11435, CPU backend (`OLLAMA_LLM_LIBRARY=cpu`) |
| Input | Bundled lecture "Introduction to Machine Learning", 7 min, 73 timed segments, ~1,200 words |
| Pipeline | The app's real `ai.study_pack`: outline → concepts/glossary/relations → quiz, JSON-schema-constrained, temperature 0.2, seed 42 |
| Tool | `tools/benchmark_models.py` (re-run: `.venv\Scripts\python tools\benchmark_models.py gemma3:4b qwen3:4b`) |
| Date | 30 September 2026 |

Candidates were chosen as the strongest open models small enough for 4 CPU cores: Gemma 3 4B (Google,
Gemma Terms of Use) and Qwen3 4B (Alibaba, Apache 2.0). Both are new to this machine and stored only in
the project's own model folder.

## First finding: the GPU made everything 8× slower

On the first attempt, Ollama auto-detected the GeForce GT 710 through its Vulkan backend. It offloaded
0 layers but still ran prompt processing on the card:

| Backend | Prompt processing | Generation |
|---|---|---|
| Auto (Vulkan, GT 710) | **6.5 tokens/s** | — (aborted) |
| CPU only | **50–55 tokens/s** | 6.5–7.3 tokens/s |

So the project's Ollama starts with the CPU backend. `COMPANION_OLLAMA_GPU=1` re-enables GPU use on
machines with a capable card.

## Results

| | gemma3:4b | qwen3:4b |
|---|---|---|
| **Total time, 7-min lecture** | **14 min 10 s** (15 min 48 s on re-run) | 22 min 44 s |
| Outline request | 4 min 39 s | 1 min 21 s — output was the prompt echoed back (see below) |
| Concepts / glossary / relations | 5 min 7 s | 12 min 6 s |
| Quiz | 4 min 24 s | 9 min 18 s |
| Timestamps written by the model | 41 | 31 |
| **Timestamps invented** (not in the transcript) | **0** | **0** |
| Followed the counts asked for | yes (7 concepts, 10 extra glossary terms, 15 relations, 8 questions) | no (27 concepts for "6–12", 11 questions for "8") |
| Outline usable | yes: accurate summary, 8 chapters with correct times | **no**: summary = "A paragraph of 4-6 sentences", one chapter titled "Chapter title" |
| Quiz answer keys | with a numeric index, **3 of 7 keys were wrong** (it mixed 0- and 1-based counting) → **8/8 correct** after switching to letters | 11/11 correct |
| Right-answer position | 7 of 8 answers were option B | spread out |

### What the numbers led to

Each failure became a safeguard in the pipeline, with a test:

| Observed failure | Safeguard | Test |
|---|---|---|
| gemma3 gave answer indexes sometimes counted from 1 | The model names the correct option by **letter**; an explanation that clearly describes another option overrides the letter | `test_ollama_study_pack_is_used_and_repaired` |
| gemma3 wrote its own "A)" labels into options | Labels stripped | same |
| gemma3 put the right answer at B 7 times out of 8 | Options **shuffled** with a seed from the question text (reproducible) | `test_answer_positions_are_shuffled_reproducibly` |
| qwen3 returned the prompt's wording as content | Prompt echoes are detected and replaced from the extractive engine | `test_prompt_echoes_are_replaced` |
| Either model may cite a timestamp that doesn't exist | Locators validated against the transcript; invalid or missing ones are set from the best-matching passage | `test_ollama_study_pack_is_used_and_repaired` |

Every repair is counted in the study kit's provenance record. The gemma3 re-run recorded
`{"locators_replaced": 29, "answers_corrected": 0, "questions_dropped": 0, "echoes_removed": 0,
"topped_up": ["relations"]}`, while a scan of its raw output found 0 invented timestamps. That run's
counter lumped together locators the model *left out* and locators that were *wrong*, so the counter is
now split into `locators_added` and `locators_replaced` for future runs.

### Quality notes (gemma3:4b)

- **Summary:** accurate and fluent, covering supervised/unsupervised learning, loss, gradient descent,
  overfitting and evaluation.
- **Chapters:** 8, in order, with start/end times that match the transcript, e.g. "Data Splitting and
  Cross-Validation [3:51]–[4:58]".
- **Quiz:** includes genuine *apply* questions, e.g. "predict the price of a used car … which type of
  supervised learning problem is this?" → regression, and the 99%-accurate fraud model → accuracy is
  misleading with imbalanced classes.
- **Chat:** "Why is accuracy a bad metric for fraud detection?" was answered in 52 s, quoting the lecture
  with its timestamp `[6:12]` and ending with a check-understanding question.

## Embeddings and speech

| Model | Measurement |
|---|---|
| `qwen3-embedding:0.6b` | Indexed the lecture (9 chunks) in 15 s. Each query took 0.5 s. **3 of 3** paraphrased questions with no keyword overlap found the passage with the answer (e.g. "my model memorised the practice questions but fails on new ones" → the overfitting passage) |
| Whisper `base` (faster-whisper, int8) | A 49 s spoken clip transcribed in 5.4 s (≈ 9× real time) with accurate text and timestamps |

## Limitations of this benchmark

One lecture, one run per configuration, and quality judged by the developer. Phase 12 replaces this
with a held-out set of lectures, repeated runs, and blind human ratings of faithfulness and usefulness.
