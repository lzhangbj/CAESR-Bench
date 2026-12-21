"""Versioned public development runtime recipes; offline inputs, no allocation."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shutil

from .artifact_development_recipe import C1_TASKS, C2_TASKS, LEGACY_C2_TASKS, CPU_TASKS, D5_TASKS, selected_profile, cpu_runtime_class, profile_revision, legacy_c2_profile
from .schema import ContractError, FileIdentity, canonical_bytes

KIND = 'harbor-artifact-development-runtime-v1'


def c1_assets(task):
    from .d2_native_runtime import assets
    return assets('D2.2' if task.startswith('D3.') or task == 'D2.2' else 'D2.3')


def c1_payload(profile):
    from .c1_native_runtime import SITE_CUSTOMIZE, stage_profile
    from caesrbench.runtime.probes import blender_runtime, scientific_runtime, session_worker
    from caesrbench.runtime.d1_1_stages import WARMUP
    from caesrbench.runtime.d1_1_gpu_probe import PROBE
    from caesrbench.runtime.d2_reconstruction_stages import FCL_WHEEL
    task = profile.task_id
    stage = next(s for s in profile.stages if s.stage_id == 'development')
    p = stage_profile(stage)
    scientific = Path(scientific_runtime.__file__).read_bytes()
    if task.startswith('D3.') or task == 'D2.2':
        marker = b"if __name__ == '__main__':"
        if scientific.count(marker) != 1:
            raise ContractError('Original scientific installer preimage changed')
        scientific = scientific.replace(marker, ('WHEELS += ' + repr((FCL_WHEEL,)) + '\n\n').encode() + marker)
    # Keep only dependency installation in immutable public. Public tools are
    # the canonical bound interface; this executable is merely their entry.
    scientific += b'''\nif __name__ == '__main__':
 import shutil
 runtime_root=Path('/runtime' if os.environ.get('CAESRBENCH_RUNTIME_VOLUME')=='1' else '/workspace/session/rootfs')
 shutil.rmtree(runtime_root/'public/wheels',ignore_errors=True)
'''
    if task.startswith('D2.'):
        # The original D2 public tool is the reconstruction CLI, not scene_tool.
        launcher = '#!/usr/bin/python3\nimport runpy,sys\nsys.path.insert(0,"/public/interface")\nrunpy.run_module("caesrbench.domains.reconstruction_tool",run_name="__main__")\n'
        scientific += (" (runtime_root/'usr/bin/caesrbench-scene').unlink(missing_ok=True)\n"
                       " launcher=runtime_root/'usr/bin/caesrbench-reconstruction'\n"
                       f" launcher.write_text({launcher!r})\n launcher.chmod(0o755)\n").encode()
    warmup = WARMUP.replace('2147483648', str(p.guest_file_bytes))
    if task.startswith('D3.') or task == 'D2.2':
        warmup = "import fcl\nassert fcl.__version__=='0.7.0.11'\n" + warmup
    return dict(**{'scientific_runtime.py': scientific,
        'offline_renderer.py': Path(blender_runtime.__file__).read_bytes(),
        'offline_install.py': Path(__file__).with_name('d2_native_install.py').read_bytes(),
        'c1_worker.py': Path(__file__).with_name('c1_native_worker.py').read_bytes(),
        'session_worker.py': Path(session_worker.__file__).read_bytes(),
        'sitecustomize.py': SITE_CUSTOMIZE,
        'stages/development/warmup.py': warmup.encode(),
        'stages/development/warmup_blender.py': (f'EXPECTED_GPU_COUNT={p.gpu_count}\nEXPECTED_CPU_THREADS={p.cpu_cores}\n' + PROBE +
            "\nimport scipy,PIL\nassert bpy.app.version_string.startswith('4.5.3')\nassert scipy.__version__=='1.15.3' and PIL.__version__=='11.3.0'\n").encode()})


def c2_payload():
    return {'development_worker.py': Path(__file__).with_name('artifact_development_worker.py').read_bytes()}


def d5_payload():
    return {'d5_development_worker.py': Path(__file__).with_name('d5_development_worker.py').read_bytes(),
            'd5_assigned_gpu.py': Path(__file__).with_name('d53_native_worker.py').read_bytes()}


@dataclass(frozen=True)
class ArtifactDevelopmentRuntime:
    root: Path
    manifest: FileIdentity
    kind: str = KIND

    @property
    def identity(self):
        from .artifact_backend import _plain
        return dict(root=str(_plain(self.root)), manifest=dict(path=self.manifest.path, sha256=self.manifest.sha256), kind=self.kind)

    @property
    def base(self):
        from .c2_ordinary_runtime import OrdinaryRuntime
        m = self.verify(full=False)
        value = m.get('base_runtime')
        if value is None:
            return None
        if m['task_id'] in D5_TASKS:
            from .d5_native_runtime import D5Runtime
            return D5Runtime(Path(value['root']), FileIdentity(**value['manifest']), value['kind'])
        if m['task_id'] in CPU_TASKS:
            return cpu_runtime_class(m['task_id'])(Path(value['root']), FileIdentity(**value['manifest']), value['kind'])
        if m['task_id'] in LEGACY_C2_TASKS and m.get('execution_revision') is None:
            from .artifact_backend import RuntimeBundle
            return RuntimeBundle(Path(value['root']), FileIdentity(**value['manifest']), value['kind'])
        return OrdinaryRuntime(Path(value['root']), FileIdentity(**value['manifest']), value['kind'])

    def verify(self, full=True):
        from .verification import published_full_verification
        return published_full_verification('shared.development-runtime-v1',
            [str(self.root), self.kind, self.manifest.path, self.manifest.sha256], full, lambda flag: self._verify_static(full=flag))

    def _verify_static(self, full=True):
        from .artifact_backend import _plain, _sha
        from .c1_native_runtime import SITE_CUSTOMIZE_BASE
        root = _plain(self.root)
        self.manifest.verify(root)
        m = json.loads((root / self.manifest.path).read_bytes())
        task = m.get('task_id')
        profile = selected_profile(task, revision=m.get('execution_revision'))
        if (self.kind != KIND or m.get('kind') != KIND or m.get('profile_sha256') != profile.sha256
                or m.get('development_seconds') != 3600 or m.get('qualification_passed') is not False):
            raise ContractError('Exact development runtime/profile required')
        payload = (c1_payload(profile) if task in C1_TASKS else d5_payload() if task in D5_TASKS
                   else {} if (legacy_c2_profile(profile) or task in CPU_TASKS) else c2_payload())
        expected = {name: hashlib.sha256(raw).hexdigest() for name, raw in payload.items()}
        if task in C1_TASKS:
            from caesrbench.runtime.probes import blender_runtime
            if (m.get('assets') != c1_assets(task) or m.get('blender_version') != '4.5.3'
                    or m.get('blender_archive_sha256') != blender_runtime.ARCHIVE_SHA256
                    or m.get('sitecustomize_preimage_sha256') != hashlib.sha256(SITE_CUSTOMIZE_BASE).hexdigest()
                    or m.get('base_runtime') is not None):
                raise ContractError('Original C1 development asset recipe changed')
            expected.update({'assets/' + sha: sha for sha in m['assets']})
        elif task in D5_TASKS:
            from .d5_native_runtime import D5Runtime, version
            from .d5_development import D5DevelopmentContext
            value = m.get('base_runtime')
            if type(value) is not dict or set(value) != {'root','manifest','kind'}:
                raise ContractError('Exact original D5 base runtime required')
            base = D5Runtime(Path(value['root']), FileIdentity(**value['manifest']), value['kind'])
            original = base.verify(full=full)
            context = D5DevelopmentContext.from_dict(m.get('d5_context'))
            if (base.kind != version(task) or original['task_id'] != task
                    or original['profile_sha256'] != profile.sha256 or context.identity['task_id'] != task):
                raise ContractError('D5 development base/context task or target device policy changed')
        elif task in CPU_TASKS:
            value=m.get('base_runtime')
            if type(value) is not dict or set(value)!={'root','manifest','kind'}:
                raise ContractError('Exact original CPU base runtime required')
            base=cpu_runtime_class(task)(Path(value['root']),FileIdentity(**value['manifest']),value['kind'])
            original=base.verify(full=full)
            if original['task_id']!=task or original['profile_sha256']!=profile.sha256:
                raise ContractError('CPU development base belongs to another task/profile')
        elif legacy_c2_profile(profile):
            from .artifact_backend import RuntimeBundle, C2_KIND
            from .c2_legacy_runtime import verify_dependencies
            value = m.get('base_runtime')
            if not isinstance(value, dict) or set(value) != {'root', 'manifest', 'kind'}:
                raise ContractError('Pinned original shared C2 base required')
            base = RuntimeBundle(Path(value['root']), FileIdentity(**value['manifest']), value['kind'])
            if base.kind != C2_KIND:
                raise ContractError('Original shared C2 runtime kind required')
            base.verify(full=full)
            verify_dependencies(m.get('legacy_dependencies'), base, task)
        else:
            from .c2_ordinary_runtime import OrdinaryRuntime
            value = m.get('base_runtime')
            if not isinstance(value, dict) or set(value) != {'root', 'manifest', 'kind'}:
                raise ContractError('Pinned ordinary C2 base runtime required')
            base = OrdinaryRuntime(Path(value['root']), FileIdentity(**value['manifest']), value['kind'])
            original = base.verify(full=full)
            if original['task_id'] != task or original['profile_sha256'] != profile.sha256:
                raise ContractError('Development base runtime belongs to another task')
        if task == 'D6.3':
            from .d63_development_dependencies import verify_manifest
            expected.update(verify_manifest(m.get('d63_dependencies')))
        elif m.get('d63_dependencies') is not None:
            raise ContractError('Foreign D6.3 dependency closure')
        if not legacy_c2_profile(profile) and m.get('legacy_dependencies') is not None:
            raise ContractError('Foreign shared C2 dependency closure')
        if task not in D5_TASKS and m.get('d5_context') is not None:
            raise ContractError('Foreign D5 development metadata')
        if m.get('files') != expected:
            raise ContractError('Installed development bootstrap identity changed')
        if full:
            actual = {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}
            if any(p.is_symlink() for p in root.rglob('*')) or actual != set(expected) | {self.manifest.path}:
                raise ContractError('Development runtime inventory changed')
            from .verification import verify_files
            verify_files((FileIdentity(name, sha) for name, sha in expected.items()), root)
            for sha, row in m['assets'].items():
                if (root / 'assets' / sha).stat().st_size > row['max_bytes']:
                    raise ContractError('Oversized pinned development asset')
        return m


def prepare_runtime(destination, profile, *, asset_cache=None, base_runtime=None, d63_release=None,
                    legacy_dependencies=None, d5_context=None):
    from .artifact_backend import _plain, _sha
    from .c1_native_runtime import SITE_CUSTOMIZE_BASE
    if profile.sha256 != selected_profile(profile.task_id, revision=profile_revision(profile)).sha256:
        raise ContractError('Unreviewed development profile')
    task = profile.task_id
    if (task == 'D6.3') != (d63_release is not None):
        raise ContractError('D6.3 development requires its own selected-release dependencies')
    if task in C1_TASKS:
        if asset_cache is None or base_runtime is not None:
            raise ContractError('C1 development requires its pinned offline asset cache')
        cache = _plain(asset_cache)
        assets = c1_assets(task)
        for sha, row in assets.items():
            FileIdentity(sha, sha).verify(cache)
            if (cache / sha).stat().st_size > row['max_bytes']:
                raise ContractError('Oversized offline development asset')
        payload = c1_payload(profile)
    elif task in D5_TASKS:
        from .d5_native_runtime import D5Runtime, version
        from .d5_development import D5DevelopmentContext
        if (type(base_runtime) is not D5Runtime or base_runtime.kind != version(task)
                or type(d5_context) is not D5DevelopmentContext or asset_cache is not None):
            raise ContractError('Exact D5 development base and metadata required')
        original = base_runtime.verify()
        d5_context.verify()
        if original['task_id'] != task or d5_context.identity['task_id'] != task:
            raise ContractError('D5 development base/context belongs to another task')
        assets, payload = {}, d5_payload()
    elif task in CPU_TASKS:
        if type(base_runtime) is not cpu_runtime_class(task) or asset_cache is not None:
            raise ContractError('CPU development requires its exact original sealed runtime')
        original=base_runtime.verify()
        if original['task_id']!=task or original['profile_sha256']!=profile.sha256:
            raise ContractError('CPU development base identity mismatch')
        assets,payload={},{}
    elif legacy_c2_profile(profile):
        from .artifact_backend import RuntimeBundle, C2_KIND
        from .c2_legacy_runtime import verify_dependencies
        if type(base_runtime) is not RuntimeBundle or base_runtime.kind != C2_KIND or asset_cache is not None:
            raise ContractError('Development requires original shared C2 runtime')
        base_runtime.verify()
        verify_dependencies(legacy_dependencies, base_runtime, task)
        assets, payload = {}, {}
    else:
        from .c2_ordinary_runtime import OrdinaryRuntime
        if type(base_runtime) is not OrdinaryRuntime or asset_cache is not None:
            raise ContractError('C2 development requires its exact original offline base')
        original = base_runtime.verify()
        if original['task_id'] != task or original['profile_sha256'] != profile.sha256:
            raise ContractError('Development base task/profile differs')
        assets = {}
        payload = c2_payload()
    if not legacy_c2_profile(profile) and legacy_dependencies is not None:
        raise ContractError('Foreign shared C2 dependencies')
    if task not in D5_TASKS and d5_context is not None:
        raise ContractError('Foreign D5 development metadata')
    root = _plain(destination)
    root.mkdir(parents=True, exist_ok=False)
    for name, raw in payload.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    for sha in assets:
        (root / 'assets').mkdir(exist_ok=True)
        shutil.copyfile(cache / sha, root / 'assets' / sha)
    d63_dependencies = None
    if task == 'D6.3':
        from .d63_development_dependencies import prepare
        d63_dependencies = prepare(d63_release, root)
    from caesrbench.runtime.probes import blender_runtime
    m = dict(kind=KIND, task_id=task, profile_sha256=profile.sha256, development_seconds=3600,
        files={str(p.relative_to(root)): _sha(p) for p in root.rglob('*') if p.is_file()}, assets=assets,
        d63_dependencies=d63_dependencies,
        base_runtime=None if base_runtime is None else base_runtime.identity,
        blender_version='4.5.3' if task in C1_TASKS else None,
        blender_archive_sha256=blender_runtime.ARCHIVE_SHA256 if task in C1_TASKS else None,
        sitecustomize_preimage_sha256=hashlib.sha256(SITE_CUSTOMIZE_BASE).hexdigest() if task in C1_TASKS else None,
        qualification_passed=False, public_only=True, os_and_assigned_driver_sealed=False,
        provisioning_network='offline exact source identities; no missing-dependency fallback')
    if legacy_c2_profile(profile):
        m['legacy_dependencies'] = legacy_dependencies
    if task in D5_TASKS:
        m['d5_context'] = d5_context.identity
    if profile_revision(profile) is not None:m['execution_revision']=profile_revision(profile)
    manifest = root / 'runtime_manifest.json'
    manifest.write_bytes(canonical_bytes(m) + b'\n')
    result = ArtifactDevelopmentRuntime(root, FileIdentity(manifest.name, _sha(manifest)))
    result.verify()
    return result
