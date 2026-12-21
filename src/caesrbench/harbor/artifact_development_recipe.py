"""Typed public/dependency development and finite post-submit layout; no allocation.

The recipe is fixed before development. A later continuation must authenticate
the accepted receipt and released development resource before deriving task
commands. It never fabricates an acceptance receipt to obtain a plan identity.
"""
from dataclasses import dataclass
import json
import math
from pathlib import Path
import shutil
import stat

from .schema import ContractError, canonical_bytes, digest, relative_path
from .scheduling import SchedulingScope

VERSION = 'harbor-artifact-development-v1'
C1_TASKS = tuple(f'D{family}.{number}' for family in (1, 2, 3) for number in range(1, 6))
LEGACY_C2_TASKS = ('D4.1', 'D4.2')
C2_TASKS = ('D4.3', 'D4.4', 'D4.5', 'D6.1', 'D6.3', 'D6.4')
CPU_TASKS = ('D6.2','D6.5')
D5_TASKS = ('D5.1', 'D5.3')
TASKS = C1_TASKS + LEGACY_C2_TASKS + C2_TASKS + CPU_TASKS + D5_TASKS
ORIGINAL_C2_CASES = {
    'D5.1': ('000','001','003','006','007','009','challenge_000','challenge_002',
             'challenge_003','challenge_006','challenge_008','challenge_010'),
    'D5.3': ('C1_reserved','C2_reserved','C3_reserved','R1_reserved','R2_reserved',
             'R3_reserved','R4_startup','R5_backlash','R6_tension','C4_reengage',
             'C5_reverse_tension','C6_switch'),
    'D4.1': ('test_stem_bend_r2_01','test_stem_bend_r2_02','test_local_bend_r2_01',
             'test_local_bend_r2_02','test_torsion_r2_01','test_torsion_r2_02',
             'challenge_fast_reversal_01','challenge_fast_reversal_03','challenge_direction_combination_02',
             'challenge_direction_combination_03','challenge_timing_coupling_01','challenge_timing_coupling_03'),
    'D4.2': ('common_0','common_1','mixed_0','mixed_1','shared_0','shared_1','yaw_0','yaw_1',
             'common_2','shared_2','yaw_2','mixed_2'),
    'D4.3': ('core_common_01','core_common_02','core_stretch_01','core_stretch_02',
             'core_shear_01','core_shear_02','challenge_02','challenge_04',
             'challenge_05','challenge_07','challenge_08','challenge_11'),
    'D4.4': ('core_left_01','core_left_02','core_right_01','core_right_02','core_symmetric_01',
             'core_symmetric_02','H1b','H2','H3','H4','core_recovery_01','core_recovery_02'),
    'D4.5': ('core_regular_01','core_regular_02','core_regular_03','core_regular_04','core_regular_05',
             'core_regular_06','heldout_01','heldout_04','heldout_07','heldout_08','heldout_10','heldout_11'),
    'D6.1': ('challenge_01','challenge_04','challenge_05','challenge_07','test_01','test_03',
             'test_04','test_06','test_07','test_08','test_10','test_11'),
    'D6.2': ('test_H1_a','test_H1_b','test_H2_a','test_H2_b','test_L1_a','test_L1_b',
             'test_L2_a','test_L2_b','test_S1_a','test_S1_b','test_S2_a','test_S2_b'),
    'D6.3': ('T01','T02','T03','T04','T05','T06','C01a','C01b','C02a','C02b','C03a','C03b'),
    'D6.4': ('N01_x','N02_x','N03_y','N04_y','V01_stagger','N06_yx','H01_low','H02_high',
             'C03_xy','C04_yx','C05_sweep_low','C01_sweep'),
    'D6.5': ('N1','N2','N3','N4','N5','N6','C1','C2','C3','C4','C5','C6'),
}


def cpu_runtime_class(task):
    if task=='D6.2':
        from .d62_artifact_runtime import D62ArtifactRuntime
        return D62ArtifactRuntime
    if task=='D6.5':
        from .d65_native_runtime import D65ArtifactRuntime
        return D65ArtifactRuntime
    raise ContractError('CPU development runtime task is not registered')


def selected_profile(task, *, revision=None):
    if task == 'D4.3':
        from .tasks.d4_case_config import VERSION as d43_revision
        if revision != d43_revision:
            raise ContractError('D43 development requires explicit per-case revision')
    if not isinstance(task, str) or task not in TASKS:
        raise ContractError('No typed artifact development runtime recipe for this task')
    if revision is not None:
        if task in C1_TASKS + D5_TASKS:
            raise ContractError('Execution revision is restricted to explicitly reviewed C2 tasks')
        if task in LEGACY_C2_TASKS + C2_TASKS:
            from .c2_ordinary_runtime import selected_profile as ordinary_profile
            return ordinary_profile(task, revision=revision)
        if task in CPU_TASKS:
            from .tasks.d6_resources import REVISION, selected_profile as resource_profile
            if revision != REVISION:raise ContractError('Unknown CPU execution revision')
            return resource_profile(task)
        raise ContractError('Unsupported execution revision/task')
    if task in C2_TASKS:
        from .c2_ordinary_runtime import selected_profile as ordinary_profile
        return ordinary_profile(task)
    if task in D5_TASKS:
        from .d5_native_runtime import selected_profile as d5_profile
        return d5_profile(task)
    if task=='D6.2':
        from .d62_artifact_runtime import selected_profile as cpu_profile
        return cpu_profile()
    if task=='D6.5':
        from .d65_native_profile import diagnostic_profile
        return diagnostic_profile()
    from .registry import load_profiles
    return load_profiles(revision='round2')[task]


