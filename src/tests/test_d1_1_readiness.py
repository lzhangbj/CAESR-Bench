"""D1.1 admission binds measured artifacts; scores alone never qualify a case."""
import copy
import json
from pathlib import Path
import pytest
from caesrbench.tasks.d1_1_primitive_scene import readiness as r


def test_acquisition_allows_only_exact_lossless_public_export(tmp_path):
    import struct,zlib
    from caesrbench.perception.evidence import RGBImage
    source=tmp_path/'source';case=tmp_path/'case'
    name='public/observations/image_00.png'
    canonical=RGBImage(512,512,b'\0'*(512*512*3)).png()
    data=b'tEXt'+b'Comment\0source metadata'
    chunk=struct.pack('>I',len(data)-4)+data+struct.pack('>I',zlib.crc32(data))
    original=canonical[:-12]+chunk+canonical[-12:]
    for root in (source,case):(root/name).parent.mkdir(parents=True)
    (source/name).write_bytes(original);(case/name).write_bytes(canonical)
    assert r._acquisition_asset_matches(case,source,name)
    (case/name).write_bytes(RGBImage(512,512,b'\1'*(512*512*3)).png())
    assert not r._acquisition_asset_matches(case,source,name)
    (source/name).write_bytes(canonical);(case/name).write_bytes(original)
    assert not r._acquisition_asset_matches(case,source,name)
    private='private/reference/capture.json'
    for root in (source,case):(root/private).parent.mkdir(parents=True)
    (source/private).write_bytes(b'original');(case/private).write_bytes(b'changed')
    assert not r._acquisition_asset_matches(case,source,private)


def write(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(obj)+'\n');return path


@pytest.fixture
def case(tmp_path):
    from caesrbench.perception.evidence import RGBImage
    case=tmp_path/'case';png=RGBImage(512,512,b'\0'*(512*512*3)).png()
    write(case/'private/reference/cameras.json',[dict(id=name) for name in r.INPUT_IDS+r.HIDDEN_IDS])
    for name in r.INPUT_IDS:
        path=case/'public/observations'/(name+'.png');path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(png)
    (case/'private/reference.npz').write_bytes(b'opaque reference fixture')
    return case


@pytest.fixture
def reviewed(case, tmp_path, monkeypatch):
    # Receipt mechanics are tested independently from raw-resource gate tests.
    monkeypatch.setattr(r, 'code_manifest', lambda: {'runtime': 'fixed-test-code'})
    monkeypatch.setattr(r, '_measure', lambda *a: {'measured': {'passed': True}})
    evidence = {key: write(tmp_path/'evidence'/f'{key}.json', {}) for key in r.REQUIRED_EVIDENCE}
    review = r.review_template(case, evidence)
    review.update(decision='approved', reviewer='Maintainer fixture', notes='Authored fixture review.',
                  checks={key: True for key in r.REVIEW_CHECKS})
    review_path = write(tmp_path/'review.json', review)
    result = r.prepare(case, evidence, review_path)
    assert result['ready']
    return case, evidence, review_path

def test_readiness_requires_bound_explicit_review(case, tmp_path, monkeypatch):
    monkeypatch.setattr(r, 'code_manifest', lambda: {'runtime': 'fixed-test-code'})
    monkeypatch.setattr(r, '_measure', lambda *a: {'measured': {'passed': True}})
    evidence = {key: write(tmp_path/f'{key}.json', {}) for key in r.REQUIRED_EVIDENCE}
    result = r.prepare(case, evidence, write=False)
    assert not result['ready'] and result['blockers'] == ['explicit_evidence_review']
    assert not (case/r.RECEIPT).exists()

def test_readonly_status_rechecks_gates_without_rewriting_receipt(reviewed, monkeypatch):
    case, _, _ = reviewed
    original = (case/r.RECEIPT).read_bytes()
    assert r.status(case)['ready']
    assert (case/r.RECEIPT).read_bytes() == original
    monkeypatch.setattr(r, '_measure', lambda *a: {'measured': {'passed': False}})
    assert not r.status(case)['ready']
    assert (case/r.RECEIPT).read_bytes() == original

