"""PDF ingestion: validate → extract text → OCR where needed → document structure → segments.

Every segment keeps its source location and its role in the document, not just its text:
    {"text", "start": None, "page": 4, "block": 2, "bbox": [x0, y0, x1, y1], "method": "text" | "ocr",
     "kind": "heading" | "paragraph" | "list" | "table" | "figure" | "reference", "section": "s3",
     "level" (headings), "items" (lists), "rows" (tables), "caption", "page_label" (the printed number),
     "confidence" (OCR only)}
The structure analysis itself is in docstructure.py.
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
MIN_FIGURE_AREA = 0.015    # an image covering at least this share of the page is a figure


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




def _font(textpage, index: int) -> tuple[float, bool, bool]:
    """(size in points, bold, italic) of one character."""
    import ctypes

    import pypdfium2.raw as raw

    size = raw.FPDFText_GetFontSize(textpage.raw, index)
    weight = raw.FPDFText_GetFontWeight(textpage.raw, index)
    buf, flags = ctypes.create_string_buffer(128), ctypes.c_int()
    raw.FPDFText_GetFontInfo(textpage.raw, index, buf, 128, ctypes.byref(flags))
    name = buf.value.decode("latin-1", "replace").lower()
    bold = weight >= 600 or any(w in name for w in ("bold", "black", "heavy", "semibold", "demi"))
    italic = any(w in name for w in ("italic", "oblique")) or bool(flags.value & (1 << 6))
    return float(size or 0), bold, italic


def _text_lines(page) -> list[dict]:
    textpage = page.get_textpage()
    width, height = page.get_size()
    lines = []
    for i in range(textpage.count_rects()):
        left, bottom, right, top = textpage.get_rect(i)
        text = textpage.get_text_bounded(left, bottom, right, top)
        if not text.strip():
            continue
        index = textpage.get_index(left + 1.5, (bottom + top) / 2, 4, 4)
        size, bold, italic = _font(textpage, index) if index is not None and index >= 0 else (0.0, False, False)
        # PDF space has its origin bottom-left; normalise to 0-1 with the origin top-left.
        lines.append({"text": text, "bbox": [left / width, 1 - top / height, right / width, 1 - bottom / height],
                      "size": size or (top - bottom) / 1.2, "bold": bold, "italic": italic})
    textpage.close()
    return lines


def _ocr_lines(page) -> list[dict]:
    from platform_core import models

    bitmap = page.render(scale=OCR_SCALE)
    image = bitmap.to_pil()
    w, h = image.size
    page_height = page.get_size()[1]
    try:
        found = models.ocr().read(image)
    except models.ModelError as exc:
        raise IngestError(str(exc)) from exc
    # OCR gives no font information; a line box is about 1.2× the font size, so its height stands in.
    return [{"text": f["text"], "score": f["score"], "bold": False, "italic": False,
             "size": (f["box"][3] - f["box"][1]) / h * page_height / 1.2,
             "bbox": [f["box"][0] / w, f["box"][1] / h, f["box"][2] / w, f["box"][3] / h]} for f in found]


def _figures(page) -> list[dict]:
    """Images large enough to be a figure (not a logo or a bullet glyph)."""
    import pypdfium2.raw as raw

    width, height = page.get_size()
    out = []
    for obj in page.get_objects(filter=(raw.FPDF_PAGEOBJ_IMAGE,)):
        left, bottom, right, top = obj.get_bounds()
        if (right - left) * (top - bottom) >= MIN_FIGURE_AREA * width * height:
            out.append({"bbox": [max(0, left / width), max(0, 1 - top / height), min(1, right / width), min(1, 1 - bottom / height)]})
    return out


def _tables(path: Path, pages: set[int]) -> dict[int, list[dict]]:
    """Ruled tables found by pdfplumber, by page number. Pages without ruling lines are skipped cheaply."""
    try:
        import pdfplumber
    except ImportError:
        return {}
    out = {}
    try:
        with pdfplumber.open(str(path)) as pdf:
            for number, page in enumerate(pdf.pages, start=1):
                if number not in pages or len(page.lines) + len(page.rects) < 4:
                    continue
                found = []
                for table in page.find_tables():
                    rows = table.extract()
                    if len(rows) >= 2 and max(len(r) for r in rows) >= 2:
                        x0, top, x1, bottom = table.bbox
                        found.append({"bbox": [x0 / page.width, top / page.height, x1 / page.width, bottom / page.height],
                                      "rows": rows})
                if found:
                    out[number] = found
    except Exception as exc:  # table detection is a refinement; the text is already extracted
        log.warning("table detection failed: %s", exc)
    return out


def extract(path: Path, progress=lambda message: None) -> tuple[list[dict], dict]:
    """Structured segments (headings, paragraphs, lists, tables, figures, references) with page,
    section and position, OCR-ing pages without a text layer."""
    import pypdfium2 as pdfium
    from platform_core import models

    from . import docstructure

    doc = pdfium.PdfDocument(str(path))
    pages, ocr_pages, ocr_available = [], [], None
    try:
        total = len(doc)
        for index in range(total):
            number = index + 1
            page = doc[index]
            progress(f"Reading page {number} of {total}")
            width, height = page.get_size()
            lines, method = _text_lines(page), "text"
            if sum(len(l["text"].strip()) for l in lines) < MIN_TEXT_CHARS:
                if ocr_available is None:
                    ocr_available = models.ocr().available()
                if ocr_available:
                    progress(f"Page {number} of {total} is scanned — reading it with OCR")
                    lines, method = _ocr_lines(page), "ocr"
            if method == "ocr" and lines:
                ocr_pages.append(number)
            pages.append({"number": number, "method": method, "width": width, "height": height, "lines": lines,
                          "figures": _figures(page) if method == "text" else [], "tables": []})
            page.close()
    finally:
        doc.close()
    progress("Finding tables, headings and sections")
    tables = _tables(path, {p["number"] for p in pages if p["method"] == "text"})
    for page in pages:
        page["tables"] = tables.get(page["number"], [])
    segments, structure = docstructure.build(pages)
    if not any(s["text"] for s in segments):
        reason = "even with OCR" if ocr_available else "and no OCR engine is available for scanned pages"
        raise IngestError(f"the PDF has no readable text ({reason})")
    with_text = {s["page"] for s in segments if s["text"]}
    ocr_conf = [s["confidence"] for s in segments if s.get("confidence") is not None]
    info = {"text_pages": len(with_text - set(ocr_pages)), "ocr_pages": [p for p in ocr_pages if p in with_text],
            "empty_pages": [p["number"] for p in pages if p["number"] not in with_text],
            "ocr_engine": models.ocr().name if ocr_pages else None,
            "ocr_confidence": round(sum(ocr_conf) / len(ocr_conf), 3) if ocr_conf else None,
            "paragraphs": sum(1 for s in segments if s["kind"] == "paragraph"),
            "structure": structure}
    return segments, info
