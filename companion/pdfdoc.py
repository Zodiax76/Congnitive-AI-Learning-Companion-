"""PDF ingestion: validate → extract text → OCR where needed → read each page's structure.

Every segment keeps its source location and what kind of block it is, not just its text:
    {"text", "start": None, "page": 4, "block": 2, "bbox": [x0, y0, x1, y1], "method": "text" | "ocr",
     "kind": "heading" | "paragraph" | "list" | "table" | "figure" | "caption" | "reference",
     "heading_path": ["3 Heat engines", "3.1 The Carnot cycle"], "page_label": "112",
     "confidence": 0.97 (OCR only), plus "level" (headings), "items" (lists), "rows" and "caption"
     (tables), "image_bbox" (figures)}
`bbox` is normalised to the page (0–1, origin top-left), so it is independent of page size and
render resolution and can later highlight the exact paragraph a citation points to. The structure
itself (headings, lists, tables, figures, page furniture) is found by docstruct.analyse (Phase 4).
"""
import ctypes
import logging
import os
from pathlib import Path

from . import docstruct
from .ingest import IngestError

log = logging.getLogger("companion.pdf")

MAX_PAGES = int(os.environ.get("COMPANION_PDF_MAX_PAGES", "1000"))
MIN_TEXT_CHARS = 25        # a page with less embedded text than this is treated as scanned
OCR_SCALE = 2.5            # render at ~180 dpi for OCR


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


_BOLD_NAMES = ("bold", "black", "heavy", "semibold", "demibold", "extrabold", "ultrabold")
_FORCE_BOLD = 1 << 18      # PDF font descriptor flag 19


def _font(textpage, rect) -> tuple[float | None, bool]:
    """The font size and boldness of a line, sampled at five points along it (pdfium has no per-rect
    font call). Bold comes from the weight when the PDF states one, else from the font's name."""
    import pypdfium2.raw as raw

    left, bottom, right, top = rect
    sizes, bold, seen = [], 0, 0
    name = ctypes.create_string_buffer(128)
    flags = ctypes.c_int()
    for k in range(5):
        x = left + (right - left) * (k + 0.5) / 5
        index = textpage.get_index(x, (top + bottom) / 2, max((right - left) / 10, 1), max((top - bottom) / 2, 1))
        if index is None or index < 0:
            continue
        size = raw.FPDFText_GetFontSize(textpage.raw, index)
        if size and size > 0:
            sizes.append(round(size * 2) / 2)
        weight = raw.FPDFText_GetFontWeight(textpage.raw, index)
        raw.FPDFText_GetFontInfo(textpage.raw, index, name, len(name), ctypes.byref(flags))
        font = name.value.decode("latin-1", "replace").lower()
        seen += 1
        bold += bool(weight >= 600 or flags.value & _FORCE_BOLD or any(word in font for word in _BOLD_NAMES))
    size = max(set(sizes), key=sizes.count) if sizes else None
    return size, seen > 0 and bold * 2 > seen


def _text_lines(page) -> list[dict]:
    textpage = page.get_textpage()
    width, height = page.get_size()
    lines = []
    for i in range(textpage.count_rects()):
        left, bottom, right, top = textpage.get_rect(i)
        text = textpage.get_text_bounded(left, bottom, right, top)
        if text.strip():
            size, bold = _font(textpage, (left, bottom, right, top))
            # PDF space has its origin bottom-left; normalise to 0-1 with the origin top-left.
            lines.append({"text": text, "bbox": [left / width, 1 - top / height, right / width, 1 - bottom / height],
                          "size": size, "bold": bold})
    textpage.close()
    return lines


def _images(page) -> list[list[float]]:
    """Where the page's images are (0-1, top-left origin): its figures, once docstruct drops icons."""
    import pypdfium2.raw as raw

    width, height = page.get_size()
    boxes = []
    try:
        for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
            left, bottom, right, top = obj.get_bounds()
            box = [max(left / width, 0.0), max(1 - top / height, 0.0), min(right / width, 1.0), min(1 - bottom / height, 1.0)]
            if box[2] > box[0] and box[3] > box[1]:
                boxes.append(box)
    except Exception as exc:  # a malformed image object must not cost the page its text
        log.warning("could not read the images on a page: %s", exc)
    return boxes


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
    """Segments with page, block, position and structural kind for every page, OCR-ing pages without
    a text layer."""
    import pypdfium2 as pdfium
    from platform_core import models

    doc = pdfium.PdfDocument(str(path))
    pages, ocr_available = [], None
    try:
        total = len(doc)
        for index in range(total):
            number = index + 1
            page = doc[index]
            progress(f"Reading page {number} of {total}")
            lines, method, images = _text_lines(page), "text", _images(page)
            if sum(len(l["text"].strip()) for l in lines) < MIN_TEXT_CHARS:
                if ocr_available is None:
                    ocr_available = models.ocr().available()
                if ocr_available:
                    progress(f"Page {number} of {total} is scanned — reading it with OCR")
                    lines, method, images = _ocr_lines(page), "ocr", []  # the scan itself is the page's image
            width, height = page.get_size()
            pages.append({"number": number, "method": method, "width": width, "height": height,
                          "lines": lines, "images": images})
            page.close()
    finally:
        doc.close()
    progress("Finding headings, lists, tables and figures")
    blocks, structure = docstruct.analyse(pages)
    segments = [_segment(b) for b in blocks]
    if not segments:
        reason = "even with OCR" if ocr_available else "and no OCR engine is available for scanned pages"
        raise IngestError(f"the PDF has no readable text ({reason})")
    with_text = {s["page"] for s in segments}
    ocr_pages = sorted({s["page"] for s in segments if s["method"] == "ocr"})
    empty_pages = [p["number"] for p in pages if p["number"] not in with_text]
    ocr_conf = [s["confidence"] for s in segments if s.get("confidence") is not None]
    info = {"text_pages": total - len(ocr_pages) - len(empty_pages), "ocr_pages": ocr_pages, "empty_pages": empty_pages,
            "ocr_engine": models.ocr().name if ocr_pages else None,
            "ocr_confidence": round(sum(ocr_conf) / len(ocr_conf), 3) if ocr_conf else None,
            "paragraphs": len(segments), "structure": structure}
    return segments, info


_OPTIONAL = ("level", "items", "rows", "caption", "image_bbox", "heading_path", "page_label")


def _segment(block: dict) -> dict:
    """A docstruct block → the segment the pipeline stores, without the working fields."""
    seg = {"text": block["text"], "start": None, "page": block["page"], "block": block["block"],
           "bbox": block["bbox"], "method": block["method"], "kind": block["kind"]}
    for key in _OPTIONAL:
        if block.get(key) is not None:
            seg[key] = block[key]
    if block["method"] == "ocr":
        scores = [s for line in block["lines"] for s in line.get("scores") or []]
        seg["confidence"] = round(sum(scores) / len(scores), 3) if scores else None
    return seg