@pytest.mark.parametrize('target', ('case','code','evidence','review','digest'))
def test_any_bound_change_revokes_admission(reviewed, monkeypatch, target):
    case, evidence, review = reviewed
    if target == 'case':
        (case/'private/reference.npz').write_bytes(b'changed')
    elif target == 'code':
        monkeypatch.setattr(r, 'code_manifest', lambda: {'runtime': 'changed'})
    elif target == 'evidence':
        write(evidence['pilot'], {'changed': True})
    elif target == 'review':
        write(review, {'decision': 'approved'})
    else:
        value = r._load(case/r.RECEIPT); value['case_digest'] = 'wrong'; write(case/r.RECEIPT, value)
    assert not r.status(case)['ready']

def test_hand_edited_ready_flag_cannot_override_missing_evidence(case):
    write(case/r.RECEIPT, dict(version=r.VERSION,task_id='D1.1',ready=True))
    assert not r.status(case)['ready']

def test_case_manifest_rejects_external_links(case, tmp_path):
    outside = tmp_path/'outside'; outside.write_text('private')
    (case/'public/leak').symlink_to(outside)
    with pytest.raises(ValueError, match='links'):
        r.case_manifest(case)

def test_cleanup_must_match_owned_pods_and_api_404(tmp_path):
    root = tmp_path/'judge'
    write(root/'backend/ownership.json',dict(name='owned',uid='owned-uid'))
    rows=[dict(stage='judge',pod='owned',uid='owned-uid',pod_absent=True,api_status=404)]
    assert r._cleanup(rows,{'judge':root})
    for change in (dict(api_status=403),dict(pod='someone-else'),dict(uid='other'),dict(pod_absent=False)):
        assert not r._cleanup([{**rows[0],**change}],{'judge':root})

def test_staged_runtime_rejects_unexpected_source_but_allows_generated_bytecode(tmp_path):
    (tmp_path/'runtime.py').write_text('trusted')
    expected={'runtime.py':r.digest(tmp_path/'runtime.py')}
    assert r._inventory(tmp_path,expected,exact=True)
    (tmp_path/'__pycache__').mkdir()
    (tmp_path/'__pycache__/runtime.cpython-311.pyc').write_bytes(b'generated cache')
    assert r._inventory(tmp_path,expected,exact=True)
    (tmp_path/'unexpected.py').write_text('unexpected source')
    assert not r._inventory(tmp_path,expected,exact=True)

def test_supervisor_manifest_requires_exact_sources_and_worker(tmp_path):
    frozen={name:'expected-'+name for name in r.SUPERVISOR_SOURCES}
    frozen['src/caesrbench/runtime/probes/session_worker.py']='worker'
    expected={name:r.hashlib.sha256(b'').hexdigest() if name in r.BOOTSTRAP_EMPTY_INITIALIZERS else frozen[name]
              for name in r.SUPERVISOR_SOURCES}
    source=write(tmp_path/'build/backend/source-manifest.json',expected)
    worker=write(tmp_path/'build/backend/worker-source.json',{'sha256':'worker'})
    assert r._supervisor_sources(tmp_path,('build',),frozen)
    write(source,{**expected,'unmeasured.py':'evil'})
    assert not r._supervisor_sources(tmp_path,('build',),frozen)
    write(source,expected);write(worker,{'sha256':'different-worker'})
    assert not r._supervisor_sources(tmp_path,('build',),frozen)

