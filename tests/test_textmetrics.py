"""Brief §14: ROUGE, the BERTScore-style score, hallucination classes, word error rate, model counters."""
import sys
from pathlib import Path

import pytest

from companion import evaluation as ev, textmetrics as tm

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))


def test_rouge_matches_hand_computed_values():
    cand, ref = "the cat was found under the bed", "the cat was under the bed"
    r = tm.rouge(cand, ref)
    assert r["rouge1"] == {"p": round(6 / 7, 4), "r": 1.0, "f": round(2 * (6 / 7) / (6 / 7 + 1), 4)}
    assert r["rouge2"]["p"] == round(4 / 6, 4) and r["rouge2"]["r"] == 0.8
    assert r["rougeL"]["r"] == 1.0                                  # the whole reference is a subsequence
    assert tm.rouge("", ref)["rouge1"]["f"] == 0.0 and tm.rouge(ref, ref)["rougeL"]["f"] == 1.0
    assert tm.rouge("Models learned", "a model learns")["rouge1"]["r"] > 0    # light stemming


def test_rouge_l_uses_the_longest_common_subsequence():
    # LCS of "a b c d e" and "a x c y e" is "a c e"
    assert tm.rouge_l("alpha beta gamma delta epsilon", "alpha xray gamma yankee epsilon")["r"] == 0.6


def test_embed_score_is_greedy_sentence_matching():
    sim = ev.Similarity()            # stem F1 without an embedding model
    same = tm.embed_score("Gradient descent reduces the loss. The learning rate sets the step.",
                          "The learning rate sets the step. Gradient descent reduces the loss.", sim)
    assert same == {"p": 1.0, "r": 1.0, "f": 1.0}                    # order doesn't matter
    half = tm.embed_score("Gradient descent reduces the loss.",
                          "Gradient descent reduces the loss. Overfitting memorises noise in training data.", sim)
    assert half["p"] == 1.0 and half["r"] < 1.0                      # missing content lowers recall only


def test_lead_baseline():
    assert tm.lead_baseline("One two three. Four five six. Seven eight nine. Ten eleven twelve.", 2) == \
        "One two three. Four five six."


EVIDENCE = "UDP is connectionless and offers no delivery guarantee. TCP halves its congestion window when it detects loss."


@pytest.mark.parametrize("claims,supported,expected", [
    (["UDP is connectionless [p. 2]."], [True], "Supported"),
    (["UDP is connectionless [p. 2].", "Essentially it trades reliability for speed."], [True, False], "Partially Supported"),
    (["It is a rather useful idea for many things."], [False], "Unsupported"),
    (["UDP is connectionless.", "TCP was designed by Vint Cerf in 1974."], [True, False], "Hallucinated"),
    (["QUIC replaces TCP for most traffic."], [False], "Hallucinated"),                # a new acronym
    ([], [], None),                                                                     # declined: no class
])
def test_hallucination_classes(claims, supported, expected):
    assert tm.hallucination_class(claims, supported, EVIDENCE, "Which protocol is connectionless?") == expected


def test_locators_and_known_terms_are_not_specifics():
    assert tm.novel_specifics("As [6:32] (6:32–6:54) explains, TCP halves the window.", EVIDENCE) == []
    assert tm.novel_specifics("Imagine you are sending a large file.", EVIDENCE) == []     # an illustration
    assert tm.novel_specifics("Imagine sending 40 files over UDP.", EVIDENCE) == ["40"]


def test_word_error_rate():
    from benchmark import word_error_rate
    assert word_error_rate("the cat sat on the mat", "the cat sat on the mat") == 0.0
    assert word_error_rate("the cat sat on mat", "the cat sat on the mat") == round(1 / 6, 4)   # one deletion
    assert word_error_rate("a cat sat on the hat", "the cat sat on the mat") == round(2 / 6, 4)  # two substitutions


def test_ollama_counters_become_model_performance():
    from platform_core.models import ollama
    s = ollama.stats({"prompt_eval_count": 1100, "prompt_eval_duration": 20e9, "eval_count": 200, "eval_duration": 40e9,
                      "load_duration": 1.5e9, "total_duration": 62e9})
    assert s["tokens_per_s"] == 5.0 and s["ttft_s"] == 21.5 and s["prompt_tokens"] == 1100
    assert s["prompt_tokens_per_s"] == 55.0 and s["total_s"] == 62.0
    assert ollama.stats({})["tokens_per_s"] is None
