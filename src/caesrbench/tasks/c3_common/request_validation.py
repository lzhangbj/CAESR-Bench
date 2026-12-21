"""Canonical bounded request fingerprints, shared without changing task dispatch."""
import hashlib
import json


def fingerprint(request, max_bytes):
    try:
        encoded=json.dumps(request,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
        if len(encoded)>max_bytes:raise ValueError('Request too large')
        return hashlib.sha256(encoded).hexdigest()
    except (TypeError,ValueError,RecursionError) as exc:
        raise ValueError('Finite bounded JSON required') from exc
