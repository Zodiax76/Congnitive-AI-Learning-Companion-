# Fine-tuning results: the Companion's tutor model (Gemma 3 4B)

Two fine-tunes of `unsloth/gemma-3-4b-it` (Gemma Terms of Use), both QLoRA on a Kaggle T4. They were trained with
`finetune/companion_finetune.ipynb`, converted for Kaggle by `kaggle-env/runner/make_kaggle.py`. The training data
is only CC BY-SA Wikipedia passages (`finetune/dataset/SOURCES.md`) plus content written against them. Nothing from
a student's own material leaves the PC.

| | v1: `companion-gemma3:4b-ft` | v2: `companion-gemma3:4b-ft2` |
|---|---|---|
| Date | 13 Oct 2026 | 14 Oct 2026 |
| Tasks | explain from sources (cite or decline), mark an answer | v1's two, plus Socratic tutoring and chat quizzes |
| Dataset | `companion_*.jsonl`: 1,237 train / 51 valid / 124 test | `companion2_*.jsonl`: 1,821 train / 83 valid / 204 test |
| Epochs / learning rate / LoRA r, alpha | 2 / 2e-4 / 16, 16 | 2 / 2e-4 / 16, 16 |
| Max sequence length | 2,304 | 2,432 (longest example 2,300 tokens, a quiz) |
| Training time on the T4 | 145.4 min | 232.4 min |
| Whole Kaggle run | 3.4 h | 5.6 h |
| Versions | unsloth 2026.10.4, transformers 5.16.1, trl 1.15.0, peft 0.20.0 | unsloth 2026.10.5, same others |
| GGUF | Q4_K_M, 2.49 GB | Q4_K_M, 2.49 GB |
| `add_space_prefix` / Ollama's `▁` marker | False / not added (same tokens as training) | False / not added (checked with `eval_companion --probe-only`) |

Held out in both: the test subjects (Water cycle, Binary search, Inflation) and the validation subject (Mitosis)
never reach training, not even as a distractor (`tests/test_finetune.py`, `tests/test_finetune_v2.py`).

## On Kaggle: before and after, on the same test examples

Greedy replies on the T4, scored by `tools/finetune/score_companion.py` (copied into the notebook unchanged).
"Before" is stock Gemma 3 4B with the same prompts. Unlike the app, the notebook doesn't constrain replies to a JSON
schema, so the stock model's 0% on marking and quizzes means "didn't write the JSON unprompted". It doesn't mean
"can't". In the app, Ollama enforces the schema (see the PC section).

| Measure | v1 test (124): before | after v1 | v2 test (204): before | after v2 |
|---|---|---|---|---|
| Answers: cited | 85.3% | 97.1% | 85.3% | **100%** |
| Answers: right sources | 67.6% | 97.1% | 67.6% | **97.1%** |
| Answers: no wrong decline | 100% | 97.1% | 100% | 100% |
| Answers: word overlap | 0.368 | 0.568 | 0.368 | 0.58 |
| Not covered: declined | 70.6% | 100% | 70.6% | **100%** |
| Marking: valid JSON / pass-fail agrees | 0% / 0% | 100% / 100% | 0% / 0% | 100% / 100% |
| Marking: mean score error | n/a | 5.9 marks | n/a | **4.8 marks** |
| Socratic: tutor OK (all five checks) | | | 29.4% | **52.9%** |
| Socratic: cited / right sources | | | 88.2% / 73.5% | 91.2% / 88.2% |
| Socratic: exactly one question | | | 88.2% | 91.2% |
| Socratic: at most three sentences | | | 79.4% | 100% |
| Socratic: answer withheld | | | 47.1% | 61.8% |
| Socratic: no wrong decline | | | 100% | 91.2% |
| Socratic, not covered: declined | | | 0% | **97.1%** |
| Quiz: valid JSON / well formed / two Bloom levels / cited | | | 0% each | **100% each** |
| Quiz: right sources | | | 0% | 83.3% |

The v2 test contains v1's 124 chat and marking examples, rebuilt the same way; only 2 differ, by the vandalised
sentence removed from their sources. So the first eight rows compare v1 and v2 directly, and the stock model's
"before" figures there are the same on both. v2 keeps or improves every one of them while learning the two new tasks.

## On the PC: through the Companion's own Ollama and model client

