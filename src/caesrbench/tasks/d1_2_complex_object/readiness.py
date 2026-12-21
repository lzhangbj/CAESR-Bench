"""Case-bound, fail-closed admission for direct-scene D1.2 evaluation.

A score is not admission. This maintainer receipt binds measured raw artifacts,
current runtime bytes, references, tests and an explicit evidence/scope review.
Qualification pilots remain unofficial; no result is selected or published here.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

RECEIPT = 'private/qualification/readiness.json'
VERSION = 'd1.2-direct-blend-readiness-v2-shared'
REVIEW_CHECKS = ('reference_scope', 'current_numeric_controls', 'oracle_parity',
                 'pilot_without_intervention', 'pilot_network_and_assets',
                 'resource_scope', 'submission_boundary')
REQUIRED_EVIDENCE = ('scientific_audit', 'oracle_build', 'oracle_judge', 'oracle_cleanup',
                     'oracle_capture_parity', 'pilot', 'pilot_cleanup', 'pilot_launch',
                     'frozen_runtime_manifest', 'frozen_code_manifest', 'case_manifest', 'regression')


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for part in iter(lambda: stream.read(1024**2), b''):
            h.update(part)
    return h.hexdigest()


def manifest_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _load(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate qualification JSON key')
            result[key] = value
        return result
    return json.loads(Path(path).read_text(), object_pairs_hook=pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite qualification JSON')))


def _safe(root, name):
    root = Path(root).resolve()
    relative = Path(name)
    if relative.is_absolute() or not relative.parts or '..' in relative.parts:
        raise ValueError('Unsafe evidence inventory path')
    current = root
    for part in relative.parts:
        current = current/part
        if current.is_symlink():
            raise ValueError('Evidence inventory must not follow links')
    if not current.is_file():
        raise ValueError('Missing bound evidence file: ' + name)
    return current


def case_manifest(case):
    root = Path(case).resolve()
    reference = _load(root/'private/reference.json')
    if (reference.get('task_id') != 'D1.2' or reference.get('precision_policy') != 'input-ray-region-v1'
            or reference.get('scoring_version') != 'd1.2-reconstruction-v3-shared'):
        raise ValueError('Expected D1.2 observed-region shared-metrics case')
    names = [p.relative_to(root).as_posix() for directory in ('public', 'private')
             for p in (root/directory).rglob('*') if p.is_file()
             and not p.is_relative_to(root/'private/qualification')]
    return {name: digest(_safe(root, name)) for name in sorted(names)}


def runtime_manifest():
    from caesrbench.runtime.d1_stages import runtime_files, public_interface
    from caesrbench.tasks.d1_common.perceptual import DEFAULT_WEIGHTS, WEIGHTS_SHA256
    if digest(DEFAULT_WEIGHTS) != WEIGHTS_SHA256:
        raise ValueError('Pinned LPIPS weights are missing or changed')
    result = {role: {name: hashlib.sha256(data).hexdigest() for name, data in
              runtime_files('D1.2', role, lpips_weights=DEFAULT_WEIGHTS if role == 'judge' else None).items()}
              for role in ('development', 'build', 'judge')}
    result['public_interface'] = {name: hashlib.sha256(data).hexdigest() for name, data in public_interface('D1.2').items()}
    return result


HOST_PACKAGE_INITIALIZERS = ('domains/__init__.py','tasks/__init__.py',
    'tasks/d1_common/__init__.py','tasks/d1_1_primitive_scene/__init__.py',
    'tasks/d1_2_complex_object/__init__.py')


def code_manifest():
    root = Path(__file__).resolve().parents[2]
    result = {role+'/'+name: sha for role, files in runtime_manifest().items() for name, sha in files.items()}
    # The hosted agent, supervisor, transport, scheduling and provider adapters
    # execute outside the staged Blender payload. Bind their complete source
    # trees so a future controller edit cannot silently inherit this admission.
    names = {p.relative_to(root).as_posix() for directory in ('runtime','agents','core','perception','configs')
             for p in (root/directory).rglob('*') if p.is_file() and p.suffix in ('.py','.c','.json')
             and '__pycache__' not in p.parts}
    names.update(('__init__.py','__main__.py','cli.py','tasks/d1_static_task.py', 'tasks/d1_2_complex_object/readiness.py','tasks/d1_2_complex_object/qualification_admission.py',
                  'domains/scene_limits.py','tasks/d1_1_primitive_scene/blender_submission.py'))
    names.update(HOST_PACKAGE_INITIALIZERS)
    for name in sorted(names):
        result['controller/'+name] = digest(root/name)
    return result



# These exact four before/after pairs were independently reviewed against the
# frozen pilot. No future semantic normalization can inherit their exception.
REVIEWED_CONTROLLER_PAIRS = {'runtime/d1_1_development.py': ('38bb3dd83f846d461e18ad1490c78027c2c23b932f0edf28e3936172ccab567c', 'dad42ac29f2d07d3adcffa728a7e0378959aab08f6924bf54b44c7d8b5a012a1', 'D1.2 retains 512 MiB package and 600-second transfer.'), 'runtime/d1_1_stages.py': ('db68638d3f0f72b8531d148d0e9cca79cb3c9bcbee9579f03e9dd0beac2ce8d2', '26023ac6e82c2fddb3c902c0d8c610ca8db0e7afbff71c9c153a28e1c732bce3', 'D1.2 phase allowance remains setup + active + 720 seconds.'), 'runtime/d1_stages.py': ('d45a9ed3330552c562c3e6ed86158568ed21069d40aa896a58c1a360e36dfcbf', '5e0cf63fb0fed362460316a5e19448d2b42452bbf852b875cf1a887cf380f074', 'D1.2 capture transfer remains 600 seconds.'), 'runtime/d1_smoke.py': ('35f1d850531907041ce071d3375ffeff1334af26fd3c013ac8abf020b7995096', 'cad19e570d4e25920c556d0cb176ecf80e4fad42f50178d73872edc1e6921746', 'Only D1.3-D1.5 default case paths changed; all CASES entries are literal strings.')}


def _controller_name(name):
    return (name in HOST_PACKAGE_INITIALIZERS or name in ('__init__.py','__main__.py','cli.py','tasks/d1_static_task.py',
                     'tasks/d1_2_complex_object/readiness.py','tasks/d1_2_complex_object/qualification_admission.py','domains/scene_limits.py','tasks/d1_1_primitive_scene/blender_submission.py')
            or (name.split('/')[0] in ('runtime','agents','core','perception','configs')
                and Path(name).suffix in ('.py','.c','.json') and '__pycache__' not in Path(name).parts))


def _controller_binding(frozen, frozen_root):
    from caesrbench.runtime.d1_profiles import stage_allocation
    if any(stage_allocation('D1.2', role).snapshot_bytes != 512*1024**2 for role in ('development','build','judge')):
        return dict(passed=False,reason='D1.2 snapshot allowance changed')
    wrappers={'runtime/d1_2_evaluation.py','runtime/d1_cli.py','tasks/d1_static_task.py',
              'tasks/d1_2_complex_object/readiness.py','tasks/d1_2_complex_object/qualification_admission.py'}
    def selected(name):
        return ('src/caesrbench/'+name in SUPERVISOR_SOURCES or
                (name not in wrappers and not name.startswith(tuple('runtime/'+prefix for prefix in ('d1_3','d1_4','d1_5','d2','d3')))))
    current={key.removeprefix('controller/'):sha for key,sha in code_manifest().items() if key.startswith('controller/')}
    old={key.removeprefix('src/caesrbench/'):sha for key,sha in frozen.items() if key.startswith('src/caesrbench/')}
    names={name for name in current if selected(name)}
    old_names={name for name in old if _controller_name(name) and selected(name)}
    rows={}
    for name in sorted(names | old_names):
        pair=REVIEWED_CONTROLLER_PAIRS.get(name)
        same=name in current and name in old and current[name]==old[name]
        reviewed=bool(pair and old.get(name)==pair[0] and current.get(name)==pair[1])
        if reviewed:
            reviewed=digest(_safe(frozen_root,'src/caesrbench/'+name))==pair[0]
        rows[name]=dict(passed=same or reviewed,frozen_sha256=old.get(name),current_sha256=current.get(name),
                        basis='byte identical' if same else pair[2] if reviewed else 'unmeasured controller change')
    return dict(passed=bool(rows) and names==old_names and all(row['passed'] for row in rows.values()),files=rows)


def _number(value, low, high):
    try:
        return type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:
        return False


def _stage(report, role):
    setup, timing = report.get('setup', {}), report.get('timing', {})
    allocation = setup.get('allocation', {})
    budget = 300 if role == 'build' else 1200
    expected_status = 'built' if role == 'build' else 'evaluated'
    from caesrbench.runtime.d1_profiles import stage_allocation
    execution = stage_allocation('D1.2', role).execution.to_dict()
    resources = report.get('final_resources', {})
    from caesrbench.runtime.d1_1_stages import verify_resources
    try:
        verify_resources(resources, stage_allocation('D1.2', role).execution)
    except (KeyError, TypeError, ValueError, RuntimeError):
        return False
    return (report.get('task_id') == 'D1.2' and report.get('role') == role
        and report.get('status') == expected_status and report.get('cleanup_confirmed') is True
        and report.get('purpose') == ('scene_preparation' if role == 'build' else 'judge')
        and report.get('executes_submission_program') is False
        and report.get('submission_format') == 'd1-blend-scene-v1'
        and allocation.get('active_seconds') == budget and allocation.get('execution') == execution
        and timing.get('active_budget_seconds') == budget
        and _number(timing.get('active_seconds'), 0.000001, budget)
        and timing.get('budget_exhausted') is False and timing.get('cleanup_recorded') is True
        and setup.get('ready') is True and setup.get('cpu_enforcement') in ('cpuset', 'cpu_quota', 'quota')
        and setup.get('runtime', {}).get('network') == 'none'
        and setup.get('runtime', {}).get('offline_packages') is True
        and setup.get('effective_renderer', {}).get('version') == '4.5.3 LTS'
        and setup.get('effective_renderer', {}).get('device') == 'CUDA'
        and resources.get('memory_max') == str(32*1024**3) and 'H100' in resources.get('gpu', '')
        and report.get('execution', {}).get('exit_code') == 0
        and report.get('execution', {}).get('cleanup_confirmed') is True)


def _scores(report, hidden):
    score = report.get('scores', {})
    views = score.get('appearance', {}).get('views', [])
    return (score.get('task_id') == 'D1.2' and score.get('primary_score_status') == 'available'
        and score.get('primary_score_version') == 'd1.2-reconstruction-v3-shared'
        and _number(score.get('primary_score'), 0, 100)
        and len(views) == len(hidden) == 6 and {v.get('id') for v in views} == set(hidden)
        and all(v.get('width') == 1024 and v.get('height') == 1024 and v.get('samples') == 128
                and _number(v.get('ssim'), -1, 1) and _number(v.get('lpips', {}).get('value'), 0, 100)
                and v.get('reconstruction', {}).get('status') == 'available' for v in views))


def _inventory(root, expected, *, exact=False):
    if not expected or not all(digest(_safe(root, name)) == sha for name, sha in expected.items()):
        return False
    if exact:
        actual = {p.relative_to(root).as_posix() for p in Path(root).rglob('*') if p.is_file()
                  and '__pycache__' not in p.parts and p.suffix != '.pyc'}
        return actual == set(expected)
    return True


def _cleanup(rows, roots):
    if type(rows) is not list or len(rows) != len(roots) or {r.get('stage') for r in rows} != set(roots):
        return False
    for row in rows:
        owner = _load(roots[row['stage']]/'backend/ownership.json')
        if (row.get('pod_absent') is not True or row.get('api_status') != 404
                or row.get('pod') != owner['name']
                or ('uid' in row and row['uid'] != owner['uid'])):
            return False
    return True



SUPERVISOR_SOURCES = ('src/caesrbench/__init__.py', 'src/caesrbench/core/__init__.py', 'src/caesrbench/core/codec.py', 'src/caesrbench/core/errors.py', 'src/caesrbench/domains/__init__.py', 'src/caesrbench/domains/scene_limits.py', 'src/caesrbench/runtime/__init__.py', 'src/caesrbench/runtime/artifact_transport.py', 'src/caesrbench/runtime/compressed_artifact.py', 'src/caesrbench/runtime/cpu_isolation.py', 'src/caesrbench/runtime/d1_1_profiles.py', 'src/caesrbench/runtime/d2_profiles.py', 'src/caesrbench/runtime/development_proxy.py', 'src/caesrbench/runtime/execution_profiles.py', 'src/caesrbench/runtime/gpu_compatibility.py', 'src/caesrbench/runtime/gvisor_preflight.py', 'src/caesrbench/runtime/probes/blender_runtime.py', 'src/caesrbench/runtime/probes/cpu_isolation.c', 'src/caesrbench/runtime/probes/development_guest.py', 'src/caesrbench/runtime/probes/development_runtime.py', 'src/caesrbench/runtime/probes/gpu_compatibility.c', 'src/caesrbench/runtime/probes/kubernetes_network.c', 'src/caesrbench/runtime/probes/resource_limits.c', 'src/caesrbench/runtime/public_stream.py', 'src/caesrbench/runtime/resource_qualification.py', 'src/caesrbench/runtime/source_policy.py', 'src/caesrbench/tasks/__init__.py', 'src/caesrbench/tasks/d1_1_primitive_scene/__init__.py', 'src/caesrbench/tasks/d1_1_primitive_scene/blender_submission.py')
from caesrbench.runtime.d2_reconstruction_submission import supervisor_validator_sources as _reconstruction_sources
from caesrbench.runtime.d3_construction_submission import supervisor_validator_sources as _construction_sources
SUPERVISOR_SOURCES = tuple(sorted(set(SUPERVISOR_SOURCES) | set(_reconstruction_sources()) | set(_construction_sources())))

BOOTSTRAP_EMPTY_INITIALIZERS = {'src/caesrbench/tasks/d1_1_primitive_scene/__init__.py',
    'src/caesrbench/tasks/__init__.py','src/caesrbench/domains/__init__.py'}


def _supervisor_sources(base, roles, frozen):
    expected={name:hashlib.sha256(b'').hexdigest() if name in BOOTSTRAP_EMPTY_INITIALIZERS else frozen[name]
              for name in SUPERVISOR_SOURCES}
    worker=frozen['src/caesrbench/runtime/probes/session_worker.py']
    return all(_load(base/role/'backend/source-manifest.json')==expected
               and _load(base/role/'backend/worker-source.json')=={'sha256':worker} for role in roles)


def _artifact_chain(base, submission, build, judge):
    from caesrbench.runtime.artifact_transport import snapshot
    from caesrbench.runtime.compressed_artifact import inventory_hash
    if _load(base/'build/report.json') != build or _load(base/'judge/report.json') != judge:
        return False
    if _load(base/'judge/results/report.json') != judge['scores']:
        return False
    package_sha=inventory_hash(snapshot(submission))
    capture_sha=inventory_hash(snapshot(base/'build/capture'))
    for path, expected, guest in (
            (base/'build/backend/stage-submission-transport.json',package_sha,'/stage/submission'),
            (base/'judge/backend/stage-capture-transport.json',capture_sha,'/stage/capture')):
        record=_load(path)
        if (record.get('status')!='staged' or record.get('guest_path')!=guest
                or record.get('inventory_sha256')!=expected
                or record.get('transport',{}).get('inventory_sha256')!=expected):
            return False
    return build['artifact']['transport']['inventory_sha256']==capture_sha


def _capture_semantics(reference, prepared):
    """Recompute semantic parity; .blend float/custom-normal encoding is lossy."""
    def close(a, b):
        if isinstance(a, list):
            return isinstance(b, list) and len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))
        return _number(a, -1e100, 1e100) and _number(b, -1e100, 1e100) and abs(a-b) <= 1e-6
    if reference.get('version') != prepared.get('version') or len(reference['meshes']) != len(prepared['meshes']):
        return False
    for a, b in zip(reference['meshes'], prepared['meshes']):
        if a['triangles'] != b['triangles'] or a['materials'] != b['materials'] or not close(a['vertices'], b['vertices']):
            return False
        # Blender stores UV coordinates as float32, as it does mesh positions.
        uv_equal=(a.get('uvs') is None and b.get('uvs') is None) or close(a.get('uvs'),b.get('uvs'))
        if not uv_equal or len(a['normals']) != len(b['normals']):
            return False
        for corners in b['normals']:
            if len(corners) != 3:
                return False
            for n in corners:
                if len(n) != 3 or not all(_number(x, -1, 1) for x in n) or abs(math.sqrt(sum(x*x for x in n))-1) > 1e-4:
                    return False
    if reference.get('textures', []) != prepared.get('textures', []):
        return False
    for key, scalar_fields in (('materials', ('color','roughness','metallic')), ('lights', ('matrix','color','power','size'))):
        if len(reference[key]) != len(prepared[key]):
            return False
        for a, b in zip(reference[key], prepared[key]):
            if not all(close(a[field], b[field]) for field in scalar_fields):
                return False
            if key == 'materials' and a.get('texture') != b.get('texture'):
                return False
            if key == 'materials' and reference.get('version')=='mesh-capture-v4-pbr-dev':
                if (any(a.get(field)!=b.get(field) for field in ('orm_texture','normal_texture'))
                        or not close(a.get('normal_strength'),b.get('normal_strength'))):
                    return False
            if key == 'lights' and (a['kind'] != b['kind'] or (a['kind'] == 'AREA' and not close(a['size_y'], b['size_y']))):
                return False
    if not all(close(reference['environment'][k], prepared['environment'][k]) for k in ('color','strength')):
        return False
    a, b = ({c['id']: c for c in obj['cameras']} for obj in (reference, prepared))
    return set(a) == set(b) and len(a) == 6 and all(close(a[key][field], b[key][field]) for key in a
        for field in ('world_from_camera','fx','fy','cx','cy','skew','distortion'))

def _measure(case, evidence, records, manifest):
    """Derive gates from raw reports and actual staged files, not summary flags."""
    root = Path(case).resolve()
    checks = {}
    def check(name, function):
        try:
            passed = function() is True
            checks[name] = dict(passed=passed)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RuntimeError) as exc:
            checks[name] = dict(passed=False, reason=str(exc))
    reference = _load(root/'private/reference.json')
    hidden = [c['id'] for c in reference['cameras']['hidden']]
    expected_runtime = runtime_manifest()
    pilot = records.get('pilot', {})
    pilot_root = Path(evidence.get('pilot', '.')).parent
    oracle_root = Path(evidence.get('oracle_build', '.')).parent.parent
    oracle_build, oracle_judge = records.get('oracle_build', {}), records.get('oracle_judge', {})
    frozen_root = Path(evidence.get('frozen_code_manifest', '.')).parent/'frozen_code'
    check('current_case_bound', lambda: records.get('case_manifest') == manifest)
    check('current_runtime_bound', lambda: records.get('frozen_runtime_manifest') == expected_runtime)
    check('frozen_code_intact', lambda: _inventory(frozen_root, records['frozen_code_manifest']))
    try:
        checks['controller_matches_measured_pilot'] = _controller_binding(records['frozen_code_manifest'], frozen_root)
    except (OSError, ValueError, KeyError, TypeError, SyntaxError) as exc:
        checks['controller_matches_measured_pilot'] = dict(passed=False,reason=str(exc))
    from .qualification_admission import verify as verify_scientific_controls
    check('current_scientific_controls', lambda: verify_scientific_controls(root,records['scientific_audit'],manifest,frozen_root))
    for label, report in (('oracle_build', oracle_build), ('oracle_judge', oracle_judge),
                          ('pilot_build', pilot.get('build', {})), ('pilot_judge', pilot.get('judge', {}))):
        role = label.split('_')[1]
        check(label+'_resources_cleanup_budget', lambda r=report, role=role: _stage(r, role))
    check('oracle_complete_score', lambda: _scores(oracle_judge, hidden)
          and oracle_judge['scores']['primary_score'] > 99.0)
    check('pilot_complete_score', lambda: _scores(pilot.get('judge', {}), hidden))
    def capture_parity():
        r = records['oracle_capture_parity']
        capture = oracle_root/'build/capture/capture.json'
        if digest(root/'private/oracle_capture.json') != r['reference_sha256'] or digest(capture) != r['prepared_sha256']:
            return False
        return _capture_semantics(_load(root/'private/oracle_capture.json'), _load(capture))
    check('oracle_capture_parity', capture_parity)
    check('oracle_independent_cleanup', lambda: _cleanup(records['oracle_cleanup'], {r: oracle_root/r for r in ('build','judge')}))
    check('pilot_independent_cleanup', lambda: _cleanup(records['pilot_cleanup'], {r: pilot_root/r for r in ('development','build','judge')}))
    def runtime_actual(base, roles):
        return (all(_inventory(base/role/'runtime-bundle', expected_runtime[role], exact=True) for role in roles)
            and _inventory(base/'public/interface', {str(Path(name).relative_to('interface')): sha
                for name, sha in expected_runtime['public_interface'].items()}, exact=True))
    check('oracle_staged_runtime', lambda: runtime_actual(oracle_root, ('build','judge')))
    check('pilot_staged_runtime', lambda: runtime_actual(pilot_root, ('development','build','judge')))
    check('oracle_supervisor_sources', lambda: _supervisor_sources(oracle_root, ('build','judge'), records['frozen_code_manifest']))
    check('pilot_supervisor_sources', lambda: _supervisor_sources(pilot_root, ('development','build','judge'), records['frozen_code_manifest']))
    check('oracle_artifact_chain', lambda: _artifact_chain(oracle_root,oracle_root/'submission',oracle_build,oracle_judge))
    check('pilot_artifact_chain', lambda: _artifact_chain(pilot_root,Path(pilot['development']['snapshot']['path']),pilot['build'],pilot['judge']))
    private_names = {'private/reference.json','private/reference.npz'}
    for camera in reference['cameras']['inputs']+reference['cameras']['hidden']:
        private_names.update(camera[k] for k in ('image','mask','auxiliary') if camera.get(k, '').startswith('private/'))
    private_files = {str(Path(name).relative_to('private')): manifest[name] for name in private_names}
    public_files = {str(Path(name).relative_to('public')): sha for name, sha in manifest.items()
                    if name.startswith('public/') and name not in ('public/TASK.md','public/budget.json')}
    check('oracle_inputs_bound', lambda: _inventory(oracle_root/'private', private_files) and _inventory(oracle_root/'public', public_files))
    check('pilot_inputs_bound', lambda: _inventory(pilot_root/'private-reference', private_files) and _inventory(pilot_root/'public', public_files))
    def accepted():
        from caesrbench.runtime.d1_submission import inspect_snapshot
        development = pilot['development']
        path = Path(development['snapshot']['path'])
        if not path.resolve().is_relative_to((pilot_root/'snapshots').resolve()):
            return False
        result = inspect_snapshot(path, 'D1.2')
        acceptance_path = pilot_root/'submission-acceptance.json'
        accepted = _load(acceptance_path) if acceptance_path.exists() else development['acceptance']
        return (pilot.get('task_id') == 'D1.2' and pilot.get('status') == 'evaluated' and development.get('status') == 'frozen'
            and development.get('stop_reason') == 'agent_submitted'
            and development.get('acceptance', {}).get('status') == 'submission_accepted'
            and result['digest'] == development['snapshot']['digest'] == development['acceptance']['digest'] == accepted['digest']
            and {'scene.blend','scene.json','submission.json','summary.md'} <= result['files'].keys()
            and not {'build_scene.py','setup_build.py'} & result['files'].keys())
    check('pilot_accepted_direct_scene', accepted)
    def development():
        d, setup = pilot['development'], pilot['setup']
        from caesrbench.runtime.d1_profiles import stage_allocation
        allocation = stage_allocation('D1.2', 'development', active_seconds=6000)
        expected = allocation.execution.to_dict()
        from caesrbench.runtime.d1_1_stages import verify_resources
        verify_resources(setup.get('resources', {}), allocation.execution)
        return (d.get('active_budget_seconds') == 6000 and _number(d.get('active_elapsed_seconds'), 0.000001, 6000)
            and pilot.get('development_cleanup_confirmed') is True and setup.get('ready') is True
            and setup.get('allocation', {}).get('execution') == expected
            and setup.get('resources', {}).get('memory_max') == str(32*1024**3)
            and 'H100' in setup.get('resources', {}).get('gpu', '')
            and setup.get('cpu_enforcement') in ('cpuset','cpu_quota','quota'))
    check('pilot_development_resources_budget', development)
    def launch():
        r = records['pilot_launch']
        return (Path(r['case']).resolve() == root and r.get('profile') == 'd1.2-blend-v3-engineering'
            and r.get('maintainer_intervention') is False and r.get('official_run') is False
            and not (Path(evidence['pilot_launch']).parent/'pilot_intervention.json').exists()
            and all(r[key+'_sha256'] == digest(evidence[key]) for key in ('case_manifest','frozen_code_manifest','frozen_runtime_manifest') if key+'_sha256' in r)
            and r.get('code_manifest_sha256') == digest(evidence['frozen_code_manifest'])
            and r.get('runtime_manifest_sha256') == digest(evidence['frozen_runtime_manifest'])
            and r.get('case_manifest_sha256') == digest(evidence['case_manifest']))
    check('pilot_frozen_launch', launch)
    def regression():
        r = records['regression']
        if (r.get('status') != 'passed' or r.get('failed') != 0 or not r.get('runs')
                or r.get('code_manifest') != code_manifest()):
            return False
        required = {'direct_scene_boundary','d12_scoring','readiness_fail_closed','official_cli'}
        if not required <= set(r.get('coverage', [])):
            return False
        for row in r['runs']:
            if row.get('exit_code') != 0 or not _number(row.get('passed'), 1, 100000) or digest(row['log']) != row['log_sha256']:
                return False
        return bool(r.get('test_files')) and all(digest(name) == sha for name, sha in r['test_files'].items())
    check('regression_tests', regression)
    return checks


def review_template(case, evidence):
    hashes = {key: digest(path) for key, path in evidence.items() if Path(path).is_file()}
    return dict(task_id='D1.2', decision='pending', reviewer='', notes='',
                case_digest=manifest_digest(case_manifest(case)), code_digest=manifest_digest(code_manifest()),
                evidence_digest=manifest_digest(hashes), checks={k: False for k in REVIEW_CHECKS},
                scope='This synthetic sewing-machine case, its recorded source/material revision, and pinned direct-scene profile only; pilots remain unofficial.')


def prepare(case, evidence, review=None, *, write=True):
    root = Path(case).resolve()
    evidence = {key: str(Path(value).resolve()) for key, value in evidence.items()}
    manifest, code = case_manifest(root), code_manifest()
    checks, records, hashes = {}, {}, {}
    for key in REQUIRED_EVIDENCE:
        try:
            records[key] = _load(evidence[key]); hashes[key] = digest(evidence[key])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            checks['evidence_'+key] = dict(passed=False, reason=str(exc))
    for key, path in evidence.items():
        if key not in hashes:
            try: hashes[key] = digest(path)
            except OSError: pass
    checks.update(_measure(root, evidence, records, manifest))
    approval = _load(review) if review else review_template(root, evidence)
    checks['explicit_evidence_review'] = dict(passed=(approval.get('task_id') == 'D1.2'
        and approval.get('decision') == 'approved'
        and isinstance(approval.get('reviewer'), str) and bool(approval['reviewer'].strip())
        and isinstance(approval.get('notes'), str) and bool(approval['notes'].strip())
        and approval.get('case_digest') == manifest_digest(manifest)
        and approval.get('code_digest') == manifest_digest(code)
        and approval.get('evidence_digest') == manifest_digest(hashes)
        and all(approval.get('checks', {}).get(key) is True for key in REVIEW_CHECKS)))
    ready = bool(checks) and all(row['passed'] is True for row in checks.values())
    result = dict(version=VERSION, task_id='D1.2', ready=ready, scientific_admission=ready,
                  benchmark_eligible=ready, status='qualified' if ready else 'qualification_pending',
                  blockers=[key for key, row in checks.items() if not row['passed']], checks=checks,
                  case_manifest=manifest, case_digest=manifest_digest(manifest), code_manifest=code,
                  evidence=evidence, evidence_sha256=hashes, review=approval,
                  review_path=str(Path(review).resolve()) if review else None,
                  review_sha256=digest(review) if review else None, official_results_selected=False)
    if write:
        target = root/RECEIPT; target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    return result


def status(case):
    """Recompute gates without rewriting receipts; stale or missing evidence fails closed."""
    try:
        receipt = Path(case)/RECEIPT
        record = _load(receipt)
        if record.get('version') != VERSION or record.get('task_id') != 'D1.2' or record.get('ready') is not True:
            return dict(ready=False, blockers=record.get('blockers', ['qualification_pending']))
        if (record['case_manifest'] != case_manifest(case) or record['code_manifest'] != code_manifest()
                or record['case_digest'] != manifest_digest(record['case_manifest'])):
            raise ValueError('Case or runtime changed after qualification')
        if any(digest(path) != record['evidence_sha256'][key] for key, path in record['evidence'].items()):
            raise ValueError('Qualification evidence changed')
        if not record.get('review_path') or digest(record['review_path']) != record['review_sha256']:
            raise ValueError('Qualification review changed')
        measured = prepare(case, record['evidence'], record['review_path'], write=False)
        if not measured['ready']:
            raise ValueError('Qualification gates no longer pass: '+', '.join(measured['blockers']))
        return dict(ready=True, blockers=[], case_digest=record['case_digest'], receipt_sha256=digest(receipt))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RuntimeError) as exc:
        return dict(ready=False, blockers=[str(exc)])


def require_ready(case):
    result = status(case)
    if not result['ready']:
        raise ValueError('D1.2 is not qualified: '+', '.join(result['blockers']))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--case', required=True, type=Path); p.add_argument('--evidence', type=Path)
    p.add_argument('--review', type=Path); p.add_argument('--write-review-template', type=Path)
    a = p.parse_args(); evidence = _load(a.evidence) if a.evidence else None
    if a.write_review_template:
        a.write_review_template.write_text(json.dumps(review_template(a.case, evidence or {}), indent=2)+'\n')
    result = prepare(a.case, evidence, a.review) if evidence is not None else status(a.case)
    print(json.dumps(result, indent=2)); return 0 if result['ready'] else 2

if __name__ == '__main__':
    raise SystemExit(main())
