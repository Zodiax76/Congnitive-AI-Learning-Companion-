r"""Write finetune/companion_finetune.ipynb, the Colab notebook that fine-tunes the Companion's model.

    .venv\Scripts\python -m tools.finetune.build_notebook

The notebook is generated, not edited by hand: this file holds its text and code. It carries an exact copy
of score_companion.py, so after changing the scorer, run this again (tests/test_finetune.py fails until the
copy matches).
"""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "finetune" / "companion_finetune.ipynb"
SCORER = (ROOT / "tools" / "finetune" / "score_companion.py").read_text(encoding="utf-8").replace("from __future__ import annotations\n\n", "")
BADGE = ("https://colab.research.google.com/github/Zodiax76/Congnitive-AI-Learning-Companion-/blob/finetune/"
         "finetune/companion_finetune.ipynb")
cells = []


def md(text):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(True)})


def code(text):
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                  "source": text.strip("\n").splitlines(True)})


md(f"""
<a href="{BADGE}" target="_parent"><img src="https://colab.research.google.com/assets/colab-badge.svg" alt="Open In Colab"/></a>

# Fine-tuning the Cognitive Companion's tutor model (Gemma 3 4B)

**What this notebook does.** The Companion answers a student's questions from their own study material, tutors them
Socratically, quizzes them and marks their typed answers. These jobs go to a local model, **Gemma 3 4B**, run by the
Companion's own Ollama. This notebook fine-tunes that model on four jobs (dataset v2), using **the app's own
prompts**, captured from its code:

1. **Answer from the sources, and cite them.** The app retrieves passages, numbers them `[S1]`, `[S2]`... and asks
   for an answer that cites every claim. When the passages don't cover the question, the model must say so plainly
   rather than invent an answer.
2. **Mark a short answer.** Given the question, the model answer and the student's answer, it returns marks out of
   100, strengths, gaps and one or two sentences of feedback, as JSON.
3. **Tutor Socratically.** When the student wants to work it out, it names the idea the question rests on (cited),
   gives at most one hint, and asks ONE guiding question, in at most three sentences, without giving the answer away.
4. **Write a quiz.** Three multiple-choice questions from the sources, at least two Bloom levels, as JSON, each
   explanation citing its source. The app's own repair step must accept them unchanged.

**The data.** 174 passages from 30 Wikipedia articles (CC BY-SA, listed in `finetune/dataset/SOURCES.md`), with 209
questions, 141 student answers written and marked against them, a Socratic turn for every question and 120 quizzes. Each question is placed among unrelated
passages at random positions, so the model must find the right source rather than learn that it is always `[S1]`.
Each also appears once with its passages removed, so it learns to decline.

**A fair test.** Three subjects (Water cycle, Binary search, Inflation) never appear in training at all, not even as
a distractor, so the test measures answering from material the model has never seen.

**How long it takes.** About 1½-2 hours, most of it training. Keep the tab open. Training saves a checkpoint to
Google Drive as it goes, so if Colab disconnects, **Run all** again and it carries on from the last checkpoint.

**What you need.**
1. A **T4 GPU**: **Runtime → Change runtime type → T4 GPU → Save**.
2. Three files from the PC, in `F:\\Dhruv\\Dhruv\\Msc IT\\CognitiveCompanion\\finetune\\dataset\\` on the
   `finetune` branch: `companion2_train.jsonl`, `companion2_valid.jsonl` and `companion2_test.jsonl`.

**Then:** **Runtime → Run all**. Step 4 asks for the three files and to connect Google Drive.
""")

md("""
## Step 1 - Check that a GPU is connected

Training needs an NVIDIA GPU. If this cell says there is none, choose **Runtime → Change runtime type → T4 GPU**
and run it again.
""")
code(r"""
!nvidia-smi

import torch
if not torch.cuda.is_available():
    raise SystemExit("No GPU. Choose Runtime -> Change runtime type -> T4 GPU, then run all cells again.")
print("GPU ready:", torch.cuda.get_device_name(0))
""")

