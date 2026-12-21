"""Private D1.4 body diagnostics, subordinate to frozen union alignment."""
import numpy as np
from scipy.spatial import cKDTree
from caesrbench.domains.human_capture import validate_human
from caesrbench.tasks.d1_common.geometry import arrays, sample, Surface
from .body import regenerate_bodies, evaluate_bodies


def body_diagnostics(capture, reference, metadata, alignment, model_dir, *,
                     accepted_body_sha256=None, require_binding=False):
    try:
        artifact=validate_human(capture,expected_sha256=accepted_body_sha256,
                                require_binding=require_binding)
    except (ValueError,TypeError,KeyError,OverflowError) as error:
        return dict(artifact_success=0,status='invalid_body_artifact',error=str(error),
                    aggregate_body_score=None,union_geometry_retained=True)
    if model_dir is None:
        raise ValueError('D1.4 requires generic SMPL-X model directory for regeneration')
    # Missing/corrupt generic model files are infrastructure errors, never score 0.
    from caesrbench.domains.smplx_numpy import _load_model
    from pathlib import Path
    for model in sorted({r['model_id'] for r in artifact['bodies']}):
        _load_model(Path(model_dir)/('SMPLX_'+model.upper()+'.npz'),model)
    try:
        generated=regenerate_bodies(artifact,model_dir)
    except (ValueError,FloatingPointError,OverflowError) as error:
        return dict(artifact_success=0,status='invalid_generated_body',error=str(error),
                    aggregate_body_score=None,union_geometry_retained=True)
    # Broken private normalization/joints are infrastructure failures, not invalid bodies.
    normalization_scale=float(metadata['normalization_scale'])
    if not np.isfinite(normalization_scale) or normalization_scale <= 0:
        raise ValueError('Invalid private canonical height')
    policy = metadata.get('body_reference_policy')
    if policy is not None and policy.get('version') != 'd1.4-smplx-surface-reference-v2':
        raise ValueError('Unknown private body reference policy')
    same_model = policy is not None
    reference_key = 'smplx_reference_joints' if same_model else 'smpl_joints'
    joints=np.asarray(reference[reference_key])
    if joints.ndim!=3 or joints.shape[1:]!=(24,3) or not len(joints) or not np.isfinite(joints).all():
        raise ValueError('Invalid private fitted body reference joints')
    original_joints = np.asarray(reference['smpl_joints'])
    if original_joints.shape != joints.shape or not np.isfinite(original_joints).all():
        raise ValueError('Invalid original cross-model diagnostic reference')
    try:
        with np.errstate(over='raise',invalid='raise'):
            # Body-joint correspondence is not yet scientifically qualified; source flag
            # alone cannot turn an engineering diagnostic into a calibrated dimension.
            result=evaluate_bodies(generated,joints,alignment,mapping_qualified=False,
                normalization_scale=normalization_scale)
            if same_model:
                result.update(body_score_version='d1.4-smplx-surface-reference-v2',
                    body_score_interpretation='same-model posed-surface reference-fit agreement; not anatomical truth',
                    status='same_model_reference_fit',
                    reference_policy=metadata['body_reference_policy'],
                    original_smpl_diagnostics=evaluate_bodies(generated,reference['smpl_joints'],alignment,
                        mapping_qualified=False,normalization_scale=normalization_scale))
            consistency=[]
            per_person=[]
            matches={m['person_id']:m['reference_index'] for m in result['matches']}
            for row in generated:
                meshes=[m for m,p in zip(capture['meshes'],capture['human']['mesh_person_ids']) if p==row['person_id']]
                vertices,faces=arrays({'meshes':meshes})
                points=sample(vertices,faces,512,seed=1901)
                # Clothing offsets are descriptive, not ground-truth skin penalties.
                cloth_to_body=cKDTree(row['vertices']).query(points,workers=1)[0]*alignment['scale']
                body_to_cloth=Surface(vertices,faces).distance(row['vertices'][::16])*alignment['scale']
                if row['person_id'] in matches and 'face_person_ids' in reference:
                    reference_id=matches[row['person_id']]
                    reference_triangles=reference['triangles'][reference['face_person_ids']==reference_id]
                    target=reference['points'][reference['labels']==reference_id][::max(1,int((reference['labels']==reference_id).sum())//512)]
                    rotation=np.asarray(alignment['rotation']);translation=np.asarray(alignment['translation']);scale=alignment['scale']
                    precision=Surface(reference['vertices'],reference_triangles).distance(scale*(points@rotation.T)+translation)
                    recall=Surface(vertices,faces).distance(((target-translation)@rotation)/scale)*scale
                    bands=[]
                    for band in metadata['distance_bands']:
                        p=float(np.exp(-precision/band).mean());r=float(np.exp(-recall/band).mean())
                        bands.append(dict(band=band,soft_precision=p,soft_recall=r,soft_f=2*p*r/(p+r) if p+r else 0.))
                    per_person.append(dict(person_id=row['person_id'],reference_index=reference_id,bands=bands,qualification='unqualified_source_instance_labels'))
                consistency.append(dict(person_id=row['person_id'],
                    cloth_to_body_vertex_distance_mean=float(cloth_to_body.mean()),
                    body_to_cloth_surface_distance_mean=float(body_to_cloth.mean()),
                    qualification='unmasked_distance_diagnostic_not_clothing_error'))
            result.update(artifact_success=1,scene_body_consistency=consistency,per_person_surface=per_person,
                          exposed_skin_agreement=None,
                          accepted_body_binding_verified=bool(require_binding),
                          model_release=artifact['model_release'],union_geometry_retained=True)
            return result
    except (ValueError,TypeError,FloatingPointError,OverflowError) as error:
        return dict(artifact_success=0,status='invalid_body_measurement',error=str(error),
                    aggregate_body_score=None,union_geometry_retained=True)
