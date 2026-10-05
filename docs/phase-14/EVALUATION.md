# Brief §14 — AI evaluation & research validation

> *"You shouldn't simply say 'The AI generated good summaries.' You need measurable evidence."*

Every number below comes from a script in `tools/`, run on this machine with the project's own
local models. The raw results are in [`evaluation/results/`](../../evaluation/results/), JSON for
analysis and Markdown for reading. Each run can be repeated with the commands in §6.

**Setup:**
- **Machine:** Intel i7-7700K (4 cores, 8 threads), 48 GB RAM, Windows 11, GeForce GT 710 (2 GB).
- **GPU:** Ollama doesn't use the GT 710: its compute capability is too old for Ollama's CUDA build,
  so every model ran on the CPU.
- **Models:**
  - language model: gemma3:4b (Q4_K_M);
  - embeddings: qwen3-embedding:0.6b;
  - speech: faster-whisper base (int8).
  All of them ran on Ollama at 127.0.0.1:11435, except Whisper, which runs in the worker process.

## 1. Text generation: summaries

`tools/evaluate_generation.py` compares three systems on two materials against reference summaries
([`evaluation/datasets/summaries.json`](../../evaluation/datasets/summaries.json)):

- the **lead-3** baseline: the material's first three sentences;
- the platform's **offline** engine;
- the local model, through the platform's own outline prompt.

| Measure | How |
|---|---|
| **ROUGE-1/2/L** | Lin (2004), implemented in [`companion/textmetrics.py`](../../companion/textmetrics.py), over lower-cased, lightly stemmed words; precision, recall, F1 |
| **Semantic (BERTScore-style)** | BERTScore's greedy matching (Zhang et al., 2020), over sentence embeddings from the local embedding model, not BERT token embeddings. BERTScore itself needs a BERT model from Hugging Face, which this network blocks, and the local-only rule would forbid it anyway |
| **Faithfulness** | share of the summary's sentences that some sentence of the material supports (cosine ≥ 0.75) |

Results: [`gen-20261005-1732.md`](../../evaluation/results/gen-20261005-1732.md).

| Material | System | Words | ROUGE-1 F | ROUGE-2 F | ROUGE-L F | Semantic F | Faithfulness |
|---|---|---|---|---|---|---|---|
| ML lecture (1,057 words) | lead-3 | 53 | 0.243 | 0.084 | 0.151 | 0.593 | 1.00 |
| | offline | 57 | 0.288 | 0.091 | 0.198 | 0.615 | 1.00 |
| | **gemma3:4b** | 119 | **0.426** | **0.119** | **0.210** | **0.628** | 0.40 |
| Transport notes (PDF, 3 pages) | lead-3 | 55 | 0.410 | **0.280** | 0.349 | 0.749 | 1.00 |
| | offline | 58 | **0.455** | 0.265 | **0.354** | **0.771** | 1.00 |
| | gemma3:4b | 83 | 0.441 | 0.073 | 0.207 | 0.763 | 0.75 |

**Reading it:**
- **Lecture.** On the spoken lecture, whose first sentences are a greeting, the model covers the
  material best on every overlap and semantic measure.
- **PDF notes.** On the short notes, which start with a definition, the extractive systems match
  the reference's wording more closely (ROUGE-2 0.27–0.28 against 0.07), while the semantic scores
  are within 0.01 of each other. The model paraphrases: it says the same things in other words,
  which ROUGE-2 counts against it and the semantic score doesn't.
- **Faithfulness.** The model scores low by construction of the measure. An abstractive sentence
  that combines two source sentences matches neither closely. Extractive systems score 1.0 because
  they copy. Faithfulness of *answers* (§2) is the better test of invention.

## 2. RAG

`tools/evaluate_rag.py` (built in §6, extended here) measures retrieval on its own, then the full
answer, on 32 in-scope questions and 5 out-of-scope ones. The §6 run's saved answers were
re-measured with the new metrics (`--rescore`, so no new generation):
[`rag-ollama-embed-20261005-1742.md`](../../evaluation/results/rag-ollama-embed-20261005-1742.md).

