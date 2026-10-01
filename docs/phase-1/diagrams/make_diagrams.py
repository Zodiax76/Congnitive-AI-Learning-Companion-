"""Generate the Phase 1 UML use-case and context diagrams as SVG.

Run:  python docs/phase-1/diagrams/make_diagrams.py
Each diagram is described as data below (actors, use cases, links), so editing a
requirement means editing a line here and re-running, not redrawing by hand.
"""
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent
INK, MUTED, ACCENT, FILL, BOUNDARY = "#1c2233", "#636b80", "#4f46e5", "#eef0ff", "#f6f7fb"
FONT = "font-family='Segoe UI, Arial, sans-serif'"


def wrap(label: str, width: int = 20) -> list[str]:
    lines, line = [], ""
    for word in label.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return lines + [line]


def actor(x, y, name, system=False):
    if system:  # external system: a «system» box
        lines = wrap(name, 16)
        h = 26 + 15 * len(lines)
        body = [f"<rect x='{x - 62}' y='{y - h / 2}' width='124' height='{h}' rx='6' fill='white' stroke='{INK}' stroke-width='1.5'/>",
                f"<text x='{x}' y='{y - h / 2 + 16}' text-anchor='middle' font-size='11' fill='{MUTED}' {FONT}>«system»</text>"]
        body += [f"<text x='{x}' y='{y - h / 2 + 33 + 15 * i}' text-anchor='middle' font-size='13' font-weight='600' fill='{INK}' {FONT}>{escape(l)}</text>"
                 for i, l in enumerate(lines)]
        return "\n".join(body), (x, y)
    s = f"stroke='{INK}' stroke-width='2' fill='none'"
    parts = [f"<circle cx='{x}' cy='{y - 30}' r='11' {s}/>", f"<line x1='{x}' y1='{y - 19}' x2='{x}' y2='{y + 8}' {s}/>",
             f"<line x1='{x - 17}' y1='{y - 8}' x2='{x + 17}' y2='{y - 8}' {s}/>",
             f"<line x1='{x}' y1='{y + 8}' x2='{x - 14}' y2='{y + 30}' {s}/>", f"<line x1='{x}' y1='{y + 8}' x2='{x + 14}' y2='{y + 30}' {s}/>"]
    parts += [f"<text x='{x}' y='{y + 48 + 15 * i}' text-anchor='middle' font-size='13' font-weight='600' fill='{INK}' {FONT}>{escape(l)}</text>"
              for i, l in enumerate(wrap(name, 14))]
    return "\n".join(parts), (x, y)


def usecase(x, y, uid, label, w=190, h=52):
    lines = wrap(label, 22)
    h = max(h, 32 + 15 * len(lines))
    top = y - (15 * len(lines) + 12) / 2          # id line, then the label lines, centred as a block
    parts = [f"<ellipse cx='{x}' cy='{y}' rx='{w / 2}' ry='{h / 2}' fill='{FILL}' stroke='{ACCENT}' stroke-width='1.5'/>",
             f"<text x='{x}' y='{top + 9}' text-anchor='middle' font-size='9.5' fill='{MUTED}' {FONT}>{uid}</text>"]
    parts += [f"<text x='{x}' y='{top + 25 + 15 * i}' text-anchor='middle' font-size='12.5' fill='{INK}' {FONT}>{escape(l)}</text>"
              for i, l in enumerate(lines)]
    return "\n".join(parts), (x, y, w / 2, h / 2)


def edge_point(shape, toward):
    """Where the line from an ellipse's centre toward a point leaves the ellipse."""
    x, y, rx, ry = shape
    dx, dy = toward[0] - x, toward[1] - y
    if dx == dy == 0:
        return x, y
    t = 1 / ((dx / rx) ** 2 + (dy / ry) ** 2) ** 0.5
    return x + dx * t, y + dy * t