md("""
## Step 2 - Install Unsloth

**Unsloth** makes fine-tuning faster and lighter on memory, which is what lets a free T4 train a 4-billion-parameter
model. It installs the libraries it builds on: `transformers` (runs models), `trl` (the training loop), `peft` (LoRA,
step 9) and `bitsandbytes` (4-bit loading, step 5). Note the printed versions for your report.
""")
code(r"""
!pip install -q unsloth

import unsloth, transformers, trl, peft
print("unsloth", unsloth.__version__, "| transformers", transformers.__version__,
      "| trl", trl.__version__, "| peft", peft.__version__)
""")

md("""
## Step 3 - Settings

- **BASE_MODEL** - Gemma 3 4B Instruct, the model the Companion uses today (`gemma3:4b` in Ollama).
- **MAX_SEQ_LENGTH** - the examples were measured with Gemma's tokenizer: the longest is a quiz of 2,300 tokens
  (1,885 of prompt, 487 of answer, at most), so 2,432 fits every one without cutting any off.
- **EPOCHS** - passes over the 1,821 training examples. Two: the validation loss (step 10) shows whether that was
  too many.
- **SCORE_SAMPLES** - how many of the 204 test examples are scored before and after. All 204 take about 30-40
  minutes each time (quizzes are long); fewer is quicker, at the cost of a less precise score.
""")
code(r"""
BASE_MODEL     = "unsloth/gemma-3-4b-it"
MAX_SEQ_LENGTH = 2432
EPOCHS         = 2
LEARNING_RATE  = 2e-4
LORA_R         = 16
LORA_ALPHA     = 16
SCORE_SAMPLES  = 204
OUTPUT_NAME    = "companion-gemma3-4b-ft2"
SEED           = 3407
""")

md("""
## Step 4 - Upload the data

Pick **all three** files when the button appears (hold Ctrl):

- `companion2_train.jsonl` - 1,821 examples the model learns from: 1,127 answers (161 of them declines), 110
  markings, 376 Socratic turns (54 of them declines) and 208 quizzes.
- `companion2_valid.jsonl` - 83 used to watch for over-training while it learns (the subject Mitosis, held out).
- `companion2_test.jsonl` - 204 it never sees in training, used for the before-and-after score.

Each line is one conversation exactly as the app sends it: the app's instructions with the numbered sources, any
earlier turns of the chat, the student's question, and the answer it should give.

Google Drive is connected here too: training saves its checkpoints there (step 10), and the finished model is
copied there (step 13).
""")
code(r"""
import json, os
from google.colab import drive, files

drive.mount("/content/drive")
DRIVE_DIR = "/content/drive/MyDrive/companion-finetune"
os.makedirs(DRIVE_DIR, exist_ok=True)

uploaded = files.upload()
need = {"companion2_train.jsonl", "companion2_valid.jsonl", "companion2_test.jsonl"}
if need - set(uploaded):
    raise SystemExit(f"Please also upload: {', '.join(sorted(need - set(uploaded)))}")

def read_jsonl(name):
    return [json.loads(line) for line in uploaded[name].decode("utf-8").splitlines() if line.strip()]

train_rows, valid_rows, test_rows = (read_jsonl(f"companion2_{s}.jsonl") for s in ("train", "valid", "test"))
print(len(train_rows), "train |", len(valid_rows), "valid |", len(test_rows), "test")
example = next(r for r in train_rows if r["task"] == "chat" and r["covered"])
print("\nOne example - question:", example["messages"][-2]["content"])
print("              answer:  ", example["messages"][-1]["content"])
""")

