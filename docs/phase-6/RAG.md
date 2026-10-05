# Brief §6 — RAG-based lecture intelligence

Questions about a lecture are answered from the lecture, never from the model's general knowledge,
and every answer says where in the lecture it comes from. This is the pipeline the brief draws:

```
User question
   ↓  query embedding                        qwen3-embedding:0.6b (the RAG service)
   ↓  vector search                          Qdrant, blended with BM25 (companion/retrieval.py)
   ↓  relevant lecture chunks                §4's semantic chunks, with their metadata
   ↓  context construction                   numbered sources [S1]… (companion/rag.py)
   ↓  Ollama LLM                             gemma3:4b, told to answer only from the sources
   ↓  grounded answer                        [S2] → the passage's own locator; invented [S9] removed
   ↓  source references                      Sources: ▶ 12:32–13:40 · ▶ 15:12   or   Page 14 · Page 16
```

| Step | Code |
|---|---|
| Retrieval (dense, sparse or hybrid) | [`companion/retrieval.py`](../../companion/retrieval.py), used by the RAG service |
| Context construction, citation resolution, coverage check | [`companion/rag.py`](../../companion/rag.py) |
| The whole pipeline | `ai.answer_question` |
| Evaluation | [`companion/evaluation.py`](../../companion/evaluation.py), [`tools/evaluate_rag.py`](../../tools/evaluate_rag.py), [`evaluation/datasets/`](../../evaluation/datasets/) |

## 1. What changed from Phase 2

Phase 2 already had a RAG engine, but chat used it only for long material: up to about 24,000
characters, the whole lecture went into the prompt. Its citations were whatever locators the model
copied. Now:

- **Every question goes through retrieval**, so the answer rests on the passages the evidence is in,
  and the pipeline is the one the evaluation measures.
- **Sources are numbered.** The model cites `[S1]`, which is easy for a 4B model to copy. The code
  turns it into the passage's real locator (`[12:32]`), so it stays clickable. A citation of a
  source that wasn't given (`[S9]` of 6) can only be invented: it is removed and counted.
- **The answer carries its source list.** It is stored with the message, so it survives a reload,
  and shown as chips under the answer: `▶ 12:32–13:40` (clicking it seeks the player) or `Page 14`
  (clicking it opens the PDF there).
- **The model is told when the material doesn't cover a question.** If the best passage's
  embedding similarity is below 0.30 (or, without embeddings, no question word occurs in the
  material), the answer says the material doesn't cover it. The offline engine says so outright;
  the model is told no sources were found. This is what keeps out-of-scope questions from being
  answered from general knowledge.
- Context passages are numbered by relevance but **shown in reading order**, within a 12,000-character
  budget. Each is labelled with its span and topic (`[S2] (4:55–5:34 · Overfitting & Underfitting)`).
- **Group `/ask`** uses the same pipeline and ends its message with `Sources: …`.
- The **offline engine** answers from the same retrieved passages: it quotes their best-matching
  sentences, each with the exact line's locator. Question words ("how does X *work*") don't count
  as matches.

## 2. Retrieval

`retrieval.rank` scores every passage three ways and returns the scores with each hit, so
retrieval can be inspected and measured on its own:

| Score | Meaning |
|---|---|
| `cosine` | similarity of meaning between question and passage embeddings |
| `bm25` | BM25 score of the question's words in the passage |
| `score` | what hits are ordered by: `hybrid` = 0.8 × normalised cosine + 0.2 × normalised BM25 (0.8 chosen by the sweep in §3) (`dense` and `bm25` use one alone) |

The RAG service counts searches by mode (`companion_rag_queries_total{mode}`).

## 3. RAG evaluation

The brief asks for retrieval precision and recall, context relevance, faithfulness, answer
correctness, hallucination rate and citation accuracy. `tools/evaluate_rag.py` measures all of
them, plus abstention, on the datasets in `evaluation/datasets/`:

| Dataset | Material | Questions |
|---|---|---|
| `ml_intro` | the bundled 7-minute lecture | 20 factual, comparison, explanation and reasoning questions; 3 **paraphrases** sharing no key word with the lecture; 3 out of scope |
| `transport_notes` | the generated 3-page lecture notes PDF (§4) | 9 questions (one answered by a *table*); 2 out of scope |

Each question records its **evidence**: the locators of the lines or pages that answer it. The
questions and expected answers were written for this evaluation by the developer. For the
dissertation they should be extended with questions written independently, ideally by other
students.

**Retrieval is measured on its own** (precision@k, recall@k, hit@k, MRR, rank-aware context
precision, context relevance), separately for BM25, dense and hybrid retrieval, so the effect of
embeddings can be seen. Then **every question goes through the full pipeline** and the answer is
measured:

| Metric | How |
|---|---|
| faithfulness | share of the answer's sentences supported by some retrieved sentence (embedding cosine ≥ 0.75, or stem F1 ≥ 0.45 without embeddings) |
| hallucination rate | share of answers with at least one unsupported sentence |
| correctness | similarity of the answer to the expected answer |
| key-term recall | share of the expected key terms present in the answer |
| citation precision | share of cited sources that contain the evidence |
| citation support | share of cited sentences supported by *their own* cited passage |
| abstention accuracy | out-of-scope questions answered with "the material doesn't cover this" |
| false abstention | in-scope questions wrongly declined |

`--judge` additionally has the local model classify each claim as supported, partial or
unsupported against the sources. That is the LLM-as-judge measure, which §14 builds on.

## 4. Results