def render(name, title, width, height, boundary, actors, usecases, assoc, deps=(), packages=()):
    shapes, svg = {}, []
    svg.append(f"<rect width='{width}' height='{height}' fill='white'/>")
    svg.append(f"<text x='24' y='34' font-size='19' font-weight='700' fill='{INK}' {FONT}>{escape(title)}</text>")
    bx, by, bw, bh, blabel = boundary
    svg.append(f"<rect x='{bx}' y='{by}' width='{bw}' height='{bh}' rx='10' fill='{BOUNDARY}' stroke='{MUTED}' stroke-width='1.5'/>")
    svg.append(f"<text x='{bx + 14}' y='{by + 22}' font-size='13' font-weight='700' fill='{MUTED}' {FONT}>{escape(blabel)}</text>")
    for px, py, pw, ph, plabel in packages:
        svg.append(f"<rect x='{px}' y='{py}' width='{pw}' height='{ph}' rx='8' fill='white' stroke='#c9cde0' stroke-dasharray='5 4'/>")
        svg.append(f"<text x='{px + 10}' y='{py + 17}' font-size='11.5' font-weight='600' fill='{MUTED}' {FONT}>{escape(plabel)}</text>")
    lines, bodies = [], []
    for aid, (x, y, label, *system) in actors.items():
        body, pos = actor(x, y, label, bool(system))
        shapes[aid] = pos
        bodies.append(body)
    for uid, (x, y, label, *w) in usecases.items():
        body, shape = usecase(x, y, uid, label, *(w or []))
        shapes[uid] = shape
        bodies.append(body)
    for aid, uid in assoc:
        ax, ay = shapes[aid]
        ex, ey = edge_point(shapes[uid], (ax, ay))
        lines.append(f"<line x1='{ax}' y1='{ay}' x2='{ex:.1f}' y2='{ey:.1f}' stroke='{INK}' stroke-width='1.1' opacity='.75'/>")
    for src, dst, kind in deps:
        s, d = shapes[src], shapes[dst]
        x1, y1 = edge_point(s, d[:2])
        x2, y2 = edge_point(d, s[:2])
        lines.append(f"<line x1='{x1:.1f}' y1='{y1:.1f}' x2='{x2:.1f}' y2='{y2:.1f}' stroke='{ACCENT}' stroke-width='1.2' "
                     f"stroke-dasharray='6 4' marker-end='url(#open)'/>")
        lines.append(f"<text x='{(x1 + x2) / 2:.1f}' y='{(y1 + y2) / 2 - 4:.1f}' text-anchor='middle' font-size='10.5' "
                     f"fill='{ACCENT}' {FONT}>«{kind}»</text>")
    defs = (f"<defs><marker id='open' viewBox='0 0 10 10' refX='10' refY='5' markerWidth='8' markerHeight='8' orient='auto'>"
            f"<path d='M0,0 L10,5 L0,10' fill='none' stroke='{ACCENT}' stroke-width='1.5'/></marker></defs>")
    doc = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {width} {height}' width='{width}' height='{height}'>"
           f"{defs}{''.join(svg)}{''.join(lines)}{''.join(bodies)}</svg>")
    (OUT / f"{name}.svg").write_text(doc, encoding="utf-8")
    print("wrote", name)


