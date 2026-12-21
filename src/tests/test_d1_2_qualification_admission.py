"""Scientific admission rejects numerical regressions after scoring migration."""
import copy
import pytest
from caesrbench.tasks.d1_2_complex_object.qualification_admission import FULL_CONTROLS, PROBES, thresholds, verify
from caesrbench.tasks.d1_2_complex_object.scoring import summarize, VERSION
from caesrbench.tasks.d1_common.metrics import VERSION as SHARED


def measurements():
    reports={}
    geometry={name:.95 for name in FULL_CONTROLS}
    geometry.update(exact=1.,retessellated=.999,global_similarity=.999)
    geometry.update({'coarse_0.005':.9,'coarse_0.015':.8,'coarse_0.04':.7})
    for name,g in geometry.items():
        rows=[dict(id=f'h{i}',samples=128,silhouette={'iou':1.},reconstruction=dict(status='available',version=VERSION,
          foreground_pixels=100,foreground_rgb_mae=0.,depth_consistency=1.,
          appearance=dict(profile=SHARED,ssim=1.,lpips={'value':0.},rgb_mae=0.))) for i in range(6)]
        report=dict(task_id='D1.2',status='evaluated_engineering',geometry_diagnostic=g,appearance={'views':rows},observed_region={'version':'d1.2-input-ray-region-v1'})
        reports[name]=summarize(report,[f'h{i}' for i in range(6)])
    probes={name:{'geometry':1.} for name in PROBES}
    probes['table_only_2000']['geometry']=.4;probes['table_transformed_2000']['geometry']=.4
    probes['handwheel_only_2000']['geometry']=.1;probes['oversized_plane_2000']['geometry']=.1
    known={'table_only':{'known_pose_geometry':.4}}
    imperfect={name:{'difference':0.} for name in ('coarse_0.015','extra_geometry')}
    convergence=copy.deepcopy(reports['exact']['appearance'])
    for row in convergence['views']:row['samples']=512
    return reports,probes,known,imperfect,convergence


def test_fresh_controls_check_components_and_convergence():
    data=measurements()
    assert all(thresholds(*data).values())
    data[-1]['views'][0]['reconstruction']['appearance']['lpips']['value']=2.
    assert not thresholds(*data)['shared_appearance_convergence_within_half_point']


@pytest.mark.parametrize('failure',['camera','shortcut','sampling','frame','coarsening'])
def test_material_geometry_regressions_fail_scientific_admission(failure):
    reports,probes,known,imperfect,convergence=measurements()
    if failure=='camera':probes['wrong_cameras_2000']['geometry']=.9
    if failure=='shortcut':probes['oversized_plane_2000']['geometry']=.8
    if failure=='sampling':probes['exact_512']['geometry']=.95
    if failure=='frame':imperfect['extra_geometry']['difference']=.1
    if failure=='coarsening':reports['coarse_0.04']['primary_score']=99.99
    assert not all(thresholds(reports,probes,known,imperfect,convergence).values())


def test_low_sample_convergence_cannot_be_relabelled():
    data=measurements();data[-1]['views'][0]['samples']=128
    with pytest.raises(ValueError,match='512'):thresholds(*data)


def test_legacy_reuse_receipt_cannot_qualify_current_formula(tmp_path):
    assert not verify(tmp_path,{'controls_root':str(tmp_path),'version':'reuse_justified'}, {},tmp_path)


def private_fixture(tmp_path):
    from caesrbench.tasks.d1_2_complex_object import readiness
    metadata={'cameras':{'inputs':[{'geometry_auxiliary':'private/rays/i.npz'}],
        'hidden':[{'image':'private/hidden/h.png','auxiliary':'private/rays/h.npz',
                   'mask':'private/masks/h.png'}]}}
    names=['reference.json','reference.npz','rays/i.npz','rays/h.npz','hidden/h.png','masks/h.png']
    manifest={}
    for name in names:
        p=tmp_path/'private'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(name.encode())
        manifest['private/'+name]=readiness.digest(p)
    return metadata,manifest,{n.removeprefix('private/'):v for n,v in manifest.items()}


