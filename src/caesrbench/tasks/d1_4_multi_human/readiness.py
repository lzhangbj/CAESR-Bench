"""Fail-closed D1.4 admission receipts owned by the maintainer/controller.

Preparing evidence is not approval. A receipt binds the current case, scorer,
measured checks and an explicit review; editing any bound file revokes readiness.
No model call, official result selection or publication is performed here.
"""
import argparse
import hashlib
import json
from pathlib import Path


REVIEW_CHECKS = ('surface_support', 'person_masks', 'contact_uncertainty',
                 'photo_render_bias', 'body_fit_calibration', 'resource_scope', 'pilot_evidence')
BODY_CHECKS = ('exact_joint_score_one', 'missing_person_penalty', 'extra_person_penalty',
               'empty_people_zero', 'body_shift_monotonic', 'wrong_pose_loses_credit',
               'person_order_invariant', 'pinned_model_regeneration_exact',
               'pinned_model_wrong_pose_loses_credit', 'frozen_scene_similarity_invariant',
               'cross_model_bias_reported_without_subtraction')
APPEARANCE_CHECKS = ('exact_photo_one', 'background_excluded', 'missing_person_loses_credit',
                     'wrong_color_loses_credit', 'black_loses_credit')
RECEIPT = 'private/qualification/readiness.json'


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''): value.update(block)
    return value.hexdigest()


def manifest_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',',':')).encode()).hexdigest()


def case_manifest(case):
    root = Path(case).resolve()
    meta = json.loads((root/'private/reference.json').read_text())
    if meta.get('task_id') != 'D1.4': raise ValueError('Expected D1.4 case')
    names = {'private/reference.json','private/reference.npz'}
    names.update('private/'+name for name in ('canonical_smpl_audit.json','cross_model_mapping_audit.json',
                 'smplx_reference_bodies.json','smplx_reference_audit.json')
                 if (root/'private'/name).is_file())
    names.update(p.relative_to(root).as_posix() for p in (root/'public').rglob('*') if p.is_file())
    names.update(p.relative_to(root).as_posix() for p in (root/'private/masks').glob('*.png'))
    for c in meta['cameras']['hidden']:
        names.add(c['image'])
        names.update(c.get('person_silhouette_masks',{}).values())
        names.update(c[k] for k in ('mask','silhouette_mask','silhouette_valid','auxiliary') if c.get(k))
    result = {}
    for name in sorted(names):
        relative = Path(name)
        if relative.is_absolute() or '..' in relative.parts or relative.parts[0] not in ('public','private'):
            raise ValueError('Unsafe qualification input')
        path = root/relative
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError('Qualification input escapes case')
        result[name] = digest(path)
    return result


def code_manifest():
    from caesrbench.runtime.d1_stages import runtime_files,task_profile_signature
    from caesrbench.tasks.d1_1_primitive_scene.readiness import SUPERVISOR_SOURCES
    files = runtime_files('D1.4','judge',accepted_body_sha256='0'*64)
    result = {k:hashlib.sha256(v).hexdigest() for k,v in files.items() if k.startswith('caesrbench/')}
    profile='caesrbench/runtime/d1_profiles.py'
    result[profile]=task_profile_signature(files[profile],'D1.4')
    for name in ('readiness.py','qualification.py','qualification_checks.py','qualification_resources.py','check_case.py'):
        result['qualification/'+name] = digest(Path(__file__).with_name(name))
    source=Path(__file__).resolve().parents[2]
    for name in ('runtime/d1_cli.py','runtime/d1_stages.py','runtime/d1_submission.py',
                 'runtime/d1_1_stages.py','runtime/d1_1_development.py','tasks/d1_static_task.py',
                 'runtime/kubernetes_backend.py','runtime/coding_controller.py',
                 'runtime/execution_profiles.py','runtime/gpu_compatibility.py',
                 'runtime/probes/session_worker.py','runtime/probes/development_runtime.py',
                 'runtime/probes/gpu_compatibility.c'):
        result['controller/'+name]=digest(source/name)
    for name in SUPERVISOR_SOURCES:
        relative=name.removeprefix('src/caesrbench/')
        result['controller/'+relative]=digest(source/relative)
    result['controller/tasks/d1_1_primitive_scene/readiness.py']=digest(
        source/'tasks/d1_1_primitive_scene/readiness.py')
    return result


