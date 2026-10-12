"""Fetch the openly licensed source passages the fine-tuning dataset is built on.

    .venv\\Scripts\\python -m tools.finetune.fetch_sources

Downloads the plain text of a fixed list of Wikipedia articles (CC BY-SA 4.0) at
a recorded revision, splits each into passages of roughly 120-220 words along
its section structure, and writes:

    finetune/dataset/sources.jsonl   one passage per line: id, article, section,
                                  text, revid, url
    finetune/dataset/SOURCES.md      the attribution CC BY-SA requires

Rerunning fetches the CURRENT revisions, which may differ; the committed
sources.jsonl is the record of what the dataset was actually built from. The
questions written against these passages (qa_authored.jsonl) cite passage ids,
so they stay valid only against this file.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]
# finetune/dataset, not finetune/data: the repository ignores every data/ folder, so that the
# app's live database can never be committed - and a training set is not live data.
OUT = ROOT / "finetune" / "dataset"
API = "https://en.wikipedia.org/w/api.php"
UA = "CognitiveCompanion-dataset/1.0 (MSc IT project; contact via repository)"

# Lecture-like subjects across the sciences, computing and the social sciences,
# so the model learns to stay inside the material whatever the subject.
ARTICLES = [
    "Photosynthesis", "Cellular respiration", "DNA replication", "Natural selection", "Mitosis",
    "Newton's laws of motion", "Laws of thermodynamics", "Electric current", "Plate tectonics", "Water cycle",
    "Supply and demand", "Inflation", "Opportunity cost", "Comparative advantage",
    "Machine learning", "Gradient descent", "Overfitting", "Database normalization", "Domain Name System",
    "Transmission Control Protocol", "Public-key cryptography", "Cryptographic hash function", "Big O notation",
    "Binary search", "Virtual memory", "Cognitive load", "Spaced repetition", "Bloom's taxonomy",
    "Working memory", "Scientific method",
]
SKIP_SECTIONS = {"see also", "references", "external links", "further reading", "notes", "bibliography",
                 "sources", "citations", "footnotes"}
PASSAGES_PER_ARTICLE = 6
MIN_WORDS, MAX_WORDS = 110, 230


def fetch(title: str) -> tuple[str, int]:
    params = {"action": "query", "prop": "extracts|revisions", "explaintext": 1, "exsectionformat": "wiki",
              "rvprop": "ids", "titles": title, "format": "json", "redirects": 1}
    req = urllib.request.Request(f"{API}?{urllib.parse.urlencode(params)}", headers={"User-Agent": UA})
    # Wikipedia answers bursts with 429 Too Many Requests. Wait as long as it asks (Retry-After), or back
    # off, and try again - a dataset build that dies on the eighth article helps nobody.
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                page = next(iter(json.load(r)["query"]["pages"].values()))
            return page["extract"], page["revisions"][0]["revid"]
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 5:
                raise
            wait = float(e.headers.get("Retry-After") or 0) or 5 * 2 ** attempt
            print(f"    rate-limited; waiting {wait:.0f}s", flush=True)
            time.sleep(wait)
    raise RuntimeError("unreachable")


def passages(title: str, text: str) -> list[dict]:
    """Split along '== Section ==' headings, then pack paragraphs into passages."""
    out, section = [], "Introduction"
    parts = re.split(r"\n(=+)\s*(.*?)\s*=+\n", "\n" + text)
    chunks = [("Introduction", parts[0])]
    for i in range(1, len(parts) - 2, 3):
        chunks.append((parts[i + 1], parts[i + 2]))
    for section, body in chunks:
        if section.strip().lower() in SKIP_SECTIONS:
            continue
        paras = [p.strip() for p in body.split("\n") if len(p.split()) >= 25]
        buf: list[str] = []
        for p in paras:
            words = sum(len(x.split()) for x in buf) + len(p.split())
            if buf and words > MAX_WORDS:
                joined = " ".join(buf)
                if len(joined.split()) >= MIN_WORDS:
                    out.append({"section": section, "text": joined})
                buf = []
            buf.append(p)
        joined = " ".join(buf)
        if len(joined.split()) >= MIN_WORDS:
            out.append({"section": section, "text": " ".join(joined.split()[:MAX_WORDS + 40])})
    return out


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows, attributions = [], []
    for title in ARTICLES:
        text, revid = fetch(title)
        url = f"https://en.wikipedia.org/w/index.php?title={urllib.parse.quote(title.replace(' ', '_'))}&oldid={revid}"
        ps = passages(title, text)[:PASSAGES_PER_ARTICLE]
        for i, p in enumerate(ps, 1):
            rows.append({"id": f"{slug(title)}-{i}", "article": title, "section": p["section"],
                         "text": p["text"], "revid": revid, "url": url})
        attributions.append((title, revid, url, len(ps)))
        print(f"  {title:32s} rev {revid}  {len(ps)} passages", flush=True)
        time.sleep(2.0)          # be polite to the API
    with open(OUT / "sources.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    lines = ["# Sources", "",
             "The passages in `sources.jsonl` are excerpts of the Wikipedia articles below, at the revisions listed,",
             "used under the **Creative Commons Attribution-ShareAlike 4.0** licence",
             "(https://creativecommons.org/licenses/by-sa/4.0/). They were split into passages and are otherwise",
             "unchanged. The datasets built from them (`companion_*.jsonl`) are shared under the same licence.", "",
             "| Article | Revision | Passages |", "|---|---|---|"]
    lines += [f"| [{t}]({u}) | {rv} | {n} |" for t, rv, u, n in attributions]
    (OUT / "SOURCES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(rows)} passages from {len(ARTICLES)} articles -> {OUT / 'sources.jsonl'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