@pytest.mark.parametrize('mutation',('submission','capture','build_report','judge_report','scores','build_transport','judge_transport','judge_output'))
def test_artifact_chain_rejects_mixed_or_modified_evidence(tmp_path,mutation):
    from caesrbench.runtime.artifact_transport import snapshot
    from caesrbench.runtime.compressed_artifact import inventory_hash
    package=tmp_path/'submission';package.mkdir();(package/'scene.blend').write_bytes(b'opaque-blend')
    capture=write(tmp_path/'build/capture/capture.json',{'meshes':[]})
    package_sha=inventory_hash(snapshot(package));capture_sha=inventory_hash(snapshot(capture.parent))
    build={'capture':{'transport':{'inventory_sha256':capture_sha}}};judge={'scores':{'primary_score':61}}
    build_path=write(tmp_path/'build/report.json',build);judge_path=write(tmp_path/'judge/report.json',judge)
    scores=write(tmp_path/'judge/results/report.json',judge['scores'])
    image=tmp_path/'judge/results/hidden_00.png';image.write_bytes(b'original render')
    judge['results']={'transport':{'inventory_sha256':inventory_hash(snapshot(scores.parent))}}
    write(judge_path,judge)
    paths={}
    for role,kind,sha in (('build','submission',package_sha),('judge','capture',capture_sha)):
        paths[role]=write(tmp_path/role/f'backend/stage-{kind}-transport.json',
            {'status':'staged','guest_path':'/stage/'+kind,'inventory_sha256':sha,'transport':{'inventory_sha256':sha}})
    assert r._artifact_chain(tmp_path,package,build,judge)
    if mutation=='submission':(package/'scene.blend').write_bytes(b'different-scene')
    elif mutation=='capture':write(capture,{'meshes':['different']})
    elif mutation=='build_report':write(build_path,{**build,'different':True})
    elif mutation=='judge_report':write(judge_path,{**judge,'different':True})
    elif mutation=='scores':write(scores,{'primary_score':99})
    elif mutation=='judge_output':image.write_bytes(b'different render')
    else:
        path=paths[mutation.split('_')[0]];value=r._load(path);value['transport']['inventory_sha256']='different';write(path,value)
    assert not r._artifact_chain(tmp_path,package,build,judge)

def test_legacy_scores_and_absent_case_never_grant_readiness(case):
    assert not r.status(case)['ready']
    write(case/'private/admission_decision.json',{'status':'qualified'})
    assert not r.status(case)['ready']
    assert not r.status(case/'missing')['ready']
    with pytest.raises(ValueError,match='not qualified'):r.require_ready(case)


def raw_stage(role):
    from caesrbench.runtime.d1_1_profiles import stage_allocation
    a=stage_allocation(role)
    return dict(role=role,status='built' if role=='build' else 'evaluated',
        purpose='scene_preparation' if role=='build' else 'judge',submission_format='d1-blend-scene-v1',executes_submission_program=False,
        setup=dict(allocation=dict(execution=a.execution.to_dict(),active_seconds=a.active_seconds),ready=True,
            cpu_enforcement='cpuset',runtime=dict(network='none',offline_packages=True),
            effective_renderer=dict(version='4.5.3 LTS',device='CUDA')),
        timing=dict(active_budget_seconds=a.active_seconds,active_seconds=10,budget_exhausted=False,cleanup_recorded=True),
        final_resources=dict(cpu_max='max 100000',cpuset_cpus_effective='0-3',memory_max=str(32*1024**3),gpu='NVIDIA H100 80GB'),
        execution=dict(exit_code=0,cleanup_confirmed=True),cleanup_confirmed=True)


@pytest.mark.parametrize('role',('build','judge'))
def test_stage_requires_measured_resources_budget_and_cleanup(role):
    value=raw_stage(role);assert r._stage(value,role)
    mutations=[lambda x:x.update(role='development'),lambda x:x.update(cleanup_confirmed=False),
        lambda x:x['timing'].update(active_seconds=1201),lambda x:x['timing'].update(budget_exhausted=True),
        lambda x:x['setup']['runtime'].update(network='internet'),lambda x:x['setup']['effective_renderer'].update(device='CPU'),
        lambda x:x['final_resources'].update(cpuset_cpus_effective='0-1'),lambda x:x['final_resources'].update(memory_max='max'),
        lambda x:x['execution'].update(cleanup_confirmed=False)]
    if role=='build':mutations+=[lambda x:x.update(executes_submission_program=True),lambda x:x.update(submission_format='program')]
    for mutate in mutations:
        candidate=copy.deepcopy(value);mutate(candidate);assert not r._stage(candidate,role)


