# Reused from d7_2_handwheel/assets.py; isolated runtime copy, original asset provenance retained.
"""Pinned, explicit robot asset installation; no downloads during simulation."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

SOURCE = 'https://github.com/google-deepmind/mujoco_menagerie.git'
REVISION = 'f3b6013629c7b94f8ee93fd977b161fa8350f9bc'
REPO = Path(__file__).resolve().parents[4]
_STAGED = Path(__file__).with_name('assets')
DEFAULT_ASSETS = _STAGED if (_STAGED/'manifest.json').is_file() else REPO / 'data/d8/assets/g1'


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def install(source, destination=DEFAULT_ASSETS):
    """Copy the selected model and license from an already downloaded pinned checkout."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    revision = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
    if revision != REVISION:
        raise ValueError('Robot checkout revision differs from pinned revision')
    if subprocess.check_output(['git', '-C', str(source), 'status', '--porcelain', '--', 'unitree_g1']):
        raise ValueError('Robot asset source contains uncommitted modifications')
    if destination.exists():
        raise FileExistsError(destination)
    folder = source / 'unitree_g1'
    destination.mkdir(parents=True)
    for name in ('g1_with_hands.xml', 'scene_with_hands.xml', 'LICENSE', 'README.md', 'CHANGELOG.md'):
        shutil.copy2(folder / name, destination / name)
    shutil.copytree(folder / 'assets', destination / 'assets')
    manifest = {'schema': 'd72-assets-v0', 'source': SOURCE, 'revision': REVISION,
                'license': 'BSD-3-Clause (see LICENSE)', 'modifications': [],
                'files': {p.relative_to(destination).as_posix(): sha256(p)
                          for p in sorted(destination.rglob('*')) if p.is_file()}}
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


def resolve(root=None, *, verify=True):
    root = Path(root or os.environ.get('D82_ASSET_ROOT', DEFAULT_ASSETS)).resolve()
    if not (root / 'manifest.json').is_file():
        raise FileNotFoundError('D8.2 robot assets are not installed: ' + str(root))
    manifest = json.loads((root / 'manifest.json').read_text())
    if manifest['revision'] != REVISION:
        raise ValueError('Unexpected robot asset revision')
    if verify:
        for name, digest in manifest['files'].items():
            p = (root / name).resolve()
            if root not in p.parents or not p.is_file() or sha256(p) != digest:
                raise ValueError('Robot asset hash/path mismatch: ' + name)
    return root
