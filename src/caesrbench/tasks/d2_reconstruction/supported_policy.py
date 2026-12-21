"""Disclosed policy for supported observations, independent of legacy full surfaces."""
from copy import deepcopy
import math

VERSION = 'd2-supported-observations-v1'
PIXEL_VERSION = 'd2-supported-observations-v2'
NOMINAL_VERSION = 'd2-supported-observations-v3'
IMAGE_VERSION = 'd2-image-supported-reconstruction-v1'
HYBRID_VERSION = 'd2-arctic-hybrid-reconstruction-v1'
TRAFFIC_VERSION = 'd2-traffic-nominal-reconstruction-v1'
TRAFFIC_FIVE_VERSION = 'd2-traffic-nominal-reconstruction-v2'
TRAFFIC_SCENE_VERSION = 'd2-traffic-observable-scene-v1'
TRAFFIC_SCENE_CONTRAST_VERSION = 'd2-traffic-observable-scene-v2'
TRAFFIC_SCENE_VERSIONS = (TRAFFIC_SCENE_VERSION, TRAFFIC_SCENE_CONTRAST_VERSION)
TRAFFIC_VERSIONS = (TRAFFIC_VERSION, TRAFFIC_FIVE_VERSION, *TRAFFIC_SCENE_VERSIONS)
# Source conversion may use intermediate policy records; live evaluation admits only current task policies.
SUPPORTED_VERSIONS = (VERSION, PIXEL_VERSION, NOMINAL_VERSION, IMAGE_VERSION, HYBRID_VERSION, *TRAFFIC_VERSIONS)
CURRENT_VERSIONS = {'D2.3': HYBRID_VERSION, 'D2.4': IMAGE_VERSION, 'D2.5': TRAFFIC_SCENE_CONTRAST_VERSION}
IMAGE_WEIGHTS = dict(projected_shape=.25, motion=.25, appearance=.25, temporal=.15, interaction=.10)
IMAGE_METHODS = {
    'projected_shape': 'target-balanced-reviewed-supported-silhouette-iou',
    'motion': 'reviewed-image-landmark-reprojection',
    'appearance': 'target-balanced-reviewed-region-pixel-rgb-only',
    'temporal': 'supported-same-camera-landmark-pairs-with-propagated-uncertainty',
    'interaction': 'reviewed-image-occlusion-order-only',
}
REAL_TASKS = {'D2.3', 'D2.4', 'D2.5'}
METHODS = {
    'geometry': 'measured-point-to-surface-and-first-return-ray-consistency',
    'motion': 'reviewed-image-landmark-reprojection-or-supported-3d-joints',
    'appearance': 'target-balanced-reviewed-region-rgb-and-silhouette',
    'temporal': 'supported-same-camera-landmark-pairs-with-propagated-uncertainty',
    'interaction': 'reviewed-image-occlusion-order-only',
    'context': 'observed-static-surface-and-reviewed-context-rgb',
}
PUBLIC_KEYS = ('version', 'task_id', 'weights', 'scales', 'target_weights', 'methods',
               'renderer', 'render_settings', 'coverage_policy', 'surface_claim',
               'appearance_policy', 'calibration_status')


def nominal_measurements(task_id):
    """The metric's nominal convention is not a sensor accuracy certificate."""
    if task_id not in ('D2.3', 'D2.5'):
        raise ValueError('Nominal sensor policy applies only to D2.3 and D2.5')
    return dict(
        scope='agreement-with-released-recorded-measurements',
        time_basis=('released-marker-frame-index-at-nominal-rate' if task_id == 'D2.3'
                    else 'nominal-scan-snapshot-at-recorded-frame-key'),
        metric_deadband_m=0., physical_accuracy_bound_m=None,
        sensor_timing_accuracy_bound_s=None,
        physical_accuracy_claim=False,
        scale_interpretation='loss-sensitivity-only; not a sensor error bound',
        observations=('released-processed-marker-centers; filtering-and-gap-filling-unknown'
                      if task_id == 'D2.3' else
                      'released-ego-deskewed-LiDAR-world-points; dynamic-motion-distortion-retained'),
        prediction_binding=('qualified-representation-invariant-marker-center-attachments-required'
                            if task_id == 'D2.3' else
                            'associated-target-surface-at-nominal-scan-time'),
        excluded_claims=['complete-hidden-surfaces', 'certified-physical-accuracy',
                         'certified-instantaneous-motion', 'nearest-opaque-first-return-free-space'])


