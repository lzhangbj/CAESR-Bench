"""Prepare separate, unqualified joint-reconstruction cases for D2.1/D2.2.

Never run this private reference generator inside an agent container. Public
assets are generic priors, not copies of the reference meshes. No legacy case
or task evaluator is modified by this module.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import time

import numpy as np
from PIL import Image

from caesrbench.domains.animation_capture import validate_assets, validate_capture
from caesrbench.tasks.d2_1_single_object_motion.data import asset, world, write_json
from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box, camera, sphere
from caesrbench.tasks.d2_1_single_object_motion.geometry_pass import render

PROFILE = 'd2-joint-reconstruction-v1'
PUBLIC_TIMES = {
    'D2.1': [0, .10, .25, .40, .55, .70, .90, 1.05, 1.20, 1.35, 1.55, 1.65, 1.75, 1.85, 1.95, 2.0],
    # Fixed before episode generation: 0.1-second acquisition plus 2.95 s.
    # Contact times and reference motion knots remain private.
    'D2.2': [0, .10, .20, .30, .40, .50, .60, .70, .80, .90, 1., 1.10,
             1.20, 1.30, 1.40, 1.50, 1.60, 1.70, 1.80, 1.90, 2., 2.10,
             2.20, 2.30, 2.40, 2.50, 2.60, 2.70, 2.80, 2.90, 2.95, 3.],
}


def _camera(task_id, index, resolution):
    eyes = ([(2.4,-3.,2.1),(-2.5,-2.2,2.3),(.1,3.1,2.4),
             (2.8,1.4,1.8),(-2.9,.6,2.)] if task_id == 'D2.1' else
            [(.9,-3.1,1.5),(.2,3.4,1.9),(0,-.25,3.7),
             (2.6,-2.2,2.),(-2.5,2.8,2.2)])
    return camera(f'c{index}', resolution, eyes[index], target=(0,0,.15 if task_id == 'D2.1' else .25))


def specification(task_id, variant=0, *, renderer='blender-cycles-v1', render_settings=None,
                  d22_studio=False, physics_step=None):
    """Return generic assets, public contract, and exact private references."""
    renderer, render_settings = rendering_configuration(renderer, render_settings)
    if task_id == 'D2.1':
        from caesrbench.tasks.d2_1_single_object_motion.data import specification as legacy_spec
        exact, contract, capture, _, _ = legacy_spec(variant)
        evidence = {'generator': 'd2.1-synthetic-fixture-v1', 'motion_origin': 'authored piecewise-linear/SLERP'}
    elif task_id == 'D2.2':
        from caesrbench.tasks.d2_2_contact_motion.physics import simulate, STEP
        options = {'studio': True, 'step': STEP/4} if d22_studio else {}
        if physics_step is not None:
            options['step'] = physics_step
        exact, context, capture, evidence = simulate(variant, **options)
        contract = {'version': 'd2-scene-contract-v1', 'task_id': task_id,
                    'interval': [0,3], 'frame': 'K',
                    'units': {'length': 'metres', 'time': 'seconds', 'angle': 'radians'},
                    'targets': [{'target_id': f't{i}', 'asset_id': f'a{i}',
                                 'role': 'stationary' if i == 9 else 'moving',
                                 'observable_rotation': i != 0,
                                 'rotation_symmetries': [[1,0,0,0]] if i == 0 else
                                 [[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]}
                                for i in range(10)], 'context': context}
        evidence['motion_origin'] = f"gravity/contact-only {evidence['generator']}; no prescribed trajectories"
    else:
        raise ValueError('Synthetic reconstruction supports D2.1 and D2.2 only')
    generic = {aid: asset(sphere(.15, [.5,.5,.5], rings=15, sectors=32)
                         if task_id == 'D2.2' and aid == 'a0' else
                         box([.25,.25,.25], [.5,.5,.5])) for aid in exact}
    contract.update(design_version=PROFILE, renderer=renderer, render_settings=render_settings, qualified=False,
                    observation_profile=f'{task_id.lower()}-joint-3x{len(PUBLIC_TIMES[task_id])}-v1',
                    public_times=PUBLIC_TIMES[task_id], coordinate_convention={
                        'world': 'right-handed Z-up metric K frame',
                        'quaternion': 'wxyz', 'asset_origin': 'axis-aligned bounding-box centre',
                        'asset_axes': 'template-local axes; world pose maps asset-local to K'},
                    reconstruction={
                        'version': 'd2-reconstruction-policy-v1', 'context_mode': 'fixed',
                        'assets': {aid: {'mode':'rigid','extent_min':[.015]*3,'extent_max':[1.5]*3,
                                         'center_tolerance_m':1e-5,'max_vertex_displacement_m':None,
                                         'max_vertices':10000,'max_triangles':20000,
                                         'preserve_topology':False} for aid in generic},
                        'max_total_vertices':100000,'max_total_triangles':200000,
                        'max_knots_per_target':4096,'context_bounds':None},
                    motion_policy={'version': 'public-time-linear-slerp-v1' if task_id == 'D2.1' else 'bounded-continuous-curves-v1',
                                   'max_knots_per_target':4096,
                                   'public_times':PUBLIC_TIMES[task_id],
                                   'all_reference_breakpoints_in_public_times':task_id == 'D2.1'},
                    qualification={'qualified':False,'reason':'Engineering case; image observability, scoring calibration and resource qualification pending'})
    if task_id == 'D2.2':
        if d22_studio:
            contract['physics_priors'] = evidence['verified_public_priors']
            contract['case_revision'] = evidence['generator']
            contract['reconstruction']['material_scene_versions'] = ['mesh-capture-v1-dev', 'mesh-capture-v5-procedural-dev']
            contract['appearance_policy'] = {'scene_version':'mesh-capture-v5-procedural-dev',
                'materials':'Principled color/roughness/metallic and bounded numeric noise textures',
                'motion_blur':False,'depth_of_field':False,
                'collision_geometry':'same target surfaces and continuous track mesh as simulation'}
        for rule in contract['reconstruction']['assets'].values():
            rule['require_convex'] = True
    validate_assets(generic)
    validate_capture(capture, contract, exact)
    return generic, contract, exact, capture, evidence


def rendering_configuration(renderer='blender-cycles-v1', settings=None):
    """The CPU renderer is an explicit historical/unit-fixture exception."""
    if renderer == 'blender-cycles-v1':
        from caesrbench.domains.reconstruction_render import validate_settings
        return renderer, validate_settings(settings)
    if renderer == 'cpu-triangle-fixture-v1' and settings in (None, {}):
        return renderer, None
    raise ValueError('Unsupported renderer or settings; GPU rendering requires CUDA')


def _render_jobs(jobs, assets, contract, *, blender=None, timeout=1200):
    """Batch RGB on CUDA; CPU masks/depth are geometric diagnostics only."""
    if contract['renderer'] == 'cpu-triangle-fixture-v1':
        return [render(j['state'], j['camera'], j['width'], j['context']) for j in jobs]
    from caesrbench.domains.reconstruction_render import render_states
    from caesrbench.tasks.d2_common.evaluation import instance_masks
    images = render_states(jobs, settings=contract['render_settings'], blender=blender, timeout=timeout)
    if len(images) != len(jobs):
        raise RuntimeError('Trusted GPU renderer returned an incomplete image batch')
    results = []
    for pixels, job in zip(images, jobs):
        if not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint8 or pixels.shape != (job['height'], job['width'], 3):
            raise RuntimeError('Trusted GPU renderer returned invalid RGB pixels')
        masks, depth = instance_masks(job['state'], assets, contract,
            {**job['camera'], 'width':job['width'], 'height':job['height']}, return_depth=True)
        labels = np.full((job['height'], job['width']), -1, dtype=int)
        for index, target in enumerate(sorted(job['state']['targets'])):
            labels[masks[target]] = index
        results.append((pixels, depth, labels))
    return results


def _save_image(path, pixels):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels).save(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare_case(root, *, task_id='D2.1', resolution=64, variant=0, mode='fixture',
                 renderer='blender-cycles-v1', render_settings=None, blender=None, render_timeout=1200,
                 acquisition=None, appearance='original', physics_step=None, camera_pairs=None):
    """Render a complete engineering case with generic public assets.

