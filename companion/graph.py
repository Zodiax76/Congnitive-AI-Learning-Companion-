"""Knowledge graph (brief §9): typed concepts and typed relationships, per lesson and across a library.

Nodes (kinds):  concept · term · topic · person · technology
Edges (types):  related to · depends on · part of · example of · prerequisite of · contrasts with

    build(analysis, segments) -> {"nodes", "edges"}       one lesson's graph
    merge(graphs) -> {"nodes", "edges"}                    a learner's whole library, nodes merged by name
    neighbours(graph, term, hops=1) -> [terms]             for graph-aided retrieval
    expand_query(question, graph) -> (expanded, matched)   a question plus its concepts' neighbours

Edges come from three places, in order of trust:
1. the language model's relations (constrained to the six types), when it ran;
2. the material's own wording: "X such as Y" (Y example of X), "X consists of / includes Y" (Y part of X),
   "unlike X, Y" / "X whereas Y" / "the opposite of X" (contrasts with), "X depends on / requires Y";
3. the definitions: when B's definition uses A and A is introduced first, A is a prerequisite of B;
   two terms discussed in the same sentence are related.
"""
import re
from collections import Counter

from . import offline

EDGE_TYPES = ["related to", "depends on", "part of", "example of", "prerequisite of", "contrasts with"]
NODE_KINDS = ["concept", "term", "topic", "person", "technology"]
# Phase 1–5 relation names, mapped onto the brief's six (the verb is kept as the edge's label).
# "involves" (B's definition mentions A) is too weak to claim a dependency; it stays "related to".
LEGACY = {"is a": "example of", "part of": "part of", "causes": "related to", "involves": "related to",
          "example of": "example of", "contrasts with": "contrasts with", "related to": "related to"}
_TECH_WORDS = re.compile(r"\b(protocol|algorithm|framework|library|language|database|api|network|server|model|engine)s?\b", re.I)
_PERSON = re.compile(r"^(?i:dr\.?|prof\.?|professor|sir|mr\.?|ms\.?|mrs\.?)\s+\w+|^[A-Z][a-z]+(?:\s+[A-Z]\.?)?\s+[A-Z][a-z]+$")


def kind_of(term: str, concepts: set[str], topics: set[str], text: str = "") -> str:
    """concept (a key concept), topic (a chapter), person, technology (an acronym or named system), or term."""
    t = term.strip()
    if t.lower() in topics:
        return "topic"
    if _PERSON.match(t) or re.search(r"\b" + re.escape(t) + r"'s (?:law|theorem|algorithm|rule|principle)", text):
        return "person"
    if re.fullmatch(r"[A-Z][A-Z0-9-]{1,9}s?", t) or re.fullmatch(r"[A-Z][a-z]+[A-Z]\w+", t):
        return "technology"
    if t.lower() in concepts:
        return "concept"
    if _TECH_WORDS.search(t) and any(w[0].isupper() for w in t.split()):
        return "technology"
    return "term"


def _pattern(term: str) -> str:
    return offline._term_pattern(term).pattern


def text_relations(nodes: list[str], units: list[dict]) -> list[dict]:
    """Typed edges stated by the material's own wording."""
    out = []
    for u in units:
        text = u["text"]
        present = [n for n in nodes if offline._term_pattern(n).search(text)]
        if len(present) < 2:
            continue
        for a in present:
            for b in present:
                if a == b or a.lower() in b.lower() or b.lower() in a.lower():
                    continue
                pa, pb = _pattern(a), _pattern(b)
                rel = None
                if re.search(pa + r"[^.]{0,40}\b(?:such as|like|e\.g\.|for example|including)\b[^.]{0,30}" + pb, text, re.I):
                    rel = (b, "example of", a)
                elif re.search(pa + r"[^.]{0,30}\b(?:consists? of|is made up of|includes?|contains?|comprises?)\b[^.]{0,30}" + pb, text, re.I):
                    rel = (b, "part of", a)
                elif re.search(r"\b(?:unlike|whereas|in contrast to|as opposed to|the opposite of|versus|vs\.?)\b[^.]{0,40}" + pa, text, re.I) \
                        or re.search(pa + r"[^.]{0,40}\b(?:whereas|while|but|unlike|versus|vs\.?)\b[^.]{0,40}" + pb, text, re.I) \
                        and re.search(r"\b(?:opposite|whereas|unlike|versus|contrast|instead)\b", text, re.I):
                    rel = (a, "contrasts with", b)
                elif re.search(pa + r"[^.]{0,30}\b(?:depends? on|requires?|relies on|needs?|is built on)\b[^.]{0,30}" + pb, text, re.I):
                    rel = (a, "depends on", b)
                if rel:
                    out.append({"source": rel[0], "target": rel[2], "relation": rel[1], "loc": u["loc"], "origin": "text"})
    return out