def _load(path):
    result=json.loads(Path(path).read_text())
    if not isinstance(result,dict):raise ValueError('Qualification records must be JSON objects')
    return result


def evaluator_manifest(case):
    """Exact public and private inputs sent to the isolated judge."""
    manifest=case_manifest(case)
    meta=_load(Path(case)/'private/reference.json')
    names={'private/reference.json','private/reference.npz'}
    names.update(k for k in manifest if k.startswith('public/'))
    for c in meta['cameras']['hidden']:
        names.add(c['image']);names.update(c.get('person_silhouette_masks',{}).values())
        names.update(c[k] for k in ('mask','silhouette_mask','silhouette_valid','auxiliary') if c.get(k))
    return {k:manifest[k] for k in sorted(names)}


def review_template(case, evidence=None):
    hashes={k:digest(path) for k,path in (evidence or {}).items() if Path(path).is_file()}
    return dict(task_id='D1.4', case_digest=manifest_digest(case_manifest(case)),
                code_digest=manifest_digest(code_manifest()),evidence_digest=manifest_digest(hashes),
                decision='pending', reviewer='', checks={k:False for k in REVIEW_CHECKS}, notes='',
                scope='Current shared appearance and weighted engineering common-joint reference fit; no anatomical-ground-truth claim or cross-model bias subtraction')


def current_pilot(pilot, case):
    """Historical program pilots cannot qualify the direct-scene interface."""
    from caesrbench.runtime.d1_profiles import profile_id
    from caesrbench.runtime.d1_submission import inspect_snapshot
    try:
        if (pilot.get('profile') != profile_id('D1.4')
                or pilot.get('submission_format') != 'd1-blend-scene-v1'
                or pilot.get('case_manifest') != evaluator_manifest(case)
                or digest(pilot['report']) != pilot.get('report_sha256')):
            return False
        report = _load(pilot['report'])
        development = report['development']
        package = inspect_snapshot(development['snapshot']['path'], 'D1.4')
        build, judge = report['build'], report['judge']
        return (report.get('status') == 'evaluated'
            and development.get('status') == 'frozen'
            and package['digest'] == development['acceptance']['digest']
            and {'scene.blend','scene.json','bodies.json','submission.json','summary.md'} <= set(package['files'])
            and report.get('development_cleanup_confirmed') is True
            and all(s.get('cleanup_confirmed') is True for s in (build, judge))
            and build.get('status') == 'built'
            and build.get('submission_format') == 'd1-blend-scene-v1'
            and build.get('purpose') == 'scene_preparation'
            and build.get('executes_submission_program') is False
            and judge.get('status') == 'evaluated'
            and judge.get('scores',{}).get('body',{}).get('artifact_success') == 1
            and judge.get('scores',{}).get('body',{}).get('accepted_body_binding_verified') is True
            and judge.get('scores',{}).get('primary_score_status') == 'available'
            and judge.get('scores',{}).get('primary_score_version') == 'd1.4-reconstruction-v2-shared-body')
    except (OSError, ValueError, KeyError, TypeError):
        return False