`tools/finetune/eval_companion.py` sends each example through the Companion's Ollama (port 11435) and the app's
model client (`OllamaLLM`, temperature 0.2, seed 42), with the app's JSON schema for marking and quizzes. Both models
were run on 15 Oct 2026 on the same 204 v2 test examples, one after the other on this PC's CPU (Ollama 0.34.3).
Every reply is in `finetune/results/companion-gemma3_4b-companion2_test-2026-10-15.json` and
`finetune/results/companion-companion-gemma3_4b-ft2-companion2_test-2026-10-15.json`. (The older
`companion-gemma3_4b-2026-10-12.json` is the stock model on v1's 124-example test.)

| Measure (examples) | gemma3:4b (stock) | companion-gemma3:4b-ft2 |
|---|---|---|
| Answers (68): cited | 89.7% | **100%** |
| Answers: right sources | 77.9% | **98.5%** |
| Answers: no wrong decline | 100% | 100% |
| Answers: word overlap | 0.408 | **0.6** |
| Not covered (34): declined | 85.3% | **100%** |
| Marking (22): valid JSON / pass-fail agrees | 100% / 90.9% | 100% / **100%** |
| Marking: mean score error | 16.8 marks | **6.8 marks** |
| Socratic (34): tutor OK (all five checks) | 38.2% | **50.0%** |
| Socratic: cited | **100%** | 94.1% |
| Socratic: exactly one question | 85.3% | **91.2%** |
| Socratic: at most three sentences | 79.4% | **100%** |
| Socratic: answer withheld | 52.9% | 55.9% |
| Socratic, not covered (34): declined | 0% | **79.4%** |
| Quiz (12): valid JSON / well formed | 58.3% / 33.3% | **100% / 100%** |
| Quiz: two Bloom levels / cited / right sources | 58.3% / 50.0% / 16.7% | **100% / 100% / 100%** |
| Median time per example | 40.8 s | 47.0 s |

What this adds to the Kaggle figures:

- **The app's JSON schema closes most of the stock model's gap on marking, but not on quizzes.** With Ollama enforcing
  the schema, the stock model always writes valid marking JSON, yet its marks are 16.8 points off on average against
  6.8 for the fine-tune. Its quizzes are often malformed or cite the wrong passages (right sources 16.7%).
- **The gains hold on the PC.** Citing the right sources (77.9% → 98.5%) and declining questions the material doesn't
  cover (85.3% → 100%) improve as on Kaggle.
- **Socratic tutoring is still the weakest task** (50.0% here, 52.9% on Kaggle). The fine-tune declines uncovered
  Socratic questions far more often (79.4%, stock 0%), but slightly less often than on Kaggle (97.1%). The usual miss
  is still "answer withheld".
- **It's about 15% slower per reply** (47.0 s against 40.8 s median). Its answers are longer and closer to the
  sources (word overlap 0.6 against 0.408).

## v3: the same v2 data for one epoch (19 Oct 2026)

v2's validation loss was lowest early in the second epoch, so the obvious next experiment was one epoch. v3
(`companion-gemma3:4b-ft3`) is v2's notebook and data with `EPOCHS = 1` and nothing else changed (Kaggle kernel
`companion-tutor-finetune-v3`, unsloth 2026.10.6). It trained in 111.7 min. It was scored as above, on the same
204 v2 test examples, through the Companion's Ollama on this PC
(`finetune/results/companion-companion-gemma3_4b-ft3-companion2_test-2026-10-19.json`).

| Measure (examples) | Kaggle: ft2 | Kaggle: ft3 | PC: ft2 | PC: ft3 |
|---|---|---|---|---|
| Answers (68): cited / right sources | 100% / 97.1% | 98.5% / 97.1% | 100% / 98.5% | 100% / 95.6% |
| Answers: word overlap | 0.58 | 0.582 | 0.6 | 0.58 |
| Not covered (34): declined | 100% | 100% | 100% | 100% |
| Marking (22): mean score error | 4.8 marks | 5.0 marks | 6.8 marks | 7.0 marks |
| Socratic (34): tutor OK | 52.9% | 44.1% | 50.0% | 50.0% |
| Socratic: answer withheld | 61.8% | 58.8% | 55.9% | 58.8% |
| Socratic, not covered (34): declined | 97.1% | 94.1% | 79.4% | **85.3%** |
| Quiz (12): well formed / right sources | 100% / 83.3% | 100% / 75.0% | 100% / 100% | 91.7% / 75.0% |
| Median time per example (PC) | | | 47.0 s | **37.4 s** |

**Decision: the app keeps ft2.** One epoch did not generalise better. On the PC it ties ft2 on Socratic tutoring
(50.0%) and declines more uncovered Socratic questions (85.3% against 79.4%), and it replies about 20% faster. But it
is worse on quizzes (one malformed, right sources 75% against 100%) and slightly worse on citing the right sources.
On Kaggle it is level or lower on every measure. The rise in v2's validation loss in its second epoch did not turn
into worse held-out scores.

![v3 loss](img/v3-loss.png)

## Caveats

- **The validation loss rose in the second epoch** in v2 (plot below). It was lowest, about 0.78, between steps 80 and
  200 of 456, then climbed to about 1.3 while the training loss kept falling. The model was starting to memorise.
  Held-out scores still rose strongly. The one-epoch run (v3, above) did not generalise better, so the second
  epoch stays.
- **Socratic tutoring is the weakest task.** 52.9% of replies pass all five checks. The usual miss is "answer
  withheld": a reply uses one of the words that would give the answer away. That check is strict (whole-word match
  on the item's reveal words), so some misses are near-misses rather than real give-aways. The replies are kept in
  the results file for checking by hand.
- **Quiz answer keys aren't scored.** The scorer checks structure and citations. In the app, the repair step
  (`practice.repair_questions`) still checks each keyed answer against its explanation.

![v2 loss](img/v2-loss.png)

v1's loss plot: `img/v1-loss.png`.
