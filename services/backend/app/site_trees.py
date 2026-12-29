"""Read planting XDATA from two immutable drawings, keeping placements separate.

The paper legend supplies a name and independent quantity evidence. Its symbols
are never plants. Only the model's reachable INSERT paths are walked; a shared
planting group key is a source link, not an object identifier or move command.
"""

import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import ezdxf
from ezdxf.math import Matrix44
from ezdxf.xclip import XClip

from .adapters import Unsupported
from .adapters.dxf import (
    MAX_ENTITIES,
    MAX_NESTING,
    MAX_POINTS,
    drawing_units,
    sample_entity,
)
from .adapters.dxf_instances import MAX_INSTANCES, _placements
from .site_editions import CURRENT, cad_reader
from .source_spatial import project_xy
from .store import digest

# A numerical coincidence bound, not field accuracy or a snap radius.
POSITION_EPS_M = 1e-7
_ATTR_CODES = (
    1000,
    1000,
    1070,
    1070,
    1000,
    1000,
    1000,
    1000,
    1000,
    1040,
    1040,
    1040,
    1040,
    1070,
    1070,
    1000,
    1040,
)
_DIMENSION = re.compile(r"([HWBR])([0-9]+(?:[.][0-9]+)?)")


def _spec(value):
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).upper()
    return re.sub("[*X×]", "x", text)


def _measurements(spec):
    # H and W are in metres. R and B are stem measurements, never crown widths.
    attrs = {}
    for part in spec.split("x"):
        m = _DIMENSION.fullmatch(part)
        if not m or m[1] in attrs:
            return {}
        value = float(m[2])
        if not math.isfinite(value) or value <= 0:
            return {}
        attrs[m[1]] = value
    return attrs


def _xdata(item):
    if item.xdata:
        for tags in item.xdata.data.values():
            yield tags[1:]  # first tag is the application identifier


def _attributes(item):
    """Type-check the known tree record prefix before using any field offsets."""
    records = []
    for tags in _xdata(item):
        if tuple(t.code for t in tags[: len(_ATTR_CODES)]) != _ATTR_CODES:
            continue
        values = [t.value for t in tags]
        group, raw, code, spec = values[0], values[4], values[5], _spec(values[15])
        if not group or not code or not spec:
            continue
        records.append((group, raw, code, spec, values[3], values[16]))
    return records[0] if len(records) == 1 else None


def _check_units(docs, matrix):
    scales = [drawing_units(int(doc.header.get("$INSUNITS", 0)))[1] for doc in docs]
    if (
        not scales[0]
        or scales[0] != scales[1]
        or len(matrix) != 9
        or not all(math.isfinite(v) for v in matrix)
        or list(matrix[6:]) != [0, 0, 1]
    ):
        raise ValueError("CAD_UNITS_REQUIRED")
    a, b, _, c, d = matrix[:5]
    scale = scales[0]
    if (
        not all(
            math.isclose(v, scale, rel_tol=1e-8)
            for v in (math.hypot(a, c), math.hypot(b, d))
        )
        or abs(a * b + c * d) > scale * scale * 1e-8
    ):
        raise ValueError("CAD_UNITS_REQUIRED")
    return scale


def _symbol(transform, nominal, scale):
    # The local planting symbol is a unit glyph. Its nominal circle is not
    # the bounding box of its decorative strokes or the surveyed crown.
    x, y = (transform.transform_direction(d) for d in ((1, 0, 0), (0, 1, 0)))
    sx, sy = math.hypot(x.x, x.y) * scale, math.hypot(y.x, y.y) * scale
    if (
        nominal > 0
        and math.isclose(sx, sy, rel_tol=1e-8)
        and abs(x.x * y.x + x.y * y.y) * scale**2 <= sx * sy * 1e-8
    ):
        return sx
    return None


@dataclass
class Plant:
    path: str
    native: tuple[float, float]
    xy: list
    block: str
    code: str
    group: str
    spec: str
    raw_name: str
    habit: str
    symbol: float | None

    @property
    def identity(self):
        return self.code.casefold(), self.spec


def _line(item, parent, scale, reader_version):
    kind = item.dxftype()
    if kind == "LEADER":
        return [parent.transform(v) for v in item.vertices]
    points, shape, _ = sample_entity(
        item, parent, 0.001 / scale, [], {}, cad_reader(reader_version)
    )
    if shape == "polygon" and points and points[-1] != points[0]:
        points.append(points[0])
    return points


