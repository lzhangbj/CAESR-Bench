"""Pinned offline scientific libraries for terminal Python 3.10 and Blender 3.11.

Executed only by trusted provisioning, before any guest code. Download hashes
are fixed here; wheels are unpacked without installing scripts or running code.
All writes remain inside the disposable pod's curated root.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import urllib.request
import zipfile

PREFIX = 'https://files.pythonhosted.org/packages/'
WHEELS = (
    ('cp310', '4b/d7/ecf66c1cd12dc28b4040b15ab4d17b773b87fa9d29ca16125de01adb36cd/numpy-1.26.4-cp310-cp310-manylinux_2_17_x86_64.manylinux2014_x86_64.whl', 'ffa75af20b44f8dba823498024771d5ac50620e6915abac414251bd971b4529f'),
    ('cp310', '8e/6d/41991e503e51fc1134502694c5fa7a1671501a17ffa12716a4a9151af3df/scipy-1.15.3-cp310-cp310-manylinux_2_17_x86_64.manylinux2014_x86_64.whl', '9e2abc762b0811e09a0d3258abee2d98e0c703eee49464ce0069590846f31d40'),
    ('cp310', 'ca/0b/c412a9e27e1e6a829e6ab6c2dca52dd563efbedf4c9c6aa453d9a9b77359/pillow-11.3.0-cp310-cp310-manylinux2014_x86_64.manylinux_2_17_x86_64.whl', 'cc3e831b563b3114baac7ec2ee86819eb03caa1a2cef0b481a5675b59c4fe23b'),
    ('cp311', 'bd/37/89f19c8c05505d0601ed5650156e50eb881ae3918786c8fd7262b4ee66d3/scipy-1.15.3-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl', '39cb9c62e471b1bb3750066ecc3a3f3052b37751c7c3dfd0fd7e48900ed52982'),
    ('cp311', '13/92/dcdd147ab02daf405387f0218dcf792dc6dd5b14d2573d40b4caeef01059/pillow-11.3.0-cp311-cp311-manylinux2014_x86_64.manylinux_2_17_x86_64.whl', '91da1d88226663594e3f6b4b8c3c8d85bd504117d043740a8e0ec449087cc494'),
)


def unpack(wheel, target):
    target = Path(target)
    size = 0
    with zipfile.ZipFile(wheel) as archive:
        if len(archive.infolist()) > 20000:
            raise ValueError('wheel member count')
        for member in archive.infolist():
            name = member.filename.rstrip('/')
            parts = name.split('/')
            if (not name or name.startswith('/') or '\\' in name
                    or any(p in ('', '.', '..') for p in parts)
                    or stat.S_ISLNK(member.external_attr >> 16)):
                raise ValueError('unsafe wheel member')
            size += member.file_size
            if size > 256 * 1024**2:
                raise ValueError('unpacked wheel exceeds bound')
            path = target / name
            if member.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            if any(p.endswith('.data') for p in parts):
                # No wheel install scripts, executable entrypoints or relocation.
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as src, path.open('xb') as dst:
                while block := src.read(1024**2):
                    dst.write(block)
            path.chmod(0o644)


def install(root):
    root = Path(root)
    if sys.version_info[:2] != (3, 10):
        raise ValueError('pinned terminal Python 3.10 required')
    if not (root / 'opt/blender/4.5/python/lib/python3.11/site-packages/numpy').is_dir():
        raise ValueError('pinned Blender Python with bundled NumPy required')
    target = {'cp310': root / 'opt/vendor',
              'cp311': root / 'opt/blender/4.5/python/lib/python3.11/site-packages'}
    reports = []
    for abi, path, expected in WHEELS:
        wheel = root / 'public/wheels' / path.rsplit('/', 1)[-1]
        digest = hashlib.sha256()
        size = 0
        with urllib.request.urlopen(PREFIX + path, timeout=60) as response, wheel.open('xb') as out:
            while block := response.read(1024**2):
                size += len(block)
                if size > 64 * 1024**2:
                    raise ValueError('wheel download bound')
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != expected:
            raise ValueError('scientific wheel digest mismatch')
        unpack(wheel, target[abi])
        reports.append({'filename': wheel.name, 'bytes': size, 'sha256': expected, 'abi': abi})
    launcher = root / 'usr/bin/caesrbench-scene'
    launcher.write_text('#!/usr/bin/python3\nimport runpy,sys\nsys.path.insert(0,"/public/interface")\n'
                        'runpy.run_path("/public/interface/scene_tool.py",run_name="__main__")\n')
    launcher.chmod(0o755)
    return {'numpy': '1.26.4', 'scipy': '1.15.3', 'pillow': '11.3.0', 'wheels': reports}


if __name__ == '__main__':
    print(json.dumps(install('/runtime' if os.environ.get('CAESRBENCH_RUNTIME_VOLUME') == '1'
                             else '/workspace/session/rootfs')))
