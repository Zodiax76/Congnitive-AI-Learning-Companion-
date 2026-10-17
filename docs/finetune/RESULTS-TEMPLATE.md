# Fine-tuning results: Companion tutor model

Fill this in after running `finetune/companion_finetune.ipynb` in Colab and `tools/finetune/install_model.ps1` on
the PC. Copy figures from the notebook's output, from `run-summary.json` on Google Drive, and from the report files
in `finetune/results/`. Leave blank anything not run, rather than estimating it.

## The run

| | |
|---|---|
| Date | |
| Base model | `unsloth/gemma-3-4b-it` (Gemma Terms of Use) |
| Epochs / learning rate / LoRA r, alpha | 2 / 2e-4 / 16, 16 (change if you changed step 3) |
| Training examples | 1,237 (`companion_train.jsonl`), validation 51 |
| Training time on the T4 (step 10) | |
| Final training loss / validation loss | |
| Library versions (step 2) | unsloth , transformers , trl , peft |
| GGUF file and size (step 12) | |
| `gguf_add_space_prefix` (run-summary.json) | |

Paste the loss plot here: `companion-gemma3-4b-ft-loss.png` from Google Drive.

## In Colab: before and after (steps 8 and 11)

Greedy replies, scored by `score_companion.py`, on the same test examples both times.

| Measure | Before | After |
|---|---|---|
| Answers: cited | | |
| Answers: right sources | | |
| Answers: no wrong decline | | |
| Answers: word overlap | | |
| Not covered: declined | | |
| Marking: valid JSON | | |
| Marking: pass/fail agrees | | |
| Marking: mean score error (marks) | | |

## On the PC: through the Companion's own Ollama and model client (`eval_companion.py`)

The stock row is from `finetune/results/companion-gemma3_4b-2026-10-12.json`. The tokeniser line is printed at the start
of each run.

| Measure | gemma3:4b (stock) | companion-gemma3:4b-ft |
|---|---|---|
| Examples scored | 124 | |
| Ollama adds the `▁` marker | yes | |
| Answers: cited | 89.7% | |
| Answers: right sources | 79.4% | |
| Answers: no wrong decline | 100% | |
| Answers: word overlap | 0.409 | |
| Not covered: declined | 85.3% | |
| Marking: valid JSON | 100% | |
| Marking: pass/fail agrees | 90.9% | |
| Marking: mean score error (marks) | 15.0 | |
| Median time per example | 40.6 s | |

## Decision

- Switched on (`COMPANION_LLM=companion-gemma3:4b-ft` in `.env`)? yes / no, and why:
- Replies worth quoting in the report (from the results file's `replies`):
