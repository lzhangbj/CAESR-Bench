"""Read-only, fail-closed admission for a frozen joint D2 release.

This module neither launches agents nor renders images. It verifies case support,
immutable inputs and measured evidence. Engineering pilot flags need not claim
official eligibility. A ready report is admission evidence, never authorization
to launch. Unsupported real reference data cannot be admitted by flipping flags.
"""
import argparse
import ast
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import stat

from caesrbench.runtime.d2_reconstruction_pilot import (
    d1_settings, same_agent_settings, validate_agent_backend,
)
from caesrbench.runtime.d2_reconstruction_stages import allocation_disclosure
from caesrbench.runtime.d2_reconstruction_submission import inspect_snapshot, profile_id, STAGES
from caesrbench.runtime.public_stream import inventory, manifest_digest

VERSION = 'd2-direct-reconstruction-release-v2'
EVIDENCE_VERSION = 'd2-reconstruction-qualification-evidence-v1'
SUPPORTED_EVIDENCE_VERSION = 'd2-supported-reconstruction-qualification-evidence-v1'
TASKS = tuple('D2.' + str(i) for i in range(1, 6))
EVIDENCE = ('oracle', 'calibration', 'hosted_pilot', 'execution_route')
ADMISSION_GLUE = {'runtime/d2_reconstruction_release.py', 'runtime/d2_reconstruction_official.py',
                  'runtime/d2_reconstruction_pilot.py', 'runtime/d2_reconstruction_development.py',
                  'runtime/d2_reconstruction_stages.py'}
EXECUTION_SOURCES = (
    'runtime/d2_reconstruction_pilot.py', 'runtime/d2_reconstruction_development.py',
    'runtime/d2_reconstruction_stages.py', 'runtime/d2_reconstruction_submission.py',
    'runtime/kubernetes_backend.py', 'runtime/public_stream.py',
    'runtime/probes/session_worker.py', 'domains/reconstruction_capture.py',
    'domains/reconstruction_build.py', 'domains/reconstruction_render.py',
    'domains/mesh_renderer.py', 'tasks/d2_reconstruction/evaluation.py',
    'tasks/d2_reconstruction/metric_policy.py', 'tasks/d2_reconstruction/rigid_frames.py',
)


