"""Per-worker, bounded snapshots of successful source-space DXF reads.

The DXF reader does not follow XREFs. Resolution, calibration, topology checks,
mapping and all job-specific evidence are deliberately outside this cache.
"""

import hashlib
import json
from collections import OrderedDict
from threading import Lock


def _digest(key, raw):
    checksum = hashlib.sha256(json.dumps(key).encode())
    checksum.update(raw)
    return checksum.digest()


class ParseCache:
    def __init__(self, budget=48 * 1024 * 1024, limit=16):
        self.budget = budget
        self.limit = limit
        self._entries = OrderedDict()
        self._lock = Lock()

    def read(self, key):
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None, "miss"
            self._entries.move_to_end(key)
        raw, expected = entry
        if _digest(key, raw) == expected:
            # Each publish may annotate its own materialization.
            return json.loads(raw), "hit"
        with self._lock:
            if self._entries.get(key) is entry:
                del self._entries[key]
        return None, "corrupt"

    def stage(self, key, parsed):
        # Reader outputs have already passed JSON decoding in the sandbox.
        raw = json.dumps(parsed, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) <= self.budget:
            return raw, _digest(key, raw)
        return None

    def publish(self, key, entry):
        if entry is None:
            return
        with self._lock:
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while (
                len(self._entries) > self.limit
                or sum(len(raw) for raw, _ in self._entries.values()) > self.budget
            ):
                self._entries.popitem(last=False)
