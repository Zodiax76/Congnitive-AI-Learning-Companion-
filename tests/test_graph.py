"""Brief §9: knowledge graph — typed nodes and edges, library graph, graph-aided retrieval."""
from companion import chunking, graph, offline
from companion import graph as graph_module
from services.learning.pipeline import sample_segments


def test_node_kinds():
    concepts, topics = {"routing"}, {"transport layer"}
    assert graph.kind_of("TCP", concepts, topics) == "technology"
    assert graph.kind_of("OSPF", concepts, topics) == "technology"
    assert graph.kind_of("Alan Turing", concepts, topics) == "person"
    assert graph.kind_of("Dr. Rao", concepts, topics) == "person"
    assert graph.kind_of("Dijkstra", concepts, topics, "We use Dijkstra's algorithm here.") == "person"
    assert graph.kind_of("routing", concepts, topics) == "concept"
    assert graph.kind_of("transport layer", concepts, topics) == "topic"
    assert graph.kind_of("checksum", concepts, topics) == "term"


def units(*sentences):
    return offline.build_units([{"text": s, "start": float(i), "page": None} for i, s in enumerate(sentences)])


def test_edges_stated_by_the_material():
    nodes = ["transport protocol", "TCP", "UDP", "packet", "header", "routing", "forwarding table"]
    found = {(e["source"], e["relation"], e["target"]) for e in graph.text_relations(nodes, units(
        "A transport protocol such as TCP provides reliable delivery.",
        "A packet consists of a header and a payload.",
        "Unlike TCP, UDP offers no delivery guarantee whereas TCP does.",
        "Routing depends on an up-to-date forwarding table."))}
    assert ("TCP", "example of", "transport protocol") in found
    assert ("header", "part of", "packet") in found
    assert any(r == "contrasts with" and {a, b} == {"TCP", "UDP"} for a, r, b in found)
    assert ("routing", "depends on", "forwarding table") in found


def test_prerequisites_follow_definitions_and_order():
    defs = [{"term": "loss function", "definition": "How far predictions are from the labels."},
            {"term": "gradient descent", "definition": "Adjusts the parameters to reduce the loss function."}]
    edges = graph.prerequisites(defs, {"loss function": 2, "gradient descent": 5})
    assert [(e["source"], e["relation"], e["target"]) for e in edges] == [("loss function", "prerequisite of", "gradient descent")]
    assert graph.prerequisites(defs, {"loss function": 9, "gradient descent": 5}) == []    # defined later: not a prerequisite


def lesson_graph():
    title, segs = sample_segments()
    pack = offline.study_pack(title, segs, chunking.analyse(segs, "sample")[1])
    return graph.build(pack["analysis"], segs, engine="offline"), pack


def test_lesson_graph_uses_the_briefs_types():
    g, pack = lesson_graph()
    assert {e["relation"] for e in g["edges"]} <= set(graph.EDGE_TYPES)
    assert {n["kind"] for n in g["nodes"]} <= set(graph.NODE_KINDS) and {"concept", "term", "topic"} <= {n["kind"] for n in g["nodes"]}
    edges = {(e["source"], e["relation"], e["target"]) for e in g["edges"]}
    assert ("loss function", "prerequisite of", "regularisation") in edges            # regularisation is defined via the loss
    assert ("overfitting", "part of", f"topic:{pack['analysis']['sections'][1]['id']}") in edges
    assert all(e["origin"] in ("extractive", "text", "definition", "chapter", "co-occurrence") for e in g["edges"])
    assert not any(e["relation"] == "depends on" and e["source"] == "clustering" for e in g["edges"])   # "involves" is weak


def test_library_graph_merges_shared_concepts():
    g, _ = lesson_graph()
    merged = graph.merge([({"id": 1, "title": "Lecture A"}, g), ({"id": 2, "title": "Lecture B"}, g)])
    overfit = next(n for n in merged["nodes"] if n["id"] == "overfitting")
    assert [l["id"] for l in overfit["lessons"]] == [1, 2] and merged["shared_concepts"] >= 10
    topics = [n for n in merged["nodes"] if n["kind"] == "topic"]
    assert len(topics) == 2 * len([n for n in g["nodes"] if n["kind"] == "topic"])     # topics stay per lesson
    e = next(e for e in merged["edges"] if e["relation"] == "prerequisite of")
    assert e["lessons"] == [1, 2]


def test_query_expansion_adds_neighbours():
    g, _ = lesson_graph()
    expanded, named = graph.expand_query("Why is overfitting a problem?", g)
    assert named == ["overfitting"] and expanded.startswith("Why is overfitting a problem? ") and len(expanded.split()) > 5
    assert graph.expand_query("How do I bake bread?", g) == ("How do I bake bread?", [])


# ---------------------------------------------------------------- through the platform

def test_every_kit_stores_its_typed_graph(new_user):
    from conftest import ready_sample

    lesson = ready_sample(new_user())
    g = lesson["analysis"]["graph"]
    assert g["nodes"] and g["edges"] and {e["relation"] for e in g["edges"]} <= set(graph.EDGE_TYPES)