def make_policy(contract, previous, *, version=None):
    if version is None:
        version = CURRENT_VERSIONS[contract['task_id']]
    if version not in SUPPORTED_VERSIONS:
        raise ValueError('Unsupported observation metric version')
    if contract['task_id'] not in REAL_TASKS:
        raise ValueError('Supported real observation policy is separate from synthetic tasks')
    ids = sorted(t['target_id'] for t in contract['targets'])
    policy = dict(version=version, task_id=contract['task_id'], weights=deepcopy(previous['weights']),
        scales=dict(geometry_m=.03, landmark_px=5., landmark_velocity_px_s=20.,
                    joint_m=.03, joint_velocity_m_s=.2, rgb=.1),
        target_weights={tid: 1/len(ids) for tid in ids}, methods=deepcopy(METHODS),
        renderer=contract['renderer'], render_settings=deepcopy(contract['render_settings']),
        coverage_policy='fixed-reviewed-inventory; missing-predictions-zero; missing-reference-components-unavailable; no-weight-renormalization',
        surface_claim='observed surfaces only; unseen geometry is not independently scored',
        appearance_policy={'rgb_weight': .75, 'silhouette_weight': .25,
                           'color': 'encoded-sRGB MAE; Standard view transform',
                           'ownership_mismatch': 'maximum per-pixel RGB error 1 on reviewed target/background ownership mismatch',
                           'region': 'union of predicted and reviewed target foreground, intersected with per-target reviewed support'},
        calibration_status='provisional; source-fit controls are predictions, not exact reference oracles')
    if version != VERSION:
        policy['appearance_policy']['rgb_aggregation'] = 'mean-pixel-credit'
        policy['appearance_policy']['rgb_kernel'] = '2^(-(encoded-sRGB-pixel-MAE/rgb-scale)^2)'
    if version in (NOMINAL_VERSION, HYBRID_VERSION, *TRAFFIC_VERSIONS):
        policy['recorded_measurements'] = nominal_measurements(contract['task_id'])
        policy['methods']['geometry'] = 'unavailable-without-independent-surface-reference'
        if contract['task_id'] == 'D2.5':
            policy['methods']['geometry'] = 'nominal-recorded-point-to-surface-agreement'
            policy['surface_claim'] = 'agreement with associated recorded LiDAR points; no unseen-surface or physical-accuracy claim'
    if version in (IMAGE_VERSION, HYBRID_VERSION):
        if version == IMAGE_VERSION and contract['task_id'] != 'D2.4':
            raise ValueError('Image-supported reconstruction policy is specific to D2.4')
        if version == HYBRID_VERSION and contract['task_id'] != 'D2.3':
            raise ValueError('Hybrid reconstruction policy is specific to D2.3')
        policy['weights'] = deepcopy(IMAGE_WEIGHTS)
        policy['methods'] = deepcopy(IMAGE_METHODS)
        policy['scales'] = dict(landmark_px=5., landmark_velocity_px_s=20., rgb=.1)
        policy['surface_claim'] = 'reviewed image-projected shape only; no physical depth, complete world pose, hidden-surface or metric-contact claim'
        policy['appearance_policy'].update(rgb_weight=1., silhouette_weight=0.)
        policy['projected_shape_policy'] = dict(
            measurement='supported silhouette intersection-over-union',
            prediction='joint perspective-correct geometric z-buffer with actor ownership',
            support='fixed human-reviewed foreground and boundary exclusions',
            aggregation='mean reviewed regions within target; fixed target weights',
            missing_prediction='zero', missing_reference='unavailable',
            physical_depth_claim=False)
    if version == HYBRID_VERSION:
        if ids != ['t_left','t_object','t_right']:
            raise ValueError('Hybrid policy requires both hands and the object')
        policy['scales'].update(joint_m=.03, joint_velocity_m_s=.2)
        policy['methods'].update(motion='equal-target-reviewed-hand-images-and-nominal-object-fiducials',
                                 temporal='equal-target-hand-image-and-object-fiducial-secants')
        policy['surface_claim'] = 'reviewed projected shape and geometry-defined nominal object fiducials; no complete hand depth, hidden-surface or metric-contact claim'
        policy['recorded_measurements'].update(
            observations='released-processed-object-marker-centers; hand markers excluded; filtering-and-gap-filling-unknown',
            prediction_binding='arctic-object-hull-axis-marker-frame-v1; geometry-defined nominal fiducials, not physical surface attachments')
        policy['hybrid_motion_policy'] = dict(
            object_adapter='arctic-object-hull-axis-marker-frame-v1',
            canonical_offsets_file='object_fiducials.json',
            targets=dict(t_left='reviewed-image-landmarks',t_right='reviewed-image-landmarks',t_object='nominal-object-fiducials'),
            aggregation='mean credits within each target; equal three-target weights; never pool raw units',
            object_pairs='successive held-out observations of the same marker; actual recorded dt',
            shape_motion_coupling=True, physical_hand_marker_attachments=False)
    if version in TRAFFIC_VERSIONS:
        if contract['task_id'] != 'D2.5':
            raise ValueError('Traffic nominal reconstruction policy is specific to D2.5')
        if version not in TRAFFIC_SCENE_VERSIONS and ids != ['v0','v1','v2','v3','v4']:
            raise ValueError('Traffic policy requires the fixed five vehicle identities')
        policy['weights'] = dict(geometry=.20,motion=.20,appearance=.20,temporal=.10,interaction=.10,context=.20)
        policy['methods'].update(motion='nominal-native-box-volume-iou',
            temporal='nominal-world-box-center-displacement-secants',
            context='equal-static-nominal-lidar-and-reviewed-bounded-context-rgb')
        policy['box_policy'] = dict(
            adapter_file='box_adapter.json',
            measurement='agreement with native released box annotations at nominal scan times',
            prediction='referenced world geometry; minimum-area enclosing XY rectangle and Z range in recorded ego frame',
            tie_break='smallest rectangle angle modulo pi/2 in recorded ego axes',
            alignment='none; recorded ego coordinates only, no reference actor alignment',
            aggregation='mean observations or pairs within target; equal five-target weights',
            inventory='retained actor/scan combinations corroborated by reviewed images and nominal LiDAR',
            temporal='successive retained box centers in declared region world; actual recorded dt',
            shape_motion_coupling=True, physical_accuracy_claim=False)
        policy['context_policy'] = dict(
            weights=dict(nominal_static_geometry=.5,reviewed_bounded_context_rgb=.5),
            geometry='frozen in-bounds nominal static points; equal classes within scan; equal scans',
            rgb='fixed accepted in-bounds static regions; mean pixel credit; static context ownership required',
            inventory='native classes 18,19,20 at both retained static-label scan groups',
            rgb_aggregation='equal regions within class/group; equal three classes; equal two groups',
            missing_reference='unavailable; require all six class/group cells',
            full_frame_rgb=False, mask_complement_as_background=False)
        if version == TRAFFIC_FIVE_VERSION:
            policy['context_policy'].update(
                reference_version='d2-reviewed-context-rgb-v2',
                inventory='fixed five visible cells: first group classes 18,19,20; later group classes 18,20',
                rgb_aggregation='equal three native classes; equal fixed cells within each class',
                cell_weights={'first:18':1/6,'first:19':1/3,'first:20':1/6,'later:18':1/6,'later:20':1/6},
                missing_reference='unavailable; require all five selected cells without redistribution')
        if version in TRAFFIC_SCENE_VERSIONS:
            if contract.get('scene_scope', {}).get('version') != 'd2.5-observable-scene-v1':
                raise ValueError('Observable scene metric requires an open scene contract')
            # Preserve the previous 30-point total appearance allocation while
            # testing equal dynamic/static contributions (15 points each).
            policy['weights'] = dict(geometry=.20, motion=.20, appearance=.30,
                                     temporal=.10, interaction=.10, context=.10)
            policy['methods'].update(appearance='balanced-dynamic-static-frozen-scene-regions',
                                     context='static-nominal-lidar-geometry')
            policy['box_policy']['aggregation'] = 'mean observations or pairs within target; equal audited-target weights'
            policy['context_policy'] = dict(
                geometry='frozen in-bounds nominal static points; equal classes within scan; equal scans',
                appearance_component='appearance', full_frame_rgb=False, mask_complement_as_background=False)
            policy['scene_appearance_policy'] = dict(dynamic_weight=.5, static_weight=.5,
                dynamic_aggregation='mean observations within actor; equal actors',
                static_aggregation='mean observations within spatial region; equal regions within category; equal categories',
                support='frozen verified foreground and negative support; boundary exclusions; occlusion regions included',
                missing_prediction='zero; retain every obligation', missing_reference='unavailable; no redistribution',
                evaluation_views='withheld times within episode; existing camera streams at recorded exposure poses',
                weight_status='candidate; calibration and release qualification required')
    if version == TRAFFIC_SCENE_CONTRAST_VERSION:
        policy['methods']['appearance'] = 'balanced-scene-regions-with-reviewed-lane-road-contrast'
        policy['scene_appearance_policy']['lane_contrast'] = dict(
            reference='same-exposure reviewed lane foreground and reviewed road within 40 pixels; boundary excluded',
            statistic='difference of mean encoded-sRGB vectors',
            kernel='2^(-(L2(predicted contrast-reference contrast)/(0.5*L2(reference contrast)))^2)',
            minimum_reference_contrast_l2=.1, minimum_road_pixels=8,
            aggregation='multiply lane cell appearance by contrast credit and predicted road ownership coverage',
            missing_road='zero; no redistribution')
        policy['scene_appearance_policy']['weight_status'] = 'fixed policy; exact-case calibration and release admission required'
    return policy


