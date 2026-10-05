"""Brief §6: RAG lecture intelligence — retrieval, context construction, grounded answers, source
references, and the evaluation metrics. Retrieval is tested on its own, independent of generation."""
import json
from pathlib import Path

import numpy as np
import pytest

from companion import ai, chunking, evaluation as ev, rag, retrieval
from conftest import ready_sample
from services.learning.pipeline import sample_segments

DATASETS = Path(__file__).resolve().parents[1] / "evaluation" / "datasets"


def hit(n, start=None, end=None, page=None, text="x", loc="", score=1.0, **kw):
    return {"text": text, "loc": loc, "timestamp_start": start, "timestamp_end": end, "page_number": page,
            "page": page, "title": "T", "score": score, **kw}


# ---------------------------------------------------------------- context construction & citations

def test_span_labels():
    assert rag.span_label(hit(1, 752, 820)) == "12:32–13:40"
    assert rag.span_label(hit(1, 752, 752.4)) == "12:32"
    assert rag.span_label(hit(1, page=14)) == "p. 14"
    assert rag.span_label({**hit(1, page=14), "page_end": 15}) == "pp. 14–15"


def test_context_is_numbered_by_rank_and_shown_in_reading_order():
    hits = [hit(1, 300, 330, text="Later passage.", loc="[5:00]"), hit(2, 10, 40, text="Early passage.", loc="[0:10]")]
    context, sources = rag.build_context(hits)
    assert [s["n"] for s in sources] == [1, 2]                       # S1 is the best match
    assert context.index("[S2] (0:10–0:40)") < context.index("[S1] (5:00–5:30)")   # but the text reads in order
    tight, kept = rag.build_context([hit(i, i, i + 5, text="w " * 4000) for i in range(3)], max_chars=9000)
    assert len(kept) == 1                                             # the budget holds


def test_citations_become_locators_and_invented_ones_are_removed():
    _, sources = rag.build_context([hit(1, 752, 820, loc="[12:32]"), hit(2, 912, 965, loc="[15:12]")])
    reply, used, invalid = rag.resolve("TCP synchronises sequence numbers [S1, S2]. It never fails [S7].", sources)
    assert reply == "TCP synchronises sequence numbers [12:32] [15:12]. It never fails."
    assert [u["span"] for u in used] == ["12:32–13:40", "15:12–16:05"] and invalid == 1


def test_coverage_needs_some_similarity():
    assert not rag.covered([])
    assert not rag.covered([hit(1, cosine=0.12, bm25=0.0)])
    assert rag.covered([hit(1, cosine=0.55, bm25=0.0)])
    assert rag.covered([hit(1, cosine=None, bm25=2.3)])               # no embeddings: words matched


def test_ranking_modes():
    passages = [{"text": "TCP uses a three-way handshake"}, {"text": "UDP is connectionless"}, {"text": "bananas"}]
    vectors = [np.array([1.0, 0.0]), np.array([0.0, 1.0]), np.array([0.7, 0.7])]
    dense, mode = retrieval.rank("which protocol shakes hands", passages, vectors, np.array([1.0, 0.0]), mode="dense")
    assert mode == "dense" and dense[0]["text"].startswith("TCP") and dense[0]["cosine"] == 1.0
    sparse, mode = retrieval.rank("UDP connectionless", passages, vectors, None, mode="hybrid")
    assert mode == "bm25" and sparse[0]["text"].startswith("UDP") and sparse[0]["cosine"] is None   # no query vector


# ---------------------------------------------------------------- the pipeline

def test_offline_answer_cites_retrieved_passages(new_user):
    client = new_user()
    lesson = ready_sample(client)
    r = client.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "What does regularisation do?"}).json()
    assert r["covered"] and r["sources"] and "regularisation" in r["reply"].lower()
    src = r["sources"][0]
    assert src["span"] and src["timestamp_start"] is not None
    import re
    cited = re.findall(r"\[\d+:\d{2}\]", r["reply"])                  # each quote cites its exact line,
    assert cited and all(any(ev.contains(s, c) for s in r["sources"]) for c in cited)   # inside a listed source
    assert all(s["chunk_id"] for s in r["retrieved"]) and r["seconds"]["retrieval"] >= 0
    history = client.get(f"/api/lessons/{lesson['id']}/chat").json()
    assert history[-1]["sources"] == r["sources"]                     # sources are kept with the answer


def test_out_of_scope_questions_are_declined(new_user):
    client = new_user()
    lesson = ready_sample(client)
    r = client.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "How do I bake sourdough bread?"}).json()
    assert r["covered"] is False and r["sources"] == [] and "doesn't seem to cover" in r["reply"]


def test_model_answer_with_citations(monkeypatch):
    def model(messages, *, schema=None, max_tokens=4096):
        system = messages[0]["content"]
        assert "[S1]" in system and "Answer only" in system
        return "Overfitting is memorising the training data [S1]."

    monkeypatch.setenv("COMPANION_ENGINE", "ollama")
    monkeypatch.setattr(ai, "_generate", model)
    _title, segs = sample_segments()
    result = ai.answer_question("What is overfitting?", [{"title": "ML", "segments": segs}], [])
    assert result["engine"] == "ollama" and result["reply"].startswith("Overfitting is memorising the training data [")
    assert len(result["sources"]) == 1 and result["sources"][0]["cited"]