md("""
## Step 5 - Load the base model in 4-bit

The model's numbers are stored in 4 bits instead of 16, so it fits on the T4. This is the **Q** in **QLoRA**: the
base model stays frozen and compressed, and only a small add-on is trained (step 9). Gemma 3 can also read images;
the Companion only sends text, so only the language part is trained.
""")
code(r"""
from unsloth import FastModel

model, tokenizer = FastModel.from_pretrained(
    model_name     = BASE_MODEL,
    max_seq_length = MAX_SEQ_LENGTH,
    load_in_4bit   = True,
)
text_tokenizer = getattr(tokenizer, "tokenizer", tokenizer)    # Gemma 3 comes with an image processor too
END = "<end_of_turn>"
END_ID = text_tokenizer.convert_tokens_to_ids(END)
print("Loaded", BASE_MODEL, "| end-of-turn token id", END_ID)
""")

md("""
## Step 6 - Write each example in exactly the layout Ollama will use

A model reads one long text with special markers. The training text must be laid out **exactly** as the text Ollama
sends on the PC, or the model is trained on one layout and used with another.

The layout below was copied from the Gemma 3 template in the Companion's own Ollama. It differs from the tokenizer's
built-in template in one way that matters here: Ollama sends the app's instructions as **their own turn**, while the
built-in template glues them onto the student's first message. So this notebook writes the layout itself, and the
finished model's Ollama file (step 12) uses the same one.

Every example is split in two: the **prompt** (everything up to where the model starts writing) and the **answer**.

*Checked on the PC.* Ollama's chat request and this text, sent raw, give the same prompt length, so the layout is
identical. One small difference remains, in how text becomes tokens. Ollama 0.34.3 adds SentencePiece's
leading-space marker `▁` to each piece of text between special markers when it runs the stock `gemma3:4b` file, so
`<start_of_turn>user` reaches the model as `<start_of_turn>▁user`, about one extra token per turn. This notebook
keeps Gemma's own tokenisation, the form the model was originally trained on. The installer on the PC
(`install_model.ps1`) checks which form Ollama uses for the fine-tuned file and reports it, and the PC evaluation
measures the model as Ollama really runs it.
""")
code(r"""
def layout(messages):
    # Ollama's Gemma 3 template: system and user messages are both "user" turns, the assistant's are "model" turns.
    # No <bos> here: the tokenizer adds exactly one itself, as Ollama does on the PC.
    *context, last = messages
    prompt = ""
    for m in context:
        turn = "user" if m["role"] in ("system", "user") else "model"
        prompt += f"<start_of_turn>{turn}\n{m['content']}<end_of_turn>\n"
    prompt += "<start_of_turn>model\n"
    return prompt, last["content"] + END      # END teaches the model to stop after its answer

prompt, answer = layout(example["messages"])
print("----- the end of one prompt -----\n" + prompt[-300:])
print("----- its answer -----\n" + answer)
""")

md("""
## Step 7 - Turn the text into tokens, and choose what the model learns from

The model should learn **only its final answer**. Everything before it (the instructions, the sources, earlier
turns, the question) is context it reads but is not marked on. Each token of context gets the label `-100`, which
tells the training step to skip it.

This matters for the chat history in particular. An earlier answer in a conversation appears the way the app stores
it, with each `[S1]` already turned into a page reference such as `[p. 2]`. If the model learnt from those turns it
would learn to write `[p. 2]` itself, which the app can't check against the sources. So the earlier turns are skipped
too, and only the last answer, with its `[S1]` citations, is learnt.
""")
code(r"""
from datasets import Dataset

def encode(row):
    prompt, answer = layout(row["messages"])
    prompt_ids = text_tokenizer(prompt, add_special_tokens=True)["input_ids"]    # starts with one <bos>
    answer_ids = text_tokenizer(answer, add_special_tokens=False)["input_ids"]
    ids = prompt_ids + answer_ids
    return {"input_ids": ids, "attention_mask": [1] * len(ids), "labels": [-100] * len(prompt_ids) + answer_ids}

train_ds = Dataset.from_list([encode(r) for r in train_rows])
valid_ds = Dataset.from_list([encode(r) for r in valid_rows])

lengths = [len(x) for x in train_ds["input_ids"]]
print(f"tokens per example: shortest {min(lengths)}, longest {max(lengths)} (limit {MAX_SEQ_LENGTH})")
if max(lengths) > MAX_SEQ_LENGTH:
    raise SystemExit("An example is longer than MAX_SEQ_LENGTH; raise it in step 3.")
first = train_ds[0]
assert first["input_ids"].count(text_tokenizer.bos_token_id) == 1, "expected exactly one <bos>"
learnt = [t for t, l in zip(first["input_ids"], first["labels"]) if l != -100]
print("The model learns only this part of the first example:\n" + text_tokenizer.decode(learnt))
""")

