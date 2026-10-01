"""PDF ingestion: validate → extract text → OCR where needed → segment pages into positioned paragraphs.

Every segment keeps its source location, not just its text:
    {"text", "start": None, "page": 4, "block": 2, "bbox": [x0, y0, x1, y1], "method": "text" | "ocr",
     "confidence": 0.97 (OCR only)}
`bbox` is normalised to the page (0–1, origin top-left), so it is independent of page size and
render resolution and can later highlight the exact paragraph a citation points to.
"""
import logging
import os
from pathlib import Path

from .ingest import IngestError

log = logging.getLogger("companion.pdf")

MAX_PAGES = int(os.environ.get("COMPANION_PDF_MAX_PAGES", "1000"))
MIN_TEXT_CHARS = 25        # a page with less embedded text than this is treated as scanned
OCR_SCALE = 2.5            # render at ~180 dpi for OCR
PARAGRAPH_GAP = 0.9        # a vertical gap above this many line-heights starts a new paragraph


def validate(path: Path) -> dict:
    """Check the file really is a readable PDF and return its document metadata."""
    with open(path, "rb") as f:
        head = f.read(1024)
    if b"%PDF-" not in head:
        raise IngestError("this file is not a PDF (its contents don't start with a PDF header)")
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):  # owner-locked PDFs open with an empty password
            raise IngestError("this PDF is password-protected; remove the password and upload it again")
        pages = len(reader.pages)
        info = reader.metadata or {}
    except IngestError:
        raise
    except Exception as exc:
        raise IngestError(f"the PDF is damaged or unreadable: {str(exc)[:160]}") from exc
    if pages == 0:
        raise IngestError("the PDF has no pages")
    if pages > MAX_PAGES:
        raise IngestError(f"the PDF has {pages} pages; the limit is {MAX_PAGES}")

    def field(name):
        value = info.get(name)
        return str(value).strip() if value else None

    return {"kind": "pdf", "pages": pages, "pdf_version": head.split(b"%PDF-")[1][:3].decode("ascii", "replace"),
            "title": field("/Title"), "author": field("/Author"), "subject": field("/Subject"),
            "creator": field("/Creator"), "producer": field("/Producer"), "created": field("/CreationDate"),
            "encrypted": bool(reader.is_encrypted), "size_bytes": path.stat().st_size}


def _group(lines: list[dict]) -> list[dict]:
    """Lines (each with a top-left-origin bbox) → paragraphs, splitting on large vertical gaps."""
    lines = sorted(lines, key=lambda l: (round(l["bbox"][1], 3), l["bbox"][0]))
    blocks, current = [], []
    for line in lines:
        if current:
            prev = current[-1]
            height = max(prev["bbox"][3] - prev["bbox"][1], 1e-6)
            gap = line["bbox"][1] - prev["bbox"][3]
            if gap > PARAGRAPH_GAP * height:
                blocks.append(current)
                current = []
        current.append(line)
    if current:
        blocks.append(current)
    out = []
    for b in blocks:
        box = [min(l["bbox"][0] for l in b), min(l["bbox"][1] for l in b),
               max(l["bbox"][2] for l in b), max(l["bbox"][3] for l in b)]
        text = " ".join(" ".join(l["text"].split()) for l in b).strip()
        scores = [l["score"] for l in b if l.get("score") is not None]
        if text:
            out.append({"text": text, "bbox": [round(v, 4) for v in box],
                        "confidence": round(sum(scores) / len(scores), 3) if scores else None})
    return out


def _text_lines(page) -> list[dict]:
    textpage = page.get_textpage()
    width, height = page.get_size()
    lines = []
    for i in range(textpage.count_rects()):
        left, bottom, right, top = textpage.get_rect(i)
        text = textpage.get_text_bounded(left, bottom, right, top)
        if text.strip():
            # PDF space has its origin bottom-left; normalise to 0-1 with the origin top-left.
            lines.append({"text": text, "bbox": [left / width, 1 - top / height, right / width, 1 - bottom / height]})
    textpage.close()
    return lines


def _ocr_lines(page) -> list[dict]:
    from platform_core import models

    bitmap = page.render(scale=OCR_SCALE)
    image = bitmap.to_pil()
    w, h = image.size
    try:
        found = models.ocr().read(image)
    except models.ModelError as exc:
        raise IngestError(str(exc)) from exc
    return [{"text": f["text"], "score": f["score"],
             "bbox": [f["box"][0] / w, f["box"][1] / h, f["box"][2] / w, f["box"][3] / h]} for f in found]


def extract(path: Path, progress=lambda message: None) -> tuple[list[dict], dict]:
    """Segments with page, paragraph and position for every page, OCR-ing pages without a text layer."""
    import pypdfium2 as pdfium
    from platform_core import models

    doc = pdfium.PdfDocument(str(path))
    segments, ocr_pages, empty_pages, ocr_available = [], [], [], None
    try:
        total = len(doc)
        for index in range(total):
            number = index + 1
            page = doc[index]
            progress(f"Reading page {number} of {total}")
            lines, method = _text_lines(page), "text"
            if sum(len(l["text"].strip()) for l in lines) < MIN_TEXT_CHARS:
                if ocr_available is None:
                    ocr_available = models.ocr().available()
                if ocr_available:
                    progress(f"Page {number} of {total} is scanned — reading it with OCR")
                    lines, method = _ocr_lines(page), "ocr"
            blocks = _group(lines)
            if method == "ocr" and blocks:
                ocr_pages.append(number)
            if not blocks:
                empty_pages.append(number)
            for k, block in enumerate(blocks, start=1):
                seg = {"text": block["text"], "start": None, "page": number, "block": k, "bbox": block["bbox"], "method": method}
                if method == "ocr":
                    seg["confidence"] = block["confidence"]
                segments.append(seg)
            page.close()
    finally:
        doc.close()
    if not segments:
        reason = "even with OCR" if ocr_available else "and no OCR engine is available for scanned pages"
        raise IngestError(f"the PDF has no readable text ({reason})")
    ocr_conf = [s["confidence"] for s in segments if s.get("confidence") is not None]
    info = {"text_pages": total - len(ocr_pages) - len(empty_pages), "ocr_pages": ocr_pages, "empty_pages": empty_pages,
            "ocr_engine": models.ocr().name if ocr_pages else None,
            "ocr_confidence": round(sum(ocr_conf) / len(ocr_conf), 3) if ocr_conf else None,
            "paragraphs": len(segments)}
    return segments, info
