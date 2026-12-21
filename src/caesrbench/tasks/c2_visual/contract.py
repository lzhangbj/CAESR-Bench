"""Inert package validation; never import a submitted program on the controller."""
import hashlib
import json
import math
from pathlib import Path

from caesrbench.tasks.d4_1_rigid_collision.package import inventory, validate_receipt, digest, IntegrityError

GIB = 1024 ** 3


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
    temporary.replace(path)


def relative(value):
    if (not isinstance(value, str) or not value or value.startswith('/') or
            '\\' in value or '\0' in value or any(p in ('', '.', '..') for p in value.split('/'))):
        raise ValueError('Expected a normalized relative path')
    return value


def load_config(path):
    value = json.loads(Path(path).read_text())
    from caesrbench.tasks.c2_registry import policy_for
    from caesrbench.tasks.c2_common.cases import validate_policy, validate_capabilities
    policy = policy_for(value.get('task_id'), 'c2_visual')
    validate_policy(value, policy, 'c2_visual')
    cases = value['cases']
    for case in cases:
        relative(case)
        if '/' in case:
            raise ValueError('Case ID must be one component')
    case_weights(cases, value.get('case_weights'))
    for key in ('input_files', 'capture_files', 'simulation_files', 'scoring_files'):
        if not isinstance(value[key], list) or not value[key]:
            raise ValueError('Missing explicit file allowlist: ' + key)
        for name in value[key]:
            relative(name)
    for key in ('rollout_entry', 'score_entry'):
        relative(value[key])
    if value['rollout_entry'] not in value['simulation_files'] or value['score_entry'] not in value['scoring_files']:
        raise ValueError('Entrypoint absent from stage allowlist')
    if value['score_entry'] in value['simulation_files']:
        raise ValueError('Private scorer must not enter development or simulation')
    for role in ('development', 'simulation', 'scoring'):
        stage = value['stages'][role]
        for key in ('cpu', 'ram_gib', 'gpu', 'storage_gib', 'seconds'):
            if type(stage[key]) is not int or stage[key] < (0 if key == 'gpu' else 1):
                raise ValueError('Invalid stage resource')
        if stage['gpu'] not in (0, 1):
            raise ValueError('Expected zero or one whole GPU')
    validate_capabilities(value, policy, 'c2_visual')
    if not 0 < value.get('capture_bytes', 128 * 1024**2) <= value['stages']['simulation']['storage_gib'] * GIB:
        raise ValueError('Invalid capture size limit')
    if value.get('readiness_policy') is not None:
        from .readiness import technical_policy
        technical_policy(value, Path(path).parent)
    return value


def validate_submission(root, *, max_bytes=5*GIB, max_files=None):
    from caesrbench.tasks.c2_common.submission import check
    return check(root,max_bytes=max_bytes,max_files=max_files,schema_version='1.0')


def source_identity(candidate, runtime):
    """Bind every candidate file plus the full shared execution dependency closure."""
    candidate, runtime = Path(candidate), Path(runtime)
    manifest = validate_receipt(candidate / 'package')
    from .observations import audit_observations
    from caesrbench.tasks.c2_registry import policy_for, policy_sources
    policy = policy_for(load_config(candidate / 'task_config.json')['task_id'], 'c2_visual')
    (policy.public_audit or audit_observations)(candidate / 'package/public')
    for name in ('TASK.md', 'DEVELOPMENT.md'):
        if not (candidate / 'package/public' / name).is_file():
            raise ValueError('Missing agent startup document: ' + name)
    validate_receipt(runtime, 'runtime_manifest.json')
    root = Path(__file__).resolve().parents[4]
    sources = list(Path(__file__).parent.glob('*.py'))
    for folder in ('runtime', 'agents', 'perception', 'tasks/c2_common', 'tasks/d4_common'):
        sources.extend((root / 'src/caesrbench' / folder).rglob('*.py'))
    for name in ('d4_3_cloth/cluster_backend.py', 'd4_3_cloth/cluster_tools.py',
                 'd4_2/media.py',
                 'd4_1_rigid_collision/package.py', 'd4_1_rigid_collision/state.py',
                 'd4_1_rigid_collision/session.py', 'd4_1_rigid_collision/runtime.py'):
        sources.append(root / 'src/caesrbench/tasks' / name)
    sources.extend(policy_sources(root))
    for directory in policy.identity_source_dirs:
        sources.extend((root / directory).glob('*.py'))
    files = {str(p.relative_to(root)): digest(p) for p in sorted(set(sources))}
    # Runtime/program directories contain maintainer-authored code only; witnesses
    # and qualification outputs are deliberately outside this identity subtree.
    extras = {}
    for name in ('stage_code', 'services'):
        if (candidate / name).exists():
            extras[name] = inventory(candidate / name)
    return dict(task=load_config(candidate / 'task_config.json')['task_id'],
                config_sha256=digest(candidate / 'task_config.json'),
                package_sha256=digest(candidate / 'package/manifest.json'),
                runtime_sha256=digest(runtime / 'runtime_manifest.json'),
                sources=files, candidate_code=extras)


def case_weights(cases, weights=None):
    """Validate predeclared aggregation; never derive weights from achieved scores."""
    if not cases or len(set(cases)) != len(cases):
        raise ValueError('Nonempty distinct cases required for weighting')
    if weights is None:
        return {case: 1 / len(cases) for case in cases}
    if not isinstance(weights, dict) or set(weights) != set(cases):
        raise ValueError('Case weights must cover exactly the declared cases')
    if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0
           for v in weights.values()):
        raise ValueError('Case weights must be finite and positive')
    if abs(math.fsum(weights.values()) - 1) > 1e-9:
        raise ValueError('Case weights must sum to one')
    return {case: float(weights[case]) for case in cases}


def validate_score_report(report, cases, weights=None):
    if report.get('status') != 'evaluated' or report.get('evaluated_cases') != len(cases):
        raise ValueError('Incomplete score report')
    rows = report.get('cases', [])
    if [r.get('case') for r in rows] != cases:
        raise ValueError('Unexpected scored case inventory/order')
    values = [report.get('score'), *[r.get('score') for r in rows]]
    if any(type(x) not in (int, float) or not math.isfinite(x) or not 0 <= x <= 1 for x in values):
        raise ValueError('Invalid score')
    expected_weights = case_weights(cases, weights)
    if weights is not None:
        if report.get('case_weights') != expected_weights:
            raise ValueError('Report case weights differ from the frozen contract')
    elif 'case_weights' in report and report['case_weights'] != expected_weights:
        raise ValueError('Undeclared report case weights')
    expected_score = math.fsum(row['score'] * expected_weights[row['case']] for row in rows)
    if abs(values[0] - expected_score) > 1e-9:
        raise ValueError('Score is not the fixed test-case weighted mean')
    percent = report.get('score_percent')
    if type(percent) not in (int, float) or not math.isfinite(percent) or abs(percent - 100 * values[0]) > 1e-8:
        raise ValueError('Score percentage mismatch')