def profile_revision(profile):
    if profile.task_id in C1_TASKS + D5_TASKS:return None
    from .c2_ordinary_resources import resource_revision
    return resource_revision(profile)


def legacy_c2_profile(profile):
    return profile.task_id in LEGACY_C2_TASKS and profile_revision(profile) is None


def post_layout(binding, profile, case_ids):
    if (not isinstance(case_ids,(tuple,list)) or not case_ids or any(not isinstance(c,str) for c in case_ids)
            or len(set(case_ids)) != len(case_ids)
            or not set(case_ids) <= set(binding.case_ids)):
        raise ContractError('Exact selected original case set required')
    if binding.task_id == 'D4.3' and tuple(case_ids) != tuple(binding.case_ids):
        raise ContractError('D43 development requires the complete ordered twelve-case continuation')
    stages = [s for s in profile.stages if s.data['kind'] not in
              ('development', 'prepare', 'transfer', 'cleanup', 'summary')]
    if not stages or any(s.data['active_seconds'] is None for s in stages):
        raise ContractError('Every native continuation stage needs its original activity allowance')
    for stage in stages:
        stage.resource_request()
    return [[case, stage.stage_id] for case in case_ids for stage in stages]


def validate_layout(task, layout, *, revision=None):
    """Pure recovery-path check against original cases and maximal stage order.

    No accepted artifact, runtime, callback or mutable installation is needed.
    The executing factory separately checks the exact selected binding subset.
    """
    if (not isinstance(task, str) or not isinstance(layout, list)
            or any(not isinstance(row, list) or len(row) != 2
                   or any(not isinstance(value, str) for value in row) for row in layout)):
        raise ContractError('Exact string task/case/stage layout required')
    profile = selected_profile(task, revision=revision)
    if not isinstance(layout, list) or not layout or layout[0] != [task, 'development']:
        raise ContractError('Exact first development allocation required')
    stages = [s.stage_id for s in profile.stages if s.data['kind'] not in
              ('development', 'prepare', 'transfer', 'cleanup', 'summary')]
    allowed = ('selected_scene',) if task.startswith('D1.') else (task,) if task in C1_TASKS else ORIGINAL_C2_CASES[task]
    tail = layout[1:]
    if not tail or len(tail) % len(stages):
        raise ContractError('Incomplete original continuation stage group')
    cases = []
    for offset in range(0, len(tail), len(stages)):
        row = tail[offset]
        if not isinstance(row, list) or len(row) != 2 or row[0] not in allowed:
            raise ContractError('Continuation case outside original task corpus')
        case = row[0]
        if case in cases or tail[offset:offset+len(stages)] != [[case, s] for s in stages]:
            raise ContractError('Continuation repeats a case or changes original stage order')
        cases.append(case)
    if task in D5_TASKS + ('D4.3',) and tuple(cases) != ORIGINAL_C2_CASES[task]:
        raise ContractError('Development must retain all twelve original ordered cases')
    return True


def public_map(binding, prefix):
    relative_path(prefix)
    files = binding.stage_files('development')
    if (files['private'] or files['metadata']
            or set(files['public']) != set(binding.public_files) or not files['public']):
        raise ContractError('Development may expose only the complete bound public inventory')
    result = {}
    for item in files['public']:
        if not item.path.startswith(prefix + '/'):
            raise ContractError('Public member escapes the explicit public namespace')
        name = item.path[len(prefix) + 1:]
        relative_path(name)
        result[name] = dict(path=item.path, sha256=item.sha256)
    if 'TASK.md' not in result:
        raise ContractError('Public namespace must name the actual task package root')
    return result


def declared_runtime_inventory(binding):
    """Compact only D5's large unexposed inventory; preserve its ordered pin.

    Recipe creation has already validated the complete binding. This digest is
    recomputed on every recipe verification and grants no byte-verification or
    guest-publication exemption.
    """
    from .tasks.d1_development import dependency_map
    exposed = {row['path'] for row in dependency_map(binding).values()}
    rows = [dict(path=f.path, sha256=f.sha256)
            for f in binding.stage_files('development')['runtime'] if f.path not in exposed]
    if binding.task_id in D5_TASKS:
        return dict(schema='harbor-d5-original-runtime-inventory-v1',
                    files=len(rows), sha256=digest(rows))
    return rows


