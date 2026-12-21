"""Supported real-observation dispatch; immutable legacy case scores stay separate."""
import hashlib
import json
from pathlib import Path
from caesrbench.domains.reconstruction_capture import materialize_reconstruction, validate_policy as validate_assets_policy
from .evaluation import InvalidCaseError, InvalidSubmissionError, unavailable
from .supported_policy import VERSION, NOMINAL_VERSION, IMAGE_VERSION, HYBRID_VERSION, TRAFFIC_VERSION, TRAFFIC_FIVE_VERSION, TRAFFIC_SCENE_VERSION, TRAFFIC_SCENE_CONTRAST_VERSION, TRAFFIC_SCENE_VERSIONS, TRAFFIC_VERSIONS, validate_policy, aggregate_components
from .supported_images import load_supported_images
from .supported_motion import evaluate_image_motion, policy_digest, validate_image_motion_reference
from .supported_visual import evaluate_visual, evaluate_interactions


def checked_file(root, record):
    root=Path(root).resolve();relative=Path(record['path'])
    path=(root/relative).resolve()
    if relative.is_absolute() or not path.is_relative_to(root) or not path.is_file():
        raise InvalidCaseError('Missing or escaped supported reference file')
    if hashlib.sha256(path.read_bytes()).hexdigest()!=record['sha256']:
        raise InvalidCaseError('Supported reference checksum mismatch')
    return path