def _model(doc, matrix, scale, notes, *, collect_lines, reader_version=CURRENT):
    plants, leaders = [], defaultdict(list)
    visited = set()
    instances = vertices = elements = 0

    def walk(layout, parent, trail, stack):
        nonlocal instances, vertices, elements
        for item in layout:
            elements += 1
            if elements > MAX_ENTITIES * 4:
                raise ValueError("DXF_RESOURCE_LIMIT")
            name = item.dxftype()
            path = trail + item.dxf.handle
            if name != "INSERT":
                if collect_lines and name in {
                    "LWPOLYLINE",
                    "POLYLINE",
                    "LEADER",
                    "LINE",
                }:
                    for tags in _xdata(item):
                        if (
                            tuple(t.code for t in tags) != (1000,) * 4
                            or not tags[0].value
                        ):
                            continue
                        try:
                            points = _line(item, parent, scale, reader_version)
                        except Unsupported as exc:
                            if reader_version == 1:
                                raise
                            notes.add(f"인출선 {path} 판독 보류 · {exc}")
                            continue
                        vertices += len(points)
                        if vertices > MAX_POINTS:
                            raise ValueError("DXF_RESOURCE_LIMIT")
                        if len(points) >= 2:
                            leaders[tags[0].value].append(
                                {
                                    "type": name,
                                    "path": path,
                                    "points": [
                                        project_xy(matrix, (v.x, v.y)) for v in points
                                    ],
                                }
                            )
                continue
            block = item.block()
            if block is None or block.block.is_xref or block.block.is_xref_overlay:
                continue  # do not resolve filesystem references
            did = block.block_record_handle
            if did in stack or len(stack) >= MAX_NESTING:
                raise ValueError("DXF_RESOURCE_LIMIT")
            if XClip(item).has_clipping_path:
                notes.add("잘린 블록은 실제 식재 범위를 확인할 때까지 제외했습니다.")
                continue
            attrs = _attributes(item)
            for cell, transform, point in _placements(item, MAX_INSTANCES - instances):
                instances += 1
                key = path + ("@" + ",".join(map(str, cell)) if cell else "")
                world = Matrix44(transform) @ parent
                if not attrs:
                    placement = (did, tuple(world))
                    if placement in visited:
                        notes.add("같은 정의의 동일 변환 참조를 한 번만 읽었습니다.")
                        continue
                    visited.add(placement)
                    walk(block, world, key + "/", (*stack, did))
                    continue
                group, raw, code, spec, habit, nominal = attrs
                block_name = item.dxf.name
                if not re.search(
                    r"(?:^|[|$])" + re.escape(code) + r"(?:$|_)",
                    block_name,
                    re.IGNORECASE,
                ):
                    notes.add("블록 코드와 식재 속성이 다른 삽입은 검토가 필요합니다.")
                    continue
                # _placements already applied the entity OCS and array shift.
                # Its insertion point is not the transformed block origin.
                pos = parent.transform(point)
                native = pos.x, pos.y
                xy = project_xy(matrix, native)
                if not all(math.isfinite(v) for v in xy):
                    raise ValueError("INVALID_GEOMETRY")
                plants.append(
                    Plant(
                        key,
                        native,
                        xy,
                        block_name,
                        code,
                        group,
                        spec,
                        raw,
                        {0: "evergreen", 1: "deciduous"}.get(habit, "unknown"),
                        _symbol(world, nominal, scale),
                    )
                )

    walk(doc.modelspace(), Matrix44(), "", ())
    return plants, leaders