def public_policy(scoring):
    keys = PUBLIC_KEYS + (('recorded_measurements',) if scoring['version'] in (NOMINAL_VERSION, HYBRID_VERSION, *TRAFFIC_VERSIONS) else ())
    if scoring['version'] in (IMAGE_VERSION, HYBRID_VERSION):
        keys += ('projected_shape_policy',)
    if scoring['version'] == HYBRID_VERSION:
        keys += ('hybrid_motion_policy',)
    if scoring['version'] in TRAFFIC_VERSIONS:
        keys += ('box_policy','context_policy')
    if scoring['version'] in TRAFFIC_SCENE_VERSIONS:
        keys += ('scene_appearance_policy',)
    return {key: deepcopy(scoring[key]) for key in keys}


def rgb_aggregation(scoring):
    version = scoring.get('version', VERSION)
    if version not in SUPPORTED_VERSIONS:
        raise ValueError('Unsupported RGB metric version')
    expected = 'mean-pixel-credit' if version != VERSION else 'credit-of-mean-error'
    policy = scoring.get('appearance_policy', {})
    if policy.get('rgb_aggregation', 'credit-of-mean-error') != expected:
        raise ValueError('RGB aggregation does not match metric version')
    if version != VERSION:
        if policy.get('rgb_kernel') != '2^(-(encoded-sRGB-pixel-MAE/rgb-scale)^2)':
            raise ValueError('Unsupported pixel RGB kernel')
        if scoring['scales']['rgb'] != .1:
            raise ValueError('Pixel-credit v2 requires the fixed RGB scale 0.1')
    return expected


