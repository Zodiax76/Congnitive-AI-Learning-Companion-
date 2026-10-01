"""Generate the Phase 2 architecture diagram (SVG). Run: python docs/phase-2/diagrams/make_architecture.py"""
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent
INK, MUTED, LINE = "#1c2233", "#636b80", "#8a91a8"
FONT = "font-family='Segoe UI, Arial, sans-serif'"
KIND = {  # fill, stroke
    "client": ("#eef0ff", "#4f46e5"), "edge": ("#e8f1ff", "#2563eb"), "service": ("#ffffff", "#4f46e5"),
    "pipeline": ("#fff7e6", "#b45309"), "model": ("#e8f7ee", "#15803d"), "rag": ("#f3e8ff", "#7c3aed"),
    "store": ("#f6f7fb", "#636b80"),
}

# name: (x, y, w, h, kind, title, subtitle)
BOXES = {
    "client": (430, 50, 300, 62, "client", "Web client — learning portal", "static/ · served by the gateway"),
    "gateway": (380, 160, 400, 70, "edge", "API gateway  :8100", "routing · token check · rate limits · CSP · WebSocket"),
    "users": (70, 290, 280, 78, "service", "User service  :8101", "accounts · tokens · RBAC · social graph"),
    "learning": (440, 290, 280, 78, "service", "Learning service  :8102", "lessons · study kits · practice · sharing"),
    "chat": (810, 290, 280, 78, "service", "Chat service  :8103", "lecture & group chat · messages · events"),
    "pipeline": (380, 430, 400, 74, "pipeline", "Processing pipeline", "durable job queue → workers: transcribe → index → generate"),
    "whisper": (70, 580, 250, 66, "model", "Whisper ASR", "faster-whisper, in the worker"),
    "ollama": (455, 580, 250, 66, "model", "Ollama — local LLM", "gemma3:4b · JSON-schema output"),
    "embed": (840, 580, 250, 66, "model", "Embeddings model", "qwen3-embedding:0.6b via Ollama"),
    "rag": (380, 710, 400, 70, "rag", "RAG engine  :8104", "chunking · embedding · hybrid search (cosine + BM25)"),
    "vector": (70, 850, 280, 70, "store", "Vector DB", "Qdrant — owned by the RAG engine"),
    "relational": (440, 850, 280, 70, "store", "Relational databases", "SQLite, one per service (+ job queue)"),
    "objects": (810, 850, 280, 70, "store", "Object storage", "AES-256-GCM files · local or S3 (MinIO)"),
}

# (from, to, label, waypoints): the path runs through the waypoints and ends with an arrow.
EDGES = [
    ("client", "gateway", "HTTPS / WebSocket", [(580, 112), (580, 154)]),
    ("gateway", "users", "", [(580, 230), (580, 258), (210, 258), (210, 284)]),
    ("gateway", "learning", "", [(580, 230), (580, 284)]),
    ("gateway", "chat", "", [(580, 258), (950, 258), (950, 284)]),
    ("learning", "pipeline", "enqueue", [(580, 368), (580, 424)]),
    ("pipeline", "whisper", "transcribe", [(380, 467), (195, 467), (195, 574)]),
    ("pipeline", "ollama", "generate", [(580, 504), (580, 574)]),
    ("pipeline", "rag", "index", [(780, 467), (812, 467), (812, 735), (786, 735)]),
    ("chat", "ollama", "answer", [(880, 368), (880, 545), (650, 545), (650, 574)]),
    ("chat", "rag", "retrieve", [(1090, 329), (1105, 329), (1105, 772), (786, 772)]),
    ("rag", "embed", "embed", [(780, 745), (965, 745), (965, 652)]),
    ("rag", "vector", "vectors", [(580, 780), (580, 815), (210, 815), (210, 844)]),
]
NOTES = [  # data ownership without crossing lines
    (580, 940, "each service reads and writes only its own database; uploads are stored by the learning service and read by workers"),
]


def path_of(points):
    return "M" + " L".join(f"{x},{y}" for x, y in points)


def box(name):
    x, y, w, h, kind, title, sub = BOXES[name]
    fill, stroke = KIND[kind]
    return (f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='10' fill='{fill}' stroke='{stroke}' stroke-width='1.8'/>"
            f"<text x='{x + w / 2}' y='{y + h / 2 - 4}' text-anchor='middle' font-size='15' font-weight='700' fill='{INK}' {FONT}>{escape(title)}</text>"
            f"<text x='{x + w / 2}' y='{y + h / 2 + 16}' text-anchor='middle' font-size='11.5' fill='{MUTED}' {FONT}>{escape(sub)}</text>")


def edge(a, b, label, points):
    out = f"<path d='{path_of(points)}' fill='none' stroke='{LINE}' stroke-width='1.6' marker-end='url(#arrow)'/>"
    if label:
        (x1, y1), (x2, y2) = points[-2], points[-1]
        lx, ly = ((x1 + x2) / 2 + 6, (y1 + y2) / 2 + 4) if x1 == x2 else ((x1 + x2) / 2, y1 - 6)
        out += f"<text x='{lx}' y='{ly}' font-size='11' fill='{MUTED}' {FONT}>{escape(label)}</text>"
    return out


def main():
    width, height = 1240, 970
    parts = [f"<rect width='{width}' height='{height}' fill='white'/>",
             f"<defs><marker id='arrow' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='7' markerHeight='7' orient='auto'>"
             f"<path d='M0,0 L10,5 L0,10 z' fill='{LINE}'/></marker></defs>",
             f"<text x='24' y='32' font-size='19' font-weight='700' fill='{INK}' {FONT}>Cognitive Companion — Phase 2 architecture</text>"]
    parts += [edge(*e) for e in EDGES]
    parts += [box(n) for n in BOXES]
    parts += [f"<text x='{x}' y='{y}' text-anchor='middle' font-size='11.5' fill='{MUTED}' {FONT}>{escape(t)}</text>" for x, y, t in NOTES]
    # cross-cutting band
    parts.append(f"<rect x='1120' y='150' width='100' height='770' rx='10' fill='#fdf3e2' stroke='#b45309' stroke-dasharray='5 4'/>")
    for i, item in enumerate(["Cross-cutting", "", "request IDs", "JSON logs", "Prometheus", "health / ready",
                              "RBAC", "service tokens", "audit chain", "encryption", "rate limits", "TLS"]):
        weight = "700" if i == 0 else "400"
        parts.append(f"<text x='1170' y='{190 + i * 26}' text-anchor='middle' font-size='12' font-weight='{weight}' fill='{INK}' {FONT}>{item}</text>")
    (OUT / "architecture.svg").write_text(
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {width} {height}' width='{width}' height='{height}'>{''.join(parts)}</svg>",
        encoding="utf-8")
    print("wrote architecture.svg")


if __name__ == "__main__":
    main()
