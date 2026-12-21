"""Read controller-only credentials without dependencies or value-bearing errors.

The supported YAML subset is a flat mapping of environment names to plain,
single-quoted or JSON-double-quoted strings. No tags, anchors or interpolation.
"""
import json
import os
from pathlib import Path
import re
import stat


def load_api_key(path, name):
    if not re.fullmatch(r'[A-Z][A-Z0-9_]*', name):
        raise ValueError('invalid credential name')
    values = load_api_keys(path)
    if name not in values:
        raise ValueError('Credential unavailable: required API-key entry is missing.')
    return values[name]


def load_api_keys(path):
    """Return the bounded private mapping; callers must never log its values."""
    try:
        fd = os.open(Path(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'r') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_size > 65536
                    or info.st_mode & 0o077 or info.st_uid != os.getuid()):
                raise ValueError()
            text = stream.read(65537)
        values = {}
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            key, sep, value = line.partition(':')
            key, value = key.strip(), value.strip()
            if not sep or not re.fullmatch(r'[A-Z][A-Z0-9_]*', key) or key in values:
                raise ValueError()
            if value.startswith('"'):
                value = json.loads(value)
            elif value.startswith("'") and value.endswith("'"):
                value = value[1:-1].replace("''", "'")
            elif not re.fullmatch(r'[A-Za-z0-9_./+=:-]+', value):
                raise ValueError()
            if not isinstance(value, str) or not value or any(c.isspace() for c in value):
                raise ValueError()
            values[key] = value
        return values
    except (OSError, ValueError, UnicodeError):
        raise ValueError('Credential unavailable: use an owner-only regular file with a flat API-key mapping.') from None
