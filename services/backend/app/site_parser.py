"""Isolated drawing-set reader. XREF names are compared, never opened."""

import json
import math
from pathlib import Path
from zipfile import ZipFile

import ezdxf


def registration(doc, scale):
    from ezdxf.units import M, conversion_factor

    if not doc.units or not math.isclose(
        conversion_factor(doc.units, M), scale, rel_tol=1e-6
    ):
        raise ValueError("CAD_UNITS_REQUIRED")
    refs = []
    for insert in doc.modelspace().query("INSERT"):
        block = doc.blocks.get(insert.dxf.name)
        if block is not None and block.block.is_xref:
            refs.append(insert)
    if len(refs) != 1 or refs[0].mcount != 1:
        raise ValueError("CAD_COMMON_XREF_REQUIRED")
    m = refs[0].matrix44()
    for pt in ((0, 0, 0), (1, 0, 0), (0, 1, 0)):
        if math.dist(m.transform(pt), pt) > 1e-9:
            raise ValueError("CAD_XREF_TRANSFORM_REQUIRED")
    return refs[0].dxf.name.casefold()


def read_study(source: Path):
    from .site_bearings import read_bearings
    from .site_ground import read_ground
    from .site_trees import read_trees

    files, bearings = [], []
    with ZipFile(source) as z:
        matrix = json.loads(z.read("matrix"))
        scale = math.hypot(matrix[0], matrix[3])
        refs = set()
        for name in ("base", "green", "primary", "planting", "facility"):
            path = source.parent / (name + ".dxf")
            path.write_bytes(z.read(name))
            files.append(path)
            doc = ezdxf.readfile(path)
            if name != "base":
                refs.add(registration(doc, scale))
            bearings.extend(read_bearings(doc, name, matrix))
            del doc
    if len(refs) != 1:
        raise ValueError("CAD_XREF_MISMATCH")
    base, green, primary, planting, facility = files
    trees = read_trees(primary, planting, matrix)
    ground = read_ground(base, green, planting, facility, matrix)
    return {**trees, **ground, "bearings": bearings}
