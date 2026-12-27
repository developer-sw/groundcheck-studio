"""Opt-in ASGI entry point for isolated, like-for-like solar benchmarks only.

Run uvicorn services.backend.tests.sun_timing:app in a dedicated process on
both builds. Production never imports this module. Measures monotonic wall
durations before response start, not network, browser parsing or rendering.
Only 'total' encloses other Server-Timing spans. Details subdivide DB time.
"""

import json
from collections import Counter
from contextvars import ContextVar
from functools import wraps
from time import perf_counter_ns

from services.backend.app import site_review, sun_study
from services.backend.app.api import app as studio

_current = ContextVar("sun_request", default=None)
_parts = (
    "db",
    "layers",
    "angles",
    "geometry",
    "rays",
    "timeline",
    "trees",
    "areas",
    "digest",
)


def _watch(owner, name, group, *, nested=False):
    original = getattr(owner, name)

    @wraps(original)
    def measured(*args, **kwargs):
        sample = _current.get()
        if sample is None:
            return original(*args, **kwargs)
        part = "trees" if group == "timeline" and len(args[2]) == 1 else group
        start = perf_counter_ns()
        try:
            return original(*args, **kwargs)
        finally:
            end = perf_counter_ns()
            if part == "review":
                sample["return"] = end
            else:
                sample["detail" if nested else "times"][part] += end - start
                sample["calls"][part] += 1

    setattr(owner, name, measured)


for _name, _group in (
    ("review", "review"),
    ("_inputs", "db"),
    ("connect", "db"),
    ("angles", "angles"),
    ("digest", "digest"),
    ("_zones", "geometry"),
):
    _watch(sun_study, _name, _group)
for _name, _group in (
    ("__init__", "geometry"),
    ("trace", "rays"),
    ("timeline", "timeline"),
    ("areas", "areas"),
):
    _watch(sun_study.SolarModel, _name, _group)
_watch(site_review, "_layers", "layers")
for _owner, _name in (
    (site_review, "scene"),
    (site_review.facade_review, "_anchors"),
    (site_review.cad_units, "held_anchors"),
    (site_review.cad_store, "source"),
    (site_review, "authorize"),
    (site_review.generation_inputs, "authorize_resource"),
):
    _watch(_owner, _name, _name, nested=True)


async def app(scope, receive, send):
    if scope["type"] != "http" or not scope["path"].endswith("/sunlight"):
        return await studio(scope, receive, send)
    sample = {"times": Counter(), "calls": Counter(), "detail": Counter()}
    token = _current.set(sample)
    start = perf_counter_ns()

    async def timed(message):
        if message["type"] == "http.response.start":
            end = perf_counter_ns()
            elapsed = {"total": end - start}
            elapsed.update({key: sample["times"][key] for key in _parts})
            elapsed["serialize"] = end - sample.get("return", end)
            elapsed["misc"] = (
                elapsed["total"] - elapsed["serialize"] - sum(sample["times"].values())
            )
            header = ", ".join(f"{k};dur={v / 1e6:.3f}" for k, v in elapsed.items())
            detail = {
                "calls": sample["calls"],
                "db_ms": {k: round(v / 1e6, 3) for k, v in sample["detail"].items()},
                "results": len(sun_study._cache),
            }
            message["headers"].extend(
                [
                    (b"server-timing", header.encode()),
                    (
                        b"x-solar-detail",
                        json.dumps(detail, separators=(",", ":")).encode(),
                    ),
                ]
            )
        await send(message)

    try:
        await studio(scope, receive, timed)
    finally:
        _current.reset(token)