def prerequisites(defs: list[dict], first_seen: dict[str, int]) -> list[dict]:
    """A is a prerequisite of B when B's definition uses A and the material introduces A first."""
    out = []
    for b in defs:
        for a in defs:
            if a is b or a["term"].lower() in b["term"].lower() or b["term"].lower() in a["term"].lower():
                continue
            if offline._term_pattern(a["term"]).search(b["definition"]) and \
                    first_seen.get(a["term"].lower(), 1e9) < first_seen.get(b["term"].lower(), 1e9):
                out.append({"source": a["term"], "target": b["term"], "relation": "prerequisite of", "loc": b.get("loc", ""),
                            "origin": "definition"})
    return out


def build(analysis: dict, segments: list[dict], engine: str = "ollama") -> dict:
    units = offline.build_units(segments)
    concepts = {c["term"].lower() for c in analysis.get("concepts", [])}
    defs = {g["term"].lower(): g for g in analysis.get("glossary", []) + analysis.get("concepts", [])}
    terms = list({d["term"].lower(): d["term"] for d in defs.values()}.values())
    topics = [s["title"] for s in analysis.get("sections", []) if s.get("title")]
    text = " ".join(u["text"] for u in units)
    first_seen = {}
    for i, u in enumerate(units):
        for t in terms:
            if t.lower() not in first_seen and offline._term_pattern(t).search(u["text"]):
                first_seen[t.lower()] = i
    importance = {c["term"].lower(): c.get("importance", 3) for c in analysis.get("concepts", [])}
    chapter = {c["term"].lower(): c.get("chapter_id") for c in analysis.get("concepts", []) + analysis.get("glossary", [])}
    nodes = [{"id": t.lower(), "label": t, "kind": kind_of(t, concepts, {x.lower() for x in topics}, text),
              "definition": defs[t.lower()]["definition"], "loc": defs[t.lower()].get("loc", ""),
              "importance": importance.get(t.lower(), 2), "chapter_id": chapter.get(t.lower())} for t in terms]
    for s in analysis.get("sections", []):
        if s.get("title"):
            # Lessons analysed before chapters had ids (brief section 5) have none: the title stands in.
            nodes.append({"id": f"topic:{s.get('id') or s['title']}".lower(), "label": s["title"], "kind": "topic",
                          "definition": s.get("summary", ""), "loc": s.get("loc", ""), "importance": 4, "chapter_id": s.get("id")})

    edges: dict[tuple, dict] = {}

    def add(e, weight):
        a, b = e["source"].lower(), e["target"].lower()
        if a == b:
            return
        pair = tuple(sorted((a, b)))
        old = next((k for k in ((a, b), (b, a), pair) if k in edges), None)
        if old is not None:
            if edges[old]["relation"] != "related to" or e["relation"] == "related to":
                return                      # the first typed edge between two terms stands
            del edges[old]                  # a typed edge replaces a plain "related to"
        key = pair if e["relation"] == "related to" else (a, b)
        edges[key] = {"source": a, "target": b, "relation": e["relation"], "label": e.get("label", e["relation"]),
                      "loc": e.get("loc", ""), "origin": e.get("origin", "model"), "weight": weight}

    for r in analysis.get("relations", []):          # the engine's own edges (model or extractive)
        rel = r["relation"] if r["relation"] in EDGE_TYPES else LEGACY.get(r["relation"], "related to")
        add({**r, "relation": rel, "label": r["relation"], "origin": "model" if engine == "ollama" else "extractive"},
            3 if engine == "ollama" else 2)
    for r in text_relations(terms, units):
        add(r, 3)
    for r in prerequisites(list(defs.values()), first_seen):
        add(r, 2)
    for t in terms:                                  # every concept belongs to its chapter's topic
        cid = chapter.get(t.lower())
        if cid and t.lower() in concepts:
            add({"source": t, "target": f"topic:{cid}", "relation": "part of", "origin": "chapter"}, 1)
    together = Counter()
    for u in units:
        present = [t for t in terms if offline._term_pattern(t).search(u["text"])]
        for i, a in enumerate(present):
            for b in present[i + 1:]:
                if a.lower() not in b.lower() and b.lower() not in a.lower():
                    together[tuple(sorted((a.lower(), b.lower())))] += 1
    for (a, b), n in together.most_common(40):
        add({"source": a, "target": b, "relation": "related to", "origin": "co-occurrence"}, n)
    used = {e["source"] for e in edges.values()} | {e["target"] for e in edges.values()}
    return {"nodes": [n for n in nodes if n["id"] in used or n["kind"] != "topic"],
            "edges": sorted(edges.values(), key=lambda e: (EDGE_TYPES.index(e["relation"]), -e["weight"]))}


