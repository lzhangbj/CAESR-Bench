import hashlib
import io
import json
import subprocess
import sys
import zipfile

import pytest

from caesrbench.agentpod.runtime_layout import WHEEL_UNPACK, delivery_steps, runtime_layout


def _fake(tmp_path):
    runtime = tmp_path / 'runtime'
    (runtime / 'assets').mkdir(parents=True)
    assets = {}
    for role, name in (('blender', 'blender-4.5.3-linux-x64.tar.xz'), ('cp310', 'numpy-cp310.whl'),
                       ('cp311', 'scipy-cp311.whl'), ('system-library', 'libsm6.deb')):
        data = name.encode()
        sha = hashlib.sha256(data).hexdigest()
        (runtime / 'assets' / sha).write_bytes(data)
        assets[sha] = {'role': role, 'urls': ['https://example.invalid/' + name], 'max_bytes': 100}
    (runtime / 'runtime_manifest.json').write_text(json.dumps({'assets': assets, 'blender_version': '4.5.3'}))
    package = tmp_path / 'package'
    (package / 'cases/D2.3/public').mkdir(parents=True)
    return package, runtime, tmp_path / 'host'


def test_d23_layout_paths_and_env(tmp_path):
    package, runtime, host = _fake(tmp_path)
    layout = runtime_layout('D2.3', package_root=package, runtime_root=runtime, host_dir=host, verify=True)
    targets = {target for _, target, _ in layout.entries()}
    assert {'/opt/blender', '/opt/vendor', '/public', '/usr/local/lib/python3.10/dist-packages',
            '/opt/blender/4.5/python/lib/python3.11/site-packages'} <= targets
    assert all(ro for _, _, ro in layout.entries())
    assert (package / 'cases/D2.3/public', '/public', True) in layout.entries()
    assert layout.env['PYTHONPATH'] == '/opt/vendor' and '/opt/caesrbench/runtime/bin' in layout.env['PATH']
    assert layout.gpu_count == 1 and layout.memory_mounts == {'/dev/shm': 1024}
    mounts = layout.volume_mounts()
    assert {'name': 'runtime', 'mountPath': '/usr/local/lib/python3.10/dist-packages',
            'subPath': 'vendor', 'readOnly': True} in mounts
    steps = delivery_steps(layout)
    kinds = [argv[0] for _, _, argv in steps]
    assert kinds.index('tar') < kinds.index('python3')  # archive before wheels unpacked into it


def test_unknown_task_and_digest(tmp_path):
    package, runtime, host = _fake(tmp_path)
    with pytest.raises(ValueError):
        runtime_layout('D9.9', package_root=package, runtime_root=runtime, host_dir=host)
    next((runtime / 'assets').iterdir()).write_bytes(b'changed')
    with pytest.raises(ValueError):
        runtime_layout('D2.3', package_root=package, runtime_root=runtime, host_dir=host, verify=True)


def test_wheel_unpack_skips_data_and_rejects_traversal(tmp_path):
    def wheel(names):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            for n in names:
                z.writestr(n, b'x')
        return buf.getvalue()
    run = lambda data: subprocess.run([sys.executable, '-I', '-c', WHEEL_UNPACK, str(tmp_path / 'out')],
                                      input=data, capture_output=True)
    assert run(wheel(['pkg/__init__.py', 'pkg-1.0.data/scripts/x'])).returncode == 0
    assert (tmp_path / 'out/pkg/__init__.py').is_file() and not (tmp_path / 'out/pkg-1.0.data').exists()
    assert run(wheel(['../evil'])).returncode != 0


def test_keep_pycache_delivers_a_directory_exactly(tmp_path):
    """A frozen submission must arrive as taken: ``Source(keep_pycache=True)`` also delivers
    ``__pycache__`` directories; the default leaves them out, and the inventory counts what is
    delivered in both cases."""
    import tarfile
    from types import SimpleNamespace
    from caesrbench.agentpod import materials
    from caesrbench.agentpod.runtime_layout import Mount, Source

    root = tmp_path / 'submission'
    (root / '__pycache__').mkdir(parents=True)
    (root / 'a.py').write_text('x = 1\n')
    (root / 'top.pyc').write_bytes(b'\0' * 7)
    (root / '__pycache__' / 'a.cpython-310.pyc').write_bytes(b'\0' * 59)

    def names(writer):
        buf = io.BytesIO()
        writer(buf)
        buf.seek(0)
        with tarfile.open(fileobj=buf, mode='r|') as tf:
            return sorted(m.name for m in tf if m.isreg())

    assert names(materials._tar_dir(root)) == ['a.py', 'top.pyc']
    assert names(materials._tar_dir(root, keep_pycache=True)) == ['__pycache__/a.cpython-310.pyc', 'a.py', 'top.pyc']

    plain = Mount('s', '/stage/submission', True, (Source('dir', root),))
    exact = Mount('s', '/stage/submission', True, (Source('dir', root, keep_pycache=True),))
    assert [k for k, _, _ in delivery_steps(SimpleNamespace(mounts=(plain,)))] == ['tar']
    assert [k for k, _, _ in delivery_steps(SimpleNamespace(mounts=(exact,)))] == ['tar-all']
    assert materials.inventory([plain])[0]['files'] == 2
    row = materials.inventory([exact])[0]
    assert row['files'] == 3 and row['keep_pycache'] is True
    with pytest.raises(ValueError):
        Source('tree', root, keep_pycache=True)