def evaluate_supported(submission, case_dir):
    root=Path(case_dir);read=lambda p:json.loads(p.read_text())
    contract=read(root/'public/scene_contract.json');templates=read(root/'public/assets.json')
    scoring=read(root/'private/scoring.json');public=read(root/'public/scoring_policy.json')
    from .supported_policy import CURRENT_VERSIONS
    if scoring.get('version') != CURRENT_VERSIONS.get(contract.get('task_id')):
        raise InvalidCaseError('Only the current task-specific reconstruction metric is supported')
    validate_policy(scoring,public,contract)
    for key, versions in (('arctic_hybrid',(HYBRID_VERSION,)),('nominal_boxes',TRAFFIC_VERSIONS),('context_rgb',TRAFFIC_VERSIONS)):
        if scoring.get(key) and scoring['version'] not in versions:
            raise InvalidCaseError('Reference '+key+' requires its approved reconstruction metric version')
    required = ('arctic_hybrid',) if scoring['version'] == HYBRID_VERSION else (('nominal_lidar','nominal_boxes','context_rgb') if scoring['version'] in TRAFFIC_VERSIONS else ())
    if scoring['version'] in TRAFFIC_SCENE_VERSIONS:
        required = ('nominal_lidar', 'nominal_boxes', 'scene_appearance')
        if scoring.get('context_rgb'):
            raise InvalidCaseError('Observable-scene appearance replaces the fixed ground-cell RGB path')
    elif scoring.get('scene_appearance'):
        raise InvalidCaseError('Scene appearance requires the observable-scene metric version')
    if any(not scoring.get(key) for key in required):
        raise InvalidCaseError('Missing required reference package for approved reconstruction scope')
    validate_assets_policy(contract,templates)
    manifest_path=checked_file(root/'private',scoring['images'])
    manifest=load_supported_images(manifest_path,case_dir=root)
    motion_policy=scoring['image_motion_policy']
    if (motion_policy['target_weights']!=scoring['target_weights'] or
        motion_policy['position_scale']!=scoring['scales']['landmark_px'] or
        motion_policy['velocity_scale']!=scoring['scales']['landmark_velocity_px_s'] or
        policy_digest(motion_policy)!=scoring['image_motion_policy_sha256']):
        raise InvalidCaseError('Supported motion policy differs from disclosed scales/weights')
    # Validate references before touching a submission, including empty-reference cases.
    from .supported_motion import _policy
    _policy(motion_policy,scoring['image_motion_policy_sha256'],scoring['images']['sha256'],image=True)
    validate_image_motion_reference(manifest,motion_policy,scoring['image_motion_policy_sha256'],scoring['images']['sha256'])
    geometry_support=None
    nominal_lidar=None
    hybrid_path=None
    box_reference=None
    context_reference=None
    scene_reference=None
    if scoring.get('scene_appearance'):
        from .traffic_scene_appearance import validate_reference, CONTRAST_VERSION
        scene_path=checked_file(root/'private',scoring['scene_appearance'])
        scene_reference=read(scene_path)
        if (scoring['version'] == TRAFFIC_SCENE_CONTRAST_VERSION) != (scene_reference['version'] == CONTRAST_VERSION):
            raise InvalidCaseError('Lane contrast reference and metric versions differ')
        try:
            validate_reference(scene_reference,scene_path.parent,contract=contract,
                               observations=read(root/'public/observations.json'))
        except (ValueError,KeyError,TypeError) as error:
            raise InvalidCaseError('Invalid observable-scene appearance reference: '+str(error)) from error
    if scoring['version'] == NOMINAL_VERSION and scoring.get('observed_geometry'):
        raise InvalidCaseError('Nominal v3 does not admit the legacy first-return reference path')
    if scoring.get('nominal_markers'):
        if scoring['version'] != NOMINAL_VERSION or contract['task_id'] != 'D2.3':
            raise InvalidCaseError('Nominal markers require D2.3 v3')
        from .supported_markers import validate_nominal_marker_reference, digest
        marker_path=checked_file(root/'private',scoring['nominal_markers'])
        marker_reference=read(marker_path)
        try:
            validate_nominal_marker_reference(marker_reference,evidence_root=marker_path.parent,
                case_sha256=hashlib.sha256((root/'public/scene_contract.json').read_bytes()).hexdigest(),
                reference_sha256=digest(marker_reference))
        except (ValueError,KeyError,TypeError) as error:
            raise InvalidCaseError('Invalid nominal marker reference: '+str(error)) from error
        marker_public=checked_file(marker_path.parent,marker_reference['public_observations'])
        if read(marker_public) != read(root/'public/observations.json'):
            raise InvalidCaseError('Nominal marker public timestamp evidence differs from task')
        if {m['target_id'] for m in marker_reference['markers'].values()} != set(scoring['target_weights']):
            raise InvalidCaseError('Nominal marker target inventory differs from task')
    if scoring.get('nominal_lidar'):
        if scoring['version'] not in (NOMINAL_VERSION,*TRAFFIC_VERSIONS) or contract['task_id'] != 'D2.5' or scoring.get('observed_geometry'):
            raise InvalidCaseError('Nominal LiDAR requires D2.5 v3 and cannot mix first-return semantics')
        from .supported_nominal_lidar import validate_nominal_lidar_reference
        nominal_path=checked_file(root/'private',scoring['nominal_lidar'])
        nominal_lidar=read(nominal_path)
        try:
            validate_nominal_lidar_reference(nominal_lidar,nominal_path.parent,
                                            case_sha256=scoring['source_case_sha256'])
        except (ValueError,KeyError,TypeError) as error:
            raise InvalidCaseError('Invalid nominal LiDAR reference: '+str(error)) from error
        if (nominal_lidar['target_weights'] != scoring['target_weights'] or
                nominal_lidar['interval'] != contract['interval']):
            raise InvalidCaseError('Nominal LiDAR target weights/interval differ from task')
    if scoring.get('arctic_hybrid'):
        from .supported_arctic_hybrid import validate_arctic_hybrid_reference
        hybrid_path=checked_file(root/'private',scoring['arctic_hybrid'])
        try:
            validate_arctic_hybrid_reference(hybrid_path.parent,case_dir=root,
                reference_sha256=scoring['arctic_hybrid']['sha256'])
        except (ValueError,KeyError,TypeError) as error:
            raise InvalidCaseError('Invalid hybrid reference: '+str(error)) from error
    if scoring.get('nominal_boxes'):
        from .supported_nominal_boxes import validate_nominal_box_reference
        box_path=checked_file(root/'private',scoring['nominal_boxes'])
        box_reference=read(box_path)
        try:
            validate_nominal_box_reference(box_reference,box_path.parent,case_sha256=scoring['source_case_sha256'])
        except (ValueError,KeyError,TypeError) as error:
            raise InvalidCaseError('Invalid nominal box reference: '+str(error)) from error
        if box_reference['target_weights'] != scoring['target_weights'] or box_reference['interval'] != contract['interval']:
            raise InvalidCaseError('Nominal box target weights/interval differ from task')
        if box_reference['provenance']['lidar_reference']['sha256'] != scoring['nominal_lidar']['sha256']:
            raise InvalidCaseError('Nominal boxes and geometry must bind the same retained LiDAR inventory')
        if read(root/'public'/scoring['box_policy']['adapter_file']) != box_reference['adapter']:
            raise InvalidCaseError('Public nominal box adapter disclosure differs from reference')
    if scoring.get('context_rgb'):
        from .supported_context_rgb import validate_context_rgb_reference
        context_path=checked_file(root/'private',scoring['context_rgb'])
        context_reference=read(context_path)
        expected_context_version = 'd2-reviewed-context-rgb-v2' if scoring['version'] == TRAFFIC_FIVE_VERSION else 'd2-reviewed-context-rgb-v1'
        if context_reference.get('version') != expected_context_version:
            raise InvalidCaseError('Context reference inventory version differs from metric policy')
        if context_reference['source_nominal']['sha256'] != scoring['nominal_lidar']['sha256']:
            raise InvalidCaseError('Context and geometry must bind the same retained LiDAR inventory')
        observations_path=checked_file(context_path.parent,context_reference['public_observations'])
        if read(observations_path) != read(root/'public/observations.json'):
            raise InvalidCaseError('Context public/heldout split differs from task')
        bounds=contract['reconstruction']['context_bounds']
        if context_reference['context_bounds'] != [[lo,hi] for lo,hi in zip(bounds['min'],bounds['max'])]:
            raise InvalidCaseError('Context reference bounds differ from task')
        try:
            validate_context_rgb_reference(context_reference,context_path.parent,case_sha256=scoring['source_case_sha256'])
        except (ValueError,KeyError,TypeError) as error:
            raise InvalidCaseError('Invalid bounded context reference: '+str(error)) from error
    if scoring.get('observed_geometry'):
        from .supported_geometry import validate_support
        geometry_path=checked_file(root/'private',scoring['observed_geometry'])
        geometry_support=read(geometry_path)
        validate_support(geometry_support,geometry_path.parent,case_sha256=scoring['source_case_sha256'])
        if ({tid:record['weight'] for tid,record in geometry_support['targets'].items()} != scoring['target_weights']
                or geometry_support['interval'] != contract['interval']):
            raise InvalidCaseError('Observed geometry target weights/interval differ from the task; context must be separate')
    try:
        assets,capture,scene_contract=materialize_reconstruction(submission,contract,templates)
    except (ValueError,KeyError,TypeError,IndexError,OverflowError) as error:
        raise InvalidSubmissionError('Invalid reconstruction submission: '+str(error)) from error
    if hybrid_path is not None:
        from .supported_arctic_hybrid import evaluate_arctic_hybrid_motion
        motions=evaluate_arctic_hybrid_motion(capture,assets,manifest_path,case_dir=root,
            image_policy=motion_policy,image_policy_sha256=scoring['image_motion_policy_sha256'],
            reference_root=hybrid_path.parent,reference_sha256=scoring['arctic_hybrid']['sha256'])
    elif box_reference is not None:
        from .supported_nominal_boxes import evaluate_nominal_boxes
        motions=evaluate_nominal_boxes(capture,assets,box_reference,evidence_root=box_path.parent,
            case_sha256=scoring['source_case_sha256'],velocity_scale_m_s=scoring['scales']['joint_velocity_m_s'])
    else:
        motions=evaluate_image_motion(capture,assets,manifest_path,case_dir=root,policy=motion_policy,
                                      policy_sha256=scoring['image_motion_policy_sha256'],
                                      landmark_bindings=scene_contract.get('landmark_bindings'))
    if scene_reference is not None:
        interaction=evaluate_interactions(capture,assets,scene_contract,manifest,manifest_path.parent)
    else:
        appearance,interaction,context=evaluate_visual(capture,assets,scene_contract,manifest,
                                                       manifest_path.parent,scoring)
    geometry=unavailable('No admitted independent surface/ray observations with identity, timing and uncertainty')
    if geometry_support is not None:
        from .supported_geometry import evaluate_supported_geometry
        geometry=evaluate_supported_geometry(capture,assets,geometry_support,evidence_root=geometry_path.parent,
            case_sha256=scoring['source_case_sha256'],scale_m=scoring['scales']['geometry_m'],context_scene=scene_contract.get('context'))
    nominal_diagnostics=None
    if nominal_lidar is not None:
        from .supported_nominal_lidar import evaluate_nominal_lidar_geometry
        nominal_diagnostics=evaluate_nominal_lidar_geometry(capture,assets,nominal_lidar,
            evidence_root=nominal_path.parent,case_sha256=scoring['source_case_sha256'],
            scale_m=scoring['scales']['geometry_m'],context_scene=scene_contract.get('context'))
        geometry=nominal_diagnostics['geometry']
    if context_reference is not None:
        from .supported_context_rgb import evaluate_context_rgb
        rgb_context=evaluate_context_rgb(capture,assets,scene_contract,context_reference,
            evidence_root=context_path.parent,case_sha256=scoring['source_case_sha256'],scoring=scoring)
        static_context=dict(nominal_diagnostics['context_geometry'])
        static_context['diagnostic_only']=False
        total,missing=aggregate_components(dict(nominal_static_geometry=static_context,reviewed_bounded_context_rgb=rgb_context),
                                          scoring['context_policy']['weights'])
        context=dict(available=not missing,score=None if total is None else total/100,
            components=dict(nominal_static_geometry=static_context,reviewed_bounded_context_rgb=rgb_context),
            weights=scoring['context_policy']['weights'],missing_components=missing,
            claim='nominal static point agreement and reviewed in-bounds photographed appearance')
    if scene_reference is not None:
        from .traffic_scene_appearance import evaluate_appearance
        appearance=evaluate_appearance(capture,assets,scene_contract,scene_reference,
            root=scene_path.parent,observations=read(root/'public/observations.json'),scoring=scoring,
            reference_contract=contract)
        context=dict(nominal_diagnostics['context_geometry'])
        context['diagnostic_only']=False
    components=dict(geometry=geometry,motion=motions['motion'],temporal=motions['temporal'],
                    appearance=appearance,interaction=interaction,context=context)
    if scoring['version'] in (IMAGE_VERSION,HYBRID_VERSION):
        shape=appearance.pop('projected_shape_component')
        components=dict(projected_shape=shape,motion=motions['motion'],temporal=motions['temporal'],
                        appearance=appearance,interaction=interaction)
    overall,missing=aggregate_components(components,scoring['weights'])
    reasons=list(scoring.get('qualification',{}).get('reasons',[]))+['Missing reference support: '+name for name in missing]
    # This version requires a separate exact-case calibration/recovery admission;
    # copying a previous synthetic qualification flag cannot qualify real data.
    reasons.append('Supported-observation release admission has not been sealed')
    report = dict(version=scoring['version'],metric_version=scoring['version'],task_id=contract['task_id'],overall_score=overall,
        components=components,weights=scoring['weights'],scales=scoring['scales'],qualified=False,
        qualification='unqualified',qualification_reasons=reasons,official_run_qualified=False,
        score_status='engineering' if overall is not None else 'unavailable',missing_components=missing,
        representation_revision=contract.get('representation_revision'),
        landmark_policy=contract['reconstruction'].get('landmark_policy'),
        measurement_scope={
            'D2.3': 'Reviewed hand-image landmarks and silhouettes; nominal object fiducials; local RGB and ordinal occlusion. No complete physical surface or contact truth.',
            'D2.4': 'Reviewed wrist-image positions/secants, silhouettes, local RGB and ordinal occlusion. Not full-body 3D motion, hidden-surface or contact accuracy.',
            'D2.5': 'Associated nominal LiDAR point-to-surface agreement, native vehicle boxes and reviewed photographic regions. No free-space or complete hidden-surface certification.',
        }.get(contract['task_id']),
        reference_coverage=manifest['coverage'],motion_observations=motions,
        surface_claim=scoring['surface_claim'],alignment='none',case_version=scoring['version'],
        nominal_measurement_diagnostics=nominal_diagnostics)

    from caesrbench.tasks.c1_scoring_adapters import apply_d2
    return apply_d2(report,root)
