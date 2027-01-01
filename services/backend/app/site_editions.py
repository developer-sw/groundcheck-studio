"""The approved reader is part of the landscape proof, not a global switch."""

from .adapters import DXF_INSTANCES

# Feature negotiation for the isolated parser only. This does not
# select a different approved geometry or change a binding signature.
PLAN_VIEW = "site_ink/2"
ANNEX_VIEW = "plan_annex/6"

FITTED = 2
BOUNDARY = 3
CURRENT = BOUNDARY
READERS = {f"site_study/{n}": n for n in range(1, CURRENT + 1)}
LATEST = f"site_study/{CURRENT}"
ORIGINAL = "site_study/1"


def cad_reader(edition):
    return DXF_INSTANCES if edition >= FITTED else 3