def read(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    return json.loads(Path(path).read_text(), object_pairs_hook=pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def file_record(path):
    path = Path(path)
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
        raise ValueError('Evidence must be an ordinary unlinked file: ' + str(path))
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        while data := stream.read(1024**2):
            sha.update(data)
    after = path.stat()
    if (metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError('File changed during evidence inspection')
    return {'bytes': metadata.st_size, 'sha256': sha.hexdigest()}


def tree(root, *, source=False):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Expected ordinary evidence directory')
    result = {}
    for directory, dirs, files in os.walk(root):
        for name in dirs:
            if (Path(directory)/name).is_symlink():
                raise ValueError('Linked evidence directory')
        if source:
            dirs[:] = [name for name in dirs if name != '__pycache__']
        for name in sorted(files):
            if source and name.endswith('.pyc'):
                continue
            path = Path(directory)/name
            result[path.relative_to(root).as_posix()] = file_record(path)
    if not result:
        raise ValueError('Empty evidence directory')
    return result


def execution_sources(root, task):
    """Conservative local import closure plus explicitly staged SDK/worker files."""
    from caesrbench.runtime.d2_reconstruction_stages import public_interface, runtime_files
    root = Path(root)
    pending = set(EXECUTION_SOURCES)
    for name in public_interface(task):
        prefix = 'interface/caesrbench/'
        if name.startswith(prefix) and name.endswith('.py'):
            pending.add(name[len(prefix):])
    for role in STAGES:
        for name in runtime_files(task, role):
            if name.startswith('caesrbench/') and name.endswith('.py'):
                pending.add(name[len('caesrbench/'):])
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen or not (root/name).is_file():
            continue
        seen.add(name)
        package = 'caesrbench.' + name.rsplit('/', 1)[0].replace('/', '.') if '/' in name else 'caesrbench'
        for node in ast.walk(ast.parse((root/name).read_text())):
            modules = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = importlib.util.resolve_name('.'*node.level+(node.module or ''), package) if node.level else (node.module or '')
                modules = [base, *[base+'.'+alias.name for alias in node.names]]
            for module in modules:
                if module.startswith('caesrbench.'):
                    relative = module[len('caesrbench.'):].replace('.', '/')
                    pending.update(candidate for candidate in (relative+'.py', relative+'/__init__.py') if (root/candidate).is_file())
    seen.update(path.relative_to(root).as_posix() for path in (root/'runtime').rglob('*.c'))
    seen.update(path.relative_to(root).as_posix() for path in (root/'configs').glob('*.json'))
    return sorted(seen)


def descriptor(path):
    path = Path(path).resolve()
    return {'path': str(path), **file_record(path)}


def checked_path(record, base=None):
    path = Path(record['path'])
    if not path.is_absolute():
        if base is None:
            raise ValueError('Relative evidence path requires a receipt directory')
        if '..' in path.parts:
            raise ValueError('Evidence path escapes receipt directory')
        path = base/path
    # Reject linked parents too: receipt hashes must refer to a stable namespace.
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        raise ValueError('Linked evidence path')
    if file_record(path) != {k: record[k] for k in ('bytes', 'sha256')}:
        raise ValueError('Stale evidence hash: ' + str(path))
    return path


def draft_manifest(case, controller_root, settings_basis, evidence=None, *, agent_backend=None):
    """Capture current bytes without making any qualification assertion.

    controller_root is the caesrbench package directory in the frozen checkout.
    Evidence documents can be absent while a maintainer works through blockers.
    """
    case, controller = Path(case).resolve(), Path(controller_root).resolve()
    task = read(case/'public/scene_contract.json')['task_id']
    if task not in TASKS:
        raise ValueError('Unknown joint reconstruction task')
    settings = d1_settings(settings_basis)
    manifest = {'version': VERSION, 'task_id': task, 'case': str(case),
        'controller_root': str(controller), 'public_files': tree(case/'public'),
        'private_files': tree(case/'private'), 'controller_files': tree(controller, source=True),
        'settings_basis': descriptor(settings_basis), 'settings': settings,
        'resources': {role: allocation_disclosure(task, role,
             active_seconds=settings['development_seconds'] if role == 'development' else None)
             for role in STAGES},
        'evidence': {kind: descriptor(path) for kind, path in (evidence or {}).items()}}
    if agent_backend is not None:
        manifest['agent_backend'] = validate_agent_backend(settings, agent_backend)
    manifest['bindings'] = expected_bindings(manifest)
    return manifest


def expected_bindings(manifest):
    names = ('public_files', 'private_files', 'controller_files', 'settings', 'resources')
    if 'agent_backend' in manifest:
        names += ('agent_backend',)
    return {'task_id': manifest['task_id'], **{name: digest(manifest[name]) for name in names}}


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def effective_scales(scoring):
    from caesrbench.tasks.d2_reconstruction.evaluation import DEFAULT_SCALES
    if _supported_metric(scoring):
        return scoring['scales']
    return {**DEFAULT_SCALES, **scoring.get('scales', {})}


def _supported_metric(scoring, task=None):
    from caesrbench.tasks.d2_reconstruction.supported_policy import HYBRID_VERSION, IMAGE_VERSION, TRAFFIC_FIVE_VERSION, TRAFFIC_SCENE_VERSION, TRAFFIC_SCENE_VERSIONS
    if scoring.get('version') in TRAFFIC_SCENE_VERSIONS:
        return task is None or task == 'D2.5'
    versions = {'D2.3': HYBRID_VERSION, 'D2.4': IMAGE_VERSION, 'D2.5': TRAFFIC_FIVE_VERSION}
    return (task in versions and scoring.get('version') == versions[task]) if task else scoring.get('version') in versions.values()


def _score(report, scoring, task):
    supported = _supported_metric(scoring, task)
    if task in ('D2.3', 'D2.4', 'D2.5'):
        _require(supported, 'Unapproved real-task metric version')
    from caesrbench.tasks.d2_reconstruction.metric_policy import joint_metric_version
    metric = scoring['version'] if supported else (joint_metric_version(scoring)
        if scoring.get('geometry_metric') is not None else 'd2-joint-reconstruction-metrics-v2')
    if scoring.get('geometry_metric') is not None:
        _require(report.get('geometry_metric') == scoring['geometry_metric'], 'Score geometry calibration differs from case')
    _require(report.get('task_id') == task and report.get('metric_version') == metric, 'Score task/metric mismatch')
    _require(report.get('weights') == scoring['weights'] and report.get('scales') == effective_scales(scoring), 'Score calibration differs from case')
    _require(not report.get('missing_components'), 'Missing mandatory score components')
    total = 0.
    for key, weight in scoring['weights'].items():
        if weight <= 0:
            continue
        component = report.get('components', {}).get(key, {})
        score = component.get('score')
        _require(component.get('available') is True and type(score) in (int, float) and math.isfinite(score) and 0 <= score <= 1,
                 'Unavailable/nonfinite mandatory component: ' + key)
        total += 100 * weight * score
    overall = report.get('overall_score')
    _require(type(overall) in (int, float) and math.isfinite(overall) and math.isclose(overall, total, abs_tol=1e-7), 'Overall score is null or does not recompute')
    visual = report['components']['appearance']
    _require(visual.get('renderer') == 'blender-cycles-v1' and visual.get('render_settings') == scoring['render_settings'], 'Score was not produced by the declared CUDA policy')
    return total


def _reference_support(case, contract, scoring):
    from PIL import Image
    import numpy as np
    from caesrbench.domains.animation_capture import validate_assets, validate_capture
    from caesrbench.domains.reconstruction_capture import validate_policy, _motion_contract
    from caesrbench.tasks.d2_reconstruction.evaluation import validate_scoring, camera_for_view, load_cameras
    from caesrbench.tasks.d2_reconstruction.metric_policy import rigid_frame_policy
    _require(contract.get('design_version') == 'd2-joint-reconstruction-v1', 'Wrong reconstruction design')
    _require(contract.get('renderer') == 'blender-cycles-v1', 'CPU fixtures cannot be released')
    if contract.get('task_id') in ('D2.3', 'D2.4', 'D2.5'):
        _require(_supported_metric(scoring, contract['task_id']), 'Unapproved real-task metric version; full-surface reference admission remains unsupported')
        return _supported_reference_support(case, contract, scoring)
    validate_scoring(scoring, contract)
    public_policy = read(case/'public/scoring_policy.json')
    for key in ('renderer', 'render_settings', 'weights', 'scales', 'rigid_frame_policy', 'geometry_metric'):
        _require(public_policy.get(key) == scoring.get(key), 'Public/private policy mismatch: ' + key)
    _require(public_policy.get('motion', {}).get('target_weights') == scoring.get('motion', {}).get('target_weights'), 'Public/private target weights differ')
    validate_policy(contract, read(case/'public/assets.json'))
    assets = read(case/'private/reference_assets.json')
    capture = read(case/'private/reference_capture.json')
    validate_assets(assets)
    validate_capture(capture, _motion_contract(contract), assets)
    expected = {target['asset_id'] for target in contract['targets']}
    _require(set(assets) == expected, 'Reference target assets differ from contract')
    if scoring.get('geometry_metric') is not None:
        from caesrbench.tasks.d2_reconstruction.metric_policy import soft_geometry_policy
        _require(scoring['geometry_metric'] == soft_geometry_policy(assets), 'Geometry metric calibration differs from reference assets')
    for aid in expected:
        _require(scoring.get('geometry', {}).get(aid, {}).get('reference_kind') in ('synthetic_exact', 'reviewed_surface'), 'Unsupported target geometry: ' + aid)
    motion = scoring.get('motion', {})
    _require(motion.get('reference_kind') in ('synthetic_exact', 'reviewed_motion'), 'Unsupported motion reference')
    frames = scoring.get('rigid_frame_policy')
    identities = read(case/'public/target_identities.json') if (case/'public/target_identities.json').exists() else None
    _require(frames == rigid_frame_policy(contract, read(case/'public/observations.json'), identities), 'Metric anchors differ from public exposure rule')
    _require(not frames['anchors'] or motion['reference_kind'] != 'reviewed_motion', 'Reviewed rigid anchor-frame uncertainty propagation is not implemented')
    bindings = {b['target_id']: b for b in capture['bindings']}
    for tid, anchor in frames['anchors'].items():
        b = bindings.get(tid)
        _require(b is not None and any(a <= anchor <= z for a, z in b.get('active_intervals', [[b['times'][0], b['times'][-1]]])), 'Reference absent at public anchor: ' + tid)
    cameras = load_cameras(case)
    visible = {split: set() for split in ('novel_view', 'novel_time', 'novel_view_time')}
    for view in scoring.get('views', []):
        _require(view.get('reference_kind') in ('synthetic_exact', 'reviewed_image'), 'Unsupported RGB reference')
        camera_for_view(view, cameras)
        path = case/'private'/view['rgb']
        _require(path.resolve().is_relative_to((case/'private').resolve()), 'Reference RGB escapes private directory')
        _require(file_record(path)['sha256'] == view.get('rgb_sha256'), 'Missing/stale RGB checksum')
        with Image.open(path) as image:
            shape = image.size
        for tid, name in view.get('target_masks', {}).items():
            path = case/'private'/name
            _require(path.resolve().is_relative_to((case/'private').resolve()), 'Mask escapes private directory')
            with Image.open(path) as image:
                _require(image.size == shape, 'Mask/RGB dimensions differ')
                if np.asarray(image.convert('L')).any():
                    visible[view['split']].add(tid)
    targets = {t['target_id'] for t in contract['targets']}
    _require(all(tids == targets for tids in visible.values()), 'Every required target needs supported masks in all three held-out splits')
    if scoring['weights'].get('interaction', 0) > 0:
        policy = scoring.get('interaction_policy')
        records = scoring.get('interactions', [])
        _require((policy and policy.get('reference_kind') in ('synthetic_exact', 'reviewed_motion')) or
                 (records and all(r.get('reference_kind') in ('synthetic_exact', 'reviewed_surface', 'reviewed_motion') for r in records)), 'Unsupported interaction references')
    if scoring['weights'].get('context', 0) > 0:
        support = scoring.get('context', {})
        _require(support.get('required') is True and support.get('reference_kind') in ('synthetic_exact', 'reviewed_surface'), 'Unsupported surroundings reference')
        _require(all(view.get('context_mask') for view in scoring['views']), 'Missing surroundings support masks')
    qualification = case/'private/qualification.json'
    if qualification.exists():
        pending = read(qualification).get('gaps', [])
        reference_gaps = [gap.get('code', '') for gap in pending if any(word in gap.get('code', '') for word in ('reference', 'support_unreviewed', 'photographic_renderer'))]
        _require(not reference_gaps, 'Pending source/reference admission: ' + ', '.join(reference_gaps))
    return {'targets': sorted(targets), 'heldout_splits': sorted(visible), 'reference_assets': len(assets)}


def _supported_reference_support(case, contract, scoring):
    """Validate approved observations and fixed weighted coverage without rendering."""
    from caesrbench.tasks.d2_reconstruction.evaluation import evaluate, InvalidSubmissionError
    from caesrbench.tasks.d2_reconstruction.supported_evaluation import checked_file
    from caesrbench.tasks.d2_reconstruction.supported_images import load_supported_images
    from caesrbench.tasks.d2_reconstruction.supported_motion import observation_id
    case = Path(case)
    _require(read(case/'public/scene_contract.json') == contract and read(case/'private/scoring.json') == scoring,
             'Reference admission arguments differ from bound case')
    try:
        evaluate(None, case)
    except InvalidSubmissionError:
        pass  # Production dispatch checks all reference bytes before this error.
    else:
        raise ValueError('Malformed prediction did not stop at reference preflight')
    path = checked_file(case/'private', scoring['images'])
    images = load_supported_images(path, case_dir=case)
    targets = set(scoring['target_weights'])
    masks = {m['target_id'] for v in images['views'] for m in v['masks']}
    _require(masks == targets, 'Every weighted target requires nonempty reviewed image support')
    occlusions = sum(len(v['occlusions']) for v in images['views'])
    _require(not scoring['weights'].get('interaction') or occlusions > 0, 'Missing reviewed ordinal interaction support')
    coverage = dict(targets=sorted(targets), masks_by_target={t:sum(m['target_id']==t for v in images['views'] for m in v['masks']) for t in targets},
                    ordinal_regions=occlusions, heldout_splits=sorted({v['split'] for v in images['views']}))
    if contract['task_id'] in ('D2.3', 'D2.4'):
        required = targets-{'t_object'} if contract['task_id'] == 'D2.3' else targets
        observations = {observation_id(v,m):m['target_id'] for v in images['views'] for m in v['landmarks'] if m['eligible']}
        temporal = {observations[p['start']] for p in scoring['image_motion_policy']['temporal_pairs']}
        _require(required <= set(observations.values()) and required <= temporal,
                 'Missing weighted image landmark or temporal target support')
        coverage.update(image_motion_targets=sorted(required), image_temporal_targets=sorted(temporal))
        # D2.3 production preflight additionally replays its fixed 540 object
        # fiducials and 531 pairs under the explicitly nominal adapter.
    elif scoring.get('scene_appearance'):
        from caesrbench.tasks.d2_reconstruction.traffic_scene_admission import reference_admission
        coverage['scene_appearance'] = reference_admission(case, contract, scoring)
        lidar = read(checked_file(case/'private', scoring['nominal_lidar']))
        _require(any(row['target_id'] == '__context__' for row in lidar['records']), 'Missing nominal static context geometry')
    else:
        from caesrbench.tasks.d2_reconstruction.supported_context_rgb import validate_context_rgb_reference
        context_path = checked_file(case/'private', scoring['context_rgb'])
        context = validate_context_rgb_reference(read(context_path), context_path.parent,
                                                 case_sha256=scoring['source_case_sha256'])
        _require(context['complete'] and len(context['accepted_cells']) == 5 and
                 all(n > 0 for n in context['supported_pixels'].values()), 'Five-cell context review is incomplete')
        lidar = read(checked_file(case/'private', scoring['nominal_lidar']))
        _require(any(row['target_id'] == '__context__' for row in lidar['records']), 'Missing nominal static context geometry')
        coverage['context'] = {k:context[k] for k in ('complete','accepted_cells','supported_pixels','cell_weights')}
    return dict(metric_version=scoring['version'], coverage=coverage, surface_claim=scoring['surface_claim'],
                complete_hidden_surfaces_scored=False,
                physical_accuracy_bound_claimed=False,
                limitation='Only approved image-supported or nominal recorded-measurement agreement; fitted scenes are predictions. Scientific calibration, public recovery and final route admission remain separate.')


def _evidence(manifest, kind):
    record = manifest.get('evidence', {}).get(kind)
    _require(record is not None, 'Missing evidence package: ' + kind)
    path = checked_path(record)
    value = read(path)
    scoring = read(Path(manifest['case'])/'private/scoring.json')
    supported = _supported_metric(scoring, manifest['task_id'])
    expected_version = SUPPORTED_EVIDENCE_VERSION if supported else EVIDENCE_VERSION
    _require(value.get('version') == expected_version and value.get('kind') == kind, 'Evidence schema/kind mismatch')
    if supported:
        _require(value.get('metric_version') == scoring['version'], 'Evidence metric version mismatch')
    _require(value.get('bindings') == expected_bindings(manifest), 'Evidence belongs to different case/controller/settings/resources')
    paths = {name: checked_path(item, path.parent) for name, item in value.get('artifacts', {}).items()}
    _require(paths, 'Evidence requires actual measured artifacts, not passed flags')
    return value, paths


def _repeat_metrics_match(first, second, field=None):
    """Keep identities exact; permit only declared CUDA measurement tolerances."""
    if isinstance(first, dict):
        return isinstance(second, dict) and first.keys() == second.keys() and all(
            _repeat_metrics_match(value, second[key], key) for key, value in first.items())
    if isinstance(first, list):
        return isinstance(second, list) and len(first) == len(second) and all(
            _repeat_metrics_match(a, b, field) for a, b in zip(first, second))
    if field in ('score', 'rgb_mae') and type(first) in (int, float) and type(second) in (int, float):
        tolerance = 1e-6 if field == 'score' else 1/255
        return math.isfinite(first) and math.isfinite(second) and math.isclose(
            first, second, rel_tol=0., abs_tol=tolerance)
    return type(first) is type(second) and first == second


def _supported_capture(path, case):
    from caesrbench.domains.reconstruction_capture import validate_reconstruction
    capture = read(path)
    validate_reconstruction(capture, read(case/'public/scene_contract.json'), read(case/'public/assets.json'))
    return capture


def _supported_render_images(paths, names, scoring, case):
    """Replay actual CUDA receipts and full camera inventory, without rendering."""
    from collections import Counter
    from PIL import Image
    from caesrbench.tasks.d2_reconstruction.supported_evaluation import checked_file
    from caesrbench.tasks.d2_reconstruction.supported_context_rgb import validate_context_rgb_reference
    _require(type(names) is list and names and len(set(names)) == len(names), 'Measured render batch receipts required')
    manifest = read(checked_file(case/'private', scoring['images']))
    # Scene appearance replaces legacy actor RGB; interaction uses depth only.
    views = ([] if scoring.get('scene_appearance') else
             [v for v in manifest['views'] if v['masks'] or v['occlusions']])
    if scoring.get('context_rgb'):
        path = checked_file(case/'private', scoring['context_rgb'])
        coverage = validate_context_rgb_reference(read(path), path.parent, case_sha256=scoring['source_case_sha256'])
        _require(coverage['complete'], 'Context render support is incomplete')
        views += coverage['views']
    if scoring.get('scene_appearance'):
        from caesrbench.tasks.d2_reconstruction.traffic_scene_appearance import validate_reference
        path = checked_file(case/'private', scoring['scene_appearance'])
        coverage = validate_reference(read(path), path.parent,
            contract=read(case/'public/scene_contract.json'),
            observations=read(case/'public/observations.json'))
        _require(coverage['complete'], 'Scene render support is incomplete')
        views += [dict(view, camera=dict(view['camera'], id=cid))
                  for cid, view in coverage['views'].items()]
    def key(camera, width, height):
        # Match the production renderer's camera serialization; exposure time
        # and dimensions are retained separately by the source image inventory.
        camera = {k:camera[k] for k in ('id','fx','fy','cx','cy','skew','distortion','world_from_camera')}
        return json.dumps(dict(camera=camera,width=width,height=height),sort_keys=True)
    expected = Counter(key(v['camera'],v['camera']['width'],v['camera']['height']) for v in views)
    images = {}
    for name in names:
        path = paths[name]
        receipt = read(path)
        proof = receipt['proof']
        _require(proof.get('device') == 'CUDA' and proof.get('blender_version') in ('4.5.3','4.5.3 LTS')
                 and proof.get('settings') == scoring['render_settings'], 'Wrong measured CUDA renderer/settings')
        _require(proof.get('jobs') == len(receipt['views']), 'Incomplete CUDA receipt')
        for view in receipt['views']:
            relative = Path(view['image'])
            _require(not relative.is_absolute() and len(relative.parts) == 1, 'Render image must be a sibling of its receipt')
            image = path.parent/relative
            _require(not any(p.is_symlink() for p in (image,*image.parents)), 'Linked render evidence')
            _require(file_record(image)['sha256'] == view['sha256'], 'Changed CUDA image bytes')
            with Image.open(image) as opened:
                _require(opened.size == (view['width'],view['height']), 'CUDA image dimensions differ')
            images.setdefault(key(view['camera'],view['width'],view['height']),[]).append(image)
    _require(Counter({k:len(v) for k,v in images.items()}) == expected, 'CUDA camera/calibration inventory differs from scored observations')
    return images


def _supported_repeatability(manifest, scoring, value, paths):
    import numpy as np
    from PIL import Image
    case = Path(manifest['case'])
    scores = [read(paths[k]) for k in ('scores','repeat_scores')]
    for score in scores:
        _score(score,scoring,manifest['task_id'])
    first = _supported_capture(paths['capture'],case)
    second = _supported_capture(paths['repeat_capture'],case)
    _require(first == second and file_record(paths['capture']) == file_record(paths['repeat_capture']),
             'Repeated supported control uses different numeric reconstruction')
    # These are predictions. No fitted asset equality or perfect-score claim.
    images = [_supported_render_images(paths,value[key],scoring,case)
              for key in ('render_batches','repeat_render_batches')]
    deltas = {k:abs(scores[0]['components'][k]['score']-scores[1]['components'][k]['score'])
              for k,w in scoring['weights'].items() if w>0}
    _require(max(deltas.values()) <= 1e-6, 'Repeated supported component exceeds CUDA tolerance')
    maximum = 0.; count = 0
    for key, originals in images[0].items():
        for a,b in zip(originals,images[1][key]):
            _require(a.resolve() != b.resolve(), 'Repeated CUDA images must be distinct artifacts')
            with Image.open(a) as aa, Image.open(b) as bb:
                x,y = np.asarray(aa.convert('RGB'),dtype=float),np.asarray(bb.convert('RGB'),dtype=float)
            maximum = max(maximum,float(np.abs(x-y).mean()/255)); count += 1
    _require(count>0 and maximum<=1/255, 'Repeated supported CUDA image exceeds RGB tolerance')
    return dict(prediction_score=scores[0]['overall_score'],synthetic_exact_oracle=False,
                source_fit_is_truth=False,repeat_image_pairs=count,repeat_image_mae_max=maximum,
                component_absolute_deltas=deltas,
                limitation='Repeatability of a valid prediction against approved observations; no complete hidden-surface or physical-accuracy bound.')


def _supported_calibration(manifest, scoring, value, paths, plan):
    _require(plan.get('metric_version') == scoring['version'], 'Calibration plan metric differs')
    required = {k for k,w in scoring['weights'].items() if w>0}
    case = Path(manifest['case']); seen = set(); measurements = []
    captures, renders = {}, set()
    def capture_for(name):
        path = paths[name]
        key = str(path), file_record(path)['sha256']
        if key not in captures:
            captures[key] = _supported_capture(path,case)
        return captures[key]
    def verify_renders(names):
        _require(type(names) is list and names, 'Measured render batch receipts required')
        key = tuple((str(paths[name]),file_record(paths[name])['sha256']) for name in names)
        if key not in renders:
            _supported_render_images(paths,names,scoring,case)
            renders.add(key)
    for control in value.get('controls',[]):
        component = control['component']
        _require(component in required, 'Unknown calibration component')
        score,baseline = (read(paths[control[k]]) for k in ('scores','baseline_scores'))
        for report in (score,baseline):
            _score(report,scoring,manifest['task_id'])
        candidate,reference = (capture_for(control[k]) for k in ('capture','baseline_capture'))
        _require(candidate != reference, 'Adverse control does not change its measured baseline reconstruction')
        for key in ('render_batches','baseline_render_batches'):
            verify_renders(control[key])
        drop = baseline['components'][component]['score']-score['components'][component]['score']
        _require(drop>1e-6, 'Measured adverse control does not distinguish its baseline beyond CUDA tolerance: '+component)
        measurements.append(dict(component=component,baseline_credit=baseline['components'][component]['score'],
            adverse_credit=score['components'][component]['score'],credit_drop=drop,
            baseline_scores=descriptor(paths[control['baseline_scores']]),scores=descriptor(paths[control['scores']])))
        seen.add(component)
    _require(seen == required, 'Missing adverse controls for mandatory components')
    return dict(covered_components=sorted(seen),measurements=measurements,rationale=plan['rationale'],
                limitations=plan['limitations'],interpretation='Measured drop from each matching baseline; no perfect fitted oracle, hidden-data scale tuning, or model-quality threshold.')


def _oracle(manifest, scoring):
    import numpy as np
    from PIL import Image
    value, paths = _evidence(manifest, 'oracle')
    if _supported_metric(scoring, manifest['task_id']):
        return _supported_repeatability(manifest, scoring, value, paths)
    scores = [read(paths[name]) for name in ('scores', 'repeat_scores')]
    exact = all(item.get('reference_kind') == 'synthetic_exact' for item in scoring['geometry'].values()) and scoring['motion'].get('reference_kind') == 'synthetic_exact' and all(item.get('reference_kind') == 'synthetic_exact' for item in scoring['views'])
    for score in scores:
        total = _score(score, scoring, manifest['task_id'])
        if exact:
            _require(total >= 99.999, 'Exact-reference oracle is not perfect')
    capture = read(paths['capture'])
    case = Path(manifest['case'])
    _require(capture.get('assets') == read(case/'private/reference_assets.json') and
             capture.get('animation') == read(case/'private/reference_capture.json'), 'Oracle capture does not contain exact admitted references')
    pairs = value.get('image_pairs', [])
    _require(pairs, 'No representative repeated GPU image evidence')
    _require(len({name for pair in pairs for name in pair}) == 2*len(pairs), 'Repeated GPU images must be distinct artifacts')
    for key, weight in scoring['weights'].items():
        if weight > 0:
            _require(math.isclose(scores[0]['components'][key]['score'], scores[1]['components'][key]['score'], abs_tol=1e-6), 'Repeated full judge component differs: '+key)
    _require(_repeat_metrics_match(scores[0]['components']['appearance'].get('splits'), scores[1]['components']['appearance'].get('splits')), 'Repeated held-out view/target metrics differ')
    maximum = 0.
    for first, second in pairs:
        a = np.asarray(Image.open(paths[first]).convert('RGB'), dtype=float)
        b = np.asarray(Image.open(paths[second]).convert('RGB'), dtype=float)
        _require(a.shape == b.shape, 'Repeated GPU image dimensions differ')
        maximum = max(maximum, float(np.abs(a-b).mean()/255))
    _require(maximum <= 1/255, 'Repeated CUDA render exceeds one RGB code-value mean difference')
    return {'oracle_score': scores[0]['overall_score'], 'repeat_image_mae_max': maximum,
            'synthetic_exact_oracle': exact,
            'reference_component_scores': {key: item.get('score') for key, item in scores[0]['components'].items()},
            'limitation': 'Real-photo reference rendering bias must retain its independently admitted support and calibration limitations'}


def _calibration(manifest, scoring):
    value, paths = _evidence(manifest, 'calibration')
    plan = read(paths['plan'])
    _require(plan.get('scales') == effective_scales(scoring) and plan.get('weights') == scoring['weights'], 'Calibration plan is for other effective scales/weights')
    required = {key for key, weight in scoring['weights'].items() if weight > 0}
    _require(type(plan.get('rationale')) is str and plan['rationale'].strip() and
             type(plan.get('limitations')) is list and all(type(v) is str for v in plan['limitations']),
             'Calibration must record policy rationale and remaining measurement limits')
    if _supported_metric(scoring, manifest['task_id']):
        return _supported_calibration(manifest, scoring, value, paths, plan)
    seen = set()
    measurements = []
    for control in value.get('controls', []):
        component = control['component']
        _require(component in required, 'Unknown calibration component')
        score = read(paths[control['scores']])
        _score(score, scoring, manifest['task_id'])
        candidate = read(paths[control['capture']])
        _require(candidate.get('version') == 'd2-reconstruction-v1', 'Control numeric capture missing')
        from caesrbench.domains.reconstruction_capture import validate_reconstruction
        case = Path(manifest['case'])
        validate_reconstruction(candidate, read(case/'public/scene_contract.json'), read(case/'public/assets.json'))
        reference_context = read(case/'private/reference_context.json') if scoring.get('context', {}).get('required') else None
        _require(candidate.get('assets') != read(case/'private/reference_assets.json') or candidate.get('animation') != read(case/'private/reference_capture.json') or candidate.get('context') != reference_context, 'Control does not perturb the reference reconstruction')
        drop = 1 - score['components'][component]['score']
        _require(drop > 0, 'Measured adverse control does not distinguish component: ' + component)
        measurements.append({'component': component, 'credit_drop': drop,
                             'scores': descriptor(paths[control['scores']])})
        seen.add(component)
    _require(seen == required, 'Missing adverse controls for mandatory components')
    return {'covered_components': sorted(seen), 'measurements': measurements,
            'rationale': plan['rationale'], 'limitations': plan['limitations'],
            'interpretation': 'Measured discrimination; no model-quality threshold or score tuning'}


def _pilot(manifest, scoring, *, execution_route=False):
    value, paths = _evidence(manifest, 'execution_route' if execution_route else 'hosted_pilot')
    report = read(paths['report'])
    expected_kind = 'official_route_validation' if execution_route else 'unofficial_agent_pilot'
    _require(report.get('task_id') == manifest['task_id'] and report.get('run_kind') == expected_kind, 'A real unofficial agent pilot is required, not a starter smoke' if not execution_route else 'Final admitted execution route has not been exercised')
    _require(report.get('submission_profile') == profile_id(manifest['task_id']) and
             report.get('stages') == list(STAGES) and 'build' not in report, 'Pilot used obsolete builder transport')
    _require(report.get('completed') is True and report.get('status') == 'evaluated', 'Pilot did not complete evaluation')
    _require(report.get('development_cleanup_confirmed') is True and all(report.get(role, {}).get('cleanup_confirmed') is True for role in ('judge',)), 'Pilot cleanup unconfirmed')
    _require(same_agent_settings(report.get('settings', {}), manifest['settings']), 'Pilot agent settings differ')
    _require(report.get('source_public_sha256') == manifest_digest(inventory(Path(manifest['case'])/'public', manifest['task_id'])), 'Pilot used different public case')
    # The admission module does not execute in the agent/build/judge pipeline;
    # adding it after an otherwise identical pilot need not invalidate that run.
    excluded = {'runtime/d2_reconstruction_release.py', 'runtime/d2_reconstruction_official.py'} if execution_route else ADMISSION_GLUE
    used = execution_sources(manifest['controller_root'], manifest['task_id'])
    pipeline = {k: manifest['controller_files'][k]['sha256'] for k in used if k not in excluded}
    _require(all(report.get('source_files', {}).get(k) == sha for k, sha in pipeline.items()), 'Pilot executed different controller sources')
    if not execution_route and report['source_files'].get('runtime/d2_reconstruction_stages.py') != manifest['controller_files']['runtime/d2_reconstruction_stages.py']['sha256']:
        old = paths['recovery_stages_source']
        _require(file_record(old)['sha256'] == report['source_files']['runtime/d2_reconstruction_stages.py'], 'Recovery stage source not bound to executed pilot')
        def function_bodies(path):
            return {node.name: ast.dump(node, include_attributes=False) for node in ast.parse(path.read_text()).body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ('runtime_files', '_provisioning_files')}
        _require(function_bodies(old) == function_bodies(Path(manifest['controller_root'])/'runtime/d2_reconstruction_stages.py'), 'Recovery pilot used different emitted stage workers')
    from caesrbench.runtime.d2_reconstruction_stages import public_interface
    delivered = paths['report'].parent/'public'
    _require(manifest_digest(inventory(delivered, manifest['task_id'])) == report.get('final_delivered_public_sha256'), 'Pilot delivered public archive changed')
    for name, data in public_interface(manifest['task_id']).items():
        if name.endswith('.py'):
            _require((delivered/name).read_bytes() == data, 'Pilot used different public SDK code: '+name)
    _require(report.get('private_files') == {k: v['sha256'] for k, v in manifest['private_files'].items()}, 'Pilot used different private references')
    for role in STAGES:
        setup = report['setup'] if role == 'development' else report[role]['setup']
        for field in ('active_seconds', 'execution'):
            _require(setup['allocation'][field] == manifest['resources'][role][field], 'Pilot resource mismatch: ' + role + '/' + field)
        _require(setup.get('ready') is True and setup.get('cuda') and setup.get('cpu_enforcement'), 'Missing measured isolated-stage resource evidence: ' + role)
        measured = setup.get('resources', {})
        execution = manifest['resources'][role]['execution']
        _require(str(measured.get('memory_max')) == str(execution['memory_mib']*1024**2), 'Measured memory limit differs: '+role)
        devices = [d for d in setup['cuda'].get('devices', []) if d.get('type') == 'CUDA']
        _require(len(devices) == execution['gpu_count'] and all('H100' in d.get('name', '') for d in devices), 'Missing measured H100 CUDA inventory: '+role)
        _require(setup.get('effective_renderer', {}).get('device') == 'CUDA', 'Stage warmup did not verify CUDA: '+role)
        if role != 'development':
            execution_result = report[role].get('execution', {})
            _require(execution_result.get('exit_code') == 0 and execution_result.get('cleanup_confirmed') is True,
                     'Stage process completion/cleanup missing: '+role)
    development = report['development']
    _require(development.get('status') == 'frozen' and development.get('reason') == 'agent_submitted', 'Pilot lacks explicit accepted submission')
    source = Path(value['accepted_source'])
    receipt = inspect_snapshot(source, manifest['task_id'])
    _require(receipt['digest'] == development['acceptance']['digest'] == development['snapshot']['digest'], 'Accepted pilot source digest differs')
    _require(report['judge'].get('submission_digest') == receipt['digest'], 'Judge did not stage accepted scene package')
    scores = read(paths['scores'])
    _require(scores == report['judge']['scores'], 'Independent judge report differs from pilot summary')
    _score(scores, scoring, manifest['task_id'])
    from caesrbench.runtime.compressed_artifact import inventory_hash
    from caesrbench.domains.reconstruction_capture import validate_reconstruction
    capture = read(paths['capture'])
    case = Path(manifest['case'])
    validate_reconstruction(capture, read(case/'public/scene_contract.json'), read(case/'public/assets.json'))
    _require(file_record(paths['capture']) == file_record(source/'reconstruction.json'),
             'Judged scene differs from accepted submission bytes')
    _require(inventory_hash({'report.json': file_record(paths['scores'])}) ==
             report['judge']['artifact']['transport']['inventory_sha256'], 'Pilot score differs from its isolated judge receipt')
    if execution_route:
        _require(report.get('admission', {}).get('mode') == 'validation' and
                 report['admission'].get('bindings') == expected_bindings(manifest), 'Execution route lacks matching admission receipt')
        _require(not report.get('provider_calls'), 'Execution route validation must not make live model calls')
        return {'stage_validation_score': scores['overall_score'], 'accepted_source_digest': receipt['digest']}
    provider = read(paths['provider_settings'])
    if 'agent_backend' in manifest:
        _require(provider.get('backend') == manifest['agent_backend'], 'Pilot agent backend differs')
    for key in ('provider', 'model', 'effort'):
        _require(provider.get(key) == manifest['settings'][key], 'Provider identity/settings mismatch: ' + key)
    _require(all(provider.get(key, 'missing') is None for key in ('max_requests', 'provider_call_seconds', 'account_testing_seconds')), 'Pilot provider limits differ from official settings')
    audit = read(paths['agent_audit'])
    _require(report.get('provider_calls') and type(audit.get('live_provider_requests')) is int and audit['live_provider_requests'] > 0, 'Missing live provider audit')
    responses = [event for event in audit.get('events', []) if event.get('kind') == 'model_response']
    _require(responses and all(event.get('model_identity_match') is True and event.get('requested_model') == manifest['settings']['model'] and event.get('returned_model') == manifest['settings']['model'] for event in responses), 'Provider response identity is not verified')
    return {'pilot_score': scores['overall_score'], 'accepted_source_digest': receipt['digest'],
            'measured_component_scores': {key: item.get('score') for key, item in scores['components'].items()},
            'raw_metrics_artifact': descriptor(paths['scores']), 'model_quality_threshold': None}


def readiness_report(manifest):
    """Inspect all gates and return concrete blockers; never render or execute submissions."""
    try:
        manifest = read(manifest) if isinstance(manifest, (str, Path)) else manifest
        _require(manifest.get('version') == VERSION and manifest.get('task_id') in TASKS, 'Invalid release manifest')
        _require(all(key in manifest for key in ('case', 'controller_root', 'public_files', 'private_files', 'controller_files', 'settings_basis', 'settings', 'resources')), 'Incomplete release manifest')
        _require(all(type(manifest[key]) is str for key in ('case', 'controller_root')) and all(type(manifest[key]) is dict for key in ('public_files', 'private_files', 'controller_files', 'settings_basis', 'settings', 'resources')), 'Malformed release binding fields')
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
        return {'version': VERSION, 'ready': False, 'official_run': False,
                'blockers': [{'gate': 'manifest', 'reason': str(error)}], 'checks': {}}
    checks, blockers = {}, []
    def check(name, operation):
        try:
            checks[name] = {'passed': True, 'details': operation()}
        except (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError) as error:
            checks[name] = {'passed': False}
            blockers.append({'gate': name, 'reason': str(error)})
    case, controller = Path(manifest['case']), Path(manifest['controller_root'])
    def binding_check():
        _require(manifest.get('bindings') == expected_bindings(manifest), 'Manifest bindings are stale')
        for name, path, source in [('public_files', case/'public', False), ('private_files', case/'private', False), ('controller_files', controller, True)]:
            _require(tree(path, source=source) == manifest[name], 'Changed/missing/added bound input: ' + name)
        loaded = Path(__file__).resolve().parents[1]
        for name in execution_sources(controller, manifest['task_id']):
            _require(file_record(controller/name) == file_record(loaded/name), 'Verifier uses different runtime source: ' + name)
        _require(d1_settings(checked_path(manifest['settings_basis'])) == manifest['settings'], 'Settings basis changed')
        if 'agent_backend' in manifest:
            validate_agent_backend(manifest['settings'], manifest['agent_backend'])
        _require(set(manifest['resources']) == set(STAGES), 'Obsolete or missing runtime stages')
        for role in STAGES:
            seconds = manifest['settings']['development_seconds'] if role == 'development' else None
            _require(allocation_disclosure(manifest['task_id'], role, active_seconds=seconds) == manifest['resources'][role], 'Resource policy changed: ' + role)
        return {'verified': True}
    check('immutable_bindings', binding_check)
    try:
        contract, scoring = read(case/'public/scene_contract.json'), read(case/'private/scoring.json')
    except (ValueError, OSError, KeyError, TypeError) as error:
        blockers.append({'gate': 'case', 'reason': str(error)})
    else:
        check('reference_admission', lambda: _reference_support(case, contract, scoring))
        check('oracle_repeatability', lambda: _oracle(manifest, scoring))
        check('scoring_calibration', lambda: _calibration(manifest, scoring))
        check('hosted_public_recovery', lambda: _pilot(manifest, scoring))
        check('official_execution_route', lambda: _pilot(manifest, scoring, execution_route=True))
    return {'version': VERSION, 'task_id': manifest['task_id'], 'ready': not blockers,
            'official_run': False, 'authorization_to_launch': False, 'manifest_sha256': digest(manifest),
            'blockers': blockers, 'checks': checks}


def all_tasks_readiness(manifests):
    reports = {task: readiness_report(value) for task, value in manifests.items()}
    missing = sorted(set(TASKS)-set(reports))
    mismatched = sorted(task for task, report in reports.items() if report.get('task_id') != task)
    return {'version': VERSION, 'ready': not missing and not mismatched and set(reports) == set(TASKS) and all(r['ready'] for r in reports.values()),
            'official_run': False, 'authorization_to_launch': False,
            'missing_tasks': missing, 'mismatched_tasks': mismatched, 'tasks': reports}


def freeze_release(manifest, output):
    report = readiness_report(manifest)
    if not report['ready']:
        raise ValueError('Release blocked: ' + '; '.join(row['gate']+': '+row['reason'] for row in report['blockers']))
    value = read(manifest) if isinstance(manifest, (str, Path)) else manifest
    payload = {'version': VERSION, 'manifest': value, 'readiness': report}
    with Path(output).open('x') as stream:
        json.dump(payload, stream, indent=2, allow_nan=False)
        stream.write('\n')
    return payload


def verify_release(path):
    """Recheck a frozen release at use time; a stored ready flag is insufficient."""
    payload = read(path)
    _require(payload.get('version') == VERSION and 'manifest' in payload, 'Invalid sealed release')
    _require(payload.get('readiness', {}).get('manifest_sha256') == digest(payload['manifest']), 'Sealed manifest digest mismatch')
    report = readiness_report(payload['manifest'])
    _require(report['ready'], 'Frozen release is no longer ready: ' + '; '.join(row['gate']+': '+row['reason'] for row in report['blockers']))
    return report


def resolve_admission(admission, *, task=None, case=None):
    """Trusted runner/stage entry gate; caller booleans never admit an execution."""
    _require(type(admission) is dict and set(admission) == {'mode', 'manifest'} and
             admission['mode'] in ('validation', 'official'), 'Invalid admitted-run request')
    path = Path(admission['manifest'])
    if admission['mode'] == 'official':
        report = verify_release(path)
        manifest = read(path)['manifest']
    else:
        manifest = read(path)
        report = readiness_report(manifest)
        # This model-free check is how final runtime evidence is obtained; it
        # cannot require its own not-yet-produced execution_route receipt.
        for gate in ('immutable_bindings', 'reference_admission'):
            _require(report.get('checks', {}).get(gate, {}).get('passed') is True,
                     'Admission validation blocked: '+gate)
    if task is not None:
        _require(manifest['task_id'] == task, 'Admission task differs from stage')
    if case is not None:
        _require(Path(manifest['case']).resolve() == Path(case).resolve(), 'Admission case differs from run')
    return manifest, {'mode': admission['mode'], 'manifest': str(path.resolve()),
                      'manifest_file': file_record(path), 'bindings': expected_bindings(manifest),
                      'manifest_sha256': digest(manifest)}


def validate_operational_public(public, manifest):
    """Run notices/budgets/SDK may change; source observations and labels may not."""
    root = Path(public)
    actual = inventory(root, manifest['task_id'])
    immutable = {name: item for name, item in manifest['public_files'].items()
                 if name not in ('TASK.md', 'budget.json') and not name.startswith('interface/')}
    _require(all(actual.get(name) == item for name, item in immutable.items()), 'Admitted public evidence differs from frozen case')
    _require(all(name in immutable or name in ('TASK.md', 'budget.json') or name.startswith('interface/') for name in actual), 'Unrecorded public evidence in admitted run')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--freeze', type=Path)
    parser.add_argument('--sealed', action='store_true', help='Reverify a previously frozen release')
    args = parser.parse_args(argv)
    report = verify_release(args.manifest) if args.sealed else readiness_report(args.manifest)
    if args.freeze:
        freeze_release(args.manifest, args.freeze)
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report['ready'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