def score():
    quality=dict(samples=4096,adaptive_sampling=False,denoising=False,seed=0)
    receipts=[dict(role=role,view=name,**quality) for role,ids in (('reference',r.HIDDEN_IDS),
        ('submission_hidden',r.HIDDEN_IDS),('submission_input_diagnostic',r.INPUT_IDS)) for name in ids]
    return dict(status='scored',metric_version='d1.1-shared-metrics-v1',evaluation_version='d1.1-r4096-shared-v1',summary=75,
        components=dict(geometry=.8,depth_consistency=.6,appearance=.8),sample_count=50000,strict_capture_inventory=True,
        render_policy=dict(**quality,reference_source='fresh static-capture renders',reference_directory='reference-r4096',render_receipts=receipts),
        views=[dict(id=name,depth_consistency=.6,foreground_rgb_mae=.1,foreground_pixels=100) for name in r.HIDDEN_IDS],
        input_diagnostics=[dict(id=name,rgb_mae=.1) for name in r.INPUT_IDS])


def test_4096_policy_requires_every_reference_hidden_and_diagnostic_render():
    baseline=score();assert r._scores(baseline)
    mutations=[lambda x:x.update(summary=float('nan')),lambda x:x.update(summary=99),lambda x:x.update(evaluation_version='old'),
        lambda x:x.update(sample_count=2000),lambda x:x.update(strict_capture_inventory=False),
        lambda x:x['render_policy'].update(samples=128),lambda x:x['render_policy'].update(adaptive_sampling=True),
        lambda x:x['render_policy'].update(denoising=True),lambda x:x['render_policy'].update(seed=1),
        lambda x:x['render_policy']['render_receipts'].pop(),lambda x:x['render_policy']['render_receipts'][0].update(samples=128),
        lambda x:x['render_policy']['render_receipts'][0].update(view='hidden_01'),lambda x:x['views'].pop(),
        lambda x:x['components'].update(appearance=float('inf'))]
    for mutate in mutations:
        candidate=copy.deepcopy(baseline);mutate(candidate);assert not r._scores(candidate)


@pytest.mark.parametrize('name',('domains/__init__.py','tasks/__init__.py','tasks/d1_1_primitive_scene/__init__.py',
    'agents/hosted.py','runtime/d2_reconstruction_submission.py','tasks/registry.py'))
def test_actual_host_imports_are_bound_separately_from_staged_sources(name):
    assert 'controller/'+name in r.code_manifest()


def test_frozen_controller_inventory_requires_matches_in_both_directions(monkeypatch):
    current={'controller/agents/hosted.py':'same'};frozen={'src/caesrbench/agents/hosted.py':'same'}
    monkeypatch.setattr(r,'code_manifest',lambda:current)
    assert r._controller_binding(frozen)['passed']
    current['controller/agents/hosted.py']='new';assert not r._controller_binding(frozen)['passed']
    current.clear();assert not r._controller_binding(frozen)['passed']
    current['controller/runtime/d2_reconstruction_submission.py']='new';assert not r._controller_binding(frozen)['passed']


def test_host_initializer_change_revokes_binding_while_curated_module_stays_fixed(monkeypatch):
    before=r.code_manifest();name='tasks/d1_1_primitive_scene/__init__.py';root=Path(r.__file__).resolve().parents[2]
    digest=r.digest
    monkeypatch.setattr(r,'digest',lambda path:'modified-import-code' if Path(path)==root/name else digest(path))
    after=r.code_manifest();key='controller/'+name
    assert before[key]!=after[key]
    assert {k:v for k,v in before.items() if not k.startswith('controller/')}=={k:v for k,v in after.items() if not k.startswith('controller/')}
    monkeypatch.setattr(r,'code_manifest',lambda:{key:after[key]})
    assert not r._controller_binding({'src/caesrbench/'+name:before[key]})['passed']


