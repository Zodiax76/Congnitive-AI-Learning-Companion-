"""Measuring the RAG pipeline (brief §6) and generated text (brief §14).

A dataset question has: the question, its evidence (the locators that answer it, e.g. ["[2:20]"] or
["[p. 3]"]), an expected answer, and key terms. kind "out_of_scope" questions have no evidence: the
right behaviour is to say the material doesn't cover them.

Retrieval is measured on its own, before any generation:
    precision@k        share of the k retrieved passages that contain evidence
    recall@k           share of the evidence items that some retrieved passage contains
    hit@k              whether any retrieved passage contains evidence
    mrr                1 / rank of the first passage with evidence
    context_precision  precision@i averaged over the ranks i where evidence was found (rank-aware, as in RAGAS)
    context_relevance  mean similarity of the question to the retrieved passages

Answers are measured against the retrieved context and the expected answer:
    faithfulness       share of the answer's sentences supported by the retrieved context
    unsupported_sentence  the answer contains at least one sentence the context does not support (called
                       "hallucinated" before section 14; the brief's classes are hallucination_class)
    correctness        similarity of the answer to the expected answer
    key_term_recall    share of the expected key terms the answer contains
    citation_precision share of cited sources that contain the evidence
    citation_support   share of cited sentences that their own cited passage supports
    abstained          the answer says the material doesn't cover the question
    context_recall     share of the expected answer's sentences that the retrieved context supports (RAGAS's
                       context recall: did retrieval bring what a correct answer needs?)
    hallucination_class  the brief's class for the answer: Supported / Partially Supported / Unsupported /
                       Hallucinated (textmetrics.hallucination_class)

"Supported" means a sentence matches some context sentence closely enough. By default that is
word overlap (stem F1 ≥ 0.45), or embedding cosine ≥ 0.75 when an embedding model is given. A
local-model judge (judge_claims) can classify claims instead, as supported / partial / unsupported.
"""
import math
import re

import numpy as np

from . import chapters, offline, textmetrics

SUPPORT_F1 = 0.45
SUPPORT_COSINE = 0.75
# Apostrophes may be typographic: the local model writes "doesn’t".
ABSTAIN = re.compile(r"doesn['’]t (?:seem to )?(?:cover|contain|mention)|does not (?:cover|contain|mention)|couldn['’]t find|"
                     r"could not find|not covered|isn['’]t covered|no information|not mentioned|not in the material", re.I)
GENERAL = re.compile(r"^(?:generally|in general|outside the material|beyond the material)\b", re.I)
BOILERPLATE = re.compile(r"^(here is what the material says|offline mode quotes|\*offline mode)", re.I)


# ---------------------------------------------------------------- evidence

def contains(passage: dict, loc: str) -> bool:
    """Does a passage span the place a locator points to?"""
    t = chapters.seconds(loc)
    if t is not None and passage.get("timestamp_start") is not None:
        end = passage.get("timestamp_end") if passage.get("timestamp_end") is not None else passage["timestamp_start"]
        return passage["timestamp_start"] - 0.5 <= t <= end + 0.5
    p = chapters.page(loc)
    if p is not None:
        first = passage.get("page_number") or passage.get("page")
        last = passage.get("page_end") or first
        return first is not None and first <= p <= last
    return False


def retrieval_metrics(hits: list[dict], evidence: list[str], k: int) -> dict:
    hits = hits[:k]
    relevant = [any(contains(h, e) for e in evidence) for h in hits]
    covered = [e for e in evidence if any(contains(h, e) for h in hits)]
    first = next((i for i, r in enumerate(relevant) if r), None)
    precisions = [sum(relevant[: i + 1]) / (i + 1) for i, r in enumerate(relevant) if r]
    return {"precision": sum(relevant) / len(hits) if hits else 0.0,
            "recall": len(covered) / len(evidence) if evidence else 0.0,
            "hit": float(first is not None), "mrr": 1 / (first + 1) if first is not None else 0.0,
            "context_precision": sum(precisions) / len(precisions) if precisions else 0.0}


# ---------------------------------------------------------------- similarity

def _stems(text: str) -> list[str]:
    return [offline.stem(w) for w in offline.content_words(text)]


def token_f1(a: str, b: str) -> float:
    x, y = _stems(a), _stems(b)
    if not x or not y:
        return 0.0
    common = sum(min(x.count(w), y.count(w)) for w in set(x))
    if not common:
        return 0.0
    p, r = common / len(x), common / len(y)
    return 2 * p * r / (p + r)


class Similarity:
    """Sentence similarity: embedding cosine when an embed function is given, else stem F1."""

    def __init__(self, embed=None):
        self.embed, self._cache = embed, {}

    @property
    def threshold(self) -> float:
        return SUPPORT_COSINE if self.embed else SUPPORT_F1

    def _vec(self, texts: list[str]) -> np.ndarray:
        missing = [t for t in texts if t not in self._cache]
        if missing:
            for t, v in zip(missing, self.embed(missing)):
                self._cache[t] = np.asarray(v, dtype=np.float32)
        return np.stack([self._cache[t] for t in texts])

    def matrix(self, a: list[str], b: list[str]) -> np.ndarray:
        if not a or not b:
            return np.zeros((len(a), len(b)))
        if self.embed:
            va, vb = self._vec(a), self._vec(b)
            va = va / np.linalg.norm(va, axis=1, keepdims=True).clip(1e-9)
            vb = vb / np.linalg.norm(vb, axis=1, keepdims=True).clip(1e-9)
            return va @ vb.T
        return np.asarray([[token_f1(x, y) for y in b] for x in a])

    def one(self, a: str, b: str) -> float:
        return float(self.matrix([a], [b])[0, 0]) if a and b else 0.0


