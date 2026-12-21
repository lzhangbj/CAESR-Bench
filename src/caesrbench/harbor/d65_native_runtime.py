"""Exact D6.5 numerical source closure and sealed native runtime descriptor.

The selected original OpenBLAS SciPy build is retained. Additional OS files are
explicit installation inputs; neither their presence nor this descriptor is a
qualification claim. No candidate, solver, renderer or resource is launched.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import posixpath
import shutil
import stat

from .c2_ordinary_resources import runtime_kind, runtime_revision
from .schema import ContractError, FileIdentity, canonical_bytes, digest, relative_path

KIND = 'harbor-d65-artifact-runtime-v1'
SEALED_SCHEMA = 'harbor-d65-sealed-runtime-v1'
EXTENSION_SCHEMA = 'harbor-d65-isolated-material-v3'
RUNTIME_MANIFEST = '41e082290f02afbd143ec28fd8418ec62f4fe62c4a5c80e3e6671c634ebc0b04'
ADMISSION = '59c2336ab15f66894bef9daf2f239b9075b3d2316200ed22b2567768e5910da2'
NATIVE_TREE = '5f524cd3c286a7790d6662e6a9bc0ce658207910f6f51d95e5ea0b68c0e4ed9c'
PYTHON = '49cad6aeb504a5656de999c303e03e4f4a41898179c077c8442c367379b0fabe'
ADAPTER = 'e49f4b4383d6da55fc1c507dfc575db90d44f8f07e646e9a159cdd1f7f811af8'
RUNNER = 'b8a6e35bd9c815dee5d342d8939ad040b27120284bcc5f2d92c6d39994eac6e7'
SCORER = '4b737595ce2281944b9f6054779e8edb4ca946a3611b997549b5f9f79eedcd0c'
VERSIONS = dict(python='3.12.7 | packaged by Anaconda, Inc. | (main, Oct  4 2024, 13:27:36) [GCC 11.2.0]',
                numpy='1.26.4', scipy='1.13.1',
                scipy_build='SciPy 1.13.1 PyPI manylinux/OpenBLAS; validated separately from host MKL')
ENVIRONMENT = dict(PATH='/runtime/bin:/usr/bin:/bin', PYTHONHOME='/runtime',
    PYTHONPATH='/public', LD_LIBRARY_PATH='/runtime/lib', HOME='/work', TMPDIR='/tmp',
    OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1',
    PYTHONDONTWRITEBYTECODE='1')
INSTALL_LIMIT = 18 * 1024**3


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            h.update(block)
    return h.hexdigest()


def trusted(path):
    path = Path(os.path.abspath(path))
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ContractError('D65 installation path must not traverse links')
    return path


def original_inventory(release):
    """Verify the selected original runtime and admission without importing it."""
    release = trusted(release)
    from .tasks.d6 import RELEASE_SHA256
    FileIdentity('release.json', RELEASE_SHA256).verify(release)
    receipt = release/'tasks/D6.5/MAINTENANCE_READY.json'
    if sha(receipt) != ADMISSION:
        raise ContractError('D65 original admission changed')
    root = release/'assets/runtimes/D6.5'
    manifest = root/'runtime.json'
    if sha(manifest) != RUNTIME_MANIFEST:
        raise ContractError('D65 original numerical manifest changed')
    value = json.loads(manifest.read_bytes())
    if {k: v for k, v in value.items() if k != 'files'} != VERSIONS:
        raise ContractError('D65 original numerical ABI changed')
    rows = {}
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in [*dirs, *names]:
            path = Path(directory)/name
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                continue
            if not stat.S_ISREG(mode):
                raise ContractError('D65 original runtime has linked/special input')
            rel = path.relative_to(root).as_posix()
            expected = RUNTIME_MANIFEST if rel == 'runtime.json' else value['files'].get(rel)
            if expected is None or sha(path) != expected:
                raise ContractError('D65 original runtime inventory changed: '+rel)
            rows[rel] = dict(sha256=expected, bytes=path.stat().st_size,
                             mode=stat.S_IMODE(mode))
    if set(rows) != set(value['files']) | {'runtime.json'}:
        raise ContractError('D65 original runtime file set changed')
    # Same canonical algorithm as original admission.tree; no cache is omitted.
    original_tree = digest({name: row['sha256'] for name, row in rows.items()})
    if (original_tree != NATIVE_TREE
            or json.loads(receipt.read_bytes())['identity']['trees']['native_runtime'] != NATIVE_TREE
            or rows['bin/python']['sha256'] != PYTHON):
        raise ContractError('D65 original admission runtime tree changed')
    return dict(schema='harbor-d65-original-runtime-v1', task_id='D6.5',
        source_release_sha256=RELEASE_SHA256, admission_sha256=ADMISSION,
        runtime_manifest_sha256=RUNTIME_MANIFEST, native_tree_sha256=NATIVE_TREE,
        versions=VERSIONS, files=rows, payload_bytes=sum(r['bytes'] for r in rows.values()))


def extension_identity(*, revision=None):
    """The actual two-guest executor must exist before a descriptor is usable."""
    from .d65_cpu_inner import extension_identity as expected
    return expected(revision=revision)


@dataclass(frozen=True)
class D65ArtifactRuntime:
    root: Path
    manifest: FileIdentity
    kind: str = KIND

    @property
    def identity(self):
        return dict(kind=self.kind, root=str(trusted(self.root)),
                    manifest=dict(path=self.manifest.path, sha256=self.manifest.sha256))

    def verify(self, full=True):
        from .d65_native_profile import diagnostic_profile
        from .verification import published_result
        return published_result('d65.runtime-static-v1',
            [str(trusted(self.root)), self.manifest.path, self.manifest.sha256,
             self.kind, diagnostic_profile(revision=runtime_revision(self.kind,KIND)).sha256, bool(full)],
            lambda: self._verify_static(full=full))

    def _verify_static(self, full=True):
        root = trusted(self.root)
        self.manifest.verify(root)
        value = json.loads((root/self.manifest.path).read_bytes())
        revision=runtime_revision(self.kind,KIND)
        if (value.get('schema') != self.kind or value.get('task_id') != 'D6.5'
                or value.get('guest') != dict(python='/runtime/bin/python',
                    original_runtime_prefix='/runtime', environment=ENVIRONMENT)
                or value.get('original_runtime_manifest_sha256') != RUNTIME_MANIFEST
                or value.get('original_admission_sha256') != ADMISSION
                or value.get('versions') != VERSIONS
                or value.get('task_extension') != extension_identity(revision=revision)):
            raise ContractError('Exact D65 runtime/ABI/material extension required')
        from .d65_native_profile import diagnostic_profile
        if value.get('profile_sha256') != diagnostic_profile(revision=revision).sha256:
            raise ContractError('D65 runtime profile changed')
        sealed = value['sealed']
        selected = Path(sealed['root'])
        if not selected.is_absolute():
            relative_path(sealed['root'])
        payload = trusted(selected if selected.is_absolute() else root/selected)
        identity = FileIdentity(**sealed['manifest'])
        identity.verify(payload)
        receipt = json.loads((payload/identity.path).read_bytes())
        if (receipt.get('schema') != SEALED_SCHEMA or receipt.get('task_id') != 'D6.5'
                or receipt.get('original_runtime_manifest_sha256') != RUNTIME_MANIFEST
                or receipt.get('payload_bytes', INSTALL_LIMIT+1)*2 > INSTALL_LIMIT
                or receipt.get('installation_upper_bound_bytes', INSTALL_LIMIT+1) > INSTALL_LIMIT):
            raise ContractError('D65 sealed receipt or capacity mismatch')
        from .d65_runtime_probe import source
        probe_sha=hashlib.sha256(source(receipt)).hexdigest()
        expected_files={'probe/check.py':probe_sha,
            **{'helpers/'+name:value['task_extension']['files'][name]
               for name in ('d65_material_protocol.py','d65_material_guest.py')}}
        if (value.get('probe') != dict(path='probe/check.py',sha256=probe_sha)
                or value.get('files') != expected_files
                or value.get('qualification_passed') is not False):
            raise ContractError('D65 exact ABI probe/material helper inventory required')
        # Every descriptor helper is independently copied, never executable cache
        # implicitly found beside a pinned source file.
        observed = set()
        for directory, dirs, names in os.walk(root, followlinks=False):
            for name in [*dirs, *names]:
                path = Path(directory)/name
                rel = path.relative_to(root).as_posix()
                if path == payload:
                    dirs.remove(name)
                    continue
                mode = path.lstat().st_mode
                if stat.S_ISDIR(mode):
                    continue
                if not stat.S_ISREG(mode) or path.stat().st_nlink != 1:
                    raise ContractError('D65 descriptor file is linked/special')
                if rel == self.manifest.path:
                    continue
                expected = value['files'].get(rel)
                if expected is None or full and sha(path) != expected:
                    raise ContractError('D65 descriptor helper drift')
                observed.add(rel)
        if observed != set(value['files']):
            raise ContractError('D65 descriptor helper inventory changed')
        if full:
            verify_sealed(payload, receipt)
        return value


def prepare(*, sealed_root, sealed_manifest_sha256, destination, revision=None):
    """Bind a verified independent original copy to the current exact helpers."""
    from .d65_native_profile import diagnostic_profile
    from .d65_runtime_probe import source
    diagnostic_profile(revision=revision)
    kind=runtime_kind(KIND, revision)
    sealed,root=trusted(sealed_root),trusted(destination)
    identity=FileIdentity('manifest.json',sealed_manifest_sha256)
    identity.verify(sealed)
    receipt=json.loads((sealed/'manifest.json').read_bytes())
    verify_sealed(sealed,receipt)
    if root.exists():
        raise ContractError('Fresh D65 runtime descriptor directory required')
    root.mkdir(parents=True)
    (root/'probe').mkdir();(root/'helpers').mkdir()
    files={}
    for name in ('d65_material_protocol.py','d65_material_guest.py'):
        target=root/'helpers'/name
        shutil.copyfile(Path(__file__).with_name(name),target)
        files['helpers/'+name]=sha(target)
    (root/'probe/check.py').write_bytes(source(receipt))
    files['probe/check.py']=sha(root/'probe/check.py')
    value=dict(schema=kind,task_id='D6.5',profile_sha256=diagnostic_profile(revision=revision).sha256,
        sealed=dict(root=str(sealed),manifest=dict(path='manifest.json',sha256=sealed_manifest_sha256)),
        original_runtime_manifest_sha256=RUNTIME_MANIFEST,original_admission_sha256=ADMISSION,
        versions=VERSIONS,guest=dict(python='/runtime/bin/python',original_runtime_prefix='/runtime',environment=ENVIRONMENT),
        files=files,probe=dict(path='probe/check.py',sha256=files['probe/check.py']),
        task_extension=extension_identity(revision=revision),qualification_passed=False)
    manifest=root/'manifest.json';manifest.write_bytes(canonical_bytes(value)+b'\n')
    result=D65ArtifactRuntime(root,FileIdentity('manifest.json',sha(manifest)),kind)
    result.verify()
    return result


def resolve_link(rel, files, links):
    """Resolve guest components against the manifest, never host '/' aliases."""
    seen = set()
    for _ in range(40):
        relative_path(rel)
        if rel in seen:
            raise ContractError('Cyclic D65 sealed symlink')
        seen.add(rel)
        parts = rel.split('/')
        for index in range(len(parts)):
            prefix = '/'.join(parts[:index+1])
            if prefix in links:
                target = links[prefix]
                if type(target) is not str:
                    raise ContractError('Invalid D65 sealed symlink')
                target = target.lstrip('/') if target.startswith('/') else posixpath.join(posixpath.dirname(prefix),target)
                rel = posixpath.normpath(posixpath.join(target,*parts[index+1:]))
                break
        else:
            if rel not in files and not any(p.startswith(rel+'/') for p in {*files,*links}):
                raise ContractError('Unresolved D65 sealed symlink')
            return rel
    raise ContractError('D65 sealed symlink depth exceeded')


def verify_sealed(root, receipt):
    """Complete rootfs and OCI verification, including executable bytecode."""
    from .verification import shared_static_result
    from .schema import digest
    return shared_static_result('shared.d65-sealed-v1', [str(root), digest(receipt)],
                                lambda: _verify_sealed_static(root, receipt))


def _verify_sealed_static(root, receipt):
    root=trusted(root)
    trusted(root/'rootfs')
    trusted(root/'oci/blobs/sha256')
    for rel in [*receipt['files'], *receipt['symlinks']]:
        relative_path(rel)
    for rel in receipt['symlinks']:
        if rel in receipt['files']:
            raise ContractError('Invalid D65 sealed symlink')
        resolve_link(rel,receipt['files'],receipt['symlinks'])
    for rel in receipt['files']:
        if any(p.as_posix() in receipt['symlinks'] for p in Path(rel).parents):
            raise ContractError('D65 sealed file descends through a symlink')
    original_manifest = root/'rootfs/runtime/runtime.json'
    if sha(original_manifest) != RUNTIME_MANIFEST:
        raise ContractError('D65 sealed original numerical manifest changed')
    original = json.loads(original_manifest.read_bytes())
    runtime_rows = {name.removeprefix('runtime/'):row['sha256']
                    for name,row in receipt['files'].items() if name.startswith('runtime/')}
    if runtime_rows != dict(original['files'], **{'runtime.json':RUNTIME_MANIFEST}):
        raise ContractError('D65 sealed original numerical inventory changed')
    actual = set()
    for directory, dirs, names in os.walk(root/'rootfs', followlinks=False):
        for name in [*dirs, *names]:
            path = Path(directory)/name
            rel = path.relative_to(root/'rootfs').as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                if receipt['symlinks'].get(rel) != os.readlink(path):
                    raise ContractError('D65 sealed link changed')
            elif stat.S_ISDIR(mode):
                continue
            elif stat.S_ISREG(mode):
                row = receipt['files'].get(rel)
                if (row is None or path.stat().st_nlink != 1 or sha(path) != row['sha256']
                        or path.stat().st_size != row['bytes'] or stat.S_IMODE(mode) != row['mode']):
                    raise ContractError('D65 sealed file changed: '+rel)
            else:
                raise ContractError('D65 sealed special file')
            actual.add(rel)
    if actual != set(receipt['files']) | set(receipt['symlinks']):
        raise ContractError('D65 sealed rootfs inventory changed')
    for key in ('config_sha256', 'layer_sha256'):
        expected = receipt['oci'][key]
        path=trusted(root/'oci/blobs/sha256'/expected)
        if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_nlink!=1 or sha(path) != expected:
            raise ContractError('D65 OCI blob changed')
    expected = receipt['oci']['image_digest'].removeprefix('sha256:')
    path=trusted(root/'oci/blobs/sha256'/expected)
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_nlink!=1 or sha(path) != expected:
        raise ContractError('D65 OCI image changed')
    image = json.loads((root/'oci/blobs/sha256'/expected).read_bytes())
    config = json.loads((root/'oci/blobs/sha256'/receipt['oci']['config_sha256']).read_bytes())
    index = json.loads((root/'oci/index.json').read_bytes())
    layout = json.loads((root/'oci/oci-layout').read_bytes())
    if (layout != {'imageLayoutVersion':'1.0.0'} or len(index.get('manifests',[])) != 1
            or index['manifests'][0].get('digest') != receipt['oci']['image_digest']
            or image.get('config',{}).get('digest') != 'sha256:'+receipt['oci']['config_sha256']
            or len(image.get('layers',[])) != 1
            or image['layers'][0].get('digest') != 'sha256:'+receipt['oci']['layer_sha256']
            or config.get('rootfs',{}).get('diff_ids') != ['sha256:'+receipt['oci']['layer_sha256']]
            or config.get('config',{}).get('Entrypoint') != ['/runtime/bin/python']):
        raise ContractError('D65 OCI descriptors changed')