def test_scientific_thresholds_detect_shortcuts_and_partial_gauge_failure():
    reports={name:dict(summary=99.9,components=dict(geometry=1.,depth_consistency=1.,appearance=1.)) for name in r.CONTROL_NAMES}
    for name in ('wrong_geometry','table_only','textured_panel','table_only_transformed','wrong_geometry_transformed','paired_blind_twin'):
        reports[name]['components']['geometry']=.1
    for name in ('wrong_color','paired_wrong_evidence'):reports[name]['components']['appearance']=.2
    for name in ('missing_one_object','missing_one_object_transformed'):reports[name]['components']['geometry']=.7
    for index,offset in enumerate((.02,.05,.1,.2)):reports['object_offset_'+str(offset)]['components']['geometry']=.9-index*.1
    assert all(r._control_thresholds(reports).values())
    altered=copy.deepcopy(reports);altered['table_only']['components']['geometry']=.6
    assert not r._control_thresholds(altered)['table_only']
    altered=copy.deepcopy(reports);altered['missing_one_object_transformed']['components']['geometry']=.679
    assert not r._control_thresholds(altered)['partial_global_gauge']
    altered=copy.deepcopy(reports);altered['object_offset_0.1']['components']['geometry']=.95
    assert not r._control_thresholds(altered)['offset_monotonic']


@pytest.fixture
def scientific_provenance(tmp_path,monkeypatch):
    from caesrbench.runtime.artifact_transport import snapshot
    from caesrbench.runtime.compressed_artifact import inventory_hash
    base=tmp_path/'controls';stage_root=base/'stage';case=tmp_path/'case';frozen=tmp_path/'frozen_code'
    name='tasks/d1_1_primitive_scene/evaluation.py'
    source=frozen/'src/caesrbench'/name;source.parent.mkdir(parents=True);source.write_text('trusted evaluator')
    alignment_name='tasks/d1_1_primitive_scene/geometry_alignment.py'
    alignment=frozen/'src/caesrbench'/alignment_name;alignment.write_text('trusted alignment')
    sources={'src/caesrbench/'+name:r.digest(source),'src/caesrbench/'+alignment_name:r.digest(alignment)}
    status=case/'public/interface/STATUS.md';status.parent.mkdir(parents=True);status.write_text('Fixture operational status')
    interface={'interface/scene_sdk.py':'sdk','interface/STATUS.md':r.digest(status)}
    monkeypatch.setattr(r,'NUMERICAL_MODULES',(name,alignment_name));monkeypatch.setattr(r,'CONTROL_NAMES',('oracle',))
    monkeypatch.setattr(r,'runtime_manifest',lambda:{'judge':{'evaluation.py':r.digest(source),'geometry_alignment.py':r.digest(alignment)},'public_interface':interface})
    monkeypatch.setattr(r,'_supervisor_sources',lambda *a:True)
    write(frozen.parent/'frozen_code_manifest.json',{})
    original=dict(meshes=[],cameras=[],lights=[],environment={},materials=[{'color':[1,1,1]}])
    twin={**original,'materials':[{'color':[0,0,0]}]}
    write(case/'private/reference/capture.json',original)
    write(base/'private/original/capture.json',original);write(base/'private/twin/capture.json',twin)
    capture=write(base/'captures/oracle/capture.json',original)
    config=write(base/'control_config.json',[dict(name='oracle',reference='original',limit_seconds=1200)])
    runtime={'evaluation.py':source.read_bytes(),'geometry_alignment.py':alignment.read_bytes(),'control_config.json':config.read_bytes(),
             'control_source_manifest.json':json.dumps(sources,indent=2).encode()}
    fresh={'control_sources':{}}
    for script in ('control_case.py','control_driver.py','prepare_controls.py'):
        path=tmp_path/script;path.write_text('trusted '+script)
        fresh['control_sources'][script]=dict(path=str(path),sha256=r.digest(path))
        if script!='prepare_controls.py':runtime[script]=path.read_bytes()
    runtime_root=stage_root/'runtime-bundle';runtime_root.mkdir(parents=True)
    for name,data in runtime.items():(runtime_root/name).write_bytes(data)
    expected={name:r.digest(runtime_root/name) for name in runtime}
    inputs={}
    for slot,folder in (('capture','captures'),('private','private')):
        inventory=snapshot(base/folder);inputs[slot]={name:row['sha256'] for name,row in inventory.items()}
        sha=inventory_hash(inventory)
        write(stage_root/f'backend/stage-{slot}-transport.json',dict(status='staged',inventory_sha256=sha,transport=dict(inventory_sha256=sha)))
    public=write(stage_root/'backend/public-bundle.json',dict(status='public_ready',guest_root_readonly=True,sha256=interface))
    metadata=dict(predeclared_thresholds=dict(partial_gauge_abs_geometry_delta_max=.02,partial_gauge_abs_depth_consistency_delta_max=.02,
        equivalent_geometry_min=.99,equivalent_depth_consistency_min=.99,equivalent_summary_min=95,oracle_summary_min=99,
        monotonic_offset_geometry='strictly decreasing',bad_geometry_max=.5,wrong_color_max=.5),control_order=['oracle'],
        stress=dict(vertices=500000,triangles=1000000,decoded_texture_pixels=32000000))
    provenance=dict(source_sha256=sources,actual_staged_source_sha256=sources,runtime_expected_sha256=expected,input_sha256=inputs)
    stage={**provenance,'runtime_actual_sha256':expected}
    for key,value in (('stage_report',stage),('cleanup',[]),('fixture_metadata',metadata),('provenance',provenance)):
        path=write(base/(key+'.json'),value);fresh[key]=str(path);fresh[key+'_sha256']=r.digest(path)
    return case,fresh,dict(source_sha256=sources),stage,frozen,runtime_root,capture,public


