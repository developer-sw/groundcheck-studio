"""Versions of each GroundCheck source reader's output and coordinate interpretation."""

# The two DXF pipelines have distinct, immutable output formats. Versions
# 1/2 (expanded) and 3 (instances) remain readable by queued and historic jobs.
DXF_FITTED = 4
DXF_INSTANCES = 5
INSTANCE_READERS = (3, DXF_INSTANCES)
CURRENT_VERSIONS = {"dxf": DXF_FITTED, "ifc": 1, "pdf": 1, "image": 1, "csv": 1}


class Unsupported(ValueError):
    """An individual element cannot be represented faithfully within these bounds."""