def merge(graphs: list[tuple[dict, dict]]) -> dict:
    """[(lesson {"id", "title"}, graph)] → one graph, nodes with the same name merged across lessons."""
    nodes, edges = {}, {}
    for lesson, g in graphs:
        for n in g["nodes"]:
            key = n["id"] if not n["id"].startswith("topic:") else f"topic:{lesson['id']}:{n['label'].lower()}"
            node = nodes.setdefault(key, {**n, "id": key, "lessons": []})
            node["lessons"].append({"id": lesson["id"], "title": lesson["title"]})
            node["importance"] = max(node.get("importance", 0), n.get("importance", 0))
        for e in g["edges"]:
            src = e["source"] if not e["source"].startswith("topic:") else f"topic:{lesson['id']}:" + next(
                (n["label"].lower() for n in g["nodes"] if n["id"] == e["source"]), e["source"])
            tgt = e["target"] if not e["target"].startswith("topic:") else f"topic:{lesson['id']}:" + next(
                (n["label"].lower() for n in g["nodes"] if n["id"] == e["target"]), e["target"])
            key = (src, tgt, e["relation"])
            if key in edges:
                edges[key]["weight"] += e["weight"]
                edges[key]["lessons"].append(lesson["id"])
            else:
                edges[key] = {**e, "source": src, "target": tgt, "lessons": [lesson["id"]]}
    shared = [n for n in nodes.values() if len(n["lessons"]) > 1]
    return {"nodes": list(nodes.values()), "edges": list(edges.values()), "shared_concepts": len(shared)}


def neighbours(graph: dict, term: str, hops: int = 1, limit: int = 6) -> list[str]:
    """Terms connected to a term, strongest edges first (topics excluded)."""
    key = term.lower()
    labels = {n["id"]: n["label"] for n in graph["nodes"]}
    frontier, seen = {key}, {key}
    found: list[tuple[float, str]] = []
    for _ in range(hops):
        nxt = set()
        for e in graph["edges"]:
            for a, b in ((e["source"], e["target"]), (e["target"], e["source"])):
                if a in frontier and b not in seen and not b.startswith("topic:"):
                    found.append((e["weight"] + (2 if e["relation"] != "related to" else 0), labels.get(b, b)))
                    nxt.add(b)
                    seen.add(b)
        frontier = nxt
    return [t for _, t in sorted(found, key=lambda x: -x[0])][:limit]


def expand_query(question: str, graph: dict, per_term: int = 2) -> tuple[str, list[str]]:
    """The question plus the strongest neighbours of the concepts it names, for graph-aided retrieval."""
    named = [n["label"] for n in graph["nodes"] if n["kind"] != "topic" and offline._term_pattern(n["label"]).search(question)]
    named = [t for t in named if not any(t != o and t.lower() in o.lower() for o in named)]   # "model" inside "model training"
    extra = []
    for t in named:
        extra += [x for x in neighbours(graph, t, limit=per_term) if x not in extra and x not in named]
    return (f"{question} {' '.join(extra)}" if extra else question), named


# ---------------------------------------------------------------- the tree view

TREE_LINKS = ["part of", "example of", "depends on", "prerequisite of", "related to"]   # strongest first


def _time(loc: str) -> float:
    """[12:34] or [p. 4] → a number to sort by (pages after times); no locator sorts last."""
    import re as _re
    m = _re.search(r"(\d+):(\d+)(?::(\d+))?", loc or "")
    if m:
        a, b, c = int(m.group(1)), int(m.group(2)), m.group(3)
        return a * 3600 + b * 60 + int(c) if c else a * 60 + b
    m = _re.search(r"p\.?\s*(\d+)", loc or "")
    return 1e6 + int(m.group(1)) if m else 1e9