md("""
## Step 8 - Score the model BEFORE training

For each test example the model writes its reply, which is scored the way the app would treat it:

**Answers, where the material covers the question**
- **cited** - it cites at least one source, and every `[Sn]` it cites exists;
- **right sources** - it cites exactly the sources the written answer cites;
- **no wrong decline** - it doesn't claim the material fails to cover the question;
- **word overlap** - how many words it shares with the written answer (0 to 1), a rough check on content.

**Questions the material doesn't cover**
- **declined** - it says so, in words the app's own decline detector recognises, before citing anything.

**Marking**
- **valid JSON** - it returns every field the app needs;
- **pass/fail agrees** - its mark and the reference mark are on the same side of the app's 60-mark pass line;
- **mean score error** - how far its mark is from the reference mark, out of 100.

**Socratic tutoring**
- **tutor OK** - all of: it cites an existing source, asks exactly one question and ends with it, uses at most three
  sentences, doesn't use any of the words that would give the answer away, and doesn't wrongly decline;
- when the material doesn't cover the question, **declined**, as for answers.

**Quizzes**
- **valid JSON** - exactly three questions, each with every field the app's schema needs;
- **well formed** - multiple choice with 4 distinct options, an answer letter, a known Bloom level and difficulty;
- **two Bloom levels**, and **cited** / **right sources** - every explanation cites a source that is really there,
  and one the written quiz uses.

The scoring code below is `tools/finetune/score_companion.py` from the repository, copied in unchanged, so the
numbers here mean the same as the ones `eval_companion.py` prints on the PC (step 13). Replies here are greedy
(the most likely word each time); the app uses temperature 0.2 with a fixed seed, which is nearly the same.
""")
code("# ---- tools/finetune/score_companion.py, copied in by the notebook's builder ----\n" + SCORER)
code(r"""
import time

def reply_for(row, max_new_tokens=None):
    prompt, _ = layout(row["messages"])
    inputs = text_tokenizer(prompt, add_special_tokens=True, return_tensors="pt").to("cuda")
    limit = max_new_tokens or {"grade": 300, "quiz": 640, "socratic": 160}.get(row["task"], 250)
    with torch.no_grad():
        out = model.generate(**inputs, max_new_tokens=limit, do_sample=False, eos_token_id=END_ID)
    return text_tokenizer.decode(out[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()

def score(rows, label):
    FastModel.for_inference(model)
    started, results, replies = time.time(), [], []
    for i, row in enumerate(rows, 1):
        reply = reply_for(row)
        replies.append(reply)
        results.append(score_row(row, reply))
        if i % 20 == 0:
            print(f"  {i}/{len(rows)} scored ({(time.time() - started) / i:.1f} s each)")
    summary = summarise(results)
    print(report(summary, f"{label} ({len(rows)} test examples)"))
    return summary, replies

score_rows = test_rows[:SCORE_SAMPLES]
before, before_replies = score(score_rows, "BEFORE training")
""")

md("""
## Step 9 - Add the small trainable add-on (LoRA)

**LoRA** trains small extra matrices beside the model's layers (about 1% of its size) instead of the whole model.

- **r = 16** - the add-on's size; **alpha = 16** - how strongly it counts.
- Only the **language** layers get one, both their attention and their feed-forward parts; the image layers are
  left alone, since the Companion never sends images.
""")
code(r"""
model = FastModel.get_peft_model(
    model,
    finetune_vision_layers     = False,
    finetune_language_layers   = True,
    finetune_attention_modules = True,
    finetune_mlp_modules       = True,
    r            = LORA_R,
    lora_alpha   = LORA_ALPHA,
    lora_dropout = 0,
    bias         = "none",
    random_state = SEED,
)
model.print_trainable_parameters()
""")

