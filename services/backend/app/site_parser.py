"""Isolated drawing-set reader. XREF names are compared, never opened."""

import json
import math
from pathlib import Path
from zipfile import ZipFile

import ezdxf

from .site_editions import ANNEX_VIEW, CURRENT, PLAN_VIEW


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


def read_study(source: Path, *, reader_version=CURRENT):
    from .annex_plan import Collector
    from .site_bearings import read_bearings
    from .site_ground import read_ground
    from .site_ink import PlanReview
    from .site_trees import extract_trees

    roles = ("base", "green", "primary", "planting", "facility")
    paths = {role: source.parent / (role + ".dxf") for role in roles}
    with ZipFile(source) as z:
        matrix = json.loads(z.read("matrix"))
        inspect_plan = "plan_review" in z.namelist() and z.read(
            "plan_review"
        ) == PLAN_VIEW.encode("ascii")
        inspect_annex = (
            inspect_plan
            and "annex" in z.namelist()
            and z.read("annex") == ANNEX_VIEW.encode("ascii")
        )
        for role, path in paths.items():
            path.write_bytes(z.read(role))
    scale = math.hypot(matrix[0], matrix[3])
    refs = set()
    bearings = {}
    annex = Collector(matrix) if inspect_annex else None

    def registered(path, doc=None):
        # Inspect the very same document consumed by the ground reader.
        # Never retain all five decoded drawings or follow an XREF path.
        if doc is None:
            doc = ezdxf.readfile(path)
        role = path.stem
        if role != "base":
            refs.add(registration(doc, scale))
            if len(refs) > 1:
                raise ValueError("CAD_XREF_MISMATCH")
        bearings[role] = read_bearings(doc, role, matrix)
        if annex:
            annex.read(role, doc)
        return doc

    # Valid text has identical strict, survey and replacement decodes. When
    # strict decoding fails, preserve BOTH historic error-handling policies.
    shared = {}

    def planting_reader(path):
        try:
            doc = trees_doc = ezdxf.readfile(path, errors="strict")
        except UnicodeDecodeError:
            doc = ezdxf.readfile(path)
            trees_doc = ezdxf.readfile(path, errors="replace")
        registered(path, doc)
        if path == paths["planting"]:
            shared[path] = doc
        return trees_doc

    trees = extract_trees(
        [planting_reader(paths[role]) for role in ("primary", "planting")],
        matrix,
        reader_version=reader_version,
    )

    def ground_reader(path):
        return shared.pop(path) if path in shared else registered(path)

    # A process already serving a prior contract may launch a fresh
    # parser. Return the previous shape until the caller opts in.
    evidence = PlanReview(matrix) if inspect_plan else None
    ground = read_ground(
        paths["base"],
        paths["green"],
        paths["planting"],
        paths["facility"],
        matrix,
        reader=ground_reader,
        evidence=evidence,
        annex=annex,
        reader_version=reader_version,
    )
    return {
        **trees,
        **ground,
        **({"plan_review": evidence.result()} if evidence else {}),
        **({"annex": annex.result(evidence.areas)} if annex else {}),
        "bearings": [item for role in roles for item in bearings[role]],
    }
