"""Read ruled paper-space facility schedules without inferring missing counts.

Paper coordinates, original cells and legends stay in their layout. In
particular a block in the key column is never another site placement.
"""

import bisect
import math
import re
from collections import defaultdict
from itertools import pairwise

from ezdxf.math import Matrix44

from .adapters.dxf import Unsupported
from .adapters.dxf_instances import _placements
from .adapters.exterior_plan import _step
from .annex_schedule import _COLUMNS, _cell
from .street_ink import _require


def compact(text):
    return re.sub(r"\s+", "", text).casefold()


def _rules(sheet):
    horizontal, vertical = [], []
    for ent in sheet.query("LINE LWPOLYLINE"):
        if ent.dxftype() == "LINE":
            a, b = ent.dxf.start, ent.dxf.end
        elif len(ent) == 2 and not ent.has_arc:
            a, b = ent.vertices_in_wcs()
        else:
            continue
        if abs(a.y - b.y) < 1.0e-6:
            horizontal.append((a.y, min(a.x, b.x), max(a.x, b.x)))
        elif abs(a.x - b.x) < 1.0e-6:
            vertical.append((a.x, min(a.y, b.y), max(a.y, b.y)))
        _require(len(horizontal) + len(vertical) < 50000)
    return horizontal, vertical


def _distinct(values, eps):
    chosen = []
    for a in sorted(values):
        if not chosen or a - chosen[-1] > eps:
            chosen.append(a)
    return chosen


def _legend(parent, scale, definition, warnings):
    block = parent.block()
    if block is None or block.block.is_xref or parent.mcount != 1:
        warnings.append(parent.dxf.handle + " · 기호 외부 참조·다중 배치 보류")
        return None
    cell, packed, origin = next(iter(_placements(parent, 1)))
    matrix = Matrix44(packed)
    key = {
        "placement": _step(parent, block, cell, packed),
        "name": parent.dxf.name,
        "point": list(origin)[:2],
        "strokes": [],
    }
    # Only a paper legend preview. Do not calibrate a paper unit as metres.
    basis = max(
        math.hypot(*matrix.transform_direction(a)) for a in ((1, 0, 0), (0, 1, 0))
    )
    if not basis:
        return key
    skipped = set()
    size = 0
    try:
        for path, info in definition(block, scale * 0.001 / basis, skipped=skipped):
            size += len(path)
            _require(size <= 40000)
            key["strokes"].append(
                {
                    "handle": info["handle"],
                    "path": [list(p)[:2] for p in matrix.transform_vertices(path)],
                }
            )
    except (ValueError, Unsupported, ArithmeticError):
        skipped.add(parent.dxf.handle)
    if skipped:
        warnings.append(
            parent.dxf.handle + " · 기호 일부 판독 보류. 종이 공간 원문을 확인하세요."
        )
    return key


def _read(sheet, scale, header, cells, rules, definition, warnings):
    x, y = header["point"]
    eps = 0.05 * scale
    horizontal, vertical = rules
    options = [
        line
        for line in horizontal
        if line[1] < x < line[2] and y < line[0] < y + 3 * scale
    ]
    if not options:
        return
    top, left, right = min(options)
    ys = _distinct(
        [
            v
            for v, l, r in horizontal
            if v <= top and max(abs(l - left), abs(r - right)) <= eps
        ],
        eps,
    )[::-1]
    if len(ys) < 3 or not ys[1] < y:
        return
    for i, (u, v) in enumerate(pairwise(ys)):
        if u - v > 6 * scale:
            ys = ys[: i + 1]
            break
    if len(ys) < 3:
        return
    xs = _distinct(
        [
            left,
            right,
            *[
                u
                for u, a, b in vertical
                if left < u < right and a <= ys[-1] + eps and b >= ys[1] - eps
            ],
        ],
        eps,
    )
    _require(len(xs) <= 128 and len(ys) <= 1000)

    def slot(point):
        a, b = point
        if not (left < a < right and ys[-1] < b < top):
            return None
        j = bisect.bisect_right(xs, a) - 1
        i = len(ys) - bisect.bisect_right(ys[::-1], b) - 1
        if min(a - xs[j], xs[j + 1] - a, ys[i] - b, b - ys[i + 1]) < eps * 0.01:
            return None
        return i, j

    grid = defaultdict(list)
    for _, c in cells:
        ij = slot(c["point"])
        if ij is not None:
            grid[ij].append(c)
    keys = []
    headers = []
    for j in range(len(xs) - 1):
        hits = grid[0, j]
        if len(hits) != 1:
            return
        key = _COLUMNS.get(compact(hits[0]["text"]))
        if not key or key in keys:
            return
        keys.append(key)
        headers += hits
    if not {"name", "unit", "count"}.issubset(keys):
        return
    title = [
        c
        for _, c in cells
        if left <= c["point"][0] <= right
        and top < c["point"][1] < top + 4 * scale
        and re.search(r"(?:수량|산출|시설물).*표", compact(c["text"]))
    ]
    legends = defaultdict(list)
    for ref in sheet.query("INSERT"):
        xy = ref.ocs().to_wcs(ref.dxf.insert)
        ij = slot((xy.x, xy.y))
        if ij and keys[ij[1]] == "symbol":
            legends[ij[0]].append(ref)
    rows = []
    for i in range(1, len(ys) - 1):
        if any(len(grid[i, j]) > 1 for j in range(len(keys))):
            warnings.append(f"{header['handle']} · {i}행 중복 셀. 수량 연결 보류")
            continue
        fields = {k: grid[i, j][0] for j, k in enumerate(keys) if grid[i, j]}
        if "name" not in fields:
            if fields:
                warnings.append(f"{header['handle']} · {i}행 시설명 누락")
            continue
        q = fields.get("count", {}).get("text", "").strip()
        row = {
            "order": i,
            **fields,
            "quantity": int(q)
            if re.fullmatch(r"[0-9]{1,9}", q) and fields.get("unit")
            else None,
            "legends": [],
            "facilities": [],
            "contexts": [],
            "references": [],
        }
        for symbol in legends[i]:
            icon = _legend(symbol, scale, definition, warnings)
            if icon:
                row["legends"].append(icon)
        rows.append(row)
    book = {"layout": sheet.name, "headers": headers, "xs": xs, "ys": ys, "rows": rows}
    if len(title) == 1:
        book["title"] = title[0]
    return book


