"""Orthographic sunlight on the approved local XY plane (metres, relative Z=0).

Azimuth runs clockwise from +Y. Rays travel towards the source, swept areas
in the opposite direction. A tangent to a closed wall or roof counts as contact.
EPS_M applies to wall/roof contact and simultaneous hits, not CAD repair.
No GPU mesh, facade, tree radius or triangulated display outline is a caster.
"""

import math
from dataclasses import dataclass

import numpy as np
import shapely as shp
from shapely.affinity import translate
from shapely.errors import GEOSException

from .building_height import resolve_building
from .height_zones import build_mesh
from .site_regions import coordinates
from .store import Problem

EPS_M = 1e-8
# Bound scratch arrays, including for many samples at once. All arithmetic
# stays in float64. Large world origins are removed before taking cross products.
BATCH_CELLS = 160_000


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _xy(p):
    return isinstance(p, (list, tuple)) and len(p) == 2 and all(map(_number, p))


def _polygon(rings):
    if not rings or not all(
        len(r) >= 4 and r[0] == r[-1] and all(map(_xy, r)) for r in rings
    ):
        raise ValueError("INVALID_POLYGON")
    p = shp.Polygon(rings[0], rings[1:])
    if p.is_empty or not p.is_valid or not math.isfinite(p.area) or p.area <= 0:
        raise ValueError("INVALID_POLYGON")
    return shp.remove_repeated_points(p)


@dataclass(frozen=True)
class Zone:
    entity_id: str
    zone_id: str | None
    roof_m: float
    polygon: shp.Polygon

    @property
    def rings(self):
        return coordinates(self.polygon)[0]


def _building_zones(e, flat):
    eid = e["entity_id"]
    if not eid or e["geometry"]["type"] != "polygon" or e.get("derived_mesh_asset_id"):
        raise ValueError("UNSUPPORTED_BUILDING_GEOMETRY")
    p = _polygon(e["geometry"]["rings"])
    h = resolve_building(e)
    if h["conflict"]:
        raise ValueError("HEIGHT_CONFLICT")
    if h["base_m"] not in (None, 0):
        raise ValueError("NONZERO_BASE")
    data = e.get("height_zones")
    if data is None:
        if not h["height_m"] or not _number(h["height_m"]):
            raise ValueError("MISSING_HEIGHT")
        return [Zone(eid, None, h["height_m"], p)]
    if (
        e.get("cad_class") != "building"
        or h["height_m"] is not None
        or data["state"] != "assumed"
        or data["base_m"] != 0
    ):
        raise ValueError("UNSUPPORTED_HEIGHT_ZONES")

    # Run the save/export validator again, including coverage and cut checks.
    # Rendering triangles can be ordered differently between GEOS versions.
    verified = build_mesh(e)
    if not math.isclose(
        verified["volume_m3"], data["mesh"]["volume_m3"], rel_tol=1e-10
    ):
        raise ValueError("STALE_HEIGHT_ZONES")
    heights = {z["zone_id"]: z["floor_height_m"] * z["floors"] for z in data["zones"]}
    roofs = {
        f["zone_id"]: f["vertices"]
        for f in data["mesh"]["faces"]
        if f["kind"] == "roof"
    }
    if roofs.keys() != heights.keys() or any(
        not k
        or not vs
        or not all(math.isclose(v[2], heights[k], abs_tol=EPS_M) for v in vs)
        for k, vs in roofs.items()
    ):
        raise ValueError("STALE_HEIGHT_ZONES")
    high = max(heights.values())
    return [
        Zone(
            eid,
            z["zone_id"],
            high if flat else heights[z["zone_id"]],
            _polygon(z["rings"]),
        )
        for z in data["zones"]
    ]


def building_zones(entity, *, flat=False):
    """The CAD study and E08 share validation, not their receiver definitions."""
    try:
        return _building_zones(entity, flat)
    except (
        KeyError,
        TypeError,
        IndexError,
        Problem,
        OverflowError,
        GEOSException,
    ) as exc:
        raise ValueError("INVALID_BUILDING") from exc


def _direction(azimuth, altitude):
    if not _number(azimuth) or not _number(altitude) or not -90 <= altitude <= 90:
        raise ValueError("INVALID_SOLAR_ANGLE")
    # Exact axes also avoid micron-thin side polygons at cardinal directions.
    a = math.radians(azimuth % 360)
    x, y = math.sin(a), math.cos(a)
    slope = math.inf if altitude == 90 else math.tan(math.radians(altitude))
    return 0 if abs(x) < 1e-15 else x, 0 if abs(y) < 1e-15 else y, slope


