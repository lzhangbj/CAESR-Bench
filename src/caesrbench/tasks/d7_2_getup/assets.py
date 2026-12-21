"""Verify pinned G1 assets in either the repository or flat isolated staging."""
import hashlib
import json
import os
from pathlib import Path

REVISION = 'f3b6013629c7b94f8ee93fd977b161fa8350f9bc'


def resolve(root=None):
    staged = Path(__file__).with_name('assets')
    default = staged if (staged / 'manifest.json').is_file() else Path(__file__).resolve().parents[4] / 'data/c3/assets/g1'
    root = Path(root or os.environ.get('D72_ASSET_ROOT', default)).resolve()
    manifest = json.loads((root / 'manifest.json').read_text())
    if manifest['revision'] != REVISION:
        raise ValueError('Unexpected G1 asset revision')
    names = list(manifest['files'])
    if len({Path(n).name for n in names}) != len(names):
        raise ValueError('G1 flat staging requires distinct asset basenames')
    for name, digest in manifest['files'].items():
        path = root / name
        if not path.is_file():
            path = root / Path(name).name
        path = path.resolve()
        if root not in path.parents or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('G1 asset hash/path mismatch: ' + name)
    return root


def staging_files():
    root = resolve()
    names = list(json.loads((root / 'manifest.json').read_text())['files']) + ['manifest.json']
    return {Path(n).name: root / n if (root / n).is_file() else root / Path(n).name for n in names}