md("""
## Step 10 - Train

The examples from step 7 already say which tokens to learn from, so a plain training loop is used rather than one
that works that out from the text. A small collator pads each batch to the same length: padding is ignored by the
model (`attention_mask` 0) and by the learning step (label `-100`).

Two numbers are printed as it trains:
- **training loss** falls as it learns;
- **validation loss** is on the 83 validation examples it doesn't learn from. If it starts rising while the training
  loss keeps falling, the model is memorising rather than learning.

One example per step at a time, with 8 added up before each update: Gemma's vocabulary of 262,000 words makes every
example's output large, and one at a time keeps that within the T4's memory. A checkpoint is saved to Google Drive
every 40 steps; if a checkpoint is already there, training resumes from it instead of starting again.
""")
code(r"""
import glob, inspect
from transformers import Trainer, TrainingArguments
from unsloth import is_bfloat16_supported

PAD_ID = text_tokenizer.pad_token_id if text_tokenizer.pad_token_id is not None else 0

def collate(batch):
    width = max(len(x["input_ids"]) for x in batch)
    def pad(key, value):
        return torch.tensor([x[key] + [value] * (width - len(x[key])) for x in batch])
    return {"input_ids": pad("input_ids", PAD_ID), "attention_mask": pad("attention_mask", 0),
            "labels": pad("labels", -100)}

# transformers has renamed a setting between versions; ask this version which name it uses.
ta = inspect.signature(TrainingArguments.__init__).parameters
eval_key = "eval_strategy" if "eval_strategy" in ta else "evaluation_strategy"

args = TrainingArguments(
    per_device_train_batch_size = 1,
    per_device_eval_batch_size  = 1,
    gradient_accumulation_steps = 8,      # 8 examples per update
    num_train_epochs            = EPOCHS,
    learning_rate               = LEARNING_RATE,
    warmup_steps                = 10,
    lr_scheduler_type           = "linear",
    optim                       = "adamw_8bit",
    weight_decay                = 0.01,
    fp16                        = not is_bfloat16_supported(),   # the T4 has no bfloat16
    bf16                        = is_bfloat16_supported(),
    logging_steps               = 10,
    eval_steps                  = 40,
    save_steps                  = 40,
    save_total_limit            = 2,
    seed                        = SEED,
    output_dir                  = f"{DRIVE_DIR}/checkpoints",
    report_to                   = "none",
    remove_unused_columns       = False,
    **{eval_key: "steps"},
)

tr = inspect.signature(Trainer.__init__).parameters
tok_key = "processing_class" if "processing_class" in tr else "tokenizer"
trainer = Trainer(model=model, args=args, train_dataset=train_ds, eval_dataset=valid_ds,
                  data_collator=collate, **{tok_key: text_tokenizer})

FastModel.for_training(model)
resume = bool(glob.glob(f"{DRIVE_DIR}/checkpoints/checkpoint-*"))
print("Resuming from the last checkpoint on Drive" if resume else "Starting training")
stats = trainer.train(resume_from_checkpoint=resume or None)
print(f"Training took {stats.metrics['train_runtime']/60:.1f} minutes")
""")
code(r"""
import matplotlib.pyplot as plt

log = trainer.state.log_history
tl = [(h["step"], h["loss"]) for h in log if "loss" in h]
vl = [(h["step"], h["eval_loss"]) for h in log if "eval_loss" in h]
plt.figure(figsize=(7, 3.5))
plt.plot(*zip(*tl), marker="o", label="training loss")
if vl:
    plt.plot(*zip(*vl), marker="s", label="validation loss")
plt.xlabel("training step"); plt.ylabel("loss (lower is better)"); plt.legend(); plt.grid(alpha=.3)
plt.title("Cognitive Companion fine-tuning")
plt.savefig(f"{OUTPUT_NAME}-loss.png", dpi=150, bbox_inches="tight")
plt.show()
""")