@pytest.mark.parametrize('missing',['reference.json','reference.npz','rays/i.npz','rays/h.npz','hidden/h.png','masks/h.png'])
def test_missing_required_private_input_cannot_hide_in_agreeing_claimed_inventories(tmp_path,missing):
    from caesrbench.tasks.d1_2_complex_object.qualification_admission import private_binding
    metadata,manifest,claimed=private_fixture(tmp_path)
    assert private_binding(tmp_path,metadata,manifest,claimed,claimed)
    (tmp_path/'private'/missing).unlink();claimed.pop(missing)
    # Both self-declared inventories agree and accurately describe retained files,
    # but the original camera/reference contract still requires the omitted input.
    assert not private_binding(tmp_path,metadata,manifest,claimed,dict(claimed))


def test_private_inputs_reject_wrong_bytes_extra_files_and_escape(tmp_path):
    from caesrbench.tasks.d1_2_complex_object.qualification_admission import private_binding,private_inputs
    metadata,manifest,claimed=private_fixture(tmp_path)
    (tmp_path/'private/reference.npz').write_bytes(b'other reference')
    assert not private_binding(tmp_path,metadata,manifest,claimed,claimed)
    (tmp_path/'private/reference.npz').write_bytes(b'reference.npz')
    (tmp_path/'private/extra.npz').write_bytes(b'extra')
    assert not private_binding(tmp_path,metadata,manifest,claimed,claimed)
    metadata['cameras']['inputs'][0]['geometry_auxiliary']='private/../unbound.npz'
    with pytest.raises(ValueError,match='within private'):private_inputs(metadata,manifest)


@pytest.mark.parametrize('slot',['runtime','capture','private'])
@pytest.mark.parametrize('damage',['top_hash','nested_hash','destination','status','missing_receipt','changed_payload'])
def test_staging_must_match_actual_transport_receipts(tmp_path,slot,damage):
    import json
    from caesrbench.runtime.artifact_transport import snapshot
    from caesrbench.runtime.compressed_artifact import inventory_hash
    from caesrbench.tasks.d1_2_complex_object.qualification_admission import staging_transport
    folders={'runtime':'stage/runtime-bundle','capture':'captures','private':'private'}
    backend=tmp_path/'stage/backend';backend.mkdir(parents=True)
    for name,folder in folders.items():
        directory=tmp_path/folder;directory.mkdir(parents=True,exist_ok=True)
        (directory/'payload').write_bytes(name.encode())
        value=inventory_hash(snapshot(directory))
        (backend/f'stage-{name}-transport.json').write_text(json.dumps(dict(status='staged',
            guest_path='/stage/'+name,inventory_sha256=value,transport={'inventory_sha256':value})))
    assert staging_transport(tmp_path)
    path=backend/f'stage-{slot}-transport.json';r=json.loads(path.read_text())
    if damage=='missing_receipt':
        path.unlink()
        with pytest.raises(ValueError,match='Missing bound'):staging_transport(tmp_path)
        return
    if damage=='changed_payload':(tmp_path/folders[slot]/'payload').write_bytes(b'changed after upload')
    elif damage=='top_hash':r['inventory_sha256']='wrong'
    elif damage=='nested_hash':r['transport']['inventory_sha256']='wrong'
    elif damage=='destination':r['guest_path']='/stage/other'
    else:r['status']='pending'
    path.write_text(json.dumps(r))
    assert not staging_transport(tmp_path)


@pytest.mark.parametrize('field',['device','case_manifest','runtime_manifest','frozen_code_manifest_sha256','weights_sha256','source_sha256'])
@pytest.mark.parametrize('damage',['missing','changed'])
def test_cpu_parity_cannot_reuse_unbound_or_stale_measurements(field,damage):
    from caesrbench.tasks.d1_2_complex_object.qualification_admission import cpu_binding
    expected=dict(manifest={'private/reference.npz':'reference'},runtime={'judge':{'scoring.py':'scorer'}},
                  frozen_sha256='frozen',weights_sha256='weights',source_sha256='driver')
    measured=dict(device='CPU',case_manifest=expected['manifest'],runtime_manifest=expected['runtime'],
                  frozen_code_manifest_sha256='frozen',weights_sha256='weights',source_sha256='driver')
    assert cpu_binding(measured,**expected)
    if damage=='missing':measured.pop(field)
    else:measured[field]='stale'
    assert not cpu_binding(measured,**expected)
