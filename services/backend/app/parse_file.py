"""Isolated entry point for format readers. Only sanitized error codes cross this boundary."""

import json
import re
import sys
from pathlib import Path

from .adapters import CURRENT_VERSIONS


def main(kind, source, output, version):
    try:
        if sys.platform.startswith("linux"):
            import resource

            resource.setrlimit(resource.RLIMIT_CPU, (180, 190))
            resource.setrlimit(resource.RLIMIT_AS, (3 * 1024**3, 3 * 1024**3))
            resource.setrlimit(resource.RLIMIT_FSIZE, (96 * 1024**2, 96 * 1024**2))
        data = Path(source).read_bytes()
        version = int(version)
        if kind == "dxf":
            from .adapters.dxf import parse

            result = parse(data, version=version)
        elif version != CURRENT_VERSIONS.get(kind):
            raise ValueError("ADAPTER_VERSION_UNAVAILABLE")
        elif kind == "csv":
            from .adapters.tabular import parse

            result = parse(data)
        elif kind == "ifc":
            from .adapters.ifc import parse

            result = parse(data)
        else:
            from .adapters.documents import parse

            result = parse(data, kind)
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