md("""
## Step 11 - Score the model AFTER training

The same test examples, scored the same way as step 8. Copy both summaries into the report. A few replies are shown
side by side with the written answer, so you can judge them yourself too.
""")
code(r"""
after, after_replies = score(score_rows, "AFTER training")

def flat(summary):
    return {f"{group}.{k}": v for group, d in summary.items() for k, v in d.items() if k != "n"}
for k, b in flat(before).items():
    print(f"{k:32s} {b!s:>6} -> {flat(after)[k]!s:>6}")

for row, b, a in list(zip(score_rows, before_replies, after_replies))[:4]:
    print("\n" + "=" * 100 + f"\n[{row['task']}] " + row["messages"][-2]["content"][-300:])
    print("\n  WRITTEN:", row["messages"][-1]["content"])
    print("\n  BEFORE: ", b)
    print("\n  AFTER:  ", a)
""")

md("""
## Step 12 - Save as a GGUF file, with its Ollama file

Unsloth merges the add-on into the model and writes one **GGUF** file, which Ollama runs on the PC. This builds
llama.cpp first, so it takes 10-15 minutes. **q4_k_m** (about 2.5 GB) is asked for, the same compression as the
stock `gemma3:4b`. Some Unsloth versions only offer **Q8_0** (about 4 GB) for Gemma 3; if so, that is used instead.

The **Modelfile** written beside it gives Ollama the same layout the model was trained on in step 6, copied from
the stock `gemma3:4b`, with its stop marker and default settings. (The Companion sends its own temperature, 0.2,
and seed with every request.)
""")
code(r"""
import glob, os

model.save_pretrained(f"{OUTPUT_NAME}-lora")
tokenizer.save_pretrained(f"{OUTPUT_NAME}-lora")

# Unsloth versions differ in what they accept for Gemma 3, so try q4_k_m first, then Q8_0, and say which worked.
attempts = [("q4_k_m", lambda: model.save_pretrained_gguf(OUTPUT_NAME, tokenizer, quantization_method="q4_k_m")),
            ("Q8_0",   lambda: model.save_pretrained_gguf(OUTPUT_NAME, tokenizer, quantization_method="Q8_0")),
            ("Q8_0",   lambda: model.save_pretrained_gguf(OUTPUT_NAME, quantization_type="Q8_0"))]
for quant, save in attempts:
    try:
        save()
        print("Saved as", quant)
        break
    except Exception as exc:
        print(f"{quant} didn't work here ({type(exc).__name__}: {str(exc)[:200]}); trying the next way")
else:
    raise SystemExit("Couldn't write a GGUF file. The LoRA add-on is saved; see finetune/README.md.")

# Only this run's folders and the current folder are searched: /content/drive is mounted below here.
gguf = sorted(set(glob.glob(f"{OUTPUT_NAME}*/*.gguf") + glob.glob(f"{OUTPUT_NAME}*.gguf") + glob.glob("*.gguf")))
gguf = [g for g in gguf if "mmproj" not in g.lower()]         # the image part isn't needed
if not gguf:
    raise SystemExit("The GGUF export reported success but no .gguf file was found; look in the Files panel.")
gguf = [g for g in gguf if "q4_k_m" in g.lower()] or [g for g in gguf if "q8_0" in g.lower()] or gguf
print("GGUF:", gguf, [f"{os.path.getsize(g)/1e9:.2f} GB" for g in gguf])

# Whether the file tells Ollama to add a leading-space marker to text (see step 6); kept in run-summary.json.
import subprocess, sys
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "gguf"], check=False)
try:
    from gguf import GGUFReader
    field = GGUFReader(gguf[0]).fields.get("tokenizer.ggml.add_space_prefix")
    space_prefix = "not set" if field is None else bool(field.parts[field.data[0]][0])
except Exception as exc:
    space_prefix = f"unknown ({type(exc).__name__})"
print("tokenizer.ggml.add_space_prefix:", space_prefix)

# Ollama's own Gemma 3 template, unchanged (the layout of step 6).
TEMPLATE = '''{{- range $i, $_ := .Messages }}
{{- $last := eq (len (slice $.Messages $i)) 1 }}
{{- if or (eq .Role "user") (eq .Role "system") }}<start_of_turn>user
{{ .Content }}<end_of_turn>
{{ if $last }}<start_of_turn>model
{{ end }}
{{- else if eq .Role "assistant" }}<start_of_turn>model
{{ .Content }}{{ if not $last }}<end_of_turn>
{{ end }}
{{- end }}
{{- end }}'''
Q3 = '"' * 3        # Ollama's TEMPLATE is wrapped in triple quotes
modelfile = (f"FROM ./{os.path.basename(gguf[0])}\n"
             f"TEMPLATE {Q3}{TEMPLATE}{Q3}\n"
             'PARAMETER stop "<end_of_turn>"\n'
             "PARAMETER temperature 1\n"
             "PARAMETER top_k 64\n"
             "PARAMETER top_p 0.95\n")
with open("Modelfile", "w") as f:
    f.write(modelfile)
print(modelfile)
""")