# ---------------------------------------------------------------- answers

def sentences(text: str) -> list[str]:
    """Claims in an answer: sentences and bullet points, without markdown, boilerplate, the tutor's
    follow-up questions ("Do you want me to explain…?") or statements that the material doesn't cover
    something, which are not claims about the material."""
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).replace("**", "").strip()
        if not line or BOILERPLATE.match(line):
            continue
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“])", line):
            s = s.strip()
            if len(s.split()) >= 4 and not s.endswith("?") and not ABSTAIN.search(s):
                out.append(s)
    return out


def _plain(text: str) -> str:
    return re.sub(r"\[[^\]]*\]", "", text).strip()


def answer_metrics(result: dict, question: dict, sim: Similarity, evidence_text: str = "") -> dict:
    """Metrics for one answer. result: ai.answer_question's output (with "retrieved" holding text).
    evidence_text: the source passages that answer the question, wherever retrieval found them."""
    reply = result["reply"]
    abstained = bool(ABSTAIN.search(reply)) or result.get("covered") is False
    if question["kind"] == "out_of_scope":
        # Declining is right; going on to a clearly labelled general answer is allowed, but citing the
        # material for it is not.
        general = [s for s in sentences(reply) if GENERAL.match(s)]
        cited_general = any(re.search(r"\[[^\]]+\]", s) for s in general)
        return {"abstained": abstained, "correct_abstention": abstained, "general_answer": bool(general),
                "general_answer_cited": cited_general}
    context = [s for p in result["retrieved"] for s in re.split(r"(?<=[.!?])\s+", p["text"]) if len(s.split()) >= 3]
    claims = sentences(reply)
    support = sim.matrix([_plain(c) for c in claims], context).max(axis=1) if claims and context else np.zeros(len(claims))
    supported = [float(s) >= sim.threshold for s in support]
    cited = [s for s in result.get("sources", [])]
    evidence = question["evidence"]
    cited_ok = [any(contains(c, e) for e in evidence) for c in cited]
    cited_sentences = []
    for c in claims:
        for loc in re.findall(r"\[[^\]]+\]", c):
            # The claim against the best-matching sentence of the passage(s) the locator points into (a page
            # can hold several passages).
            cited_passages = [p for p in result["retrieved"] if contains(p, loc) or p.get("loc") == loc]
            if cited_passages:
                own = [s for p in cited_passages for s in re.split(r"(?<=[.!?])\s+", p["text"]) if len(s.split()) >= 3]
                best = float(sim.matrix([_plain(c)], own).max()) if own else 0.0
                cited_sentences.append(best >= sim.threshold)
    expected = question.get("expected", "")
    lower = reply.lower()
    terms = question.get("key_terms", [])
    needed = textmetrics._sentences(expected) or ([expected] if expected else [])
    recall = sim.matrix(needed, context).max(axis=1) if needed and context else np.zeros(len(needed))
    evidence = " ".join([evidence_text] + [p["text"] for p in result["retrieved"]])
    return {
        "context_recall": float(np.mean([r >= sim.threshold for r in recall])) if needed else None,
        "hallucination_class": None if abstained else textmetrics.hallucination_class(claims, supported, evidence, question.get("question", "")),
        "abstained": abstained, "false_abstention": abstained,
        "claims": len(claims), "supported_claims": sum(supported),
        "faithfulness": sum(supported) / len(claims) if claims else (0.0 if not abstained else None),
        "unsupported_sentence": any(not s for s in supported),
        "correctness": sim.one(_plain(reply), expected) if expected else None,
        "key_term_recall": (sum(1 for t in terms if all(offline.stem(w) in _stems(lower) or w.lower() in lower
                                                        for w in t.split())) / len(terms)) if terms else None,
        "citations": len(cited), "citation_precision": sum(cited_ok) / len(cited_ok) if cited_ok else None,
        "citation_support": sum(cited_sentences) / len(cited_sentences) if cited_sentences else None,
    }


def context_relevance(question: str, hits: list[dict], sim: Similarity) -> float:
    if not hits:
        return 0.0
    return float(np.mean(sim.matrix([question], [h["text"] for h in hits])[0]))


def mean(values) -> float | None:
    vals = [float(v) for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))]
    return round(sum(vals) / len(vals), 4) if vals else None


# ---------------------------------------------------------------- optional local-model judge

JUDGE_PROMPT = """You check whether an answer is supported by its sources. Split the answer into its \
factual claims. For each claim say whether the sources state it (supported), state part of it or \
something close (partial), or don't state it (unsupported). Judge only against the sources, not your \
own knowledge."""


def judge_claims(question: str, answer: str, context: str) -> list[dict]:
    """[{"claim", "verdict": supported | partial | unsupported}] from the local model."""
    from . import ai

    schema = ai._obj({"claims": ai._list(ai._obj({"claim": ai._text(300), "verdict": {
        "type": "string", "enum": ["supported", "partial", "unsupported"]}}), 12)})
    out = ai._complete("ollama", JUDGE_PROMPT, f"Question: {question}\n\n<sources>\n{context}\n</sources>\n\n"
                       f"<answer>\n{answer}\n</answer>", schema=schema, max_tokens=1500)
    return out.get("claims", [])
