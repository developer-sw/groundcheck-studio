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

    roles = ("base", "green", "primary", "planting", "facility")
    paths = {role: source.parent / (role + ".dxf") for role in roles}
    with ZipFile(source) as z:
        matrix = json.loads(z.read("matrix"))
        for role, path in paths.items():
            path.write_bytes(z.read(role))
    scale = math.hypot(matrix[0], matrix[3])
    refs = set()
    bearings = {}

    def registered(path):
        # Inspect the very same document consumed by the ground reader.
        # Never retain all five decoded drawings or follow an XREF path.
        doc = ezdxf.readfile(path)
        role = path.stem
        if role != "base":
            refs.add(registration(doc, scale))
            if len(refs) > 1:
                raise ValueError("CAD_XREF_MISMATCH")
        bearings[role] = read_bearings(doc, role, matrix)
        return doc

    # The two tree inputs have an explicit replacement policy for malformed
    # legacy names. Keep that decode separate from the survey evidence.
    registered(paths["primary"])
    ground = read_ground(
        paths["base"],
        paths["green"],
        paths["planting"],
        paths["facility"],
        matrix,
        reader=registered,
    )
    trees = read_trees(paths["primary"], paths["planting"], matrix)
    return {
        **trees,
        **ground,
        "bearings": [item for role in roles for item in bearings[role]],
    }
