"""Read sheet-local role evidence. Never resolve an external drawing or filename."""

import math
import re
import unicodedata
from collections import Counter

from .store import Problem

VERSION = 1
LABEL = {
    "green": "구적도",
    "primary": "교목도",
    "planting": "관목·초화도",
    "facility": "시설물계획도",
}
# Titles identify the design subject. A second, independent schedule or
# category heading must substantiate it. Tree glyphs occur on multiple plans.
_PLANTS = r"(?:상록|낙엽)?(?:교목|관목|초화|화초|지피)(?:류)?"
_PLAN = (
    r"(?:식재계획도|식재도)[\(【\[]?(?P<plants>"
    + _PLANTS
    + r"(?:[·,./+및]+"
    + _PLANTS
    + r")*)[\)】\]]?"
)
_TITLES = {
    "green": r"(?:조경|녹지|식재)?(?:면적)?구적도|조경면적산출도|LANDSCAPEAREA(?:PLAN|DIAGRAM)",
    "primary": r"교목(?:식재)?(?:계획)?도|TREE(?:PLANTING)?PLAN",
    "planting": r"(?:관목|초화|지피)(?:식재)?(?:계획)?도|(?:SHRUB|GROUNDCOVER|PERENNIAL)(?:PLANTING)?PLAN",
    "facility": r"(?:조경)?시설물?(?:배치|계획)도|(?:SITE)?(?:FACILITIES|FURNITURE|EQUIPMENT)PLAN",
}
_HEADERS = {
    "green": r"(?:조경|녹지|식재|자연지반|인공지반)(?:면적)?(?:산출|구적|계산)표|LANDSCAPEAREASCHEDULE",
    "primary": r"(?:상록|낙엽|침엽|활엽)교목(?:합계)?|교목(?:수량|산출|규격)표|TREESCHEDULE",
    "planting": r"(?:상록|낙엽)관목(?:합계)?|(?:관목|초화|지피)(?:류)?(?:수량|산출|규격)표|(?:SHRUB|GROUNDCOVER|PERENNIAL)SCHEDULE",
    "facility": r"시설물?(?:수량|산출|규격|일람)표|(?:FACILITIES|FURNITURE|EQUIPMENT)SCHEDULE",
}
_NUMBER = re.compile(r"[A-Z가-힣]{1,12}[-.]\d{1,8}(?:[-.]\w+)?$")


def _plain(text):
    return re.sub(r"[\s\u200b\ufeff]+", "", unicodedata.normalize("NFKC", text)).upper()


def _subjects(text):
    # Restrict matches to complete headings. A note pointing to a different
    # sheet ("…계획도 참조") cannot authenticate this sheet's subject.
    text = re.sub(r"^(?:도면명|DRAWINGTITLE)[:：]?", "", text)
    text = re.sub(r"\(\d{1,4}(?:/\d{1,4})?\)$", "", text)
    if match := re.fullmatch(_PLAN, text):
        plants = match["plants"]
        if "교목" in plants:
            yield "primary"
        if re.search("관목|초화|지피|화초", plants):
            yield "planting"
    else:
        yield from (
            role for role, pattern in _TITLES.items() if re.fullmatch(pattern, text)
        )


def _sheet_text(doc, layout):
    from ezdxf.lldxf import const

    # Prefer active paper over model-space annotations. Only visit reachable
    # local blocks. Unused definitions, xrefs and invisible defaults are not
    # evidence for this sheet. A shared title block may use INSERT attributes.
    visited = set()
    remaining = 100_000

    def walk(items, depth):
        nonlocal remaining
        if depth > 12:
            raise ValueError("DXF_RESOURCE_LIMIT")
        for item in items:
            remaining -= 1
            if remaining < 0:
                raise ValueError("DXF_RESOURCE_LIMIT")
            if item.dxf.get("invisible", 0):
                continue
            try:
                layer = doc.layers.get(item.dxf.layer)
                if layer.is_off() or layer.is_frozen():
                    continue
            except const.DXFTableEntryError:
                continue
            kind = item.dxftype()
            if kind == "INSERT":
                block = item.block()
                if block is None or block.block.is_xref or block.block.is_xref_overlay:
                    continue
                yield from walk(item.attribs, depth + 1)
                if block.name not in visited:
                    visited.add(block.name)
                    yield from walk(block, depth + 1)
            elif kind in ("TEXT", "MTEXT", "ATTRIB"):
                if kind == "ATTRIB" and item.is_invisible:
                    continue
                value = _plain(item.plain_text()[:1024])
                if value:
                    yield item.dxf.handle, value

    yield from walk(layout, 0)


