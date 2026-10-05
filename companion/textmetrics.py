"""Text-generation metrics (brief §14): ROUGE, a BERTScore-style semantic score, and the brief's
four hallucination classes.

    rouge(candidate, reference)      ROUGE-1, ROUGE-2 (n-gram overlap) and ROUGE-L (longest common
                                     subsequence), each as precision / recall / F1, as Lin (2004)
                                     defines them, over lower-cased word tokens with light stemming
    embed_score(candidate, ref, sim) BERTScore's greedy matching (Zhang et al., 2020), applied to
                                     sentences embedded by the local embedding model instead of tokens
                                     embedded by BERT: precision = mean over candidate sentences of the
                                     best cosine to a reference sentence, recall the other way, F1 their
                                     harmonic mean. (BERTScore itself needs a BERT model from Hugging
                                     Face, which this network blocks; this keeps the method and the
                                     local-only rule.)
    hallucination_class(...)         Supported / Partially Supported / Unsupported / Hallucinated

The classes, for one answer, from its claims (sentences) and the evidence:
    Supported            every claim is supported by the source evidence
    Partially Supported  some claims are supported, some aren't
    Unsupported          no claim is supported, but none asserts new specifics either (paraphrase,
                         elaboration or an illustration rather than an invented fact)
    Hallucinated         an unsupported claim asserts a specific the evidence doesn't contain: a number,
                         or a named term (a proper noun or an acronym) found neither in the evidence nor
                         in the question. This is the most serious class and takes precedence.

Ordinary vocabulary doesn't make a claim hallucinated: a tutor that explains a supported fact in its
own words ("essentially, it measures how well…") is elaborating, which the faithfulness score already
counts against it. The first version counted any two new content words, and on the real model's
answers it called every elaboration a hallucination; checked by hand, none invented a fact.
"""
import re

from . import offline

_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
STOP = set("""a an the and or but if then so of to in on at by for with from as is are was were be been being this that
these those it its into than which who whom what when where why how not no can could would should may might will shall do
does did done has have had having we you they he she i our your their his her them us also such there here very more most
some any each other all just only about over under between through during before after up down out off again further once
same both few own too s t don isn aren wasn weren hasn haven hadn doesn didn won wouldn shouldn couldn mustn""".split())


def tokens(text: str) -> list[str]:
    return [offline.stem(w) for w in _WORD.findall((text or "").lower())]


def _ngrams(words: list[str], n: int) -> dict[tuple, int]:
    out: dict[tuple, int] = {}
    for i in range(len(words) - n + 1):
        g = tuple(words[i:i + n])
        out[g] = out.get(g, 0) + 1
    return out


def _prf(overlap: float, cand: int, ref: int) -> dict:
    p = overlap / cand if cand else 0.0
    r = overlap / ref if ref else 0.0
    return {"p": round(p, 4), "r": round(r, 4), "f": round(2 * p * r / (p + r), 4) if p + r else 0.0}


def rouge_n(candidate: str, reference: str, n: int) -> dict:
    c, r = _ngrams(tokens(candidate), n), _ngrams(tokens(reference), n)
    overlap = sum(min(k, r.get(g, 0)) for g, k in c.items())
    return _prf(overlap, sum(c.values()), sum(r.values()))


def _lcs(a: list[str], b: list[str]) -> int:
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b, 1):
            cur.append(prev[j - 1] + 1 if x == y else max(prev[j], cur[j - 1]))
        prev = cur
    return prev[-1]


def rouge_l(candidate: str, reference: str) -> dict:
    c, r = tokens(candidate), tokens(reference)
    return _prf(_lcs(c, r), len(c), len(r))


def rouge(candidate: str, reference: str) -> dict:
    return {"rouge1": rouge_n(candidate, reference, 1), "rouge2": rouge_n(candidate, reference, 2),
            "rougeL": rouge_l(candidate, reference)}


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if len(s.split()) >= 3]


def embed_score(candidate: str, reference: str, sim) -> dict:
    """BERTScore-style greedy matching over sentences. sim: evaluation.Similarity."""
    c, r = _sentences(candidate), _sentences(reference)
    if not c or not r:
        return {"p": 0.0, "r": 0.0, "f": 0.0}
    m = sim.matrix(c, r)
    p, rec = float(m.max(axis=1).mean()), float(m.max(axis=0).mean())
    return {"p": round(p, 4), "r": round(rec, 4), "f": round(2 * p * rec / (p + rec), 4) if p + rec else 0.0}


def lead_baseline(text: str, n: int = 3) -> str:
    """The classic summarisation baseline: the first n sentences of the source."""
    return " ".join(_sentences(text)[:n])


# ---------------------------------------------------------------- hallucination classes

CLASSES = ["Supported", "Partially Supported", "Unsupported", "Hallucinated"]


_LOCATOR = re.compile(r"\[[^\]]+\]|\(?\b\d{1,2}:\d{2}(?::\d{2})?(?:\s*[–-]\s*\d{1,2}:\d{2}(?::\d{2})?)?\)?")
_NUMBER = re.compile(r"\b\d+(?:[.,]\d+)?\b")
_NAMED = re.compile(r"\b(?:[A-Z]{2,}[A-Za-z0-9-]*|[A-Z][a-z]+(?:[A-Z][a-z]+)+|[A-Z][a-z]{2,})\b")
_SENTENCE_START = re.compile(r"(?:^|[.!?:;]\s+|[\"“(]\s*)$")


def novel_specifics(claim: str, evidence: str, question: str = "") -> list[str]:
    """Specifics a claim asserts that neither the evidence nor the question contains: numbers, and
    named terms (acronyms, CamelCase names, capitalised words that don't start a sentence).
    Timestamps and page locators are not specifics."""
    text = _LOCATOR.sub(" ", claim).strip()
    known = set(re.findall(r"[a-z0-9]+(?:[.,]\d+)?", (evidence + " " + question).lower()))
    found = {n for n in _NUMBER.findall(text) if n not in known}
    for m in _NAMED.finditer(text):
        word = m.group(0)
        acronym = word[:2].isupper()
        if (not acronym and _SENTENCE_START.search(text[:m.start()])) or word.lower() in STOP:
            continue
        if not all(part in known for part in re.findall(r"[a-z0-9]+", word.lower())):
            found.add(word)
    return sorted(found)


def hallucination_class(claims: list[str], supported: list[bool], evidence: str, question: str = "") -> str | None:
    """The brief's class for one answer; None when it has no claims (it declined)."""
    if not claims:
        return None
    for claim, ok in zip(claims, supported):
        if not ok:
            if novel_specifics(claim, evidence, question):
                return "Hallucinated"
    n = sum(supported)
    return "Supported" if n == len(claims) else "Partially Supported" if n else "Unsupported"