| Brief measure | Metric | ML lecture | Transport notes |
|---|---|---|---|
| Context relevance | mean similarity of question to retrieved passages | 0.457 | 0.512 |
| Context precision | rank-aware precision of the passages with evidence (RAGAS) | 0.975 | 0.867 |
| **Context recall** (new) | share of the expected answer's sentences the retrieved context supports (RAGAS) | 0.957 | 0.667 |
| Retrieval accuracy | precision@1 / MRR (hybrid) | 0.957 / 0.978 | 1.0 / 1.0 |
| Answer faithfulness | share of answer sentences the context supports | 0.964 | 0.732 |
| | local-model judge, claims supported | 0.967 | 1.0 |
| Citation correctness | citations pointing at evidence / cited sentences their passage supports | 0.783 / 0.725 | 0.833 / 0.667 |
| Abstention | out-of-scope questions declined | 3/3 | 2/2 |

The notes' lower context recall and faithfulness come from the same cause. Their expected answers
are phrased differently from the PDF's terse table rows ("Header size: TCP 20 bytes"), so sentence
similarity stays under the 0.75 bar even when the fact is there. The judge, which reads meaning,
finds every claim supported.

## 3. Hallucination

**The dataset.** The brief's dataset (Question · Expected Answer · Source Evidence · AI Answer)
is written by every run as a CSV:
[`…-hallucination.csv`](../../evaluation/results/rag-ollama-embed-20261005-1742-hallucination.csv).
The source evidence is every passage containing the question's evidence locators.

**The classes,** for each answer ([`textmetrics.hallucination_class`](../../companion/textmetrics.py)):

| Class | Rule |
|---|---|
| Supported | every claim is supported by the evidence |
| Partially Supported | some claims are supported, some aren't |
| Unsupported | no claim is supported, but none invents a specific |
| **Hallucinated** | an unsupported claim asserts a **specific** absent from the evidence and the question: a number, or a named term (acronym, proper noun). It takes precedence over the others |

**Results:**

| | Supported | Partially Supported | Unsupported | Hallucinated |
|---|---|---|---|---|
| ML lecture (23) | 21 | 2 | 0 | 0 |
| Transport notes (9) | 5 | 3 | 1 | 0 |
| **All (32)** | **26 (81%)** | **5 (16%)** | **1 (3%)** | **0** |

**How the rule was validated.** The first version called any claim with two new content words
hallucinated. It labelled 4 answers Hallucinated. Each was checked by hand: none invented a fact.
They were:
- explanations in the model's own words ("essentially, it measures how well…");
- an illustration ("imagine you're sending a large file");
- digits from a time span ("(6:32–6:54)").

The rule now counts only numbers and named terms, and ignores locators. Unit tests pin both sides:
"TCP was designed by Vint Cerf in 1974" is Hallucinated, and the paraphrases are not.

**Naming.** The §6 metric "hallucination rate", meaning answers with at least one unsupported
sentence, is renamed **unsupported-sentence rate** (0.087 and 0.444). It measures something else,
and two different numbers shouldn't share a name.

## 4. Performance

`tools/benchmark.py` times each stage while a sampler records the hardware every second. Results:
[`bench-20261005-1752.md`](../../evaluation/results/bench-20261005-1752.md).

| Stage | Result |
|---|---|
| **Transcript processing** (speech to text) | 477 s of lecture audio in **34.2 s**: real-time factor **0.072**; word error rate **5.6%** |
| Transcript normalisation | 3 ms for 100 Whisper segments |
| PDF extraction | 0.07 s for the 3-page notes |
| **Embedding** | 8 passages in 8.0 s: **~1 s per passage** (segmentation adds 9.3 s, embedding ~40-word blocks) |
| **Retrieval** | **0.36 s** per question, of which ranking is 0.9 ms and the rest embeds the question |
| **LLM generation**, cold prompt | **36.9 s**: 25.2 s reading the ~1,320-token prompt, then ~66 tokens at 6.0 tokens/s |
| LLM generation, repeated prompt | **11.9 s**: Ollama reuses the cached prompt |
| **Total response time** | **37.2 s** cold, **12.2 s** repeated (retrieval 0.34 s in both) |