# ---------------------------------------------------------------- UC-01 overview
render("uc-01-overview", "UC-01  System overview — Cognitive AI Learning Companion", 1180, 760,
       (190, 60, 800, 670, "Cognitive AI Learning Companion"),
       actors={"learner": (90, 250, "Learner"), "peer": (90, 560, "Peer learner"),
               "admin": (1090, 610, "Administrator"),
               "yt": (1090, 170, "YouTube", True), "ai": (1090, 380, "Local AI runtime (Ollama, Whisper)", True)},
       packages=[(215, 85, 360, 300, "Learning content"), (605, 85, 360, 300, "Study & assessment"),
                 (215, 410, 360, 300, "Collaboration"), (605, 410, 360, 300, "Account, analytics & export")],
       usecases={"UC-C1": (395, 170, "Add lecture source (URL, media, PDF)"), "UC-C3": (395, 290, "Generate study kit"),
                 "UC-L1": (785, 150, "Chat with lecture"), "UC-L2": (785, 230, "Take Bloom quiz"),
                 "UC-L3": (785, 315, "Review flashcards (spaced repetition)"),
                 "UC-S1": (395, 465, "Find user by username"), "UC-S2": (395, 525, "Connect with user"),
                 "UC-S4": (395, 590, "Share material with permission"), "UC-S6": (395, 660, "Private chat"),
                 "UC-A1": (785, 480, "Register / sign in"), "UC-E1": (785, 565, "View learning analytics"),
                 "UC-E2": (785, 650, "Export report / Anki deck")},
       assoc=[("learner", u) for u in ("UC-A1", "UC-C1", "UC-C3", "UC-L1", "UC-L2", "UC-L3", "UC-S1", "UC-S2", "UC-S4",
                                        "UC-E1", "UC-E2")] +
             [("peer", "UC-S2"), ("peer", "UC-S6"), ("peer", "UC-S4"), ("learner", "UC-S6"),
              ("yt", "UC-C1"), ("ai", "UC-C3"), ("ai", "UC-L1"), ("admin", "UC-E1")])

# ---------------------------------------------------------------- UC-02 content & AI
render("uc-02-content-ai", "UC-02  Content ingestion and AI study-kit generation", 1180, 820,
       (190, 60, 800, 740, "Content & AI subsystem"),
       actors={"learner": (90, 330, "Learner"), "yt": (1090, 150, "YouTube", True),
               "asr": (1090, 330, "Whisper ASR (local)", True), "llm": (1090, 560, "Ollama LLM + embeddings (local)", True)},
       usecases={"UC-C1": (370, 130, "Ingest YouTube URL"), "UC-C2": (370, 225, "Upload audio / video"),
                 "UC-C4": (370, 320, "Upload PDF"), "UC-C5": (370, 415, "Upload text / subtitles"),
                 "UC-C6": (700, 170, "Obtain transcript (captions or speech-to-text)", 230),
                 "UC-C7": (640, 330, "Extract PDF text by page", 210),
                 "UC-C3": (860, 470, "Generate study kit", 200),
                 "UC-C12": (420, 555, "Index for semantic search", 200), "UC-C8": (330, 665, "Detect chapters & key points", 200),
                 "UC-C9": (545, 725, "Build glossary", 170), "UC-C10": (740, 715, "Build knowledge graph", 190),
                 "UC-C11": (890, 620, "Generate quiz & flashcards", 190)},
       assoc=[("learner", "UC-C1"), ("learner", "UC-C2"), ("learner", "UC-C4"), ("learner", "UC-C5"),
              ("yt", "UC-C6"), ("asr", "UC-C6"), ("llm", "UC-C3"), ("llm", "UC-C12")],
       deps=[("UC-C1", "UC-C6", "include"), ("UC-C2", "UC-C6", "include"), ("UC-C4", "UC-C7", "include"),
             ("UC-C6", "UC-C3", "include"), ("UC-C7", "UC-C3", "include"), ("UC-C5", "UC-C3", "include"),
             ("UC-C3", "UC-C8", "include"), ("UC-C3", "UC-C9", "include"), ("UC-C3", "UC-C10", "include"),
             ("UC-C3", "UC-C11", "include"), ("UC-C3", "UC-C12", "include")])