All numbers are from this PC (CPU only). Embeddings come from `qwen3-embedding:0.6b`; the answers
were written by `gemma3:4b` and judged by the same model; k = 6. The full outputs, including every
answer, are in [`evaluation/results/`](../../evaluation/results/).

### Retrieval, independent of generation

| Dataset | Mode | P@1 | R@3 | MRR | Context precision |
|---|---|---|---|---|---|
| ml_intro (23 questions) | BM25 | 0.826 | 0.957 | 0.895 | 0.895 |
| | dense | 0.957 | 1.000 | 0.978 | 0.954 |
| | **hybrid (0.8 / 0.2)** | **0.957** | **1.000** | **0.978** | **0.975** |
| transport_notes (9 questions) | BM25 | 0.889 | 0.944 | 0.926 | 0.886 |
| | dense | 1.000 | 1.000 | 1.000 | 0.904 |
| | **hybrid (0.8 / 0.2)** | **1.000** | **1.000** | **1.000** | 0.867 |

Recall@6 is 1.0 for every mode: the evidence is always among the six passages. The paraphrase
questions, which share no key word with the lecture, are all found.

**The hybrid weight was chosen by measuring it.** Phase 2's 0.6 cosine / 0.4 BM25 was worse than
dense alone at the top rank, so the weight was swept:

| Weight on meaning | 0.0 (BM25) | 0.6 (Phase 2) | 0.7 | **0.8** | 1.0 (dense) |
|---|---|---|---|---|---|
| mean P@1 | 0.857 | 0.879 | 0.901 | **0.978** | 0.978 |
| mean MRR | 0.910 | 0.940 | 0.950 | **0.989** | 0.989 |

0.8 matches dense while keeping some weight on exact words (codes, numbers, acronyms). It was tuned
on the same questions it is measured on, so a held-out question set should confirm it before it is
reported as a finding.

### Answers: the full pipeline with the local model

| Metric | ml_intro | transport_notes |
|---|---|---|
| Faithfulness, embedding check (cosine ≥ 0.75 to a retrieved sentence) | 0.964 | 0.732 |
| Claims supported, local-model judge | 0.967 | 1.000 |
| Hallucination rate (≥ 1 sentence failing the embedding check) | 0.087 | 0.444 |
| Correctness (cosine to the expected answer) | 0.733 | 0.690 |
| Key-term recall | 0.870 | 1.000 |
| Citation precision (cited source contains the evidence) | 0.783 | 0.833 |
| Citation support (cited passage supports its sentence) | 0.725 | 0.667 |
| Out-of-scope questions declined | 3 / 3 | 2 / 2 |
| In-scope questions wrongly declined | 0 | 0 |
| A labelled general answer that also cited the material | 1 of 3 | 0 of 2 |
| Mean time per answer (retrieval / generation) | 41 s (0.5 / 38) | 24 s (0.4 / 22) |

**Reading these numbers.**

- **The two faithfulness measures bracket the truth.** The embedding check is strict. It counts an
  accurate paraphrase as unsupported when it is short and its source sentence is long: *"UDP is
  connectionless"* against *"…UDP, which is connectionless and offers no delivery guarantee"*. That
  is most of the PDF's 0.73. The judge reads meaning, but it is the same model family grading its own
  kind of output, which risks leniency. Manually labelling the answers (§14) is how to settle where
  the true value lies.
- **Declining works.** The model said the material doesn't cover every out-of-scope question.
  Inspecting the answers showed that my first abstention measure had missed this, because the model
  writes *"doesn’t"* with a typographic apostrophe. The metric was fixed and the saved answers
  re-scored (`--rescore`); no answer was regenerated.
- **Two real model faults** are visible in the answers:
  - it sometimes cites the right idea at the wrong place (*"[6:32] explains that 'If you tune your
    model on the test set…'"*, where the quote is at 4:46). That is what citation precision below
    1.0 measures;
  - after declining, one general answer about CNNs carried a lecture citation (`[0:00]`). The prompt
    says general answers take no citation, and a post-check now enforces it: once an answer
    declines, citations in its "Generally…" sentences are removed (`rag.strip_general_citations`).
    The table's figure is from before that check.
- **Latency.** Retrieval takes about half a second; generation takes 20–40 s on this CPU.


## 5. Verification

**Automated.** [`tests/test_rag.py`](../../tests/test_rag.py) has 13 tests:

- span labels;
- context numbering and reading order, and the context budget;
- citations becoming locators, with grouped (`[S1, S2]`) and invented (`[S7]`) citations handled;
- the coverage threshold;
- the three ranking modes;
- the offline pipeline through the API, with sources kept in the history;
- out-of-scope questions declined;
- a model answer with `[S1]`;
- group `/ask` listing its sources;
- each metric on hand-made cases (including an invented "discovered by Alan Turing in 1950"
  sentence caught as unsupported);
- **a retrieval regression test on both datasets** (BM25, no model needed: recall@6 ≥ 0.9,
  MRR ≥ 0.75). This tests retrieval independently of generation, as the brief's testing section
  asks.

**Live** (real platform, Chromium):
- *"How does cross-validation work?"* is answered from 4:55–4:58 with `Sources: ▶ 4:55–5:34`, and
  clicking the source highlights the transcript there;
- the PDF's *"How large is the UDP header?"* is answered from the **table** (*"Header size: TCP 20
  bytes; UDP 8 bytes"*) with `Sources: Page 2`;
- *"How do I bake sourdough bread?"* is declined;
- sources survive a reload;
- no console errors, and no horizontal scrolling on a phone.