def _model_features(model):
    """Count reachable definition content once. These are not quantities."""
    from .site_trees import _attributes

    seen, counts = set(), Counter()
    pending = [model]
    while pending:
        for item in pending.pop():
            counts[item.dxftype()] += 1
            if item.dxftype() != "INSERT":
                continue
            block = item.block()
            if block is None or block.block.is_xref or block.block.is_xref_overlay:
                continue
            if _attributes(item) is not None:
                counts["plant_records"] += 1
            elif block.name not in seen:
                seen.add(block.name)
                pending.append(block)
    return counts


def inspect_sheet(doc):
    """Return small, reviewable evidence, independent of the requested slot."""
    from ezdxf.units import M, conversion_factor

    from .site_parser import registration

    scale = conversion_factor(doc.units, M) if doc.units else 0
    if not scale or not math.isfinite(scale):
        raise ValueError("CAD_UNITS_REQUIRED")
    reference = registration(doc, scale)
    model = doc.modelspace()
    active = doc.layouts.active_layout()
    texts = list(_sheet_text(doc, active))
    if not texts:
        active = model
        texts = list(_sheet_text(doc, model))
    titles, headers, numbers, common = {}, {}, [], []
    markers = []
    for handle, text in texts:
        marker = f"{handle} · {text[:100]}"
        matches = list(_subjects(text))
        if matches:
            for role in matches:
                titles.setdefault(role, marker)
            if len(markers) < 12:
                markers.append(marker)
            # Never let one string satisfy both evidence requirements.
            continue
        if _NUMBER.fullmatch(text) and len(numbers) < 4:
            numbers.append(marker)
        if text == "수목수량표" and not common:
            common.append(marker)
        for role, pat in _HEADERS.items():
            if re.fullmatch(f"(?:{pat})" + r"(?:\([^()]{1,40}\))?", text):
                headers.setdefault(role, marker)
                if len(markers) < 12:
                    markers.append(marker)

    shapes = _model_features(model)
    subjects = set(titles) | set(headers)
    detected = next(iter(subjects)) if len(subjects) == 1 else None
    evidence = list(
        dict.fromkeys([*titles.values(), *headers.values(), *common, *markers])
    )
    return {
        "sheet": active.name,
        "numbers": numbers,
        "markers": evidence,
        "titles": sorted(titles),
        "headings": sorted(headers),
        "detected_role": detected,
        "xref": reference,
        "metres_per_unit": scale,
        "tree_records": shapes["plant_records"],
        "hatches": shapes["HATCH"],
        "inserts": shapes["INSERT"],
        "polylines": shapes["POLYLINE"] + shapes["LWPOLYLINE"],
    }


def read_sheet(path):
    import ezdxf

    # ezdxf honours $DWGCODEPAGE and DXF Unicode escapes. Never infer a
    # missing Korean heading from the filename if the text is unreadable.
    return inspect_sheet(ezdxf.readfile(path, errors="strict"))


def classify(slot, facts):
    titles, headings = set(facts["titles"]), set(facts["headings"])
    if (titles | headings) - {slot}:
        other = "·".join(LABEL[r] for r in sorted((titles | headings) - {slot}))
        status = "conflict"
        reason = (
            f"{LABEL[slot]} 자리에 {other} 근거가 있습니다. 표제와 본문을 대조하세요."
        )
    elif not titles or not headings:
        status = "unverified"
        missing = "표제의 도면명" if not titles else "역할별 산출표 또는 분류 표제"
        reason = f"{LABEL[slot]}의 {missing} 근거가 부족합니다. 활성 시트와 원본을 확인하세요."
    else:
        status, reason = "verified", f"{LABEL[slot]} 도면명과 본문 일치"
    return {"role": slot, "status": status, "reason": reason, **facts}


def require(checks):
    for status, code in [
        ("conflict", "SITE_ROLE_CONFLICT"),
        ("unverified", "SITE_ROLE_UNVERIFIED"),
    ]:
        reasons = [c["reason"] for c in checks if c["status"] == status]
        if reasons:
            raise Problem(422, code, " ".join(reasons))
