"""Isolated entry point for format readers. Only sanitized error codes cross this boundary."""

import json
import re
import sys
from pathlib import Path

from .adapters import CURRENT_VERSIONS, INSTANCE_READERS
from .site_editions import READERS


def main(kind, source, output, version):
    try:
        if sys.platform.startswith("linux"):
            import resource

            resource.setrlimit(resource.RLIMIT_CPU, (180, 190))
            resource.setrlimit(resource.RLIMIT_AS, (3 * 1024**3, 3 * 1024**3))
            resource.setrlimit(resource.RLIMIT_FSIZE, (96 * 1024**2, 96 * 1024**2))
        version = int(version)
        if kind == "site_roles" and version == 1:
            from .site_roles import read_sheet

            result = read_sheet(Path(source))
        elif kind == "exterior_plan" and version == 1:
            from .adapters.exterior_plan import read

            result = read(Path(source))
        elif kind == "site_study" and version in READERS.values():
            from .site_parser import read_study

            result = read_study(Path(source), reader_version=version)
        elif kind == "building_lines" and version in INSTANCE_READERS:
            from .adapters.building_strokes import read

            ids = json.loads(
                Path(source).with_name("definitions.json").read_text("utf8")
            )
            if isinstance(ids, dict):
                result = read(
                    source, version, set(ids["blocks"]), outlines=set(ids["outlines"])
                )
            else:
                result = read(source, version, set(ids))
        elif kind == "facade_index" and version in INSTANCE_READERS:
            from .adapters.dxf_instances import facade_index

            result = facade_index(source, version)
        elif kind == "dxf":
            from .adapters.dxf import parse

            result = parse(Path(source).read_bytes(), version=version)
        elif version != CURRENT_VERSIONS.get(kind):
            raise ValueError("ADAPTER_VERSION_UNAVAILABLE")
        elif kind == "csv":
            from .adapters.tabular import parse

            result = parse(Path(source).read_bytes())
        elif kind == "ifc":
            from .adapters.ifc import parse

            result = parse(Path(source).read_bytes())
        else:
            from .adapters.documents import parse

            result = parse(Path(source).read_bytes(), kind)
        Path(output).write_text(json.dumps(result, allow_nan=False), "utf8")
    except Exception as exc:  # noqa: BLE001 -- keep third-party parser diagnostics inside the child
        msg = str(exc)
        code = (
            msg
            if isinstance(exc, ValueError) and re.fullmatch(r"[A-Z][A-Z0-9_]{1,64}", msg)
            else kind.upper() + "_PARSE_FAILED"
        )
        Path(output).write_text(json.dumps({"error": code}), "utf8")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
