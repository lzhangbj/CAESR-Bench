"""Controller-only official launch gate, separate from engineering scoring."""
import hashlib
import json
from pathlib import Path
from .qualification import readiness as score_readiness

REQUIRED = ('direct_scene_control', 'production_resources', 'images_only_workflow',
            'isolation_and_cleanup', 'metric_controls', 'source_access_policy')


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            h.update(block)
    return h.hexdigest()


def code_digest():
    from caesrbench.tasks.d1_1_primitive_scene.readiness import SUPERVISOR_SOURCES
    root = Path(__file__).resolve().parents[2]
    files = list((root/'tasks/d1_5_street').glob('*.py'))
    files += list((root/'tasks/d1_common').glob('*.py'))
    files += [root/name for name in (
        'runtime/d1_5_evaluation.py', 'runtime/d1_5_official.py', 'runtime/d1_cli.py',
        'runtime/d1_stages.py', 'runtime/d1_smoke.py', 'runtime/d1_1_stages.py',
        'runtime/d1_1_development.py', 'runtime/d1_4_evaluation.py',
        'runtime/kubernetes_backend.py', 'runtime/artifact_transport.py',
        'runtime/probes/session_worker.py', 'runtime/development_proxy.py',
        'runtime/source_policy.py', 'runtime/kubernetes_qualification.py',
        'runtime/d1_profiles.py', 'runtime/d1_1_gpu_probe.py',
        'runtime/probes/scientific_runtime.py',
        'tasks/d1_1_primitive_scene/readiness.py')]
    # The supervisor's Python and C GPU boundary are part of admission, including
    # the two-device visibility implementation, not just the in-guest scorer.
    files += [root/name.removeprefix('src/caesrbench/') for name in SUPERVISOR_SOURCES]
    h = hashlib.sha256()
    for path in sorted(set(files)):
        h.update(path.relative_to(root).as_posix().encode()+b'\0')
        h.update(path.read_bytes())
    return h.hexdigest()


def public_digest(case):
    root = Path(case)/'public'
    h = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError('Public launch case cannot contain symlinks')
        if path.is_file():
            h.update(path.relative_to(root).as_posix().encode()+b'\0')
            h.update(bytes.fromhex(digest(path)))
    return h.hexdigest()


def status(case, *, verify_digest=True):
    root = Path(case)
    path = root/'private/launch_qualification.json'
    engineering = score_readiness(root)
    blockers = list(engineering['blockers'])
    if not path.is_file():
        return dict(ready=False, blockers=blockers+list(REQUIRED), official_run=False)
    record = json.loads(path.read_text())
    for name in REQUIRED:
        row = record.get('checks', {}).get(name, {})
        if row.get('passed') is not True:
            blockers.append(name)
            continue
        relative = Path(row.get('receipt', ''))
        if relative.is_absolute() or '..' in relative.parts or relative.parts[:2] != ('private', 'launch_evidence'):
            blockers.append(name+':invalid_receipt')
            continue
        evidence = root/relative
        if (not evidence.is_file() or evidence.is_symlink()
                or not evidence.resolve().is_relative_to((root/'private/launch_evidence').resolve())
                or digest(evidence) != row.get('sha256')):
            blockers.append(name+':missing_or_changed_receipt')
    if record.get('admission_mode') != 'synthetic_observed_surface_and_novel_view':
        blockers.append('invalid_admission_mode')
    if record.get('score_fingerprint') != engineering.get('fingerprint'):
        blockers.append('score_qualification_changed')
    score_receipt = root/'private/native_qualification.json'
    if (not score_receipt.is_file() or score_receipt.is_symlink()
            or digest(score_receipt) != record.get('score_receipt_sha256')):
        blockers.append('score_receipt_changed')
    if verify_digest:
        if public_digest(root) != record.get('public_digest'):
            blockers.append('public_case_changed')
        if code_digest() != record.get('code_digest'):
            blockers.append('code_changed')
        from caesrbench.runtime.d1_stages import validate_installed_interface
        try:
            validate_installed_interface(root/'public', 'D1.5')
        except ValueError:
            blockers.append('stale_public_interface')
    return dict(ready=not blockers, blockers=blockers, official_run=False,
                case_digest=record.get('score_fingerprint'), public_digest=record.get('public_digest'),
                code_digest=record.get('code_digest'), receipt_sha256=digest(path),
                admission_mode=record.get('admission_mode'))


def require_ready(case, expected=None):
    current = status(case)
    if not current['ready']:
        raise ValueError('D1.5 official launch blocked: '+', '.join(current['blockers']))
    if expected is not None and any(current[k] != expected[k] for k in
                                   ('case_digest','public_digest','code_digest','receipt_sha256')):
        raise ValueError('D1.5 qualification changed during evaluation')
    return current
