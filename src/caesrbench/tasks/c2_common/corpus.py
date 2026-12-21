"""Versioned, model-free corpus validation. This does not issue readiness.

Physical input identities are verified independently of simulation/reference
admission. The latter remains the responsibility of each native task controller.
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re

VERSION = 'c2-core12-v1'
SCHEMA = 'c2-core12-coverage-1'


@dataclass(frozen=True)
class CorpusPolicy:
    demo_count: int = 6
    group_sizes: tuple = (('ordinary', 6), ('challenge', 6))
    challenge_pair_count: int | None = None


def _policy(value):
    from caesrbench.tasks.c2_registry import corpus_policy_for
    return corpus_policy_for(value.get('task_id'), value.get('corpus_version'))


def _ids(values, label):
    if (not isinstance(values, list) or not values or
            any(not isinstance(v, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', v)
                or v in ('.', '..') for v in values) or len(values) != len(set(values))):
        raise ValueError('Invalid or duplicate ' + label)
    return values


def canonical_groups(groups):
    if not isinstance(groups, dict):
        raise ValueError('Missing corpus groups')
    result = dict(groups)
    if 'regular' in result:
        if 'ordinary' in result:
            raise ValueError('Ambiguous ordinary/regular group aliases')
        result['ordinary'] = result.pop('regular')
    return result


def _partition(cases, groups, policy):
    groups = canonical_groups(groups)
    if set(groups) != dict(policy.group_sizes).keys():
        raise ValueError('Core corpus requires ordinary and challenge groups')
    for name, size in policy.group_sizes:
        if len(_ids(groups[name], 'group cases')) != size:
            raise ValueError('Incorrect core group size')
    flat = [case for members in groups.values() for case in members]
    if len(flat) != len(set(flat)) or set(flat) != set(cases):
        raise ValueError('Core groups must partition the declared cases')
    return groups


def _weight(value, expected):
    return type(value) in (int, float) and math.isfinite(value) and abs(value - expected) <= 1e-12


def validate_config(value):
    """Validate new corpus configs; absence of a version preserves legacy rules."""
    declared = value.get('case_contract') or {}
    if 'corpus_version' not in value:
        if declared.get('corpus_version') is not None:
            raise ValueError('Corpus version must be bound by the task config')
        return False
    policy = _policy(value)
    if declared.get('corpus_version', value['corpus_version']) != value['corpus_version']:
        raise ValueError('Conflicting corpus versions')
    cases = _ids(value.get('cases'), 'core cases')
    if len(cases) != sum(size for _, size in policy.group_sizes):
        raise ValueError('Incorrect core case count')
    demos = _ids(value.get('demo_cases'), 'demo cases')
    if len(demos) != policy.demo_count:
        raise ValueError('Incorrect demo count for trusted task profile')
    groups = _partition(cases, value.get('case_groups', value.get('case_splits')), policy)
    if 'case_groups' in value and 'case_splits' in value:
        if canonical_groups(value['case_splits']) != groups:
            raise ValueError('Conflicting case_groups/case_splits')
    weights = value.get('case_weights')
    if isinstance(weights, dict):
        if set(weights) != set(cases):
            raise ValueError('Core weights must cover exactly the cases')
        weights = [weights[case] for case in cases]
    if not isinstance(weights, list) or len(weights) != len(cases) or any(
            not _weight(weight, 1 / len(cases)) for weight in weights):
        raise ValueError('Core cases require fixed equal weights')
    return True


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def report_metadata(config):
    """Keep the changed corpus protocol distinguishable from its stable metric."""
    if not validate_config(config):
        return {}
    return dict(corpus_version=config['corpus_version'],
                corpus_contract=dict(task_id=config['task_id'],
                    demo_cases=list(config['demo_cases']), cases=list(config['cases']),
                    groups=canonical_groups(config.get('case_groups', config.get('case_splits'))),
                    group_weights={'ordinary': .5, 'challenge': .5},
                    case_weights={case: 1 / 12 for case in config['cases']}))


def _identities(value):
    if isinstance(value, dict):
        if 'path' in value or 'sha256' in value:
            if not isinstance(value.get('path'), str) or not isinstance(value.get('sha256'), str):
                raise ValueError('Identity requires path and sha256')
            yield value
        else:
            for nested in value.values():
                yield from _identities(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _identities(nested)


def _check_identity(value, root, check_files, cache):
    records = list(_identities(value))
    if not records:
        raise ValueError('Missing concrete input identity')
    for record in records:
        path = Path(record['path'])
        if (path.is_absolute() or '..' in path.parts or '\\' in record['path'] or
                not re.fullmatch(r'[0-9a-f]{64}', record['sha256'])):
            raise ValueError('Expected repository-relative identity and SHA-256')
        if check_files:
            resolved = (root / path).resolve()
            if not resolved.is_relative_to(root.resolve()) or not resolved.is_file():
                raise ValueError('Input identity is absent or escapes the repository: ' + str(path))
            key = str(resolved)
            if key not in cache:
                cache[key] = digest(resolved)
            if cache[key] != record['sha256']:
                raise ValueError('Input identity changed: ' + str(path))
    return tuple(sorted(record['sha256'] for record in records))


def validate_coverage(value, *, root=None, check_files=False, require_references=False):
    if value.get('schema') != SCHEMA:
        raise ValueError('Unknown coverage schema')
    policy = _policy(value)
    root = Path(root) if root is not None else Path.cwd()
    samples = value.get('samples')
    if not isinstance(samples, list) or not samples or any(not isinstance(s, dict) for s in samples):
        raise ValueError('Missing coverage samples')
    _ids([s.get('sample_id') for s in samples], 'sample IDs')
    roles = defaultdict(list)
    native_ids = set()
    signatures = {}
    pairs = defaultdict(list)
    cache = {}
    required_text = ('native_case_id', 'control_family', 'coverage_intent',
                     'public_visibility', 'exposure_status')
    for sample in samples:
        role = sample.get('role')
        if role not in ('demo', 'core_test', 'extended_test'):
            raise ValueError('Unsupported sample role')
        if any(not isinstance(sample.get(key), str) or not sample[key].strip() for key in required_text):
            raise ValueError('Missing sample coverage/boundary declaration')
        _ids([sample['native_case_id']], 'native case ID')
        key = (role, sample['native_case_id'])
        if key in native_ids:
            raise ValueError('Duplicate native case within a role')
        native_ids.add(key)
        if (sample.get('task_id', value['task_id']) != value['task_id'] or
                sample.get('corpus_version', value['corpus_version']) != value['corpus_version']):
            raise ValueError('Mixed task or corpus version in coverage')
        duration = sample.get('duration_seconds')
        if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
            raise ValueError('Expected a positive physical duration_seconds')
        if not isinstance(sample.get('provenance'), dict) or not sample['provenance']:
            raise ValueError('Missing provenance')
        control = _check_identity(sample.get('control_identity'), root, check_files, cache)
        initial = _check_identity(sample.get('initial_state_identity'), root, check_files, cache)
        history_value = sample.get('history_identity')
        history = _check_identity(history_value, root, check_files, cache) if history_value is not None else ()
        signature = (control, initial, history)
        # Native IDs can intentionally match across demo/probe roles. Check the
        # actual bound inputs instead of rejecting those legitimate names.
        if signature in signatures:
            raise ValueError('Repeated identical physical inputs across samples: ' + sample['sample_id'])
        signatures[signature] = sample['sample_id']
        if role == 'core_test':
            if sample.get('group') not in dict(policy.group_sizes) or not _weight(sample.get('case_weight'), 1 / 12):
                raise ValueError('Incorrect core group or case weight')
            if sample.get('pair_id') is not None:
                if not isinstance(sample['pair_id'], str) or not sample['pair_id']:
                    raise ValueError('Invalid pair ID')
                pairs[(sample['group'], sample['pair_id'])].append(sample['sample_id'])
        elif sample.get('case_weight') not in (None, 0):
            raise ValueError('Non-core sample cannot contribute to core score')
        if role == 'demo' and sample.get('group') is not None:
            raise ValueError('Demo cannot be assigned a test group')
        reference = sample.get('reference_identity')
        if reference is not None:
            _check_identity(reference, root, check_files, cache)
        elif require_references and role in ('demo', 'core_test'):
            raise ValueError('Core/demo reference identity missing')
        roles[role].append(sample)
    if len(roles['demo']) != policy.demo_count or len(roles['core_test']) != 12:
        raise ValueError('Coverage must contain the full trusted demo/core inventory')
    group_counts = Counter(sample['group'] for sample in roles['core_test'])
    if dict(group_counts) != dict(policy.group_sizes):
        raise ValueError('Coverage must contain six ordinary and six challenge cases')
    if any(len(members) != 2 for members in pairs.values()):
        raise ValueError('Core pair requires both distinct members')
    if policy.challenge_pair_count is not None:
        challenge_pairs = [members for (group, _), members in pairs.items() if group == 'challenge']
        if len(challenge_pairs) != policy.challenge_pair_count:
            raise ValueError('Incorrect number of history challenge pairs')
    return dict(schema='c2-core12-design-check-1', task_id=value['task_id'],
                corpus_version=value['corpus_version'], passed=True,
                counts={name:len(roles[name]) for name in ('demo', 'core_test', 'extended_test')},
                groups=dict(group_counts), verified_identity_files=len(cache),
                reference_bindings_required=require_references,
                scope='Design and input identity validation only; not execution qualification',
                model_calls=0)


def validate_candidate_manifest(manifest, *, root, config=None, public_manifest=None,
                                require_references=False):
    """Bind a candidate's inventory to its private frozen design and migration.

    Native controllers must still verify actual control files, reference outputs,
    stage behavior and admission. This check does not infer those from metadata.
    """
    root = Path(root)
    if manifest.get('schema') != 'c2-core12-candidate-1':
        raise ValueError('Unknown candidate corpus schema')
    validate_config(manifest)
    cache = {}
    for key in ('design', 'extended_index'):
        identity = manifest.get(key)
        if not isinstance(identity, dict) or 'path' not in identity or 'sha256' not in identity:
            raise ValueError('Candidate requires a direct ' + key + ' identity')
        _check_identity(identity, root, True, cache)
    design = json.loads((root / manifest['design']['path']).read_text())
    receipt = validate_coverage(design, root=root, check_files=True,
                                require_references=require_references)
    if (design['task_id'], design['corpus_version']) != (manifest['task_id'], manifest['corpus_version']):
        raise ValueError('Candidate design belongs to another task/corpus')
    core = [s for s in design['samples'] if s['role'] == 'core_test']
    expected_cases = [s['native_case_id'] for s in core]
    expected_demos = [s['native_case_id'] for s in design['samples'] if s['role'] == 'demo']
    expected_groups = {group: [s['native_case_id'] for s in core if s['group'] == group]
                       for group, _ in _policy(manifest).group_sizes}
    if (manifest['cases'] != expected_cases or manifest['demo_cases'] != expected_demos or
            canonical_groups(manifest.get('case_groups', manifest.get('case_splits'))) != expected_groups):
        raise ValueError('Candidate inventory differs from frozen design')
    migration = json.loads((root / manifest['extended_index']['path']).read_text())
    if (migration.get('task_id'), migration.get('corpus_version')) != (manifest['task_id'], manifest['corpus_version']):
        raise ValueError('Candidate migration belongs to another task/corpus')
    if config is not None:
        if not validate_config(config):
            raise ValueError('Core candidate cannot execute with legacy config')
        for key in ('task_id', 'corpus_version', 'cases', 'demo_cases'):
            if config[key] != manifest[key]:
                raise ValueError('Execution config differs from candidate: ' + key)
        if canonical_groups(config.get('case_groups', config.get('case_splits'))) != expected_groups:
            raise ValueError('Execution config groups differ from candidate')
    if public_manifest is not None:
        allowed = {'schema', 'corpus_version', 'task_id', 'demo_cases', 'core_case_count',
                   'group_counts', 'group_weights', 'formal_development_seconds', 'demo_pair_count'}
        if set(public_manifest) - allowed:
            raise ValueError('Unexpected fields in public corpus manifest')
        if (public_manifest.get('schema') != 'c2-core12-public-1' or
                any(public_manifest.get(key) != manifest[key] for key in ('task_id', 'corpus_version', 'demo_cases')) or
                public_manifest.get('core_case_count') != 12 or
                public_manifest.get('group_counts') != {'ordinary': 6, 'challenge': 6} or
                public_manifest.get('group_weights') != {'ordinary': .5, 'challenge': .5} or
                public_manifest.get('formal_development_seconds') != 6000):
            raise ValueError('Public corpus manifest differs from trusted design')
        if 'demo_pair_count' in public_manifest and (
                manifest['task_id'] != 'D6.3' or manifest['corpus_version'] != VERSION or
                public_manifest['demo_pair_count'] != 12):
            raise ValueError('Unsupported public demo pair declaration')
    return dict(receipt, schema='c2-core12-candidate-check-1',
                design_sha256=manifest['design']['sha256'],
                migration_sha256=manifest['extended_index']['sha256'],
                config_checked=config is not None, public_manifest_checked=public_manifest is not None,
                scope='Inventory/design binding only; native execution and admission still required')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('coverage', type=Path)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[4])
    parser.add_argument('--check-files', action='store_true')
    parser.add_argument('--require-references', action='store_true')
    args = parser.parse_args()
    result = validate_coverage(json.loads(args.coverage.read_text()), root=args.root,
                              check_files=args.check_files, require_references=args.require_references)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