def _legend(doc, plants, notes):
    """Resolve rows by nearby columns and the actual/credited header order."""
    result = []
    blocks = {p.block.casefold() for p in plants}
    for layout in doc.layouts:
        if layout.is_modelspace:
            continue
        symbols, texts = [], []
        for e in layout:
            if e.dxftype() == "INSERT" and e.dxf.name.casefold() in blocks:
                v = e.ocs().to_wcs(e.dxf.insert)
                symbols.append((v.x, v.y, e))
            elif e.dxftype() in {"TEXT", "MTEXT"}:
                pts, _, value = sample_entity(e, Matrix44(), 0, [], {}, 3)
                h = e.dxf.height if e.dxftype() == "TEXT" else e.dxf.char_height
                texts.append((pts[0].x, pts[0].y, h, value.strip()))
        if len(symbols) * len(texts) > 4_000_000:
            raise ValueError("DXF_RESOURCE_LIMIT")
        for x, y, e in symbols:
            right = min(
                (a for a, b, _ in symbols if a > x and abs(b - y) < 1e-6),
                default=math.inf,
            )
            cells = [
                (a, text)
                for a, b, h, text in sorted(texts)
                if x < a < right and abs(b - y) <= 0.35 * h
            ]
            row = [text for _, text in cells]
            spec = [j for j, s in enumerate(row) if "H" in _measurements(_spec(s))]
            if len(spec) != 1 or spec[0] < 1:
                continue
            j = spec[0]
            fields = {}
            for a, b, _, s in sorted(texts, key=lambda t: (t[1], t[0])):
                if x < a < right and b > y:
                    name = re.sub(r"\s+", "", s)
                    if name in ("실수량", "실제수량", "인정수량"):
                        fields.setdefault("credited" if "인정" in name else "listed", a)
            amounts = {"listed": None, "credited": None}
            # An adjacent summary need not have a legend INSERT. Match only
            # cells within the corresponding header's column, not its totals.
            if len(fields) == 2:
                half = abs(fields["listed"] - fields["credited"]) / 2
                for field, position in fields.items():
                    values = [
                        int(v.replace(",", ""))
                        for a, v in cells[j + 1 :]
                        if abs(a - position) < half
                        and re.fullmatch(r"\d+(?:,\d{3})*", v)
                    ]
                    if len(values) == 1:
                        amounts[field] = values[0]
            if None in amounts.values():
                notes.add("표 수량 열 또는 머리글이 모호해 수량 확정을 보류했습니다.")
            result.append(
                (
                    e.dxf.name.casefold(),
                    {
                        "path": e.dxf.handle,
                        "species": row[j - 1],
                        "spec": _spec(row[j]),
                        "placed": 0,
                        **amounts,
                    },
                )
            )
    return result


def _match(left, right, scale):
    """Remove exact pairs first. A near pair must be unique in both directions."""
    matched = {}
    remaining = {p.path: p for p in right}
    exact = defaultdict(list)
    occupied = Counter((p.identity, p.native) for p in left)
    for p in right:
        exact[p.identity, p.native].append(p)
    for p in left:
        key = (p.identity, p.native)
        candidates = exact[key]
        if len(candidates) == 1 and occupied[key] == 1:
            other = candidates[0]
            matched[p.path] = ("exact", remaining.pop(other.path))

    # Cell size is the floating-point coincidence threshold in *source*
    # units. Comparing original differences avoids cancellation at large origins.
    def cell(p):
        return tuple(math.floor(v * scale / POSITION_EPS_M) for v in p.native)

    grid = defaultdict(list)
    for p in remaining.values():
        grid[p.identity, *cell(p)].append(p)
    neighbors = defaultdict(list)
    claims = Counter()
    visited = 0
    for p in left:
        if p.path in matched:
            continue
        x, y = cell(p)
        for i in (x - 1, x, x + 1):
            for j in (y - 1, y, y + 1):
                for other in grid.get((p.identity, i, j), ()):
                    visited += 1
                    if visited > MAX_POINTS:
                        raise ValueError("DXF_RESOURCE_LIMIT")
                    if math.dist(p.native, other.native) * scale <= POSITION_EPS_M:
                        neighbors[p.path].append(other)
                        claims[other.path] += 1
    for path, options in neighbors.items():
        if len(options) == 1 and claims[options[0].path] == 1:
            matched[path] = ("tolerance", remaining.pop(options[0].path))
        else:
            matched[path] = ("ambiguous", None)
    return matched, list(remaining.values())


def _name(value):
    return (
        value
        if value and value.isprintable() and not re.search(r"[?�]", value)
        else None
    )


def _center(items):
    return [math.fsum(p.xy[i] for p in items) / len(items) for i in (0, 1)]