def prepare(case, evidence, review=None, *, write=True):
    """Bind concrete measured files; incomplete evidence produces a blocked receipt."""
    root = Path(case); evidence = {k:str(Path(p).resolve()) for k,p in evidence.items()}
    manifest = case_manifest(root); code = code_manifest(); checks = {}; hashes = {}
    try:
        from .check_case import check_case
        check_case(root)
        checks['structure']=dict(passed=True)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        checks['structure']=dict(passed=False,reason=str(exc))
    records = {}
    for key,path in evidence.items():
        try: records[key]=_load(path); hashes[key]=digest(path)
        except (OSError,ValueError): checks[key]=dict(passed=False, reason='Evidence missing or unreadable')
    geometry = records.get('geometry',{})
    required_geometry = {'reference_above_099','similarity_delta_below_001','cameras_do_not_choose_alignment',
        'near_halfturn_delta_below_001',
        'missing_person_loses_credit','moved_person_loses_credit','extra_person_loses_credit',
        'mesh_order_delta_below_002','sample_count_delta_below_001'}
    checks['geometry'] = dict(passed=geometry.get('status')=='passed'
        and required_geometry <= set(geometry.get('checks',{}))
        and all(geometry['checks'][k] is True for k in required_geometry)
        and geometry.get('reference_sha256')==manifest['private/reference.npz'])
    render = records.get('renders',{})
    checks['renders'] = dict(passed=render.get('status')=='passed'
        and render.get('current_reference_sha256')==manifest['private/reference.npz']
        and bool(render.get('input_sha256'))
        and all(manifest.get(k)==v for k,v in render.get('input_sha256',{}).items())
        and all(render.get('checks',{}).get(k) is True for k in
            ('eight_views','repeat_mae_below_one_byte','sampling_color_delta_below_001')))
    checks['shared_appearance_convergence'] = dict(passed=render.get('checks',{}).get(
        'sampling_shared_appearance_delta_below_001') is True)
    from .scoring import VERSION
    for key, required in (('body_controls', BODY_CHECKS), ('appearance_controls', APPEARANCE_CHECKS)):
        measured = records.get(key,{})
        checks[key] = dict(passed=measured.get('status')=='passed'
            and measured.get('scorer_version')==VERSION
            and measured.get('reference_sha256')==manifest['private/reference.npz']
            and measured.get('reference_metadata_sha256')==manifest.get('private/reference.json')
            and all(measured.get('checks',{}).get(k) is True for k in required))
    isolated = records.get('isolated',{})
    scores = isolated.get('scores',{})
    checks['isolated'] = dict(passed=isolated.get('status')=='evaluated'
        and isolated.get('cleanup_confirmed') is True
        and scores.get('primary_score_status')=='available'
        and scores.get('primary_score_version')=='d1.4-reconstruction-v2-shared-body'
        and scores.get('body',{}).get('accepted_body_binding_verified') is True
        and len(scores.get('appearance',{}).get('views',[]))==2)
    setup=isolated.get('setup',{});allocation=setup.get('allocation',{})
    execution=allocation.get('execution',{});timing=isolated.get('timing',{})
    checks['isolated_resources']=dict(passed=allocation.get('active_seconds')==1200
        and execution.get('memory_mib')==32768 and execution.get('cpu_cores')==4
        and execution.get('gpu_count')==1 and setup.get('cpu_enforcement') in ('cpuset','quota')
        and setup.get('effective_renderer',{}).get('device')=='CUDA'
        and 'H100' in isolated.get('final_resources',{}).get('gpu','')
        and isolated.get('final_resources',{}).get('memory_max')==str(32*1024**3)
        and setup.get('runtime',{}).get('network')=='none'
        and setup.get('runtime',{}).get('offline_packages') is True
        and isinstance(timing.get('active_seconds'),(int,float))
        and 0<timing['active_seconds']<=1200
        and timing.get('budget_exhausted') is False)
    # Bind the code actually staged, not merely a recent similarly named result.
    isolated_code = records.get('isolated_code',{})
    isolated_code=dict(isolated_code)
    profile='caesrbench/runtime/d1_profiles.py'
    if profile in isolated_code:
        from caesrbench.runtime.d1_stages import task_profile_signature
        staged_profile=Path(evidence['isolated_code']).parent/'public/interface'/profile
        if staged_profile.is_file() and digest(staged_profile)==isolated_code[profile]:
            isolated_code[profile]=task_profile_signature(staged_profile.read_bytes(),'D1.4')
    checks['isolated_code'] = dict(passed=bool(isolated_code)
        and isolated_code=={k:v for k,v in code.items() if k.startswith('caesrbench/')})
    checks['isolated_case']=dict(passed=records.get('isolated_case')==evaluator_manifest(root))
    resources = records.get('resources',{})
    checks['resources'] = dict(passed=resources.get('status')=='passed'
        and resources.get('nontrivial_capture_bytes',0)>=256*1024**2
        and resources.get('byte_boundary_passed') is True
        and records.get('budget_tests',{}).get('status')=='passed'
        and records.get('budget_tests',{}).get('failed',1)==0
        and records.get('budget_tests',{}).get('tests',0)>=4)
    pilot = records.get('pilot',{})
    checks['pilot'] = dict(passed=pilot.get('status')=='evaluated'
        and pilot.get('body_artifact_success')==1 and pilot.get('all_cleanup_confirmed') is True
        and current_pilot(pilot,root),
        scope='Current .blend acceptance, preparation and judging; qualification pilot is not official')
    preparation = records.get('preparation',{})
    checks['scene_preparation'] = dict(passed=preparation.get('status')=='passed'
        and preparation.get('exact_capture_parity') is True
        and preparation.get('purpose')=='scene_preparation'
        and preparation.get('executes_submission_program') is False
        and preparation.get('build_cleanup_confirmed') is True
        and bool(preparation.get('accepted_body_sha256'))
        and preparation.get('isolated_capture_sha256')==preparation.get('local_capture_sha256'),
        scope='Current isolated .blend preparation preserves local capture exactly')
    support = records.get('reference',{})
    checks['reference_evidence'] = dict(passed=support.get('task_id')=='D1.4'
        and support.get('hidden_cameras_used_for_support') is False
        and len(support.get('people',[]))==2
        and all(p.get('supported_samples',0)>0 for p in support.get('people',[])))
    meta=_load(root/'private/reference.json')
    checks['reviewed_support_applied']=dict(passed=meta.get('reference_support',{}).get('qualification')=='reviewed_conservative_input_support',
        reason='The current all-surface reference must be replaced by the reviewed supported reference before admission')
    approval = _load(review) if review else review_template(root,evidence)
    approved = (approval.get('task_id')=='D1.4' and approval.get('decision')=='approved'
        and isinstance(approval.get('reviewer'),str) and bool(approval['reviewer'].strip())
        and isinstance(approval.get('notes'),str) and bool(approval['notes'].strip())
        and approval.get('case_digest')==manifest_digest(manifest)
        and approval.get('code_digest')==manifest_digest(code)
        and approval.get('evidence_digest')==manifest_digest(hashes)
        and all(approval.get('checks',{}).get(k) is True for k in REVIEW_CHECKS))
    checks['reference_and_scope_review'] = dict(passed=bool(approved),
        reason='An explicit review of the bound current references, bias and resource limits is required')
    ready = all(row['passed'] for row in checks.values())
    result = dict(task_id='D1.4',ready=ready,scientific_admission=ready,benchmark_eligible=ready,
        status='qualified' if ready else 'qualification_pending', checks=checks,
        blockers=[k for k,v in checks.items() if not v['passed']],case_manifest=manifest,
        case_digest=manifest_digest(manifest),code_manifest=code,evidence=evidence,evidence_sha256=hashes,
        review=approval,review_path=str(Path(review).resolve()) if review else None,
        review_sha256=digest(review) if review else None,
        body_accuracy_policy='weighted_engineering_common_joint_reference_fit', official_results_selected=False)
    if write:
        target=root/RECEIPT;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    return result


