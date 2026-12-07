"""Reference projection of fixture coordinates and manual moves for the TS parity check."""

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker


ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


domain = read("contracts/domain.schema.json")

if sys.argv[1:] == ["--validate-batch"]:
    results = []
    for case in json.load(sys.stdin):
        schema = {**domain, "$ref": "#/$defs/" + case["name"]}
        results.append(Draft202012Validator(schema, format_checker=FormatChecker()).is_valid(case["value"]))
    print(json.dumps(results))
    sys.exit(0)


def validated_fixture(filename, definition):
    instance = read("fixtures/" + filename)
    schema = {**domain, "$ref": "#/$defs/" + definition}
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(instance)
    return instance


def vertices(geometry):
    if geometry["type"] == "point":
        return [geometry["coordinates"]]
    if geometry["type"] == "polyline":
        return geometry["coordinates"]
    return [point for ring in geometry["rings"] for point in ring]


bundle = validated_fixture("demo_bundle.json", "DemoBundle")
change = validated_fixture("change_set.json", "ChangeSet")
moves = {cmd["entity_id"]: cmd["delta_m"] for cmd in change["commands"]}
projection = []
for entity in bundle["scene"]["entities"]:
    dx, dy, dz = moves.get(entity["entity_id"], [0, 0, 0])
    z = entity["vertical"]["z_min_m"]
    positions = [[x + dx, None if z is None else z + dz, -(y + dy)]
                 for x, y in vertices(entity["geometry"])]
    projection.append([entity["entity_id"], entity["vertical"]["status"], positions])

print(json.dumps({"context": bundle["review_context"], "positions": projection}))
