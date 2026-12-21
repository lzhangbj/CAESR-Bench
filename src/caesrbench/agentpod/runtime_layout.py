"""Task runtime layout for the plain agent container.

The gVisor guest used to see a curated root assembled inside the Pod. In the
plain container the root is the Pod image; the task runtime is delivered into a
Pod-local *runtime volume* before the agent starts and mounted read-only (volume
``subPath`` mounts) at the exact paths the guest used. No image registry, no
extra privileges for the agent container.

``runtime_layout(task_id, ...)`` returns, per mount, the host sources (directory,
``.tar.xz`` archive or wheel) and the container path, plus the agent process
environment. Add tasks to ``_LAYOUTS``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path

BLENDER_ARCHIVE_PREFIX = 'blender-4.5.3-linux-x64'
BLENDER_PY311_SITE = '4.5/python/lib/python3.11/site-packages'
LAUNCHERS = {
    # Same text the trusted D2 installer wrote to /usr/bin in the guest root.
    'D2': ('caesrbench-reconstruction',
           '#!/usr/bin/python3\nimport runpy,sys\nsys.path.insert(0,"/public/interface")\n'
           'runpy.run_module("caesrbench.domains.reconstruction_tool",run_name="__main__")\n'),
}
_DEFAULT = object()


@dataclass(frozen=True)
class Source:
    """One host input. ``kind``: ``dir`` (regular files and directories copied, links
    dropped, modes normalised), ``tree`` (files, directories and symlinks, modes kept), ``tar.xz`` (archive,
    ``strip`` top-level directory removed) or ``wheel`` (unzipped, ``*.data``
    members skipped, as the original offline installer did). ``into`` is a
    relative directory inside the mount. ``dir`` and ``tree`` leave out directories named
    ``__pycache__`` (our own packages must not carry them); ``keep_pycache=True`` (``dir`` only)
    delivers them too: a frozen submission is data and must arrive exactly as it was taken
    (a sealed manifest may list such files)."""
    kind: str
    path: Path
    into: str = ''
    strip: str | None = None
    keep_pycache: bool = False

    def __post_init__(self):
        if self.keep_pycache and self.kind != 'dir':
            raise ValueError('keep_pycache applies to dir sources only')


@dataclass(frozen=True)
class Mount:
    name: str            # subPath in the runtime volume
    target: str          # mount path in the agent container
    read_only: bool
    sources: tuple[Source, ...]
    aliases: tuple[str, ...] = ()   # further container paths showing the same subPath


@dataclass(frozen=True)
class RuntimeLayout:
    task_id: str
    mounts: tuple[Mount, ...]
    env: dict[str, str]
    container_env: dict[str, str] = field(default_factory=dict)   # set on the container (runtime hooks)
    memory_mounts: dict[str, int] = field(default_factory=dict)   # path -> MiB (emptyDir medium Memory)
    gpu_count: int = 0
    runtime_volume_mib: int = 0

    def entries(self):
        """``[(host source path, container path, read_only)]``."""
        return [(s.path, target + ('/' + s.into if s.into else ''), m.read_only)
                for m in self.mounts for target in (m.target, *m.aliases) for s in m.sources]

    def volume_mounts(self, volume: str = 'runtime'):
        """Kubernetes ``volumeMounts`` for the agent container."""
        return [{'name': volume, 'mountPath': target, 'subPath': m.name, 'readOnly': m.read_only}
                for m in self.mounts for target in (m.target, *m.aliases)]


def _manifest(runtime_root: Path, *, verify: bool):
    manifest = json.loads((runtime_root / 'runtime_manifest.json').read_bytes())
    if verify:
        for sha in manifest['assets']:
            digest = hashlib.sha256()
            with (runtime_root / 'assets' / sha).open('rb') as f:
                while block := f.read(1 << 20):
                    digest.update(block)
            if digest.hexdigest() != sha:
                raise ValueError('runtime asset digest mismatch: ' + sha)
    return manifest


def prepare_host_files(task_id: str, runtime_root: Path, host_dir: Path, launcher=_DEFAULT):
    """Write the small generated inputs (system libraries, launcher) under host_dir.

    ``launcher``: ``(name, text)`` for ``host_dir/bin``, ``None`` for no launcher; by default
    the task family's entry of :data:`LAUNCHERS` if it has one (only D2 has)."""
    from caesrbench.runtime.probes import blender_runtime
    host_dir = Path(host_dir)
    (host_dir / 'lib').mkdir(parents=True, exist_ok=True)
    (host_dir / 'bin').mkdir(parents=True, exist_ok=True)
    for _, digest, soname in blender_runtime.SYSTEM_PACKAGES:
        data = (Path(runtime_root) / 'assets' / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('system package digest mismatch')
        out = host_dir / 'lib' / soname
        out.write_bytes(blender_runtime.deb_library(data, soname))
        out.chmod(0o755)
    if launcher is _DEFAULT:
        launcher = LAUNCHERS.get(task_id.split('.')[0])
    if launcher is not None:
        name, text = launcher
        (host_dir / 'bin' / name).write_text(text)
        (host_dir / 'bin' / name).chmod(0o755)


def blender_static_mounts(task_id, public_dir, runtime_root, *, verify=False) -> tuple:
    """Blender 4.5.3 (+ cp311 wheels), the cp310 vendor wheels and ``/public`` of a published
    C1 runtime (``runtime_manifest.json`` + ``assets/``). ``public_dir`` is the task's own
    public directory (it differs between D1, D2 and D3 packages)."""
    m = _manifest(Path(runtime_root), verify=verify)
    assets = Path(runtime_root) / 'assets'
    by_role = {}
    for sha, row in sorted(m['assets'].items()):
        by_role.setdefault(row['role'], []).append((sha, row['urls'][0].rsplit('/', 1)[-1]))
    if m.get('blender_version') != '4.5.3' or len(by_role.get('blender', ())) != 1:
        raise ValueError('Blender 4.5.3 runtime required')
    wheels = lambda role, into: tuple(Source('wheel', assets / sha, into) for sha, _ in by_role.get(role, ()))
    blender = Mount('blender', '/opt/blender', True,
                    (Source('tar.xz', assets / by_role['blender'][0][0], strip=BLENDER_ARCHIVE_PREFIX),
                     *wheels('cp311', BLENDER_PY311_SITE)))
    return (
        blender,
        # The guest's sitecustomize appended /opt/vendor so `python3 -I` saw it too;
        # the image's own site dir (empty in the Pod image) gives the same effect.
        Mount('vendor', '/opt/vendor', True, wheels('cp310', ''),
              aliases=('/usr/local/lib/python3.10/dist-packages',)),
        Mount('public', '/public', True, (Source('dir', Path(public_dir)),)),
    )


def blender_host_mounts(host_dir, *, launcher: bool = True) -> tuple:
    """Mounts of what :func:`prepare_host_files` wrote (system libraries, optional launcher)."""
    host_dir = Path(host_dir)
    out = (Mount('lib', '/opt/caesrbench/runtime/lib', True, (Source('dir', host_dir / 'lib'),)),)
    if launcher:
        out += (Mount('bin', '/opt/caesrbench/runtime/bin', True, (Source('dir', host_dir / 'bin'),)),)
    return out


def blender_env() -> dict:
    """Agent environment of the Blender runtime (guest values, adapted per DESIGN.md)."""
    return {
        'PATH': '/work/venv/bin:/opt/caesrbench/runtime/bin:/opt/caesrbench/bin:/usr/local/bin:/usr/bin:/bin',
        'HOME': '/work/home', 'TMPDIR': '/work/tmp',
        'PYTHONPATH': '/opt/vendor', 'PYTHONDONTWRITEBYTECODE': '1',
        'PIP_NO_INDEX': '1', 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'LANG': 'C.UTF-8',
        # libSM/libICE are not in the Pod image; Blender's own libs use RPATH.
        'LD_LIBRARY_PATH': '/opt/caesrbench/runtime/lib',
        'CUDA_CACHE_DISABLE': '0', 'CUDA_CACHE_PATH': '/work/cuda-cache',
        'CUDA_CACHE_MAXSIZE': str(4096 * 1024 ** 2),
    }


BLENDER_CONTAINER_ENV = {'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility'}


def _blender_d2(task_id, package_root, runtime_root, host_dir, verify):
    mounts = (*blender_static_mounts(task_id, package_root / 'cases' / task_id / 'public', runtime_root,
                                     verify=verify),
              *blender_host_mounts(host_dir))
    return RuntimeLayout(task_id, mounts, blender_env(), container_env=dict(BLENDER_CONTAINER_ENV),
                         memory_mounts={'/dev/shm': 1024}, gpu_count=1, runtime_volume_mib=8192)


_LAYOUTS = {'D2.3': _blender_d2}

# Wheel unpack in the loader container (Pod-image python3, stdin = wheel bytes):
# same member rules as the original scientific installer, *.data skipped.
WHEEL_UNPACK = r'''
import io,pathlib,stat,sys,zipfile
target=pathlib.Path(sys.argv[1]);z=zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read()))
for m in z.infolist():
 n=m.filename.rstrip('/');p=n.split('/')
 if not n or n.startswith('/') or '\\' in n or any(x in ('','.','..') for x in p) or stat.S_ISLNK(m.external_attr>>16):raise SystemExit('unsafe wheel member')
 if any(x.endswith('.data') for x in p):continue
 d=target/n
 if m.is_dir():d.mkdir(parents=True,exist_ok=True);continue
 d.parent.mkdir(parents=True,exist_ok=True);d.write_bytes(z.read(m));d.chmod(0o644)
'''


def delivery_steps(layout: RuntimeLayout, volume_root: str = '/rt'):
    """``[(stdin_kind, host_path, argv)]`` to run in the loader container, in order.

    stdin_kind ``tar`` means: stream ``tar -C host_path -cf - .`` (regular files only);
    ``tar-all`` the same without leaving out ``__pycache__`` directories (``keep_pycache``);
    ``tree`` the same with symlinks and modes kept; ``file`` means:
    stream the file's bytes. Archives come before wheels unpacked into them."""
    steps = []
    for m in layout.mounts:
        for s in m.sources:
            dest = f'{volume_root}/{m.name}' + (f'/{s.into}' if s.into else '')
            if s.kind in ('dir', 'tree'):
                stdin_kind = ('tar-all' if s.keep_pycache else 'tar') if s.kind == 'dir' else 'tree'
                steps.append((stdin_kind, s.path, ['sh', '-c', f'mkdir -p "{dest}" && tar -xf - -C "{dest}" --no-same-owner']))
            elif s.kind == 'tar.xz':
                steps.append(('file', s.path, ['tar', '-xJf', '-', '-C', dest, '--no-same-owner',
                                               '--strip-components=1', s.strip + '/']))
            elif s.kind == 'wheel':
                steps.append(('file', s.path, ['python3', '-I', '-c', WHEEL_UNPACK, dest]))
            else:
                raise ValueError('unknown source kind ' + s.kind)
    return steps


def runtime_layout(task_id: str, *, package_root, runtime_root, host_dir, verify: bool = False) -> RuntimeLayout:
    """Layout for ``task_id``.

    package_root: published package (``cases/<task>/public``); runtime_root:
    published development runtime (``runtime_manifest.json`` + ``assets/``);
    host_dir: where ``prepare_host_files`` wrote generated inputs.
    """
    if task_id not in _LAYOUTS:
        raise ValueError('no agent-pod runtime layout for ' + str(task_id))
    return _LAYOUTS[task_id](task_id, Path(package_root), Path(runtime_root), Path(host_dir), verify)
