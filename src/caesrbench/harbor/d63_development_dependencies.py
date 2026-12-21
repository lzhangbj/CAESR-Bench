"""D6.3's own selected-release admission trees, independent of D6.4 extras."""
import hashlib
import json
from pathlib import Path
import shutil

from .schema import ContractError, FileIdentity, canonical_bytes, relative_path

ADMISSION = 'b6b2240b82e02748b0a3e073f995efee8a4f00cd50d03574053f2088a8957bae'
TREES = {
    'runtime_extra': ('D6.3-extra', 'opt/share', '6eeb225b4de38abfbe39c22083c6517a36ed987d08c3a8fabdd28c0d671f5b9d'),
    'renderer': ('blender', 'opt/blender', '928087d82b8bf3c8e951346d626ed0eb50dc28cdb7242f7680e4f3e3ed890b9f'),
    'renderer_libraries': ('blender-system-libs', 'opt/blender-system-libs', '4f49f4d9a9f3d07fb2844d5c26d55713d3d561d99e4e339148492f58ac43ac74'),
}


def tree_hash(files):
    # Exact original d6_common.admission.tree canonical encoding. Do not import
    # the original module into the controller: it eagerly imports NumPy.
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def verify_manifest(value):
    if not isinstance(value, dict) or set(value) != {'admission_sha256', 'trees'} or value['admission_sha256'] != ADMISSION:
        raise ContractError('Exact D6.3 selected-release admission required')
    if set(value['trees']) != set(TREES):
        raise ContractError('Incomplete original D6.3 dependency closure')
    expected = {'d63_admission.json': ADMISSION}
    for label, (_, guest, sha) in TREES.items():
        files = value['trees'][label]
        if not isinstance(files, dict) or tree_hash(files) != sha:
            raise ContractError('Original D6.3 dependency tree changed: ' + label)
        for name, digest in files.items():
            relative_path(name)
            if not isinstance(digest, str):
                raise ContractError('Unexpected linked D6.3 dependency')
            expected['rootfs/' + guest + '/' + name] = digest
    return expected


def prepare(release_root, destination):
    """Copy only the three authoritative trees; source aliases are resolved."""
    from .artifact_backend import _plain, _sha
    release = _plain(release_root)
    receipt = release / 'tasks/D6.3/MAINTENANCE_READY.json'
    FileIdentity(receipt.name, ADMISSION).verify(receipt.parent)
    admission = json.loads(receipt.read_bytes())
    groups = {}
    roots = {}
    for label, (source, _, sha) in TREES.items():
        root = (release / 'assets/runtimes' / source).resolve(strict=True)
        _plain(root)
        files = {}
        for path in sorted(root.rglob('*')):
            if '__pycache__' in path.parts or path.suffix == '.pyc':
                continue
            if path.is_symlink():
                raise ContractError('Unexpected original D6.3 dependency symlink')
            if path.is_file():
                files[path.relative_to(root).as_posix()] = _sha(path)
        if tree_hash(files) != sha or admission['identity']['trees'][label] != sha:
            raise ContractError('Selected D6.3 admission dependency drift: ' + label)
        groups[label], roots[label] = files, root
    value = dict(admission_sha256=ADMISSION, trees=groups)
    verify_manifest(value)
    destination = Path(destination)
    shutil.copyfile(receipt, destination / 'd63_admission.json')
    for label, files in groups.items():
        guest = TREES[label][1]
        for name, sha in files.items():
            source = roots[label] / name
            out = destination / 'rootfs' / guest / name
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, out)
            out.chmod(source.stat().st_mode & 0o777)
            if _sha(out) != sha:
                raise ContractError('D6.3 dependency copy drift')
    return value