def _differences(left, remaining, matched, leaders, names):
    """Compare residual point sets, without implying any pairwise moves."""
    groups = defaultdict(lambda: ([], []))
    for p in left:
        if not matched.get(p.path, (None, None))[1]:
            groups[p.group, p.identity][0].append(p)
    for p in remaining:
        groups[p.group, p.identity][1].append(p)
    result = []
    for key, (a, b) in groups.items():
        p = (a or b)[0]
        ambiguous = any(q.path in matched for q in a)
        distance = (
            math.dist(_center(a), _center(b)) if a and b and not ambiguous else None
        )
        result.append(
            {
                "key": "diff-" + digest(key)[:20],
                "species": names.get(p.identity, _name(p.raw_name) or p.code),
                "spec": p.spec,
                "left": [v.path for v in a],
                "right": [
                    {"path": v.path, "xy": v.xy, "raw_name": v.raw_name or None}
                    for v in b
                ],
                "distance_m": distance,
                "leaders": leaders.get(p.group, []),
            }
        )
    return result


def read_trees(primary: Path, secondary: Path, matrix: list[float]) -> dict:
    """Both local sources share a reviewed drawing frame; never fit from plants."""
    docs = [ezdxf.readfile(path, errors="replace") for path in (primary, secondary)]
    return extract_trees(docs, matrix)


def extract_trees(docs, matrix: list[float], *, reader_version=CURRENT) -> dict:
    scale = _check_units(docs, matrix)
    notes = set()
    left, leaders = _model(
        docs[0], matrix, scale, notes, collect_lines=True, reader_version=reader_version
    )
    right, _ = _model(
        docs[1],
        matrix,
        scale,
        notes,
        collect_lines=False,
        reader_version=reader_version,
    )
    legend = _legend(docs[0], left, notes)
    if not legend and _legend(docs[1], right, set()):
        # Both roles can contain exactly the same active glyphs. Only a
        # schedule on the comparison side is inconsistent with this choice.
        raise ValueError("SITE_PLANTING_ROLES")
    rows = defaultdict(list)
    for block, row in legend:
        rows[block, row["spec"]].append(row)
    matched, remaining = _match(left, right, scale)
    trees = []
    names = {}
    for p in left:
        options = rows[p.block.casefold(), p.spec]
        row = options[0] if len(options) == 1 else None
        if row:
            row["placed"] += 1
        else:
            notes.add("대응하는 표 행을 하나로 특정할 수 없는 식재가 있습니다.")
        species = (
            (_name(row["species"]) if row else None) or _name(p.raw_name) or p.code
        )
        names[p.identity] = species
        status, other = matched.get(p.path, ("unmatched", None))
        if p.raw_name != species or (other and other.raw_name != species):
            notes.add(
                "이름이 다르거나 손상된 경우 원문을 보존하고 블록 코드·규격과 표를 대조했습니다."
            )
        if other and other.group != p.group:
            notes.add(
                "같은 위치·코드·규격이지만 도면 간 연결 키가 다른 식재가 있습니다."
            )
        attrs = _measurements(p.spec)
        trees.append(
            {
                "path": p.path,
                "xy": p.xy,
                "block": p.block,
                "species": species,
                "raw_name": p.raw_name or None,
                "spec": p.spec,
                "group": p.group,
                "habit": p.habit,
                "height_m": attrs.get("H"),
                "width_m": attrs.get("W"),
                "symbol_m": p.symbol,
                "schedule": row["path"] if row else None,
                "match_path": other.path if other else None,
                "match_xy": other.xy if other else None,
                "match": status,
            }
        )
    if any(row["listed"] != row["placed"] for _, row in legend):
        notes.add(
            "배치 수와 표 실수량이 일치하지 않거나 수량이 불명확한 행이 있습니다."
        )
    if any(t["symbol_m"] is None for t in trees):
        notes.add("비균일 배율 또는 기호 크기 근거 부족으로 일부 지름은 미확인입니다.")
    if not trees or not right:
        notes.add("한쪽 도면에서 식재 속성이 있는 유효한 교목 배치를 찾지 못했습니다.")
    notes.add(
        "배치도와 비교도의 미대응 위치는 그룹별 점 집합입니다. 개별 이동이나 도면 선후 관계는 미확인입니다."
    )
    return {
        "trees": trees,
        "schedule": [row for _, row in legend],
        "differences": _differences(left, remaining, matched, leaders, names),
        "tree_notes": sorted(notes),
    }