# ---------------------------------------------------------------- UC-03 learning & assessment
render("uc-03-learning", "UC-03  Learning, cognitive assessment and analytics", 1180, 780,
       (190, 60, 800, 700, "Learning & assessment subsystem"),
       actors={"learner": (90, 380, "Learner"), "llm": (1090, 300, "Ollama LLM (local)", True)},
       usecases={"UC-L1": (420, 130, "Chat with lecture (RAG)"), "UC-L4": (780, 130, "Jump to cited timestamp / page", 220),
                 "UC-L2": (420, 240, "Take Bloom's-taxonomy quiz", 210), "UC-L3": (420, 350, "Review flashcards (SM-2)", 210),
                 "UC-L5": (420, 460, "Explain it back (Feynman)", 210), "UC-L6": (780, 460, "Grade explanation", 190),
                 "UC-E1": (420, 570, "View learning analytics", 200), "UC-E3": (780, 570, "Generate AI learning report", 210),
                 "UC-E2": (420, 680, "Export PDF / Anki / transcript", 230), "UC-L7": (780, 275, "See answer explanation", 200),
                 "UC-E4": (780, 680, "Read lecture report", 190)},
       assoc=[("learner", u) for u in ("UC-L1", "UC-L2", "UC-L3", "UC-L5", "UC-E1", "UC-E2")] +
             [("llm", "UC-L1"), ("llm", "UC-L6"), ("llm", "UC-E3")],
       deps=[("UC-L4", "UC-L1", "extend"), ("UC-L7", "UC-L2", "extend"), ("UC-L5", "UC-L6", "include"),
             ("UC-E3", "UC-E1", "extend"), ("UC-E2", "UC-E4", "include")])

# ---------------------------------------------------------------- UC-04 collaboration
render("uc-04-collaboration", "UC-04  Connections, sharing and collaboration", 1180, 800,
       (190, 60, 800, 720, "Collaboration subsystem"),
       actors={"learner": (90, 300, "Learner"), "peer": (1090, 300, "Peer learner"), "member": (1090, 640, "Group member"),
               "llm": (90, 660, "Ollama LLM (local)", True)},
       usecases={"UC-S1": (420, 130, "Search users by unique username", 220), "UC-S2": (420, 230, "Send connection request", 210),
                 "UC-S3": (780, 230, "Accept / decline request", 200), "UC-S4": (420, 340, "Share lesson (view / reshare / edit)", 240),
                 "UC-S5": (780, 340, "Change or revoke access", 200), "UC-S6": (600, 450, "Private user-to-user chat", 220),
                 "UC-S7": (420, 560, "Create / join study group", 210), "UC-S8": (780, 560, "Group chat", 170),
                 "UC-S9": (600, 680, "Ask AI in group (/ask)", 200), "UC-S10": (780, 130, "Open shared material", 200)},
       assoc=[("learner", u) for u in ("UC-S1", "UC-S2", "UC-S4", "UC-S6", "UC-S7", "UC-S5")] +
             [("peer", "UC-S3"), ("peer", "UC-S6"), ("peer", "UC-S10"), ("member", "UC-S8"), ("member", "UC-S7"),
              ("llm", "UC-S9")],
       deps=[("UC-S2", "UC-S1", "extend"), ("UC-S9", "UC-S8", "extend"), ("UC-S4", "UC-S10", "include")])

# ---------------------------------------------------------------- context diagram
render("context", "System context — what the platform talks to", 1180, 560,
       (420, 170, 340, 220, "Cognitive AI Learning Companion"),
       actors={"learner": (110, 200, "Learner / peer (web browser)"), "admin": (110, 420, "Administrator"),
               "yt": (1070, 110, "YouTube (captions, audio)", True), "asr": (1070, 250, "Whisper ASR — local", True),
               "llm": (1070, 390, "Ollama — local LLM & embeddings", True),
               "store": (590, 480, "SQLite database + file storage (local)", True)},
       usecases={"SYS": (590, 290, "Web app + API + processing pipeline", 280, 110)},
       assoc=[("learner", "SYS"), ("admin", "SYS"), ("yt", "SYS"), ("asr", "SYS"), ("llm", "SYS"), ("store", "SYS")])
