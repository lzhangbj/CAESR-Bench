"""Atomic exclusive immutable messages between trusted controller processes.

The final pathname appears only after all canonical bytes have been written.
A preexisting destination is never replaced. Temporary link count two is only
inside publication; the completed file has one link. Neither mutable candidate
outputs nor stage receipt protocols use this helper.
"""
import os
from pathlib import Path
import tempfile
from .schema import canonical_bytes


def write(path,value):
    """Publish a complete immutable message exclusively before readers see it."""
    path=Path(path);raw=canonical_bytes(value)+b'\n'
    descriptor,temporary=tempfile.mkstemp(prefix='.publish-',dir=path.parent)
    temporary=Path(temporary)
    try:
        with os.fdopen(descriptor,'wb') as stream:stream.write(raw)
        temporary.chmod(0o444)
        os.link(temporary,path)  # Exclusive destination; neither replay nor replacement.
    finally:temporary.unlink(missing_ok=True)