def status(case):
    """Treat absent, malformed, changed or incomplete receipts as ineligible."""
    try:
        r=_load(Path(case)/RECEIPT)
        if r.get('task_id')!='D1.4' or r.get('ready') is not True:
            return dict(ready=False,blockers=r.get('blockers',['qualification_pending']))
        if r['case_manifest']!=case_manifest(case) or r['code_manifest']!=code_manifest():
            raise ValueError('Case or scorer changed after qualification')
        if any(digest(path)!=r['evidence_sha256'][key] for key,path in r['evidence'].items()):
            raise ValueError('Qualification evidence changed')
        if not r.get('review_path') or digest(r['review_path'])!=r['review_sha256']:
            raise ValueError('Qualification review changed')
        # Recompute every gate from the bound evidence, ignoring a hand-edited ready flag.
        # Gate verification shares prepare logic without rewriting the live receipt.
        recomputed=prepare(case,r['evidence'],r['review_path'],write=False)
        if not recomputed['ready']: raise ValueError('Qualification gates do not pass')
        return dict(ready=True,blockers=[],case_digest=r['case_digest'],receipt_sha256=digest(Path(case)/RECEIPT))
    except (OSError,ValueError,KeyError,TypeError) as exc:
        return dict(ready=False,blockers=[str(exc)])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--case',type=Path,required=True)
    p.add_argument('--evidence',type=Path,help='JSON mapping check names to measured report paths')
    p.add_argument('--review',type=Path)
    p.add_argument('--write-review-template',type=Path)
    a=p.parse_args()
    evidence=_load(a.evidence) if a.evidence else None
    if a.write_review_template:
        a.write_review_template.write_text(json.dumps(review_template(a.case,evidence),indent=2)+'\n')
    r=prepare(a.case,evidence,a.review) if evidence is not None else status(a.case)
    print(json.dumps({k:r[k] for k in ('ready','blockers')},indent=2))


if __name__=='__main__': main()
