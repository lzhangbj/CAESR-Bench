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
    from .cases import validate_policy, validate_capabilities
    policy = policy_for(value.get('task_id'), 'c2_common')
    declared = validate_policy(value, policy, 'c2_common')
    cases = value['cases']
    for case in cases:
        relative(case)
        if '/' in case:
            raise ValueError('Case ID must be one component')
    for key in ('input_files', 'capture_files', 'simulation_files', 'scoring_files'):
        if not isinstance(value[key], list) or not value[key]:
            raise ValueError('Missing explicit file allowlist: ' + key)
        for name in value[key]:
            relative(name)
    for key in ('rollout_entry', 'score_entry'):
        relative(value[key])
    if value['rollout_entry'] not in value['simulation_files'] or value['score_entry'] not in value['scoring_files']:
        raise ValueError('Entrypoint absent from stage allowlist')
    for role in ('development', 'simulation', 'scoring'):
        stage = value['stages'][role]
        for key in ('cpu', 'ram_gib', 'gpu', 'storage_gib', 'seconds'):
            if type(stage[key]) is not int or stage[key] < (0 if key == 'gpu' else 1):
                raise ValueError('Invalid stage resource')
        if stage['gpu'] not in (0, 1):
            raise ValueError('Expected zero or one whole GPU')
    if value['stages']['development']['seconds'] != 6000:
        raise ValueError('Development allowance must be 100 minutes')
    validate_capabilities(value, policy, 'c2_common')
    capture_limit=value['stages']['simulation']['storage_gib']*GIB if declared else GIB
    if not 0 < value.get('capture_bytes', 128 * 1024**2) <= capture_limit:
        raise ValueError('Invalid capture size limit')
    return value


def split_scores(report, config):
    """Report declared split means without changing the fixed case-mean score."""
    result = {}
    rows = {row['case']: row['score'] for row in report['cases']}
    for name, cases in config.get('case_splits', {}).items():
        # Subset evaluations must not be mislabeled as complete split scores.
        if set(cases) <= rows.keys():
            result[name] = dict(cases=len(cases), score_percent=100 * sum(rows[c] for c in cases)/len(cases))
    return result


def validate_submission(root):
    from .submission import check
    return check(root, schema_version='1.0')


def source_identity(candidate, runtime):
    """Bind every candidate file plus the full shared execution dependency closure."""
    candidate, runtime = Path(candidate), Path(runtime)
    manifest = validate_receipt(candidate / 'package')
    for name in ('TASK.md', 'DEVELOPMENT.md'):
        if not (candidate / 'package/public' / name).is_file():
            raise ValueError('Missing agent startup document: ' + name)
    validate_receipt(runtime, 'runtime_manifest.json')
    root = Path(__file__).resolve().parents[4]
    sources = list(Path(__file__).parent.glob('*.py'))
    for folder in ('runtime', 'agents', 'perception'):
        sources.extend((root / 'src/caesrbench' / folder).rglob('*.py'))
    # Native probes and their pinned validator configuration are executable
    # dependencies too. Bind authored files explicitly, never generated caches.
    sources.extend(root / name for name in (
        'src/caesrbench/runtime/probes/cpu_isolation.c',
        'src/caesrbench/runtime/probes/resource_limits.c',
        'src/caesrbench/runtime/probes/gpu_compatibility.c',
        'src/caesrbench/runtime/probes/kubernetes_network.c',
        'src/caesrbench/runtime/probes/gvisor_hello.c',
        'src/caesrbench/tasks/d3_construction/landscape_requirements_v2.json'))
    for name in ('d4_3_cloth/cluster_backend.py', 'd4_3_cloth/cluster_tools.py',
                 'd4_2/media.py',
                 'd4_1_rigid_collision/package.py', 'd4_1_rigid_collision/state.py',
                 'd4_1_rigid_collision/session.py', 'd4_1_rigid_collision/runtime.py'):
        sources.append(root / 'src/caesrbench/tasks' / name)
    from caesrbench.tasks.c2_registry import policy_sources
    sources.extend(policy_sources(root))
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


def validate_score_report(report, cases):
    if report.get('status') != 'evaluated' or report.get('evaluated_cases') != len(cases):
        raise ValueError('Incomplete score report')
    rows = report.get('cases', [])
    if [r.get('case') for r in rows] != cases:
        raise ValueError('Unexpected scored case inventory/order')
    values = [report.get('score'), *[r.get('score') for r in rows]]
    if any(type(x) not in (int, float) or not math.isfinite(x) or not 0 <= x <= 1 for x in values):
        raise ValueError('Invalid score')
    if abs(values[0] - sum(values[1:]) / len(cases)) > 1e-9:
        raise ValueError('Score is not the fixed test-case mean')
    percent = report.get('score_percent')
    if type(percent) not in (int, float) or not math.isfinite(percent) or abs(percent - 100 * values[0]) > 1e-8:
        raise ValueError('Score percentage mismatch')
