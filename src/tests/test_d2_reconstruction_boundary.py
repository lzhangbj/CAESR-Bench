"""Adversarial independent-boundary and public-program integration checks."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.domains.reconstruction_capture import validate_reconstruction, materialize_reconstruction, parse_reconstruction
from caesrbench.domains.reconstruction_sdk import Reconstruction
from caesrbench.tasks.d2_reconstruction.synthetic import specification


@pytest.fixture
def case():
    templates, contract, assets, animation, _ = specification('D2.1')
    submission = {'version': 'd2-reconstruction-v1', 'assets': assets, 'animation': animation, 'context': None}
    return templates, contract, submission


def rehash(submission, aid='a0'):
    submission['assets'][aid]['sha256'] = asset_digest(submission['assets'][aid])
    for b in submission['animation']['bindings']:
        if b['asset_id'] == aid:
            b['asset_sha256'] = submission['assets'][aid]['sha256']


def test_geometry_and_motion_are_one_validated_scene(case):
    templates, contract, submission = case
    assert templates['a0']['sha256'] != submission['assets']['a0']['sha256']
    assets, motion, effective = materialize_reconstruction(submission, contract, templates)
    assert assets == submission['assets'] and motion == submission['animation']
    assets['a0']['scene']['materials'][0]['color'] = [0, 0, 0]
    assert assets != submission['assets']  # Materialization cannot mutate submission.
    assert effective['context'] == contract['context']


def test_fake_asset_hash_rejected(case):
    templates, contract, s = case
    s['assets']['a0']['scene']['materials'][0]['color'] = [0, 0, 0]
    with pytest.raises(ValueError, match='digest'):
        validate_reconstruction(s, contract, templates)


def test_hidden_lighting_camera_and_context_changes_rejected(case):
    templates, contract, original = case
    s = deepcopy(original); s['assets']['a0']['scene']['environment']['strength'] = 2; rehash(s)
    with pytest.raises(ValueError, match='lighting'):
        validate_reconstruction(s, contract, templates)
    s = deepcopy(original); s['context'] = deepcopy(contract['context'])
    with pytest.raises(ValueError, match='Fixed surroundings'):
        validate_reconstruction(s, contract, templates)


def test_geometry_cannot_absorb_world_translation(case):
    templates, contract, s = case
    for mesh in s['assets']['a0']['scene']['meshes']:
        for vertex in mesh['vertices']:
            vertex[0] += .1
    for b in s['animation']['bindings']:
        if b['asset_id'] == 'a0':
            for p in b['translations']:
                p[0] -= .1
    rehash(s)
    with pytest.raises(ValueError, match='canonical center'):
        validate_reconstruction(s, contract, templates)


def test_resource_and_nan_boundaries(case):
    templates, contract, s = case
    contract['reconstruction']['max_total_vertices'] = 1
    with pytest.raises(ValueError, match='geometry budget'):
        validate_reconstruction(s, contract, templates)
    with pytest.raises(ValueError):
        parse_reconstruction(b'{"version":NaN}', contract, templates)


def test_unobserved_excursion_breaks_disclosed_d21_motion(case):
    templates, contract, s = case
    b = s['animation']['bindings'][0]
    t = (b['times'][0] + b['times'][1]) / 2
    b['times'].insert(1, t); b['translations'].insert(1, [10, 0, 0]); b['quaternions'].insert(1, [1, 0, 0, 0])
    with pytest.raises(ValueError, match='interpolation guarantee'):
        validate_reconstruction(s, contract, templates)


def test_public_sdk_program_to_independent_data_validation(case, tmp_path):
    from caesrbench.runtime.d2_reconstruction_stages import install_interface
    templates, contract, s = case
    public = tmp_path / 'public'; public.mkdir()
    (public / 'assets.json').write_text(json.dumps(templates))
    (public / 'scene_contract.json').write_text(json.dumps(contract))
    (public / 'observations.json').write_text('[]')
    (public / 'cameras.json').write_text('{}')
    install_interface(public, 'D2.1')
    assert not list((public / 'interface').rglob('evaluation.py'))
    assert not list((public / 'interface').rglob('synthetic.py'))
    source = tmp_path / 'submission'; source.mkdir()
    (source / 'solution.json').write_text(json.dumps(s))
    (source / 'build_reconstruction.py').write_text(
        'import json\nfrom pathlib import Path\n'
        'def build_reconstruction(asset_dir):\n'
        '    return json.loads(Path(__file__).with_name("solution.json").read_text())\n')
    output = tmp_path / 'capture.json'
    command = [sys.executable, '-I', '-c',
               'import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module("caesrbench.domains.reconstruction_build",run_name="__main__")',
               str(public / 'interface'), '--public', str(public), '--submission', str(source), '--output', str(output)]
    proc = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert parse_reconstruction(output.read_bytes(), contract, templates) == s


def test_current_dispatch_rejects_retired_profiles():
    from caesrbench.tasks.registry import load_task, available_tasks
    for i in range(1, 6):
        task = f'D2.{i}'
        assert load_task(task).profile == task.lower() + '-direct-reconstruction-v2'
        old_profile = 'd2.5-traffic-scene-v2' if i == 5 else task.lower() + '-k-animation-v1-draft'
        with pytest.raises(ValueError):load_task(task, profile=old_profile)
    records = [r for r in available_tasks() if r['task_id'].startswith('D2.')]
    assert len(records) == 5 and all(not r['benchmark_eligible'] for r in records)


def test_sdk_rehashes_reconstructed_assets(case):
    templates, contract, s = case
    template_hash = templates['a0']['sha256']
    templates['a0']['scene']['materials'][0]['color'] = [.1, .2, .3]
    obj = Reconstruction(contract['interval'], templates)
    assert obj.assets['a0']['sha256'] != template_hash
    assert obj.assets['a0']['sha256'] == asset_digest(obj.assets['a0'])


def test_fresh_curated_judge_scores_and_rejects_numeric_submission(tmp_path):
    from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case
    from caesrbench.runtime.d2_reconstruction_stages import runtime_files
    root = tmp_path / 'case'; prepare_case(root, task_id='D2.1', resolution=24, renderer='cpu-triangle-fixture-v1')
    capture_dir = tmp_path / 'capture'; capture_dir.mkdir()
    capture = capture_dir / 'reconstruction.json'
    capture.write_bytes((root / 'private/reference_submission.json').read_bytes())
    from caesrbench.runtime.d2_reconstruction_submission import seal_package
    (capture_dir/'summary.md').write_text('Independent judge fixture')
    marker = tmp_path/'executed'
    (capture_dir/'build_reconstruction.py').write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n')
    seal_package(capture_dir, 'D2.1')
    runtime = tmp_path / 'runtime'; runtime.mkdir()
    for name, data in runtime_files('D2.1', 'judge').items():
        p = runtime / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
    script = runtime / 'judge.py'
    text = script.read_text()
    for source, destination in [('/stage/runtime', runtime), ('/work/case', tmp_path / 'judge-case'),
                                ('/public', root / 'public'), ('/stage/private', root / 'private'),
                                ('/stage/submission', capture_dir), ('/work/results', tmp_path / 'results')]:
        text = text.replace(source, str(destination))
    script.write_text(text)
    def judge():
        import shutil
        shutil.rmtree(tmp_path / 'judge-case', ignore_errors=True)
        result = subprocess.run([sys.executable, '-I', str(script)], cwd=tmp_path,
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stderr
        return json.loads((tmp_path / 'results/report.json').read_text())
    assert judge()['overall_score'] == pytest.approx(100)
    assert not marker.exists()
    capture.write_text('{invalid json')
    seal_package(capture_dir, 'D2.1')
    report = judge()
    assert report['status'] == 'invalid_submission' and report['overall_score'] == 0


def test_sdk_export_roundtrip_is_same_scene(case, tmp_path):
    templates, contract, capture = case
    result = Reconstruction(contract['interval'], capture['assets'], capture['context'])
    # Preserve the SDK channel container; install the known continuous bindings.
    result.animation.to_capture = lambda: deepcopy(capture['animation'])
    path = result.export(tmp_path/'reconstruction.json', contract=contract, templates=templates)
    expected = deepcopy(capture)
    for asset in expected['assets'].values():
        asset.setdefault('rig', None)
    assert parse_reconstruction(path.read_bytes(), contract, templates) == expected


def test_source_only_package_cannot_be_accepted(tmp_path):
    from caesrbench.runtime.d2_reconstruction_submission import seal_package
    (tmp_path/'build_reconstruction.py').write_text('raise RuntimeError("must not execute")')
    (tmp_path/'summary.md').write_text('No exported scene')
    with pytest.raises(ValueError, match='reconstruction.json'):
        seal_package(tmp_path, 'D2.4')