md("""
## Step 13 - Copy to Google Drive, then install on the PC

The files go to **My Drive → companion-finetune** (leave out the `checkpoints` folder, which is only for resuming).
Download the rest and put it in:

`F:\\Dhruv\\Dhruv\\Msc IT\\CognitiveCompanion-env\\models\\companion-gemma3-4b-ft2\\`

Then in PowerShell, in the CognitiveCompanion folder:

```powershell
.\\tools\\finetune\\install_model.ps1 -Folder ..\\CognitiveCompanion-env\\models\\companion-gemma3-4b-ft2 `
    -Name companion-gemma3:4b-ft2 -Data finetune\\dataset\\companion2_test.jsonl
```

That adds it to **the Companion's own** Ollama (port 11435) and runs `tools/finetune/eval_companion.py` on the
test set, through the app's real model client. To use it in the app, set `COMPANION_LLM` in `.env` to the model's
name and restart.
""")
code(r"""
import shutil

target = DRIVE_DIR
for f in gguf + ["Modelfile", f"{OUTPUT_NAME}-loss.png"]:
    shutil.copy(f, target)
shutil.copytree(f"{OUTPUT_NAME}-lora", f"{target}/{OUTPUT_NAME}-lora", dirs_exist_ok=True)
with open(f"{target}/run-summary.json", "w") as out:
    json.dump({"dataset": "companion2", "base_model": BASE_MODEL, "epochs": EPOCHS, "learning_rate": LEARNING_RATE,
               "lora_r": LORA_R, "lora_alpha": LORA_ALPHA, "max_seq_length": MAX_SEQ_LENGTH,
               "train": len(train_rows), "scored": len(score_rows), "gguf": os.path.basename(gguf[0]),
               "gguf_add_space_prefix": space_prefix,
               "before": before, "after": after,
               "train_minutes": round(stats.metrics["train_runtime"] / 60, 1),
               "versions": {"unsloth": unsloth.__version__, "transformers": transformers.__version__,
                            "trl": trl.__version__, "peft": peft.__version__}}, out, indent=2)
print("Saved to", target, "->", sorted(os.listdir(target)))
""")

nb = {"cells": cells, "metadata": {"accelerator": "GPU", "colab": {"gpuType": "T4", "provenance": []},
                                   "kernelspec": {"name": "python3", "display_name": "Python 3"},
                                   "language_info": {"name": "python"}},
      "nbformat": 4, "nbformat_minor": 0}
OUT.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
print("wrote", OUT.relative_to(ROOT), len(cells), "cells")
