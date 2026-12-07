"""Layer results use local metre/Z-up geometry. A missing input stays explicit."""

import json
from uuid import NAMESPACE_URL, uuid5

from .store import digest


def feature(
    key,
    label,
    value,
    unit,
    formula,
    *,
    entity_ids=(),
    geometry=None,
    overlays=(),
    evidence_ids=(),
    assumptions=(),
    missing=(),
    outcome=None,
    threshold=None,
    at=None,
    identity=None,
    state=None,
):
    ids = list(dict.fromkeys(entity_ids))
    # Convert numeric tuples from the geometry kernels to contract JSON arrays.
    geometry, overlays = json.loads(json.dumps([geometry, list(overlays)], allow_nan=False))
    fid = str(uuid5(NAMESPACE_URL, digest([key, ids, at, geometry, identity])))
    return {
        "feature_id": fid,
        "label": label,
        "metric": {
            "key": key,
            "value": value,
            "unit": unit,
            "definition": formula,
            "state": state or ("unknown" if value is None else "computed"),
            "missing_inputs": list(dict.fromkeys(missing)),
        },
        "outcome": outcome or ("unknown" if value is None else "computed"),
        "geometry": geometry,
        "overlays": list(overlays),
        "entity_ids": ids,
        "evidence_ids": sorted(set(evidence_ids)),
        "assumptions": list(assumptions),
        "threshold_value": threshold,
        "observed_at": at,
    }


def geojson(shape):
    if shape["type"] == "polygon":
        return {"type": "Polygon", "coordinates": shape["rings"]}
    return {
        "type": {"point": "Point", "polyline": "LineString"}[shape["type"]],
        "coordinates": shape["coordinates"],
    }


def parts(geo):
    """Retain disconnected pieces and polygon holes in the canonical overlay."""
    if not geo:
        return []
    kind = geo["type"]
    if kind == "GeometryCollection":
        return [part for g in geo["geometries"] for part in parts(g)]
    if not geo.get("coordinates"):
        return []
    if kind.startswith("Multi"):
        return [
            part
            for coords in geo["coordinates"]
            for part in parts({"type": kind[5:], "coordinates": coords})
        ]
    field = "rings" if kind == "Polygon" else "coordinates"
    return [
        {
            "type": {"Polygon": "polygon", "Point": "point", "LineString": "polyline"}[kind],
            field: geo["coordinates"],
        }
    ]
