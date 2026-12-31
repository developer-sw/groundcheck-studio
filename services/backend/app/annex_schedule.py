"""Paper-space sign schedules are evidence, never project XY or entrance counts."""

import bisect
import re

from ezdxf.math import Vec3

_SIGN = re.compile(
    r"입구.*(?:표지|안내)|(?:종합|진입).*안내판|entrance.*sign|directory", re.IGNORECASE
)
_COLUMNS = {
    "시설명": "name",
    "품명": "name",
    "기호": "symbol",
    "단위": "unit",
    "수량": "count",
    "비고": "note",
    "규격": "spec",
}


def _cell(e):
    # Preserve paper units, particularly a right-justified quantity. Unlike
    # a site annotation this point must never pass through model calibration.
    d = e.dxf
    if e.dxftype() == "TEXT":
        alignment, point, _ = e.get_placement()
        alignment = alignment.name
        xyz = e.ocs().to_wcs(Vec3(point))
    else:
        xyz, alignment = d.insert, "MTEXT-" + str(d.attachment_point)
    return {
        "handle": d.handle,
        "text": e.plain_text()[:1024],
        "point": [xyz.x, xyz.y],
        "alignment": alignment,
    }


def _fields(elements, name, header):
    """Use column order and text alignment rather than equal cell widths."""
    scale, x, y, row = name
    left = header[0][1]
    if x < left - 2 * scale:
        return {}
    result = {}
    for _, px, py, c in elements:
        if (
            abs(y - py) > scale * 0.76
            or px < left - 1.5 * scale
            or px > header[-1][1] + 14 * scale
        ):
            continue
        col = bisect.bisect_right([h[1] for h in header], px + scale * 0.4) - 1
        # Names are commonly anchored to a left margin before their centered
        # header. Keep the adjacent symbol or specification in its own column.
        field = _COLUMNS[header[max(0, col)][0]]
        if c is row:
            field = "name"
        elif px < x and any(h[0] == "기호" for h in header):
            field = "symbol"
        elif px > x and field == "name" and any(h[0] == "규격" for h in header):
            field = "spec"
        if field in result:
            return {}
        result[field] = c
    return result


def schedule(doc, warnings):
    seen = 0
    for sheet in doc.layouts:
        if sheet.is_modelspace:
            continue
        cells = []
        for e in sheet.query("TEXT MTEXT"):
            seen += 1
            if seen > 50000:
                warnings.add("종이 공간 표 검색 한도 · 표지 근거 일부 보류")
                return
            cell = _cell(e)
            if cell["text"].strip():
                cells.append(
                    (
                        e.dxf.height if e.dxftype() == "TEXT" else e.dxf.char_height,
                        *cell["point"],
                        cell,
                    )
                )
        ordered = [(re.sub(r"\s+", "", c["text"]), x, y, c) for _, x, y, c in cells]
        cols = [c for c in ordered if c[0] in _COLUMNS]
        if len(cols) > 1024:
            warnings.add(f"{sheet.name} · 머리글이 너무 많아 표지 수량 대조 보류")
            continue
        for t in cells:
            scale, x, y, c = t
            name = re.sub(r"\s+", "", c["text"])
            if not _SIGN.search(name) or scale <= 0:
                continue
            seen += len(cells)
            if seen > 500000:
                warnings.add("종이 공간 수량표 대조 한도 초과")
                return
            option = [
                col
                for col in cols
                if _COLUMNS[col[0]] == "name"
                and abs(col[1] - x) <= 6 * scale
                and col[2] > y
            ]
            if not option:
                continue
            _, u, v, _ = min(option, key=lambda p: p[2] - y + abs(p[1] - x))
            header = sorted(
                [
                    h
                    for h in cols
                    if abs(h[2] - v) < scale and -24 * scale < h[1] - u < 80 * scale
                ],
                key=lambda a: a[1],
            )
            fields = [_COLUMNS[a[0]] for a in header]
            if not {"unit", "name", "count"} <= set(fields) or len(fields) != len(
                set(fields)
            ):
                continue
            row = _fields(cells, t, header)
            if not (
                {"unit", "name", "count"} <= row.keys()
                and re.fullmatch(r"\d+(?:[.,]\d+)*", row["count"]["text"].strip())
            ):
                warnings.add(c["handle"] + " · 표지 수량·단위 열 대응 보류")
                continue
            # A matching glyph does not identify a physical installation.
            # Retain exact name matches only as text cross-references.
            other = [
                t.dxf.handle
                for t in doc.modelspace().query("TEXT MTEXT")
                if re.sub(r"\s+", "", t.plain_text()) == name
            ]
            yield {
                "drawing": "facility",
                "layout": sheet.name,
                "headers": [h[3] for h in header],
                **row,
                "placements": other,
            }
