"""Source transport receipts remain static, versioned and independently checked."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from caesrbench.runtime import d2_reconstruction_submission as submission
from caesrbench.runtime import public_stream


@pytest.fixture
def package(tmp_path):
    root = tmp_path / 'submission'
    root.mkdir()
    (root / 'reconstruction.json').write_text('{}')
    (root / 'summary.md').write_text('Static source package fixture.\n')
    return root


@pytest.mark.parametrize('task', ['D2.1', 'D2.2', 'D2.3', 'D2.4', 'D2.5'])
def test_static_receipt_and_worker_digest_match(package, task):
    sealed = submission.seal_package(package, task)
    assert sealed['profile'] == task.lower() + '-direct-reconstruction-v2'
    snapshot = submission.inspect_snapshot(package, task)
    worker_value = {key: sealed[key] for key in ('profile', 'files', 'total_bytes')}
    expected = hashlib.sha256(json.dumps(worker_value, sort_keys=True,
                                         separators=(',', ':')).encode()).hexdigest()
    assert snapshot['digest'] == expected
    assert submission.inspect_package(package, task) == sealed


def test_version_profile_and_entrypoint_do_not_accept_legacy(package):
    submission.seal_package(package, 'D2.1')
    with pytest.raises(ValueError, match='Manifest/profile'):
        submission.inspect_package(package, 'D2.2')
    manifest = json.loads((package / 'submission.json').read_text())
    manifest['entrypoint'] = 'build_animation.py'
    (package / 'submission.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='Manifest/profile'):
        submission.inspect_package(package, 'D2.1')
    with pytest.raises(ValueError, match='Unknown'):
        submission.worker_validator('D1.1')


def test_changed_and_added_files_require_new_receipt(package):
    before = submission.seal_package(package, 'D2.1')
    (package / 'summary.md').write_text('Changed summary')
    with pytest.raises(ValueError, match='hashes'):
        submission.inspect_snapshot(package, 'D2.1')
    after = submission.seal_package(package, 'D2.1')
    assert before != after
    (package / 'unsealed.bin').write_bytes(b'extra')
    with pytest.raises(ValueError, match='hashes'):
        submission.inspect_package(package, 'D2.1')


@pytest.mark.parametrize('kind', ['symlink', 'hardlink', 'manifest_symlink'])
def test_linked_files_are_rejected_before_sealing(package, tmp_path, kind):
    outside = tmp_path / 'outside'
    outside.write_text('unchanged')
    if kind == 'hardlink':
        os.link(outside, package / 'linked')
    else:
        (package / ('submission.json' if kind == 'manifest_symlink' else 'linked')).symlink_to(outside)
    with pytest.raises(ValueError):
        submission.seal_package(package, 'D2.1')
    assert outside.read_text() == 'unchanged'


def test_supervisor_uses_trusted_dependencies_and_matches_controller(package, tmp_path):
    expected = submission.seal_package(package, 'D2.1')
    for name, source in submission.supervisor_validator_sources().items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    public = tmp_path / 'public'
    public.mkdir()
    (public / 'blender_submission.py').write_bytes(submission.worker_validator('D2.1'))
    decoy = public / 'caesrbench'
    decoy.mkdir()
    (decoy / '__init__.py').write_text('raise RuntimeError("untrusted dependency")')
    script = '''import json, sys
sys.path.insert(0, sys.argv[1])
import caesrbench.runtime
sys.path.insert(0, sys.argv[2])
from blender_submission import inspect_package
import caesrbench.runtime.d2_reconstruction_submission as adapter
assert adapter.__file__.startswith(sys.argv[1])
print(json.dumps(inspect_package(sys.argv[3])))
'''
    result = subprocess.run([sys.executable, '-I', '-c', script, str(tmp_path / 'src'),
                             str(public), str(package)], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == expected


def test_public_cli_packages_and_inspects_without_building(package, tmp_path, capsys):
    from caesrbench.domains.reconstruction_tool import main
    public = tmp_path / 'public'
    public.mkdir()
    from caesrbench.tasks.d2_reconstruction.synthetic import specification
    templates, contract, assets, animation, _ = specification('D2.1')
    (public / 'scene_contract.json').write_text(json.dumps(contract))
    (public / 'assets.json').write_text(json.dumps(templates))
    (package / 'reconstruction.json').write_text(json.dumps(dict(
        version='d2-reconstruction-v1', assets=assets, animation=animation, context=None)))
    common = ['--public', str(public), '--submission', str(package)]
    assert main(['package', *common]) == 0
    packaged = json.loads(capsys.readouterr().out)
    assert main(['inspect-package', *common]) == 0
    assert json.loads(capsys.readouterr().out) == packaged


def test_curated_public_sdk_cli_and_wrapper_are_self_contained(package, tmp_path):
    from caesrbench.runtime.d2_reconstruction_stages import public_interface
    public = tmp_path / 'public'
    for name, data in public_interface('D2.1').items():
        path = public / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    from caesrbench.tasks.d2_reconstruction.synthetic import specification
    templates, contract, assets, animation, _ = specification('D2.1')
    (public / 'scene_contract.json').write_text(json.dumps(contract))
    (public / 'assets.json').write_text(json.dumps(templates))
    (package / 'reconstruction.json').write_text(json.dumps(dict(
        version='d2-reconstruction-v1', assets=assets, animation=animation, context=None)))
    script = '''import json, sys
sys.path.insert(0, sys.argv[1])
from caesrbench.domains.reconstruction_tool import main
main(['package', '--public', sys.argv[2], '--submission', sys.argv[3]])
from blender_submission import inspect_package
result = inspect_package(sys.argv[3])
assert result['profile'] == 'd2.1-direct-reconstruction-v2'
'''
    result = subprocess.run([sys.executable, '-I', '-c', script, str(public / 'interface'),
                             str(public), str(package)], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == submission.inspect_package(package, 'D2.1')


def test_new_public_metadata_round_trips_through_worker(tmp_path):
    public = tmp_path / 'source'
    public.mkdir()
    for name, data in [('scoring_policy.json', b'{"version":"fixture"}'),
                       ('target_identities.json', b'[]')]:
        (public / name).write_bytes(data)
    manifest = public_stream.inventory(public, 'D2.1')
    base, guest, work = (tmp_path / name for name in ('base', 'guest', 'work'))
    for directory in (base, guest, work):
        directory.mkdir()
    call = lambda **request: public_stream.receive(base, guest, work, request)
    call(op='public-stream-begin', task_id='D2.1')
    for name, record in manifest.items():
        call(op='public-stream-file', name=name, **record)
        call(op='public-stream-chunk', offset=0,
             data=base64.b64encode((public / name).read_bytes()).decode())
        call(op='public-stream-end-file')
    result = call(op='public-stream-finish', inventory_sha256=public_stream.manifest_digest(manifest))
    assert result['status'] == 'public_ready'
    assert public_stream.inventory(guest / 'public', 'D2.1') == manifest


@pytest.mark.parametrize('name', ['private/scoring.json', 'reference_assets.json',
                                  'scoring.json', '../scoring_policy.json',
                                  'scoring_policy.json/secret'])
def test_public_metadata_allowlist_remains_narrow(name):
    with pytest.raises(ValueError):
        public_stream.public_name(name)