def books(doc, definition, warnings):
    budget = 0
    for sheet in doc.layouts:
        if sheet.is_modelspace:
            continue
        cells = []
        for e in sheet.query("TEXT MTEXT"):
            cell = _cell(e)
            if cell["text"].strip():
                cells.append(
                    (e.dxf.height if e.dxftype() == "TEXT" else e.dxf.char_height, cell)
                )
        rules = _rules(sheet)
        seen = set()
        for scale, header in cells:
            if scale <= 0 or _COLUMNS.get(compact(header["text"])) != "name":
                continue
            budget += len(cells) + sum(map(len, rules)) + len(sheet)
            _require(budget < 1000000)
            record = _read(sheet, scale, header, cells, rules, definition, warnings)
            if record and header["handle"] not in seen:
                seen.add(header["handle"])
                yield record
            else:
                warnings.append(
                    header["handle"] + " · 시설 표 격자·단위·수량 열을 확인하세요."
                )


def measured_rows(books, kind):
    """Feed only unambiguous numeric cells back to the older comparison."""
    rows = defaultdict(list)
    for book in books:
        for row in book["rows"]:
            name = row["name"]
            family = kind(name["text"])
            if family and row["quantity"] is not None:
                rows[family].append(
                    (
                        name["text"].strip(),
                        row["quantity"],
                        name["handle"],
                        row["count"]["handle"],
                    )
                )
    return rows


def paper_hatches(doc, books):
    """Only a complete, single-cell paper loop is a legend. Never a model placement."""
    from .annex_ink import occurrence

    identity = [1, 0, 0, 0, 1, 0, 0, 0, 1]
    remaining = 200000
    for book in books:
        xs, ys = book["xs"], book["ys"]
        columns = [
            j
            for j, c in enumerate(book["headers"])
            if _COLUMNS.get(compact(c["text"])) == "symbol"
        ]
        if len(columns) != 1:
            continue
        j = columns[0]
        sheet = doc.layouts.get(book["layout"])
        entries = {r["order"]: r for r in book["rows"]}
        for ent in sheet.query("HATCH"):
            remaining -= 1
            _require(remaining > 0)
            if len(ent.paths) != 1:
                continue
            try:
                item = occurrence(
                    ent, identity, "paper", "종이 범례", drawing="facility"
                )
            except (ValueError, ArithmeticError, Unsupported):
                continue
            if not item.get("area_m2") or not item["source"]["closed"]:
                continue
            pts = item["points"]
            remaining -= len(pts)
            _require(remaining > 0)
            x, y = zip(*pts, strict=True)
            i = len(ys) - bisect.bisect_right(ys[::-1], max(y)) - 1
            if (
                i in entries
                and xs[j] < min(x) <= max(x) < xs[j + 1]
                and ys[i + 1] < min(y) <= max(y) < ys[i]
            ):
                yield {
                    "layout": book["layout"],
                    "cell": entries[i]["name"]["handle"],
                    "source": item["source"],
                    "points": pts,
                    "pattern": item["hatch"]["pattern"],
                }
