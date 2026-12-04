"""Read native PDF spans or OCR text in displayed page coordinates (origin at top left)."""

from __future__ import annotations

import csv
import io
import math
import subprocess
from contextlib import closing

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf import PdfReader

MAX_PAGES = 100
MAX_IMAGE_PIXELS = 32_000_000
OCR_PIXELS = 4_000_000
MAX_ITEMS = 8000


class _DocumentError(ValueError):
    """Recognized input failure with a stable adapter error code."""


def _item(page, method, index, label, bbox, size, quote=None, **attributes):
    width, height = size
    outline = method == "page_outline"
    ring = [[0, 0], [width, 0], [width, height], [0, height], [0, 0]]
    return {
        "key": f"p{page}-{method}-{index}",
        "label": label,
        "layer": "page_outline" if outline else method,
        "locator_type": "page_bbox",
        "locator": f"page={page}; bbox=" + ",".join(f"{v:.4f}" for v in bbox),
        "page": page,
        "quote": quote,
        "geometry": {"type": "polygon", "rings": [ring]} if outline else None,
        "attributes": {
            "page": page,
            "bbox": list(bbox),
            "page_width": width,
            "page_height": height,
            "method": method,
            **attributes,
        },
    }


def _outline(page, size):
    return _item(page, "page_outline", 1, f"{page}쪽 원본 영역", (0, 0, *size), size)


def _ocr(image, page, size):
    # Bound work before encoding pixels or starting the OCR process.
    if image.has_transparency_data:
        rgba = image.convert("RGBA")
        image = Image.new("RGB", rgba.size, "white")
        image.paste(rgba, mask=rgba.getchannel("A"))
    else:
        image = image.convert("RGB")
    scale = min(1.0, math.sqrt(OCR_PIXELS / (image.width * image.height)))
    if scale < 1:
        image = image.resize(
            (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
        )
    png = io.BytesIO()
    image.save(png, format="PNG")
    try:
        output = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng+kor", "--psm", "11", "tsv"],
            input=png.getvalue(),
            capture_output=True,
            timeout=30,
            check=True,
        )
    except FileNotFoundError:
        return [], [f"p{page}: OCR_UNAVAILABLE"]
    except subprocess.TimeoutExpired:
        return [], [f"p{page}: OCR_TIMEOUT"]
    except subprocess.CalledProcessError:
        return [], [f"p{page}: OCR_FAILED"]

    sx, sy = size[0] / image.width, size[1] / image.height
    items = []
    # Tesseract word boxes are exact raster offsets. Preserve confidence as
    # engine metadata and the quote as a review candidate.
    for row in csv.DictReader(
        io.StringIO(output.stdout.decode("utf-8", "replace")),
        delimiter="\t",
        quoting=csv.QUOTE_NONE,
    ):
        word = (row.get("text") or "").strip()
        if row["level"] != "5" or not word:
            continue
        x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
        bbox = [x * sx, y * sy, (x + w) * sx, (y + h) * sy]
        items.append(
            _item(
                page,
                "ocr",
                len(items) + 1,
                word[:120],
                bbox,
                size,
                word,
                confidence=float(row["conf"]),
            )
        )
        if len(items) >= MAX_ITEMS:
            raise _DocumentError("DOCUMENT_ITEM_LIMIT")
    if items:
        warnings = (
            [f"p{page}: OCR_LANGUAGE_PARTIAL"]
            if b"Failed loading language" in output.stderr
            else []
        )
        return items, warnings
    return [], [f"p{page}: OCR_NO_TEXT"]


def _display_box(rect, crop, rotation, unit):
    left, bottom, right, top = crop
    width, height = right - left, top - bottom

    def transform(x, y):
        dx, dy = x - left, y - bottom
        if rotation == 90:
            return dy * unit, dx * unit
        if rotation == 180:
            return (width - dx) * unit, dy * unit
        if rotation == 270:
            return (height - dy) * unit, (width - dx) * unit
        return dx * unit, (height - dy) * unit

    x0, y0, x1, y1 = rect
    x0, y0 = max(left, x0), max(bottom, y0)
    x1, y1 = min(right, x1), min(top, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    a, b = transform(x0, y0), transform(x1, y1)
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])]


def _table_candidates(layout, page, number, size, unit):
    media, crop = page.get_mediabox(), page.get_bbox()
    rotation = page.get_rotation()
    x0, y0, x1, y1 = _display_box(crop, media, rotation, 1)
    # pdfplumber table cell boxes are top-down and relative to its rotated
    # media box; translate the visible crop to our shared viewer origin.
    left, top = layout.bbox[:2]
    visible = (left + x0, top + y0, left + x1, top + y1)
    region = layout.crop(visible, strict=False)
    if len(region.edges) > 5000:
        return [], [f"p{number}: TABLE_LAYOUT_LIMIT"]
    result = []
    for index, table in enumerate(region.find_tables(), 1):
        if len(table.cells) > 2048:
            return result, [f"p{number}: TABLE_LAYOUT_LIMIT"]
        rows = table.extract()
        if len(rows) < 2 or max(map(len, rows), default=0) < 2:
            continue
        bx, by, ex, ey = table.bbox
        bbox = [
            (bx - visible[0]) * unit,
            (by - visible[1]) * unit,
            (ex - visible[0]) * unit,
            (ey - visible[1]) * unit,
        ]
        quote = "\n".join(" | ".join(cell or "" for cell in row) for row in rows)
        result.append(
            _item(
                number,
                "table_candidate",
                index,
                f"{number}쪽 표 후보 {index}",
                bbox,
                size,
                quote,
                rows=rows,
                review_required=True,
            )
        )
    return result, []


