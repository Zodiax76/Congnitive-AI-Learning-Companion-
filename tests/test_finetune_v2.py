"""Dataset v2 for the local model (Socratic tutoring and chat quizzes) and the scorer's v2 measures. Nothing here
trains or calls a model."""
import json
from pathlib import Path

import pytest

from companion import ai, practice
from tools.finetune import build_companion_dataset_v2 as build2
from tools.finetune import score_companion as sc

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "finetune" / "dataset"
SPLITS = ("train", "valid", "test")


@pytest.fixture(scope="module")
def rows():
    return {s: [json.loads(l) for l in (DATA / f"companion2_{s}.jsonl").read_text(encoding="utf-8").splitlines()]
            for s in SPLITS}


def test_scorer_quiz_rules_are_the_apps():
    assert sc.QUIZ_KEYS == tuple(ai.CHAT_QUIZ_SCHEMA["properties"]["quiz"]["items"]["properties"])
    assert list(sc.BLOOM) == practice.BLOOM and list(sc.DIFFICULTY) == practice.DIFFICULTY


def test_every_v2_target_scores_perfectly(rows):
    for split, rs in rows.items():
        s = sc.summarise([sc.score_row(r, r["messages"][-1]["content"]) for r in rs])
        assert s["chat_covered"]["right_sources"] == s["chat_not_covered"]["declined"] == 100.0, split
        assert s["grade"]["mean_score_error"] == 0.0, split
        assert s["socratic"]["n"] and s["socratic_not_covered"]["n"] and s["quiz"]["n"], split
        assert all(v == 100.0 for k, v in s["socratic"].items() if k != "n"), (split, s["socratic"])
        assert s["socratic_not_covered"]["declined"] == 100.0, split
        assert all(v == 100.0 for k, v in s["quiz"].items() if k != "n"), (split, s["quiz"])


def test_bad_tutoring_scores_badly(rows):
    soc = next(r for r in rows["test"] if r["task"] == "socratic" and r["covered"])
    target = soc["messages"][-1]["content"]
    assert not sc.score_row(soc, target.rstrip("?") + ". What else? Anything?")["one_question"]
    assert not sc.score_row(soc, f"It is {soc['reveal'][0]}. " + target)["withheld"]
    assert not sc.score_row(soc, "One. Two. Three. " + target)["short"]
    assert not sc.score_row(soc, "What do you think happens next?")["cited"]
    quiz = next(r for r in rows["test"] if r["task"] == "quiz")
    two = json.loads(quiz["messages"][-1]["content"])
    two["quiz"] = two["quiz"][:2]
    assert not sc.score_row(quiz, json.dumps(two))["json"]
    same = json.loads(quiz["messages"][-1]["content"])
    for q in same["quiz"]:
        q["bloom"] = "remember"
    assert not sc.score_row(quiz, json.dumps(same))["levels"]
    uncited = json.loads(quiz["messages"][-1]["content"])
    uncited["quiz"][0]["explanation"] = "Because the passage says so."
    assert not sc.score_row(quiz, json.dumps(uncited))["cited"]


def test_authored_content_validates():
    from tools.finetune import validate_tutoring
    assert validate_tutoring.main([]) == 0


def test_whole_words_only_for_reveal(rows):
    soc = next(r for r in rows["test"] if r["task"] == "socratic" and r["covered"])
    row = {**soc, "reveal": ["ns"]}
    assert sc.score_row(row, soc["messages"][-1]["content"].replace("?", " kinds?", 1))["withheld"]


def test_v2_files_are_current(rows, monkeypatch):
    """The v2 files were built from the app's prompts and the authored content; rebuild if either changes
    (python -m tools.finetune.build_companion_dataset_v2)."""
    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    rebuilt = build2.build()
    for s in SPLITS:
        assert rebuilt[s] == rows[s], f"companion2_{s}.jsonl is out of date: rebuild it"


def test_v2_held_out_passages_never_reach_training(rows):
    sources, _ = build2.load()
    held = {"Water cycle", "Binary search", "Inflation", "Mitosis"}
    train = [json.dumps(r["messages"], ensure_ascii=False) for r in rows["train"]]
    for p in sources.values():
        if p["article"] in held:
            snippet = json.dumps(p["text"][40:120], ensure_ascii=False)[1:-1]
            assert not any(snippet in t for t in train), p["id"]


def test_v2_removes_the_vandalised_sentence(rows):
    for s in SPLITS:
        assert not any("awareness buffer" in json.dumps(r, ensure_ascii=False) for r in rows[s]), s