@pytest.mark.parametrize('mutation',('staged_evaluator','control_fixture','trusted_driver','public_sdk','input_transport'))
def test_scientific_stage_cannot_inherit_different_code_or_fixtures(scientific_provenance,mutation):
    case,fresh,aggregate,stage,frozen,runtime,capture,public=scientific_provenance
    assert r._scientific_provenance(case,fresh,aggregate,stage,frozen)
    if mutation=='staged_evaluator':(runtime/'evaluation.py').write_text('different scorer')
    elif mutation=='control_fixture':capture.write_text('{"different":"scene"}')
    elif mutation=='trusted_driver':Path(fresh['control_sources']['control_driver.py']['path']).write_text('different driver')
    elif mutation=='public_sdk':write(public,dict(status='public_ready',guest_root_readonly=True,sha256={'interface/scene_sdk.py':'different'}))
    else:
        path=runtime.parent/'backend/stage-capture-transport.json';value=r._load(path);value['inventory_sha256']='other-fixture';write(path,value)
    assert not r._scientific_provenance(case,fresh,aggregate,stage,frozen)


def test_actual_public_stage_inventory_binds_images_and_disallows_extra_sources(tmp_path,monkeypatch):
    monkeypatch.setattr(r,'runtime_manifest',lambda:{'public_interface':{'interface/sdk.py':'unused'}})
    names={'interface/sdk.py','TASK.md','budget.json','observations/manifest.json'} | {'observations/'+name+'.png' for name in r.INPUT_IDS}
    hashes={}
    for name in names:
        path=tmp_path/'public'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('immutable '+name);hashes[name]=r.digest(path)
    write(tmp_path/'build/backend/public-bundle.json',dict(status='public_ready',guest_root_readonly=True,sha256=hashes))
    assert r._public_stage_binding(tmp_path,('build',))
    (tmp_path/'public/budget.json').write_text('trusted deadline publication')
    assert r._public_stage_binding(tmp_path,('build',))
    (tmp_path/'public/observations/image_00.png').write_text('different evidence')
    assert not r._public_stage_binding(tmp_path,('build',))
    (tmp_path/'public/observations/image_00.png').write_text('immutable observations/image_00.png')
    (tmp_path/'public/injected.py').write_text('unmeasured source')
    assert not r._public_stage_binding(tmp_path,('build',))


def test_case_coverage_requires_visible_object_extent_not_just_pixel_count(tmp_path):
    import numpy as np
    reference=tmp_path/'private/reference';reference.mkdir(parents=True)
    labels=np.zeros((512,512),dtype='<u2')
    for i in range(5):labels[10:42,10+50*i:42+50*i]=i+2
    for name in r.INPUT_IDS+r.HIDDEN_IDS:(reference/(name+'.labels.u16')).write_bytes(labels.tobytes())
    for name in r.HIDDEN_IDS:(reference/(name+'.supported.u8')).write_bytes(np.ones((512,512),dtype='u1').tobytes())
    assert r._case_coverage(tmp_path)
    labels[labels==2]=0;labels[10:42,10]=2  # 32 pixels but only one pixel wide.
    for name in r.INPUT_IDS:(reference/(name+'.labels.u16')).write_bytes(labels.tobytes())
    assert not r._case_coverage(tmp_path)