def tree(graph: dict, lesson: dict) -> dict:
    """One lesson's graph as a tree: lesson → topics (its chapters) → key concepts → terms.

    Each idea appears once. A concept hangs under its topic (a "part of" edge, or its chapter). A term
    hangs under the concept it is most strongly linked to (part of, example of, depends on,
    prerequisite of, related to), else under its topic. Ideas linked to nothing go under "Other ideas".
    Every edge that isn't a branch of the tree is kept in "links", so the view can draw it across."""
    nodes = {n["id"]: n for n in graph.get("nodes", [])}
    topics = sorted((n for n in nodes.values() if n.get("kind") == "topic"), key=lambda n: _time(n.get("loc", "")))
    by_chapter = {t.get("chapter_id"): t["id"] for t in topics if t.get("chapter_id")}
    parent: dict[str, str] = {}
    used: set[tuple] = set()

    def rank(e):
        return TREE_LINKS.index(e["relation"]) if e["relation"] in TREE_LINKS else len(TREE_LINKS)

    edges = sorted(graph.get("edges", []), key=lambda e: (rank(e), -e.get("weight", 1)))
    # 1. concepts (and anything a "part of" edge places) under topics
    for e in edges:
        a, b = e["source"], e["target"]
        if e["relation"] == "part of" and b in nodes and nodes[b].get("kind") == "topic" and a in nodes and a not in parent \
                and nodes[a].get("kind") != "topic" and nodes[a].get("kind") != "term":
            parent[a] = b
            used.add((a, b, e["relation"]))
    for n in nodes.values():
        if n.get("kind") not in ("topic", "term") and n["id"] not in parent and by_chapter.get(n.get("chapter_id")):
            parent[n["id"]] = by_chapter[n["chapter_id"]]
    # 2. terms under the concept they're most strongly linked to
    concepts = {i for i, n in nodes.items() if n.get("kind") not in ("topic", "term")}
    for e in edges:
        if e["relation"] not in TREE_LINKS:
            continue
        for child, head in ((e["source"], e["target"]), (e["target"], e["source"])):
            loose = e["relation"] == "related to"   # a loose link only places a term within its own chapter
            if child in nodes and nodes[child].get("kind") == "term" and child not in parent and head in concepts \
                    and not (loose and nodes[child].get("chapter_id") != nodes[head].get("chapter_id")):
                parent[child] = head
                used.add((e["source"], e["target"], e["relation"]))
                break
    # 3. the rest under their topic, or "Other ideas"
    for n in nodes.values():
        if n.get("kind") != "topic" and n["id"] not in parent:
            parent[n["id"]] = by_chapter.get(n.get("chapter_id")) or "other"

    def node(n):
        return {"id": n["id"], "label": n.get("label", n["id"]), "kind": n.get("kind", "term"),
                "definition": n.get("definition", ""), "loc": n.get("loc", ""), "importance": n.get("importance", 1),
                "lessons": n.get("lessons", [{"id": lesson["id"], "title": lesson["title"]}]), "children": []}

    built = {i: node(n) for i, n in nodes.items()}
    root = {"id": f"lesson:{lesson['id']}", "label": lesson["title"], "kind": "lesson", "lesson_id": lesson["id"],
            "definition": "", "loc": "", "children": [built[t["id"]] for t in topics]}
    other = {"id": f"other:{lesson['id']}", "label": "Other ideas", "kind": "group", "definition": "", "loc": "", "children": []}
    for child, head in parent.items():
        (built[head]["children"] if head in built else other["children"]).append(built[child])
    if other["children"]:
        root["children"].append(other)

    def order(n):
        n["children"].sort(key=lambda c: (c["kind"] == "group", {"topic": 0, "concept": 1, "term": 3}.get(c["kind"], 2),
                                          _time(c.get("loc", "")), c["label"].lower()))
        for c in n["children"]:
            order(c)
        n["size"] = 1 + sum(c["size"] for c in n["children"])
    order(root)
    links = [{"source": e["source"], "target": e["target"], "relation": e["relation"]}
             for e in graph.get("edges", []) if (e["source"], e["target"], e["relation"]) not in used
             and not (e["relation"] == "part of" and parent.get(e["source"]) == e["target"])
             and e["source"] in nodes and e["target"] in nodes]
    return {"lesson_id": lesson["id"], "title": lesson["title"], "root": root, "links": links,
            "topics": len(topics), "ideas": len(nodes) - len(topics)}
