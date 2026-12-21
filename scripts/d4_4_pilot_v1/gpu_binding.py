"""Resolve the NVIDIA device node independently of container-visible GPU indices."""
from pathlib import Path
import os
import re
import stat


def device_minor(uuid, *, information_root=Path('/proc/driver/nvidia/gpus'), device_root=Path('/dev')):
    if not isinstance(uuid, str) or not re.fullmatch(r'GPU-[0-9a-f-]{36}', uuid):
        raise ValueError('Explicit GPU UUID required')
    matching = []
    for path in information_root.glob('*/information'):
        fields = dict(line.split(':', 1) for line in path.read_text().splitlines() if ':' in line)
        if fields.get('GPU UUID', '').strip() == uuid:
            matching.append(int(fields['Device Minor'].strip()))
    if len(matching) != 1:
        raise ValueError('Selected GPU UUID has no unique NVIDIA device mapping')
    minor = matching[0]
    node = device_root / ('nvidia' + str(minor))
    info = node.lstat()
    if not stat.S_ISCHR(info.st_mode) or os.minor(info.st_rdev) != minor:
        raise ValueError('Selected NVIDIA device is not the expected character device')
    return minor


def validate(resources):
    expected = resources.get('gpu_device_minor', resources['gpu_index'])
    if type(expected) is not int or expected < 0:
        raise ValueError('GPU device minor must be a nonnegative integer')
    actual = device_minor(resources['gpu_uuid'])
    if actual != expected:
        raise ValueError(f'GPU UUID maps to /dev/nvidia{actual}, plan selects /dev/nvidia{expected}')
    return actual
