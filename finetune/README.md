# Fine-tuning the Companion's tutor model

This fine-tunes **Gemma 3 4B Instruct**, the Companion's local model, on its two model jobs:
- **answering from the study material with citations**, and saying so when the material doesn't cover a question;
- **marking short answers** as JSON.

Training runs on a free Google Colab T4 GPU with Unsloth (QLoRA). The result runs on the PC in the Companion's own
Ollama (port 11435), never another project's.

## Run it

1. **Open the notebook in Colab.** Use the badge at the top of `companion_finetune.ipynb` on GitHub. Or, in Colab,
   go to **File → Open notebook → GitHub**, tick **Include private repos**, and choose
   `Zodiax76/Congnitive-AI-Learning-Companion-`, branch `finetune`, `finetune/companion_finetune.ipynb`. The first
   time, Colab asks to see private repos: allow it.
2. **Choose the GPU:** **Runtime → Change runtime type → T4 GPU**.
3. **Run it:** **Runtime → Run all**. When asked, allow Google Drive and upload `dataset/companion_train.jsonl`,
   `dataset/companion_valid.jsonl` and `dataset/companion_test.jsonl`.
4. **Copy it to the PC.** Download **My Drive → companion-finetune**, leaving out its `checkpoints` folder, and put
   it in `F:\Dhruv\Dhruv\Msc IT\CognitiveCompanion-env\models\companion-gemma3-4b-ft\`.
5. **Install and score it.** In PowerShell, in the CognitiveCompanion folder:
   ```powershell
   .\tools\finetune\install_model.ps1            # all 124 test examples: one to three hours on this PC
   .\tools\finetune\install_model.ps1 -Limit 30  # a quicker first look
   ```
   This adds `companion-gemma3:4b-ft` to the Companion's Ollama and scores it through the app's own model
   client. Compare the result with the stock model's report in `results/`.
6. **Switch it on, only if it scored better.** In `.env`, set `COMPANION_LLM=companion-gemma3:4b-ft` and restart.
   To go back, set it to `gemma3:4b`.

Expect 1½–2 hours in Colab. Keep the tab open. If Colab disconnects, **Run all** again: training resumes from its
last checkpoint on Drive.

## What's here

| File | What it is |
|---|---|
| `companion_finetune.ipynb` | The notebook. Each step has a plain-English explanation above it. |
| `dataset/` | The data, with `DATASET.md` (how it was made, why the test is fair, its limits) and `SOURCES.md` (licences). |
| `results/` | Scores from `eval_companion.py`, one file per model and date, with every reply. |
| `../tools/finetune/build_notebook.py` | Writes the notebook. Edit this, not the `.ipynb`, then run it. |
| `../tools/finetune/build_companion_dataset.py` | Rebuilds the dataset from the app's own prompt code. |
| `../tools/finetune/score_companion.py` | How a reply is scored. The notebook carries an exact copy, so Colab and PC figures mean the same. |
| `../tools/finetune/eval_companion.py` | Scores any model on the test set through the Companion's Ollama. |
| `../tools/finetune/install_model.ps1` | Adds the downloaded model to the Companion's Ollama, checks its tokeniser, and scores it. |
| `../tests/test_finetune.py` | Checks the dataset, the scorer and the notebook (no GPU or model needed). |

## If something goes wrong in Colab

- **"No GPU":** choose **Runtime → Change runtime type → T4 GPU** and run all again.
- **Disconnected during training:** **Run all** again. Step 10 finds the checkpoint on Drive and carries on.
- **Out of memory in step 10:** use **Runtime → Disconnect and delete runtime** and run all again: a fresh T4
  starts with all 15 GB free. If it happens again, set `LORA_R = 8` and `LORA_ALPHA = 8` in step 3. Don't lower
  `MAX_SEQ_LENGTH`, because step 7 stops rather than cut examples short.
- **Step 12 can't write a GGUF file:** the trained add-on is already saved (`companion-gemma3-4b-ft-lora`). Run
  steps 12 and 13 again after `!pip install -q --upgrade unsloth`, or copy the `-lora` folder to Drive by hand.

## Decisions worth knowing

- **The training text is Ollama's layout, not the tokenizer's.** Ollama's Gemma 3 template sends the app's
  instructions as their own turn, while the tokenizer's built-in template merges them into the first question. The
  notebook writes Ollama's layout itself, and its Modelfile uses Ollama's template unchanged.
- **Only the final answer is learnt.** Instructions, sources, earlier turns and the question get the label `-100`.
  Earlier answers in a chat carry resolved `[p. 2]` locators, which the model must not learn to write.
- **Batch size 1, with 8 accumulated.** Gemma's 262,000-word vocabulary makes each example's output large. One
  example at a time keeps a 2,300-token example inside the T4's memory.
- **Checkpoints go to Drive,** so a dropped Colab session costs minutes, not the run.
- **Two of the app's three model jobs.** Chat answers and marking are trained. Study-pack generation
  (`study_pack`: outline, concepts, quiz, flashcards) is not, for two reasons:
  - it runs once per lesson, in the background;
  - Ollama's JSON-schema decoding already holds it to its structure.

  Citing, declining and marking are interactive, and they are where grounding matters most. Study packs would be
  the next dataset to add.

## Licences

- **The model:** Gemma 3 is released under the [Gemma Terms of Use](https://ai.google.dev/gemma/terms). A
  fine-tuned Gemma is a "model derivative" under those terms. It carries the same use restrictions, and the terms
  must go with it if it is shared.
- **The data:** the passages are Wikipedia text under CC BY-SA 4.0 (`dataset/SOURCES.md`), and so are the
  datasets built from them.

## Checked, and not checked

**Checked on the PC:**
- **The layout.** Sent raw to the Companion's Ollama, the notebook's prompt text gives the same prompt length as a
  normal chat request carrying the same messages. So the layout is identical.
- **The Modelfile.** It was installed with `install_model.ps1` (on a copy of the stock model file). Ollama reported
  "using existing layer" for both its template and its settings: they are byte-for-byte the stock `gemma3:4b`
  ones. The installer also corrected a stale `FROM` line, then removed the test model.
- **The scorer.** Every target scores 100% on its own measures. Missing, invented or misplaced citations, answers
  that should have declined, and invalid marking JSON all score low. Its patterns are the app's.
- **The dataset.** It is rebuilt from the app's prompt code and matches the files exactly. Held-out subjects never
  reach training.
- **The tests.** `tests/test_finetune.py` (10 tests) and the existing suite: 281 passed.

**Found, not changed:**
- **A tokeniser difference.** Ollama 0.34.3 adds SentencePiece's leading-space marker `▁` to each piece of text
  between special markers for Gemma 3. So `<start_of_turn>user` reaches the stock model as
  `<start_of_turn>▁user`. Gemma's own tokenizer doesn't do this, and the notebook trains on Gemma's own form. The
  installer reports which form Ollama uses for the fine-tuned file. Either way, `eval_companion.py` measures the
  model as Ollama really runs it.

**Not yet run:** the notebook itself, because it needs Colab's GPU. Its first run is the real test.