def test_capture_parity_allows_float32_camera_roundtrip_but_rejects_larger_drift():
    camera=dict(world_from_camera=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]],
        fx=539.245551,fy=539.245551,cx=256.,cy=256.,skew=0.,distortion=[0.]*5)
    scene=dict(meshes=[],materials=[],lights=[],environment=dict(color=[.5,.5,.5],strength=1.),
               cameras=[dict(id=name,**copy.deepcopy(camera)) for name in r.INPUT_IDS])
    prepared=copy.deepcopy(scene);prepared['cameras'][0]['fx']=539.245544
    assert r._capture_semantics(scene,prepared)
    prepared['cameras'][0]['fx']=scene['cameras'][0]['fx']+.001
    assert not r._capture_semantics(scene,prepared)
    prepared=copy.deepcopy(scene);prepared['cameras'][0]['world_from_camera'][0][3]=2e-6
    assert not r._capture_semantics(scene,prepared)
    prepared=copy.deepcopy(scene);prepared['cameras'][0]['distortion'][0]=2e-6
    assert not r._capture_semantics(scene,prepared)


@pytest.mark.parametrize('change',('order_only','changed_hash','extra_key','missing_key'))
def test_scientific_dependency_manifest_checks_contents_independently_of_json_order(scientific_provenance,change):
    case,fresh,aggregate,stage,frozen,runtime,_,_=scientific_provenance
    path=runtime/'control_source_manifest.json'
    original=path.read_bytes();sources=r._load(path)
    reordered=dict(reversed(list(sources.items())))
    if change=='changed_hash':reordered[next(iter(reordered))]='unmeasured dependency'
    elif change=='extra_key':reordered['unmeasured.py']='extra dependency'
    elif change=='missing_key':reordered.pop(next(iter(reordered)))
    path.write_text(json.dumps(reordered,indent=2))
    assert path.read_bytes()!=original
    # Model an honestly recorded transfer of these serialized bytes. Source
    # identity still has to match the independently bound frozen dependencies.
    sha=r.digest(path)
    stage['runtime_expected_sha256'][path.name]=sha
    stage['runtime_actual_sha256'][path.name]=sha
    provenance=r._load(fresh['provenance']);provenance['runtime_expected_sha256'][path.name]=sha
    write(Path(fresh['provenance']),provenance);fresh['provenance_sha256']=r.digest(fresh['provenance'])
    write(Path(fresh['stage_report']),stage);fresh['stage_report_sha256']=r.digest(fresh['stage_report'])
    assert r._scientific_provenance(case,fresh,aggregate,stage,frozen) is (change=='order_only')


def test_generic_case_status_is_bound_without_relaxing_sdk_hashes(tmp_path, monkeypatch):
    import hashlib
    from caesrbench.tasks.d1_1_primitive_scene import public_package
    case=tmp_path/'case';folder=case/'public/interface';folder.mkdir(parents=True)
    observations=case/'public/observations';observations.mkdir()
    for key in r.INPUT_IDS:(observations/(key+'.png')).write_bytes(b'fixture image')
    generic=b'Exact generic status';operational=b'Exact operational status'
    expected={'interface/STATUS.md':hashlib.sha256(operational).hexdigest(),'interface/scene_sdk.py':'bound-sdk-hash'}
    monkeypatch.setattr(public_package,'package',lambda images:{'interface/STATUS.md':generic})
    (folder/'STATUS.md').write_bytes(generic)
    measured=r._case_interface_manifest(case,expected)
    assert measured['interface/STATUS.md']==hashlib.sha256(generic).hexdigest()
    assert measured['interface/scene_sdk.py']=='bound-sdk-hash'
    assert expected['interface/STATUS.md']==hashlib.sha256(operational).hexdigest()
    (folder/'STATUS.md').write_bytes(operational)
    assert r._case_interface_manifest(case,expected)==expected
    (folder/'STATUS.md').write_bytes(b'Unreviewed status text')
    with pytest.raises(ValueError,match='Unrecognized'):r._case_interface_manifest(case,expected)