def _edges(polygon):
    rings = [np.asarray(r.coords) for r in (polygon.exterior, *polygon.interiors)]
    return np.concatenate([np.stack((r[:-1], r[1:]), axis=1) for r in rings])


def _sweep(z, dx, dy):
    """Union the caps and swept wall faces, including the courtyard walls."""
    p = z.polygon
    if not dx and not dy:
        return p
    edges = _edges(p)
    delta = edges[:, 1] - edges[:, 0]
    wall = edges[delta[:, 0] * dy != delta[:, 1] * dx]
    quads = np.concatenate((wall, wall[:, ::-1] + (dx, dy)), axis=1)
    walls = shp.polygons(quads)
    return shp.union_all([p, translate(p, dx, dy), *walls[shp.area(walls) > 0]])


class SolarModel:
    def __init__(self, entities, site_polygons, *, flat=False):
        buildings = [e for e in entities if e["kind"] == "building"]
        if not buildings or len({e["entity_id"] for e in buildings}) != len(buildings):
            raise ValueError("INVALID_BUILDING_SET")
        self.zones = sorted(
            [z for e in buildings for z in building_zones(e, flat=flat)],
            key=lambda z: (z.entity_id, z.zone_id or ""),
        )
        self.site = shp.union_all([_polygon(p) for p in site_polygons])
        if self.site.is_empty:
            raise ValueError("MISSING_SITE")
        self.footprints = shp.union_all([z.polygon for z in self.zones])
        self.ground = self.site.difference(self.footprints)
        shp.prepare(self.site)
        shp.prepare(self.footprints)
        x0, y0, x1, y1 = shp.total_bounds([self.site, self.footprints])
        self._span = math.hypot(x1 - x0, y1 - y0) + 1
        edges = [_edges(z.polygon) for z in self.zones]
        self._starts = np.cumsum([0, *map(len, edges[:-1])])
        self._ax, self._ay = np.concatenate(edges)[:, 0].T
        self._bx, self._by = np.concatenate(edges)[:, 1].T
        self._heights = np.array([z.roof_m for z in self.zones])
        self._batch = max(1, BATCH_CELLS // len(self._ax))

    def _points(self, points):
        xy = np.array(
            [p if _xy(p) else (np.nan, np.nan) for p in points], float
        ).reshape(-1, 2)
        reasons = np.full(len(xy), None, dtype=object)
        reasons[~shp.intersects_xy(self.site, *xy.T)] = "OUTSIDE_SITE"
        reasons[shp.intersects_xy(self.footprints, *xy.T)] = "ON_BUILDING"
        reasons[~np.isfinite(xy).all(axis=1)] = "INVALID_POINT"
        return xy, reasons

    def _distances(self, xy, uv):
        # Project endpoints into each ray's along/across basis. Count tangencies
        # and collinear edges by considering both endpoints independently.
        x, y = xy.T[:, :, None]
        u, v = uv.T[:, :, None]
        ax, ay, bx, by = self._ax - x, self._ay - y, self._bx - x, self._by - y
        a, b = ay * u - ax * v, by * u - bx * v
        ta, tb = ax * u + ay * v, bx * u + by * v
        cross = (a < 0) != (b < 0)
        t = np.full_like(a, np.inf)
        np.divide(a * tb - b * ta, a - b, out=t, where=cross)
        t[t < -EPS_M] = np.inf
        for perp, along in ((a, ta), (b, tb)):
            np.minimum(
                t, along, out=t, where=(np.abs(perp) <= EPS_M) & (along >= -EPS_M)
            )
        # A vertical prism has a constant roof. Once the ray passes above its
        # nearest wall no later re-entry into this same zone can block it.
        return np.maximum(np.minimum.reduceat(t, self._starts, axis=1), 0)

    def _hits(self, xy, directions):
        distances = self._distances(xy, directions[:, :2])
        blocked = distances * directions[:, 2:3] <= self._heights + EPS_M
        first = np.min(np.where(blocked, distances, np.inf), axis=1)
        ties = blocked & (distances <= first[:, None] + EPS_M)
        return distances, first, ties

    def _contact(self, k, xy, direction, distance):
        z = self.zones[k]
        return {
            "entity_id": z.entity_id,
            "zone_id": z.zone_id,
            "distance_m": float(distance),
            "xy": (xy + distance * direction[:2]).tolist(),
            "ray_m": float(distance * direction[2]),
            "roof_m": z.roof_m,
        }

    def trace(self, points, azimuth_deg, altitude_deg):
        """First obstruction, simultaneous alternatives, and earlier lower roofs."""
        direction = np.array([_direction(azimuth_deg, altitude_deg)])
        slope = direction[0, 2]
        xy, reasons = self._points(points)
        results = [
            {
                "state": "unknown" if r else "night" if slope <= 0 else "clear",
                "hit": None,
                "passed": [],
                "ties": [],
                "reason": r,
            }
            for r in reasons
        ]
        if not 0 < slope < math.inf:
            return results
        ids = np.flatnonzero(~reasons.astype(bool))
        for i in range(0, len(ids), self._batch):
            group = ids[i : i + self._batch]
            distances, first, ties = self._hits(xy[group], direction)
            for j, idx in enumerate(group):
                hits = [
                    self._contact(k, xy[idx], direction[0], distances[j, k])
                    for k in np.flatnonzero(ties[j])
                ]
                if hits:
                    results[idx].update(state="blocked", hit=hits[0], ties=hits[1:])
                prior = np.flatnonzero(distances[j] < first[j] - EPS_M)
                results[idx]["passed"] = [
                    self._contact(k, xy[idx], direction[0], distances[j, k])
                    for k in prior[np.argsort(distances[j, prior])]
                ]
        return results

    def timeline(self, points, angles):
        """Same contact test in sample order, without generating contact payloads."""
        xy, reasons = self._points(points)
        directions = np.asarray([_direction(*a) for a in angles], float).reshape(-1, 3)
        results = np.full((len(directions), len(xy)), "clear", dtype=object)
        slope = directions[:, 2]
        results[slope <= 0] = "night"
        results[:, reasons.astype(bool)] = "unknown"
        samples = np.flatnonzero((slope > 0) & np.isfinite(slope))
        ids = np.flatnonzero(~reasons.astype(bool))
        codes = np.array(
            [z.entity_id + "/" + (z.zone_id or "") for z in self.zones], object
        )
        for offset in range(0, len(samples) * len(ids), self._batch):
            flat = np.arange(offset, min(offset + self._batch, len(samples) * len(ids)))
            rows, cols = samples[flat // len(ids)], ids[flat % len(ids)]
            _, first, ties = self._hits(xy[cols], directions[rows])
            hit = np.isfinite(first)
            results[rows[hit], cols[hit]] = codes[np.argmax(ties[hit], axis=1)]
        return results.tolist()

    def _shade(self, u, v, slope):
        if not 0 < slope < math.inf:
            return shp.Polygon()
        # A cast longer than the entire model diagonal cannot hit any further
        # receiving surface. This bound handles arbitrarily low positive angles.
        lengths = (min(self._span, z.roof_m / slope) for z in self.zones)
        swept = [
            _sweep(z, -u * d, -v * d) for z, d in zip(self.zones, lengths, strict=True)
        ]
        return shp.union_all(swept).intersection(self.ground)

    def areas(self, azimuth_deg, altitude_deg, other=None, *, projections=None):
        """Per-scene exterior totals and, separately, common exterior comparison."""
        direction = _direction(azimuth_deg, altitude_deg)

        def projected(model):
            # Both directions of a revision comparison use exactly the same
            # projections. This mapping belongs to one request, not the model.
            if projections is None:
                return model._shade(*direction)
            key = model, direction
            if key not in projections:
                projections[key] = model._shade(*direction)
            return projections[key]

        shade = projected(self)
        night = altitude_deg <= 0
        result = {
            "site_m2": self.site.area,
            "excluded_m2": self.site.intersection(self.footprints).area,
            "ground_m2": self.ground.area,
            "shadow_m2": shade.area,
            "clear_m2": 0 if night else self.ground.difference(shade).area,
            "night_m2": self.ground.area if night else 0,
            "shadow_polygons": coordinates(shade),
            "common_m2": None,
            "common_shadow_m2": None,
            "other_shadow_m2": None,
            "both_shadow_m2": None,
            "neither_shadow_m2": None,
            "only_shadow_m2": None,
            "other_only_shadow_m2": None,
            "only_ground_m2": None,
            "other_only_ground_m2": None,
            "only_ground_polygons": [],
            "other_only_ground_polygons": [],
        }
        if other is not None:
            common = self.ground.intersection(other.ground)
            mine = self.ground.difference(other.ground)
            theirs = other.ground.difference(self.ground)
            a = common.intersection(shade)
            b = common.intersection(projected(other))
            result.update(
                common_m2=common.area,
                common_shadow_m2=a.area,
                other_shadow_m2=b.area,
                both_shadow_m2=a.intersection(b).area,
                neither_shadow_m2=0 if night else common.difference(a.union(b)).area,
                only_shadow_m2=a.difference(b).area,
                other_only_shadow_m2=b.difference(a).area,
                only_ground_m2=mine.area,
                other_only_ground_m2=theirs.area,
                only_ground_polygons=coordinates(mine),
                other_only_ground_polygons=coordinates(theirs),
            )
        return result