@dataclass(frozen=True)
class ArtifactDevelopmentRecipe:
    _json: str

    @classmethod
    def create(cls, *, binding, profile, case_ids, public_prefix, scheduling,
               creation_ledger, authorization, development_runtime, post_runtime,
               source_evidence=None, controls=None):
        from .artifact_backend import _plain
        if profile.sha256 != selected_profile(binding.task_id, revision=profile_revision(profile)).sha256:
            raise ContractError('Exact original or reviewed diagnostic development profile required')
        binding.validate_identity(profile)
        stage = next(s for s in profile.stages if s.stage_id == 'development')
        if stage.data['kind'] != 'development' or stage.data['active_seconds'] != 3600:
            raise ContractError('Original fixed 3600-second development stage required')
        stage.resource_request()
        layout = [[binding.task_id, 'development'], *post_layout(binding, profile, case_ids)]
        validate_layout(binding.task_id, layout, revision=profile_revision(profile))
        if (type(scheduling) is not SchedulingScope or scheduling.data['max_attempts'] != 1
                or scheduling.data['units'] != len(layout)):
            raise ContractError('One original development plus exact post-stage creation scope required')
        SchedulingScope.from_dict(scheduling.data)
        a = dict(authorization)
        if (set(a) != {'not_before', 'expires_at', 'authorization_ref'}
                or not isinstance(a['authorization_ref'], str) or not a['authorization_ref']
                or any(type(a[k]) not in (int, float) or not math.isfinite(a[k]) for k in ('not_before', 'expires_at'))
                or not 0 < a['expires_at'] - a['not_before']):
            raise ContractError('One fixed finite development/continuation window required')
        from .allocation_policy import artifact_envelope,validate_window
        window=(artifact_envelope(binding.task_id,profile,controls,case_ids)
            if controls is not None and controls.pod_create_seconds is not None else None)
        validate_window(a['not_before'],a['expires_at'],window['maximum_window_seconds'] if window else 86400)
        if binding.task_id.startswith('D1.') != isinstance(source_evidence, dict):
            raise ContractError('Only D1 requires its original bound source evidence')
        value = dict(schema=VERSION, task_id=binding.task_id, binding_sha256=binding.sha256,
            profile_sha256=profile.sha256, selected_case_ids=list(case_ids), public_prefix=public_prefix,
            public_files=public_map(binding, public_prefix), development_seconds=3600,
            declared_unexposed_runtime=declared_runtime_inventory(binding),
            development_resources=stage.resource_request(), maximal_case_stages=layout,
            scheduling=scheduling.data, creation_ledger=str(_plain(creation_ledger)), authorization=a,
            development_runtime=development_runtime.identity, post_runtime=post_runtime.identity,
            source_evidence_sha256=digest(source_evidence) if source_evidence is not None else None,
            qualification_passed=False)
        if profile_revision(profile) is not None:value['execution_revision']=profile_revision(profile)
        if binding.task_id == 'D1.4':
            from .tasks.d1_development import dependency_map
            value['development_dependencies'] = dependency_map(binding)
        if window is not None:value['allocation_authorization']=window
        return cls(canonical_bytes(value).decode())

    @property
    def data(self):
        return json.loads(self._json)

    @property
    def sha256(self):
        return digest(self.data)

    @property
    def post_template_id(self):
        return 'native-artifact-development-post-recipe-v1:' + self.sha256

    @property
    def post_layout(self):
        return self.data['maximal_case_stages'][1:]


def project_public(binding, package_root, recipe, destination):
    from .artifact_backend import _plain, _sha
    if type(recipe) is not ArtifactDevelopmentRecipe:
        raise ContractError('Typed public development recipe required')
    root = _plain(package_root)
    expected = public_map(binding, recipe.data['public_prefix'])
    if expected != recipe.data['public_files']:
        raise ContractError('Development public projection changed')
    from .tasks.d1_development import dependency_map
    dependencies = dependency_map(binding)
    if dependencies != recipe.data.get('development_dependencies', {}):
        raise ContractError('Development dependency projection changed')
    output = _plain(destination)
    public = output / 'public'
    public.mkdir(parents=True, exist_ok=False)
    for name, row in expected.items():
        from .schema import FileIdentity
        FileIdentity(**row).verify(root)
        source, target = root / row['path'], public / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o444 | (source.stat().st_mode & 0o111))
        if _sha(target) != row['sha256']:
            raise ContractError('Development public copy changed')
    if dependencies:
        (output / 'stage').mkdir(exist_ok=False)
    for name, row in dependencies.items():
        from .schema import FileIdentity
        FileIdentity(row['path'], row['sha256']).verify(root)
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / row['path'], target)
        target.chmod(row['mode'])
        if _sha(target) != row['sha256'] or stat.S_IMODE(target.stat().st_mode) != row['mode']:
            raise ContractError('Development dependency copy changed')
    return output
