"""Fine-tuning the local model: the dataset, the scorer the Colab notebook and the PC evaluation share, and
the notebook itself. Nothing here trains or calls a model."""
import ast
import json
from pathlib import Path

import pytest

from companion import ai, rag
from tools.finetune import build_companion_dataset as build
from tools.finetune import score_companion as sc

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "finetune" / "dataset"
NOTEBOOK = ROOT / "finetune" / "companion_finetune.ipynb"
SPLITS = ("train", "valid", "test")


@pytest.fixture(scope="module")
def rows():
    return {s: [json.loads(l) for l in (DATA / f"companion_{s}.jsonl").read_text(encoding="utf-8").splitlines()]
            for s in SPLITS}


@pytest.fixture(scope="module")
def notebook_code():
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    return ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]


# ---------------------------------------------------------------- the scorer reads replies as the app does

def test_scorer_patterns_are_the_apps():
    assert sc.CITE.pattern == rag.CITE.pattern
    assert sc.CITE_GROUP.pattern == rag.CITE_GROUP.pattern
    assert sc.DECLINED.pattern == rag._DECLINED.pattern and sc.DECLINED.flags == rag._DECLINED.flags
    assert sc.GRADE_FIELDS == tuple(ai.EXPLANATION_SCHEMA["properties"])


def test_every_target_scores_perfectly(rows):
    for split, rs in rows.items():
        s = sc.summarise([sc.score_row(r, r["messages"][-1]["content"]) for r in rs])
        assert s["chat_covered"]["cited"] == s["chat_covered"]["right_sources"] == 100.0, split
        assert s["chat_covered"]["no_wrong_decline"] == 100.0 and s["chat_covered"]["overlap"] == 1.0, split
        assert s["chat_not_covered"]["declined"] == 100.0, split
        assert s["grade"]["valid_json"] == s["grade"]["verdict_agrees"] == 100.0, split
        assert s["grade"]["mean_score_error"] == 0.0, split


def test_bad_replies_score_badly(rows):
    covered = next(r for r in rows["test"] if r["task"] == "chat" and r["covered"])
    assert not sc.score_row(covered, "Water evaporates.")["cited"]                    # no citation
    assert not sc.score_row(covered, "Water evaporates [S99].")["cited"]              # a source that isn't there
    assert not sc.score_row(covered, "The material doesn't cover that.")["no_decline"]
    missing = next(r for r in rows["test"] if r["task"] == "chat" and not r["covered"])
    assert not sc.score_row(missing, "It is X [S1].")["declined"]                     # answered anyway
    assert not sc.score_row(missing, "It is X [S1]. The material doesn't cover it.")["declined"]
    assert sc.score_row(missing, "The material doesn't cover it. Generally, X.")["declined"]
    grade = next(r for r in rows["test"] if r["task"] == "grade")
    want = json.loads(grade["messages"][-1]["content"])
    assert not sc.score_row(grade, "Good answer, 80/100")["json"]
    flipped = {**want, "score": 100 - want["score"] if abs(want["score"] - 50) > 10 else 0}
    assert sc.score_row(grade, json.dumps(flipped))["error"] == abs(flipped["score"] - want["score"])


def test_grouped_citations_count_like_resolve():
    assert sc.cited("A [S1, S3] and [S2; 4].") == [1, 3, 2, 4]


# ---------------------------------------------------------------- the dataset

def test_split_sizes_and_tasks(rows):
    assert [len(rows[s]) for s in SPLITS] == [1237, 51, 124]
    for rs in rows.values():
        assert {r["task"] for r in rs} == {"chat", "grade"}
        assert any(r["task"] == "chat" and not r["covered"] for r in rs)


def test_held_out_subjects_never_reach_training(rows):
    """Not as a question, not as a distractor: the test measures material the model has never seen."""
    def articles(r):
        return set(rag_titles(r["messages"][0]["content"])) if r["task"] == "chat" else set()
    for r in rows["train"]:
        assert not articles(r) & (build.TEST_ARTICLES | build.VALID_ARTICLES), r["question_id"]
    for r in rows["valid"]:
        assert not articles(r) & build.TEST_ARTICLES, r["question_id"]
    train_q = {r["question_id"] for r in rows["train"]}
    assert not train_q & {r["question_id"] for r in rows["test"]}
    assert not train_q & {r["question_id"] for r in rows["valid"]}


def rag_titles(system: str) -> list[str]:
    # "[S3] (Binary search · p. 3 · Approximate matches)"
    return [line.split("(", 1)[1].split(" · ")[0] for line in system.splitlines() if sc.SOURCE_LINE.match(line)]


def test_prompts_are_the_apps_current_prompts(rows, monkeypatch):
    """The dataset was captured from the app's own prompt code; if CHAT_PROMPT or the grading prompt changes,
    the dataset must be rebuilt (python -m tools.finetune.build_companion_dataset)."""
    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    rebuilt = build.build()
    for s in SPLITS:
        assert rebuilt[s] == rows[s], f"companion_{s}.jsonl is out of date: rebuild the dataset"


# ---------------------------------------------------------------- the notebook

def test_notebook_cells_parse(notebook_code):
    for src in notebook_code:
        ast.parse("\n".join(l for l in src.splitlines() if not l.lstrip().startswith("!")))


def test_notebook_carries_the_scorer_unchanged(notebook_code):
    embedded = next(c for c in notebook_code if c.startswith("# ---- tools/finetune/score_companion.py"))
    source = (ROOT / "tools" / "finetune" / "score_companion.py").read_text(encoding="utf-8")
    assert embedded.split("\n", 1)[1] == source.replace("from __future__ import annotations\n\n", "").rstrip("\n")


def test_notebook_layout_is_ollamas_gemma3_template(notebook_code, rows):
    ns = {"END": "<end_of_turn>"}
    exec(next(c for c in notebook_code if c.startswith("def layout")).split("prompt, answer = layout(")[0], ns)
    r = next(r for r in rows["test"] if r["task"] == "chat" and len(r["messages"]) > 3)
    prompt, answer = ns["layout"](r["messages"])
    sys_, q1, a1, q2, target = (m["content"] for m in r["messages"])
    assert prompt == (f"<start_of_turn>user\n{sys_}<end_of_turn>\n<start_of_turn>user\n{q1}<end_of_turn>\n"
                      f"<start_of_turn>model\n{a1}<end_of_turn>\n<start_of_turn>user\n{q2}<end_of_turn>\n"
                      "<start_of_turn>model\n")
    assert answer == target + "<end_of_turn>"
    modelfile_cell = next(c for c in notebook_code if "TEMPLATE = '''" in c)
    assert '{{- if or (eq .Role "user") (eq .Role "system") }}<start_of_turn>user' in modelfile_cell