def _pdf_page(page, number, unit, layout):
    width, height = page.get_size()
    if not all(
        math.isfinite(n) and 0 < n <= 1_000_000
        for n in (width, height, unit, width * unit, height * unit)
    ):
        raise _DocumentError("INVALID_PAGE_SIZE")
    size = width * unit, height * unit
    items, warnings = [_outline(number, size)], []
    crop, rotation = page.get_bbox(), page.get_rotation()
    with closing(page.get_textpage()) as text:
        if text.count_chars() > 200_000:
            raise _DocumentError("DOCUMENT_ITEM_LIMIT")
        n = text.count_rects()
        if n > MAX_ITEMS:
            raise _DocumentError("DOCUMENT_ITEM_LIMIT")
        for i in range(n):
            rect = text.get_rect(i)
            bbox = _display_box(rect, crop, rotation, unit)
            if bbox is None:
                continue
            # Restrict quoted text to the *visible* intersection as well.
            clipped = (
                max(rect[0], crop[0]),
                max(rect[1], crop[1]),
                min(rect[2], crop[2]),
                min(rect[3], crop[3]),
            )
            quote = text.get_text_bounded(*clipped).strip()
            if quote:
                partial = clipped != rect
                if partial:
                    warnings.append(f"p{number}: TEXT_CLIPPED ({i + 1})")
                items.append(
                    _item(
                        number,
                        "native_text",
                        i + 1,
                        quote[:120],
                        bbox,
                        size,
                        quote,
                        clipped=partial,
                    )
                )
    if len(items) > 1:
        tables, issues = _table_candidates(layout, page, number, size, unit)
        if layout.images:
            warnings.append(f"p{number}: EMBEDDED_IMAGES_NOT_OCR")
        return items + tables, warnings + issues

    scale = min(2.5, math.sqrt(OCR_PIXELS / (width * height)))
    if max(width, height) * scale > 12000:
        scale = 12000 / max(width, height)
    with closing(page.render(scale=scale)) as bitmap:
        words, warnings = _ocr(bitmap.to_pil(), number, size)
    return items + words, warnings


def _pdf(data):
    try:
        # Reader provides the PDF user unit and encryption status. PDFium
        # rectangles are in the crop box's unrotated PDF canvas units.
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise _DocumentError("PDF_ENCRYPTED")
        with (
            pdfium.PdfDocument(data) as document,
            pdfplumber.open(io.BytesIO(data)) as layout,
        ):
            if len(document) == 0:
                raise _DocumentError("PDF_CORRUPT")
            if len(document) > MAX_PAGES:
                raise _DocumentError("DOCUMENT_PAGE_LIMIT")
            items, warnings = [], []
            for i in range(len(document)):
                with closing(document[i]) as page:
                    values, issues = _pdf_page(
                        page, i + 1, float(reader.pages[i].user_unit), layout.pages[i]
                    )
                items.extend(values)
                warnings.extend(issues)
                if len(items) > MAX_ITEMS:
                    raise _DocumentError("DOCUMENT_ITEM_LIMIT")
            return items, warnings
    except _DocumentError:
        raise
    except Exception as exc:
        raise ValueError("PDF_CORRUPT") from exc


def _image(data):
    try:
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise _DocumentError("IMAGE_SIZE_LIMIT")
            # Match the browser's from-image orientation before recording coordinates.
            upright = ImageOps.exif_transpose(source)
            items, warnings = _ocr(upright, 1, upright.size)
            if getattr(source, "n_frames", 1) > 1:
                warnings.append("IMAGE_FIRST_FRAME_ONLY")
            return [_outline(1, upright.size), *items], warnings
    except Image.DecompressionBombError as exc:
        raise ValueError("IMAGE_SIZE_LIMIT") from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError("IMAGE_CORRUPT") from exc


def parse(data: bytes, kind: str) -> dict:
    if kind == "pdf":
        items, warnings = _pdf(data)
    elif kind == "image":
        items, warnings = _image(data)
    else:
        raise ValueError("UNSUPPORTED_FORMAT")
    return {
        "unit": "pt" if kind == "pdf" else "px",
        "metres_per_unit": None,
        "axis": "y_down",
        "items": items,
        "warnings": warnings,
        "unsupported_count": len(warnings),
    }