Both modes are deliberately unqualified. ``engineering`` defaults to 256 pixels
via the CLI; ``fixture`` defaults to 64. Both default to CUDA rendering. The CPU
triangle renderer requires explicit selection for unit fixtures. Resources are
measured, not asserted to be official budgets.
"""
    if type(resolution) is not int or not 16 <= resolution <= 768:
        raise ValueError('Resolution must be an integer in 16..768')
    if mode not in ('fixture','engineering'):
        raise ValueError('Unknown preparation mode')
    root = Path(root)
    if root.exists() and any(root.iterdir()):
        raise ValueError('Case output must be empty')
    started = time.monotonic()
    generic, contract, exact, capture, evidence = specification(task_id, variant, renderer=renderer,
        render_settings=render_settings, d22_studio=appearance == 'd22-studio-v1', physics_step=physics_step)
    if appearance not in ('original', 'studio-v2', 'd22-studio-v1'):
        raise ValueError('Unknown synthetic appearance revision')
    if appearance == 'studio-v2' and task_id != 'D2.1':
        raise ValueError('studio-v2 requires D2.1')
    if appearance == 'd22-studio-v1' and (task_id != 'D2.2' or renderer != 'blender-cycles-v1'):
        raise ValueError('D2.2 studio requires D2.2 and Blender CUDA')
    if appearance == 'studio-v2':
        if renderer != 'blender-cycles-v1':
            raise ValueError('Studio procedural materials require Blender CUDA; no CPU fixture appearance')
        from .d21_appearance import revise
        exact, contract, capture = revise(exact, contract, capture)
    acquisition_rows = [{'time': t, 'views': [0, 1, 2]} for t in PUBLIC_TIMES[task_id]]
    if acquisition is not None and task_id == 'D2.1':
        from .d21_acquisition import apply_contract, reference_motion_check, schedule
        evidence['seven_knot_motion_check'] = reference_motion_check(capture)
        contract = apply_contract(contract, acquisition)
        acquisition_rows = schedule(acquisition)
    elif acquisition is not None:
        if appearance != 'd22-studio-v1':
            raise ValueError('D2.2 acquisition experiment requires audited studio physics')
        from .d22_acquisition import apply_contract, schedule
        contract = apply_contract(contract, acquisition, pairs=camera_pairs)
        acquisition_rows = schedule(acquisition, pairs=camera_pairs)
    from caesrbench.runtime.d2_reconstruction_submission import scene_policy
    contract['submission_policy'] = scene_policy()
    public, private = root/'public', root/'private'
    public.mkdir(parents=True, exist_ok=True); private.mkdir(parents=True, exist_ok=True)
    contract['image_size'] = [resolution,resolution]
    write_json(public/'assets.json', generic)
    write_json(public/'scene_contract.json', contract)
    write_json(private/'reference_assets.json', exact)
    write_json(private/'reference_capture.json', capture)
    oracle = {'version':'d2-reconstruction-v1','assets':exact,'animation':capture,'context':None}
    from caesrbench.domains.reconstruction_capture import validate_reconstruction
    validate_reconstruction(oracle, contract, generic)
    write_json(private/'reference_submission.json', oracle)
    write_json(private/'physics.json' if task_id == 'D2.2' else private/'motion_provenance.json', evidence)
    observations, cameras, identities = [], [], {}
    public_jobs, public_records = [], []
    for index, acquisition_row in enumerate(acquisition_rows):
        timestamp = acquisition_row['time']
        posed = world(capture, exact, timestamp)
        for view in acquisition_row['views']:
            cam = _camera(task_id, view, resolution); cam['id'] = f'c{view}_{index:03d}'
            path = f'observations/c{view}_{index:03d}.png'
            public_jobs.append(dict(state=posed, context=contract['context'], camera=cam,
                                    width=resolution, height=resolution))
            public_records.append((timestamp, cam, path))
    public_images = _render_jobs(public_jobs, exact, contract, blender=blender, timeout=render_timeout)
    for job, (timestamp, cam, path), (pixels, _, labels) in zip(public_jobs, public_records, public_images):
        observations.append({'path':path,'camera_id':cam['id'],'time':timestamp,
                             'sha256':_save_image(public/path,pixels)})
        cameras.append({'time':timestamp,'camera':cam})
        # D2.1 acquisition comparisons share identity examples and metric anchors
        # at t=0 in c0/c1, which exist in every candidate. Removing observations
        # must not also change the geometry/motion score frame.
        identity_eligible = (task_id != 'D2.1' or acquisition is None or
                             (timestamp == 0 and cam['id'].startswith(('c0_', 'c1_'))))
        if task_id == 'D2.2' and acquisition is not None:
            from .d22_acquisition import PAIRS
            initial_views = (camera_pairs or PAIRS)[0]
            identity_eligible = timestamp == 0 and any(cam['id'].startswith(f'c{v}_') for v in initial_views)
        for target_index, tid in enumerate(sorted(job['state']['targets'])):
            yy, xx = np.where(labels == target_index)
            if identity_eligible and len(xx) and (tid not in identities or len(xx) > identities[tid]['visible_pixels']):
                identities[tid] = {'target_id':tid,'image':path,'camera_id':cam['id'],
                                  'time':timestamp,'bbox_xyxy':[int(xx.min()),int(yy.min()),int(xx.max())+1,int(yy.max())+1],
                                  'visible_pixels':len(xx)}
    write_json(public/'observations.json', observations)
    write_json(public/'cameras.json', cameras)
    write_json(public/'target_identities.json', list(identities.values()))
    from .prompt import write_prompt
    write_prompt(public)
    write_json(public/'budget.json', {'profile':'engineering-unqualified','official_resources_frozen':False,
                                     'stages':['development','export_validation','judging'],
                                     'qualification_required':['cpu','ram','gpu_vram','storage','time_limit']})
    # Three evaluation splits: each has explicit camera calibration, timestamp,
    # RGB and visible target masks. RGB contains fixed context; only target masks
    # receive appearance credit for these tasks.
    # Keep the same held-out test images across acquisition candidates. 1.20 s
    # is observed by all three D2.1 schedules.
    middle = 1.20 if task_id == 'D2.1' else PUBLIC_TIMES[task_id][len(PUBLIC_TIMES[task_id])//2]
    hidden = [.173,.613,1.113,1.793] if task_id == 'D2.1' else [.173,.583,1.063,1.719,2.713]
    requests = [('novel_view', middle, view) for view in (3,4)]
    requests += [('novel_time', timestamp, view) for timestamp in hidden for view in (0,1,2)]
    requests += [('novel_view_time', timestamp, view) for timestamp in hidden for view in (3,4)]
    heldout, private_cameras, heldout_jobs = [], [], []
    for index, (split,timestamp,view) in enumerate(requests):
        posed = world(capture,exact,timestamp)
        cam = _camera(task_id,view,resolution); cam['id'] = f'heldout_{index:03d}'
        heldout_jobs.append(dict(state=posed, context=contract['context'], camera=cam,
                                 width=resolution, height=resolution))
    heldout_images = _render_jobs(heldout_jobs, exact, contract, blender=blender, timeout=render_timeout)
    for index, ((split, timestamp, view), job, (rgb, depth, labels)) in enumerate(zip(requests, heldout_jobs, heldout_images)):
        posed, cam = job['state'], job['camera']
        relative = f'heldout/{index:03d}'
        rgb_hash = _save_image(private/f'{relative}.png',rgb)
        np.save(private/f'{relative}_depth.npy',depth,allow_pickle=False)
        masks = {}
        for target_index,tid in enumerate(sorted(posed['targets'])):
            masks[tid] = f'{relative}_{tid}.png'
            _save_image(private/masks[tid],np.uint8(labels == target_index)*255)
        heldout.append({'camera_id':cam['id'],'camera':cam,'resolution':resolution,
                        'time':timestamp,'split':split,'reference_kind':'synthetic_exact',
                        'rgb':f'{relative}.png','rgb_sha256':rgb_hash,
                        'depth':f'{relative}_depth.npy','target_masks':masks})
        private_cameras.append({'time':timestamp,'camera':cam})
    write_json(private/'cameras.json',private_cameras)
    interactions = []
    if task_id == 'D2.2':
        # Solver contact records support event timing. Surface-distance scoring
        # uses the exact reference at that event, avoiding an invented zero gap.
        from .evaluation import surface_gap
        for event in evidence['first_contacts']:
            posed = world(capture,exact,event['time'])
            a,b = event['pair']
            distance = surface_gap(posed['targets'][a], posed['targets'][b])
            interactions.append({'time':event['time'],'targets':[a,b],
                                 'reference_distance_m':distance,'uncertainty_m':.002,
                                 'reference_kind':'synthetic_exact',
                                 'distance_definition':'deterministic sampled triangle surface distance; reference-relative'})
    weights = {'geometry':.25,'motion':.25,'appearance':.25,'temporal':.15,'interaction':.1} if interactions else {
        'geometry':.3,'motion':.3,'appearance':.25,'temporal':.15,'interaction':0.}
    scoring = {'version':PROFILE,'task_id':task_id,'renderer':contract['renderer'],
               'render_settings':contract['render_settings'],
               'qualification':{'qualified':False,'reasons':(['CPU fixture renderer'] if renderer == 'cpu-triangle-fixture-v1' else ['GPU rendering not resource-qualified']) + ['Observability not qualified','Weights not calibrated','Agent resources not measured']},
               'geometry':{aid:{'reference_kind':'synthetic_exact','uncertainty_m':0} for aid in exact},
               'motion':{'reference_kind':'synthetic_exact','times':np.linspace(.031,contract['interval'][1]-.027,25).tolist(),
                         'position_uncertainty_m':0,'joint_uncertainty_m':0},
               'views':heldout,'context':{'required':False},'interactions':interactions,
               'weights':weights,'scales':{'geometry_m':.03,'position_m':.05,'orientation_deg':10,
                                           'joint_m':.03,'rgb':.1,'velocity_m_s':.2,
                                           'angular_velocity_deg_s':90.,'interaction_m':.03}}
    if task_id == 'D2.2':
        from .evaluation import build_interaction_policy
        scoring['interaction_policy'] = build_interaction_policy(capture, exact)
    if task_id == 'D2.1':
        scoring['motion']['target_weights'] = {'t0':.8,'t1':.1,'t2':.1}
    from .metric_policy import rigid_frame_policy, soft_geometry_policy
    import json
    scoring['rigid_frame_policy'] = rigid_frame_policy(contract,
        json.loads((public/'observations.json').read_text()),
        json.loads((public/'target_identities.json').read_text()))
    scoring['geometry_metric'] = soft_geometry_policy(exact)
    write_json(private/'scoring.json',scoring)
    disclosure = {
        'version':PROFILE,'weights':scoring['weights'],'scales':scoring['scales'],
        'renderer':contract['renderer'],'render_settings':contract['render_settings'],
        'rigid_frame_policy':scoring['rigid_frame_policy'],
        'geometry_metric':scoring['geometry_metric'],
        'motion':{'target_weights':scoring['motion']['target_weights']} if task_id == 'D2.1' else {}}
    if task_id == 'D2.2':
        hidden = {'reference_kind','reference_events','reference_max_penetration_m',
                  'reference_scan_samples','support_samples'}
        disclosure['interaction_policy'] = {k:v for k,v in scoring['interaction_policy'].items() if k not in hidden}
    write_json(public/'scoring_policy.json', disclosure)
    write_json(private/'provenance.json',{'profile':PROFILE,'task_id':task_id,'variant':variant,'mode':mode,
               'renderer':contract['renderer'],'render_settings':contract['render_settings'],
               'mask_renderer':'cpu-triangle-geometry-diagnostic-v1' if renderer == 'blender-cycles-v1' else renderer,
               'qualified':False,'public_templates':'generic gray primitive priors independent of target dimensions/materials',
               'exact_reference':'synthetic geometry and authored D2.1 / physics D2.2 animation',
               'input_views':max(len(row['views']) for row in acquisition_rows),'input_times':len(acquisition_rows),'input_images':len(public_records),
               'acquisition_schedule':acquisition_rows,'appearance':appearance,'resolution':resolution,
               'elapsed_seconds':time.monotonic()-started,'gpu_used':renderer == 'blender-cycles-v1',
               'limitations':(['CPU fixture renderer does not model specular BRDF or indirect lighting'] if renderer == 'cpu-triangle-fixture-v1' else ['CPU masks/depth are geometric diagnostics, not Cycles visibility passes']) + ['Reference generator must remain private']})
    from caesrbench.runtime.d2_reconstruction_stages import install_interface
    install_interface(public, task_id)
    write_json(private/'public_integrity.json', {
        path.relative_to(public).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(public.rglob('*')) if path.is_file()})
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--task',choices=('D2.1','D2.2'),required=True)
    parser.add_argument('--mode',choices=('fixture','engineering'),default='fixture')
    parser.add_argument('--resolution',type=int)
    parser.add_argument('--variant',type=int,default=0)
    parser.add_argument('--renderer', choices=('blender-cycles-v1','cpu-triangle-fixture-v1'), default='blender-cycles-v1')
    parser.add_argument('--blender', type=str)
    parser.add_argument('--acquisition', choices=('full48','sparse19','knots14','full96','three_view24','sparse16'))
    parser.add_argument('--appearance', choices=('original','studio-v2','d22-studio-v1'), default='original')
    parser.add_argument('--physics-step', type=float)
    args = parser.parse_args()
    prepare_case(args.output,task_id=args.task,resolution=args.resolution or (256 if args.mode == 'engineering' else 64),
                 variant=args.variant,mode=args.mode,renderer=args.renderer,blender=args.blender,
                 acquisition=args.acquisition,appearance=args.appearance,physics_step=args.physics_step)


if __name__ == '__main__':
    main()