def test_group_ask_lists_its_sources(new_user):
    from conftest import connect

    alice, bob = new_user("alice"), new_user("bob")
    connect(alice, bob)
    gid = alice.post("/api/groups", json={"name": "ML study"}).json()["id"]
    bob.post(f"/api/groups/{gid}/join")
    lesson = ready_sample(alice)
    alice.post(f"/api/lessons/{lesson['id']}/share", json={"group_id": gid})
    bob.post(f"/api/groups/{gid}/messages", json={"content": "/ask what is cross-validation?"})
    last = bob.get(f"/api/groups/{gid}/messages").json()[-1]
    assert last["user_id"] is None and "\n\nSources: " in last["content"] and "[4:" in last["content"].split("Sources:")[1]


# ---------------------------------------------------------------- metrics

def test_evidence_and_retrieval_metrics():
    hits = [hit(1, 100, 130), hit(2, 140, 170), hit(3, 300, 330)]
    m = ev.retrieval_metrics(hits, ["[2:20]", "[5:10]"], k=3)       # 140 s is in hit 2; 310 s in hit 3
    assert m == {"precision": pytest.approx(2 / 3), "recall": 1.0, "hit": 1.0, "mrr": 0.5,
                 "context_precision": pytest.approx((1 / 2 + 2 / 3) / 2)}
    assert ev.contains({"page_number": 2, "page_end": 3}, "[p. 3]") and not ev.contains({"page_number": 2}, "[p. 3]")


def test_plain_text_sources_leave_no_empty_citation():
    from companion import rag
    reply, used, invalid = rag.resolve("Chlorophyll absorbs red and blue light [S1].", [{"n": 1, "loc": "", "span": "", "title": "Notes"}])
    assert reply == "Chlorophyll absorbs red and blue light." and len(used) == 1 and invalid == 0


def test_answer_metrics_catch_unsupported_claims():
    q = {"kind": "factual", "evidence": ["[0:10]"], "expected": "Overfitting is memorising the training data.",
         "key_terms": ["memorising"]}
    context = [{"text": "Overfitting is when a model memorises the training data and fails to generalise.",
                "loc": "[0:10]", "timestamp_start": 10, "timestamp_end": 20}]
    faithful = {"reply": "Overfitting is when a model memorises the training data [0:10].", "retrieved": context,
                "sources": context, "covered": True}
    invented = {"reply": "Overfitting is when a model memorises the training data [0:10]. It was discovered by Alan Turing in 1950.",
                "retrieved": context, "sources": context, "covered": True}
    sim = ev.Similarity()
    good, bad = ev.answer_metrics(faithful, q, sim), ev.answer_metrics(invented, q, sim)
    assert good["faithfulness"] == 1.0 and not good["unsupported_sentence"] and good["citation_precision"] == 1.0
    assert good["citation_support"] == 1.0 and good["key_term_recall"] == 1.0
    assert bad["faithfulness"] == 0.5 and bad["unsupported_sentence"]
    declined = ev.answer_metrics({"reply": rag_not_covered(), "retrieved": [], "sources": [], "covered": False},
                                 {"kind": "out_of_scope", "evidence": []}, sim)
    assert declined["abstained"] and declined["correct_abstention"] and not declined["general_answer_cited"]
    labelled = ev.answer_metrics({"reply": "The material doesn’t cover CNNs. Generally, a CNN processes images [0:00].",
                                  "retrieved": [], "sources": [], "covered": True}, {"kind": "out_of_scope", "evidence": []}, sim)
    assert labelled["abstained"] and labelled["general_answer"] and labelled["general_answer_cited"]   # typographic ’ too


def rag_not_covered():
    return ai.NOT_COVERED


@pytest.mark.parametrize("name, floor", [("ml_intro", 0.9), ("transport_notes", 0.9)])
def test_retrieval_regression_on_the_evaluation_datasets(name, floor):
    """Retrieval alone, BM25 (no model needed): the evidence must keep being found."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from evaluate_rag import load_material

    data = json.loads((DATASETS / f"{name}.json").read_text(encoding="utf-8"))
    title, source_type, segs = load_material(data["source"])
    chunks, _ = chunking.analyse(segs, source_type, 1)
    passages = [chunking.public(c) for c in chunks]
    rows = [ev.retrieval_metrics(retrieval.rank(q["question"], passages, [None] * len(passages), None, k=6, mode="bm25")[0],
                                 q["evidence"], 6) for q in data["questions"] if q["kind"] != "out_of_scope"]
    assert ev.mean(r["recall"] for r in rows) >= floor
    assert ev.mean(r["mrr"] for r in rows) >= 0.75


def test_general_answers_after_declining_carry_no_citation():
    reply = ("The material doesn’t cover what a convolutional neural network is. Generally, a CNN is a deep learning "
             "model for images [0:00]. Do you want to know more?")
    clean, removed = rag.strip_general_citations(reply)
    assert removed == 1 and "[0:00]" not in clean and clean.startswith("The material doesn’t cover")
    kept = "Overfitting is memorising the data [3:51]. Generally, more data helps [5:27]."
    assert rag.strip_general_citations(kept) == (kept, 0)              # nothing was declined: citations stand