About the speech row: the recording was synthesised from the sample lecture's script with Windows'
built-in speech synthesiser. That made the exact reference transcript known, so the word error rate
could be measured. A synthetic voice is clearer than a lecturer, so 5.6% is a best case.

From §5, generating a whole study kit takes about 18 minutes on this CPU:
- summaries, chapters, glossary, 14+ questions and cards;
- roughly 4,000 output tokens at 5–6 tokens/s.

### Prompt caching

The benchmark's first version reported a 0.4 s time to first token, because Ollama had cached the
prompts from a previous run. Each question is now asked twice:
- once **cold**, with a unique first line so nothing can be reused;
- once **repeated**.

Both are reported. In real use a follow-up question in the same chat reuses the shared beginning of
the prompt (instructions and sources), so it falls between the two.

## 5. Hardware and model

| Stage | CPU mean / max | RAM in use (machine) | Ollama + runners | GPU | VRAM |
|---|---|---|---|---|---|
| Transcription | 55% / 60% | 28.0 GB | 8.4 GB | not used | 0.79 GB, the desktop's |
| Embedding | 51% / 57% | 27.9 GB | 8.4 GB | not used | |
| LLM answers (cold) | 55% / 72% | 29.3 GB | 10.1 GB | not used | |
| LLM answers (repeat) | 54% / 59% | 30.0 GB | 10.8 GB | not used | |

- **Memory.** Ollama's own process is small. The models live in its `llama-server` child
  processes: gemma3 ~6 GB, the embedder ~1.5 GB. The benchmark counts them.
- **CPU use.** It stays near 55%: the model runner uses the 4 physical cores, not the 8 threads.
- **GPU.** nvidia-smi reports no utilisation figure for the GT 710 (`[N/A]`).
- **Disk:**
  - Ollama models: 3.77 GB;
  - Whisper base: 141 MB;
  - the platform's data: 214 MB.

| Model metric | gemma3:4b on this CPU |
|---|---|
| Tokens/s (generation) | 5.9–6.1 |
| Time to first token | 25.2 s cold (≈ 1,320 prompt tokens at 52 tokens/s); 0.41 s with the prompt cached |
| Total generation time | 36.9 s cold, 11.9 s repeated, for ~66 output tokens |
| Context length | prompts of 1,233–1,355 tokens; the platform sets num_ctx to 8,192 (doubling for long material, up to 32,768) |

## 6. Reproducing

```
.venv\Scripts\python tools\evaluate_generation.py                  # §1 (~15 min with the local model)
.venv\Scripts\python tools\evaluate_rag.py --judge                 # §2–3, new answers (~40 min)
.venv\Scripts\python tools\evaluate_rag.py --rescore <results.json> # §2–3, re-measure saved answers
.venv\Scripts\python tools\benchmark.py                            # §4–5 (~12 min)
```

Each script writes JSON, Markdown and, for RAG, the hallucination CSV to `evaluation/results/`.
The tests for the metrics themselves are in
[`tests/test_textmetrics.py`](../../tests/test_textmetrics.py):
- hand-computed ROUGE values;
- the LCS;
- greedy matching;
- each hallucination class;
- word error rate;
- Ollama's counters.

## 7. Threats to validity

- **Who wrote the references.** The reference summaries and questions were written by the
  developer, against material the developer chose. For the dissertation, add independently written
  references (two per material, so agreement can be reported) and more, longer material.
- **Tuning on test data.** The hybrid weight (0.8) was tuned on these questions (§6).
- **The semantic score is BERTScore-style, not BERTScore.** Its absolute values aren't comparable
  with published BERTScore numbers; comparisons between systems here are.
- **The hallucination classes are a rule.** They are validated on 32 answers and backed by a model
  judge. The judge itself is the same model family that wrote the answers.
- **Small samples.** 2 materials and 37 questions. The differences between systems in §1 are within
  what one more material could reverse.
- **One machine.** CPU only, with other applications using ~25 GB of RAM in the background; the GPU
  was not used. Timings will differ, but the tools measure any machine they run on.