def validate_policy(scoring, public, contract):
    from .evaluation import InvalidCaseError, rendering_policy
    if scoring.get('version') not in SUPPORTED_VERSIONS or scoring.get('task_id') != contract['task_id'] or contract['task_id'] not in REAL_TASKS:
        raise InvalidCaseError('Supported-observation task/version mismatch')
    if public != public_policy(scoring):
        raise InvalidCaseError('Supported-observation public/private policy mismatch')
    expected_methods = deepcopy(METHODS)
    image_supported = scoring['version'] in (IMAGE_VERSION, HYBRID_VERSION)
    if scoring['version'] == IMAGE_VERSION:
        if contract['task_id'] != 'D2.4':
            raise InvalidCaseError('Image-supported policy requires D2.4')
        expected_methods = IMAGE_METHODS
        expected_policy = make_policy(contract, scoring, version=IMAGE_VERSION)
        for field in ('weights', 'scales', 'target_weights', 'surface_claim', 'coverage_policy', 'projected_shape_policy'):
            if scoring.get(field) != expected_policy[field]:
                raise InvalidCaseError('Image-supported '+field+' disclosure differs from approved policy')
        if any(scoring.get(field) for field in ('observed_geometry','nominal_lidar','nominal_markers','recorded_measurements')):
            raise InvalidCaseError('Image-supported policy cannot activate 3D measurement references')
    if scoring['version'] in (HYBRID_VERSION, *TRAFFIC_VERSIONS):
        try:
            expected_policy = make_policy(contract, scoring, version=scoring['version'])
        except ValueError as error:
            raise InvalidCaseError(str(error)) from error
        expected_methods = expected_policy['methods']
        for field, value in public_policy(expected_policy).items():
            if scoring.get(field) != value:
                raise InvalidCaseError('Approved reconstruction '+field+' disclosure differs from policy')
        forbidden = ('observed_geometry', 'nominal_lidar', 'nominal_boxes', 'context_rgb') if scoring['version'] == HYBRID_VERSION else ('observed_geometry', 'nominal_markers', 'arctic_hybrid')
        if any(scoring.get(field) for field in forbidden):
            raise InvalidCaseError('Reference type outside approved reconstruction scope')
    if scoring['version'] == NOMINAL_VERSION:
        try:
            expected_measurements = nominal_measurements(contract['task_id'])
        except ValueError as error:
            raise InvalidCaseError(str(error)) from error
        if scoring.get('recorded_measurements') != expected_measurements:
            raise InvalidCaseError('Nominal recorded-measurement disclosure differs from the policy')
        expected_methods['geometry'] = 'unavailable-without-independent-surface-reference'
        if contract['task_id'] == 'D2.5':
            expected_methods['geometry'] = 'nominal-recorded-point-to-surface-agreement'
        expected_policy = make_policy(contract, scoring, version=NOMINAL_VERSION)
        for field in ('surface_claim', 'coverage_policy'):
            if scoring.get(field) != expected_policy[field]:
                raise InvalidCaseError('Nominal '+field+' disclosure differs from the policy')
    if scoring['methods'] != expected_methods:
        raise InvalidCaseError('Unsupported observation measurement semantics')
    ids = {t['target_id'] for t in contract['targets']}
    if set(scoring['target_weights']) != ids:
        raise InvalidCaseError('Target weights must cover the complete fixed target inventory')
    for name in ('weights', 'target_weights'):
        weights = scoring[name]
        if not weights or any(type(x) not in (int,float) or not math.isfinite(x) or x <= 0 for x in weights.values()) or not math.isclose(sum(weights.values()),1.,abs_tol=1e-9):
            raise InvalidCaseError('Positive normalized fixed weights required')
    if not image_supported and (set(scoring['weights'])-set(METHODS) or not {'geometry','motion','appearance','temporal'} <= set(scoring['weights'])):
        raise InvalidCaseError('Required supported-observation components missing')
    for value in scoring['scales'].values():
        if type(value) not in (int,float) or not math.isfinite(value) or value <= 0:
            raise InvalidCaseError('Positive finite error scales required')
    rgb_weight,silhouette_weight = (1.,0.) if image_supported else (.75,.25)
    if scoring['appearance_policy']['rgb_weight'] != rgb_weight or scoring['appearance_policy']['silhouette_weight'] != silhouette_weight:
        raise InvalidCaseError('Unsupported appearance aggregation')
    if scoring['version'] != VERSION and scoring['appearance_policy'] != make_policy(contract, scoring, version=scoring['version'])['appearance_policy']:
        raise InvalidCaseError('Appearance disclosure differs from the v2 measurement policy')
    try:
        rgb_aggregation(scoring)
    except ValueError as error:
        raise InvalidCaseError(str(error)) from error
    if rendering_policy(scoring, contract) is None:
        raise InvalidCaseError('Supported real observations require the CUDA rendering profile')


def aggregate_components(components, weights):
    missing = [name for name, weight in weights.items() if weight > 0 and not components.get(name, {}).get('available')]
    for name, weight in weights.items():
        if weight > 0 and name not in missing:
            value = components[name]['score']
            if type(value) not in (int,float) or not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError('Invalid available component score: '+name)
    return (None if missing else 100*sum(weights[name]*components[name]['score'] for name in weights)), missing