def test_library_graph_joins_lessons(new_user):
    from conftest import ready_sample

    client = new_user()
    a, b = ready_sample(client), ready_sample(client)
    g = client.get("/api/graph").json()
    assert {l["id"] for l in g["lessons"]} == {a["id"], b["id"]} and g["shared_concepts"] >= 10
    overfit = next(n for n in g["nodes"] if n["id"] == "overfitting")
    assert {l["id"] for l in overfit["lessons"]} == {a["id"], b["id"]}
    assert g["edge_types"] == graph.EDGE_TYPES


def test_chat_lists_related_concepts_and_expansion_is_opt_in(new_user, monkeypatch):
    from conftest import ready_sample
    from services.rag import app as rag_app

    client = new_user()
    lesson = ready_sample(client)
    seen = []
    real = rag_app.retrieval.rank
    monkeypatch.setattr(rag_app.retrieval, "rank", lambda *a, **kw: (seen.append(kw.get("lexical_query")), real(*a, **kw))[1])
    r = client.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "Why is overfitting a problem?"}).json()
    assert r["related"] and "overfitting" not in r["related"] and r["graph_terms"] == [] and seen == [None]
    monkeypatch.setenv("COMPANION_GRAPH_RETRIEVAL", "1")
    r = client.post(f"/api/lessons/{lesson['id']}/chat", json={"message": "Why is overfitting a problem?"}).json()
    assert r["graph_terms"] and seen[-1].startswith("Why is overfitting a problem? ")
    assert client.get(f"/api/lessons/{lesson['id']}/chat").json()[-1]["related"] == r["related"]


# ---------------------------------------------------------------- the tree view (knowledge map)

def _walk(n, depth=0, out=None):
    out = [] if out is None else out
    out.append((depth, n))
    for c in n["children"]:
        _walk(c, depth + 1, out)
    return out


def test_tree_puts_each_idea_once_under_lesson_topic_concept():
    graph = {"nodes": [
        {"id": "topic:c1", "label": "Basics", "kind": "topic", "chapter_id": "c1", "loc": "[0:00]"},
        {"id": "topic:c2", "label": "Training", "kind": "topic", "chapter_id": "c2", "loc": "[3:00]"},
        {"id": "model", "label": "model", "kind": "concept", "chapter_id": "c1", "loc": "[0:30]", "importance": 5},
        {"id": "loss function", "label": "loss function", "kind": "concept", "chapter_id": "c2", "loc": "[3:10]"},
        {"id": "regression", "label": "regression", "kind": "term", "chapter_id": "c1", "loc": "[1:00]"},
        {"id": "mse", "label": "mse", "kind": "term", "chapter_id": "c2", "loc": "[3:30]"},
        {"id": "noise", "label": "noise", "kind": "term", "chapter_id": "c2", "loc": "[4:00]"},
        {"id": "orphan", "label": "orphan", "kind": "term", "loc": ""}],
        "edges": [{"source": "model", "target": "topic:c1", "relation": "part of"},
                  {"source": "mse", "target": "loss function", "relation": "example of"},
                  {"source": "regression", "target": "model", "relation": "related to"},
                  {"source": "noise", "target": "model", "relation": "related to"},     # loose and across chapters: not a branch
                  {"source": "loss function", "target": "model", "relation": "depends on"}]}
    t = graph_module.tree(graph, {"id": 7, "title": "Intro"})
    rows = _walk(t["root"])
    labels = [n["label"] for _, n in rows]
    assert sorted(labels) == sorted(["Intro", "Basics", "Training", "model", "loss function", "regression", "mse", "noise",
                                     "Other ideas", "orphan"])                       # every idea exactly once
    parent = {c["label"]: n["label"] for _, n in rows for c in n["children"]}
    assert parent["Basics"] == parent["Training"] == "Intro"                         # lesson → topics, in lecture order
    assert [c["label"] for c in t["root"]["children"]][:2] == ["Basics", "Training"]
    assert parent["model"] == "Basics" and parent["loss function"] == "Training"     # concepts under their topic
    assert parent["mse"] == "loss function"                                          # terms under their concept
    assert parent["regression"] == "model"                                           # a loose link within the chapter
    assert parent["noise"] == "Training"                                             # …but not across chapters
    assert parent["orphan"] == "Other ideas"
    assert {"source": "loss function", "target": "model", "relation": "depends on"} in t["links"]   # cross-links kept
    assert not any(l["relation"] == "example of" and l["source"] == "mse" for l in t["links"])     # tree edges aren't repeated
    assert t["root"]["size"] == len(rows) and t["topics"] == 2 and t["ideas"] == 6


def test_tree_endpoint_for_the_library_and_one_lesson(new_user):
    from conftest import ready_sample
    client, other = new_user("map"), new_user("map")
    lesson = ready_sample(client)
    ready_sample(client)
    data = client.get("/api/graph/tree").json()
    assert len(data["lessons"]) == 2 and data["lessons"][0]["root"]["kind"] == "lesson"
    assert "overfitting" in data["shared"] and len(data["shared"]["overfitting"]) == 2      # the same idea in both lessons
    one = client.get(f"/api/graph/tree?lesson_id={lesson['id']}").json()
    assert [t["lesson_id"] for t in one["lessons"]] == [lesson["id"]]
    topics = one["lessons"][0]["root"]["children"]
    assert topics and all(t["kind"] in ("topic", "group") for t in topics) and any(t["children"] for t in topics)
    assert other.get(f"/api/graph/tree?lesson_id={lesson['id']}").status_code == 404   # not someone else's
    assert other.get("/api/graph/tree").json()["lessons"] == []
