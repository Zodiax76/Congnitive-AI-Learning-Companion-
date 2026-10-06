# Brief §9 — Knowledge graph

```
                TCP
               /   \
         Connection  Reliability
             │           │
          3-Way HS      ACK
             └─────┬─────┘
              Flow Control
```

Each lesson gets a typed graph of its ideas, and a learner's lessons join into one library graph.
The brief's types are used exactly:

| | Types |
|---|---|
| **Nodes** | concept (a key concept) · term (a glossary term) · topic (a chapter) · person · technology |
| **Edges** | related to · depends on · part of · example of · prerequisite of · contrasts with |

Code: [`companion/graph.py`](../../companion/graph.py). Every study kit stores its graph as
`analysis.graph`; lessons analysed earlier get one built on request. `GET /api/graph` returns the
library graph.

## 1. Where the edges come from

Ordered by trust; the first typed edge between two terms stands, and a typed edge replaces a plain
*related to*:

1. **The language model's relations**, constrained by the schema to the six types, with a short
   definition of each in the prompt ("A prerequisite of B means B can't be understood without A").
2. **The material's own wording:**
   - *"X such as Y"* / *"for example"*: Y **example of** X;
   - *"X consists of / includes Y"*: Y **part of** X;
   - *"unlike X…"* / *"X whereas Y"* / *"versus"*: **contrasts with**;
   - *"X depends on / requires Y"*: **depends on**.
3. **Definitions.** When B's definition uses A, and the material introduces A first, A is a
   **prerequisite of** B (*loss function → regularisation*: regularisation is defined as a penalty
   added to the loss function).
4. **Structure.** Every key concept is **part of** its chapter's topic.
5. **Co-occurrence.** Two terms discussed in the same sentence are **related to** each other.

Phase 1's relation names map onto the six: *is a* → example of; *involves* (B's definition mentions
A) → only *related to*, because a mention doesn't establish a dependency (it had produced
"clustering depends on label", where clustering is grouping *without* labels).

**Node kinds:** acronyms and CamelCase names (TCP, OSPF, QuickSort) are technologies; titled or
two-part names, or a name followed by *'s law / theorem / algorithm*, are people; chapter titles are
topics; key concepts are concepts; everything else is a term.

## 2. The library graph

`graph.merge` joins every ready lesson the learner can study: their own and those shared with them.
Concepts are merged by name, and each node lists the lessons that cover it. Topics stay per lesson.
The **Graph** page draws it, with shared concepts drawn larger and outlined, and clicking a node
lists and links its lessons. With two copies of the sample lecture, 26 concepts are shared.

The lesson **Graph** tab colours nodes by kind (with a legend), labels typed edges with arrows, and
has a filter per edge type. Turning off *related to* leaves just the structure: *part of* and
*prerequisite of*.

## 3. Using the graph for retrieval: measured, and turned off

The brief suggests the graph "can also be used by the RAG system to improve contextual retrieval".
That was implemented as **graph-aided retrieval**: the concepts a question names bring their
strongest graph neighbours into the keyword side of the hybrid search (`expand_query`; the
embedding is still of the question alone). The section 6 evaluation measured it:

| Dataset | Mode | P@1 | MRR |
|---|---|---|---|
| ml_intro | hybrid | 0.957 | 0.978 |
| ml_intro | hybrid + graph | 0.870 | 0.935 |
| transport_notes | hybrid | 1.000 | 1.000 |
| transport_notes | hybrid + graph | 1.000 | 1.000 |

It made top-rank retrieval worse on the lecture and no better on the notes. Neighbour terms pull
keyword matching toward *other* passages, the classic query-drift problem of query expansion. So it
is **off by default** (`COMPANION_GRAPH_RETRIEVAL=1` turns it on, and `tools/evaluate_rag.py --graph`
measures it). The graph is used where it clearly helps instead: every chat answer lists the
**related concepts** of what was asked, as follow-up leads. Expansion that weights neighbours below
the original terms, or uses only typed edges, would be the next thing to try.

## 4. Verification

[`tests/test_graph.py`](../../tests/test_graph.py) (9 tests):
- node kinds;
- edges stated by the material (example of, part of, contrasts with, depends on);
- prerequisites from definitions and order;
- the lesson graph using only the brief's types (and no dependency from a mere mention);
- library merging, with shared concepts and per-lesson topics;
- query expansion;
- every kit storing its graph;
- `/api/graph` across two lessons;
- chat's related concepts, and expansion only when configured (with the lexical query reaching the
  RAG service).

Live in Chromium: the lesson graph showed 24 nodes with *related to (20)*, *part of (12)* and
*prerequisite of (12)* filters; the library graph joined 2 lessons with 22 shared nodes drawn; and
chat answers listed related concepts. No console errors, and no horizontal scrolling at 390 px.

## The knowledge map (tree view)

Added after review. The force-directed network drew every idea at once, and on real lessons the
labels piled on top of each other. The Graph page and each lesson's Knowledge graph tab now open on
a **map**: a tree you explore. The network stays one click away as the **Network** view.

```
Main topic (the lesson) → its topics (chapters) → key concepts → terms
```

**How each idea is placed** (`graph.tree`, served by `GET /api/graph/tree`). Each idea appears once:

- **Concepts** hang under their topic, through a "part of" edge or their chapter.
- **Terms** hang under the concept they are most strongly linked to: part of, example of, depends
  on, prerequisite of, then related to. A loose "related to" only places a term within its own
  chapter.
- **Anything else** goes under its topic, or under "Other ideas".
- **Cross-links.** Every edge that isn't a branch of the tree is kept, and drawn as a curved, dashed
  line when one of its ideas is selected. Typed links are labelled; the many "related to" links are
  drawn faintly.

**In the browser:**

- **Main topics.** One card per lesson, with its number of topics and ideas.
- **Opening branches.** Click a box to open and select it; the badge on a box opens or closes it
  and shows how many ideas are inside. Expand all and Collapse do the whole tree.
- **Zoom and pan:**
  - scroll or pinch to zoom;
  - the level is shown, and clicking it returns to 100%;
  - drag to pan, Fit to frame the tree, full screen (Esc to leave).
  The Network view zooms and pans the same way.
- **Keyboard.** The arrow keys walk the tree (← parent or close, → open or first child, ↑↓
  siblings), Enter opens or closes, and Home goes to the main topic.
- **Search.** Find any idea; the map opens the path to it, in whichever lesson it is.
- **Details panel:**
  - the idea's definition;
  - **▶ Open at 2:20**, which opens the lesson at that moment or page;
  - what it is part of and what it includes;
  - its linked ideas (each clickable);
  - the other lessons that share it (marked ◆ on the map);
  - Practise, Flashcards and Ask-about-it shortcuts.
- **Movement and layout.** Boxes slide into place as branches open and close. Labels sit inside
  their boxes, so they never overlap. It works in light and dark themes and at phone width.

**Tests:**
- in `tests/test_graph.py`: placement of each idea, ordering, kept cross-links, the endpoint for
  the library and for one lesson, and access;
- in `tests/test_legacy_lessons.py`: lessons from earlier versions.

It was also checked live in Chromium: branches, selection, search, keys, zoom, pan, both views, the
lesson tab and phone width, with no console errors.
