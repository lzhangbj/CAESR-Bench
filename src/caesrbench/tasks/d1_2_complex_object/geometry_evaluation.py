"""D1.2 observed-region geometry, with independent fit and score sample streams."""
import json
from pathlib import Path

import numpy as np

from caesrbench.domains.mesh_scene import validate_capture
from caesrbench.runtime.d1_profiles import profile_id
from caesrbench.tasks.d1_common.geometry import arrays, sample, Surface
from caesrbench.tasks.d1_common.evaluation import load_reference, camera_diagnostics
from caesrbench.tasks.d1_1_primitive_scene.geometry_alignment import apply
from .observed_region import ObservedRegion, VERSION as REGION_VERSION, soft_f
from .registration import register
from .scoring import summarize, VERSION


def evaluate_geometry(capture, case_root, *, sample_count=2000):
    root = Path(case_root)
    meta, ref = load_reference(root)
    profile = json.loads((root/'public/task_profile.json').read_text())
    observations = json.loads((root/'public/observations.json').read_text())
    if meta['task_id'] != 'D1.2' or profile['task_id'] != 'D1.2' or meta['reference_kind'] != 'mesh':
        raise ValueError('D1.2 requires an exact mesh reference')
    validate_capture(capture, [x['id'] for x in observations],
                     shared_intrinsics=profile['shared_intrinsics'], image_sizes=profile['image_sizes'])
    vertices, faces = arrays(capture)
    source_center = vertices.mean(0)
    source_unit = float(np.linalg.norm(np.ptp(vertices, axis=0)))
    surface = Surface((vertices-source_center)/source_unit, faces)
    reference_surface = Surface(ref['vertices'], ref['triangles'])
    points = ref['points']
    fit_ids = np.linspace(0, len(points)-1, min(1024, len(points)), dtype=int)
    fit_target = points[fit_ids]
    diagonal = float(meta['normalization_scale'])
    region = ObservedRegion(root, meta)
    from ..d1_common.metrics import geometry_bands
    bands = geometry_bands(diagonal)
    alignment = register(vertices, faces, fit_target, reference_surface, region, diagonal, bands,
                         target_normals=ref['normals'][fit_ids])
    transformed = apply(sample(vertices, faces, sample_count, seed=1702), alignment)
    eligible, outside = region.classify(transformed)
    precision_distance = reference_surface.distance(transformed)
    rng = np.random.default_rng(1703)
    target = points[rng.choice(len(points), min(sample_count, len(points)), replace=False)]
    local = ((target-alignment['translation']) @ np.asarray(alignment['rotation']))/alignment['scale']
    recall_distance = surface.distance((local-source_center)/source_unit)*alignment['scale']*source_unit
    rows = []
    for band, (precision, recall, f) in zip(bands, soft_f(precision_distance, recall_distance, eligible, outside, bands)):
        hp = float(((precision_distance <= band) & ~outside)[eligible].mean()) if eligible.any() else 0.
        hr = float((recall_distance <= band).mean())
        rows.append(dict(band=float(band), soft_precision=precision, soft_recall=recall, soft_f=f,
                         hard_precision=hp, hard_recall=hr, hard_f=2*hp*hr/(hp+hr) if hp+hr else 0.,
                         group_soft_recall={'0': recall}))
    report = dict(task_id='D1.2', profile=profile_id('D1.2'), status='evaluated_engineering',
                  official_run=False, scientific_admission=False, primary_score=None,
                  geometry_score_version=VERSION,
                  geometry_diagnostic=float(np.mean([x['soft_f'] for x in rows])),
                  bands=rows, alignment=alignment, camera_diagnostics=camera_diagnostics(capture, meta, alignment),
                  precision_coverage=float(eligible.mean()),
                  observed_region=dict(version=REGION_VERSION, eligible_samples=int(eligible.sum()),
                                       outside_frustum_samples=int(outside.sum()),
                                       unknown_samples=int((~eligible).sum()),
                                       depth_band_fraction=.0025, boundary_guard_pixels=1,
                                       reference_inputs_only=True),
                  recall_distance_mean=float(recall_distance.mean()), reference_kind='mesh',
                  sample_count=sample_count,
                  limitations=['Occluded submitted surface is unknown, not empty-space truth.',
                               'Bounded registration is not a proof of the global optimum.',
                               'Scientific admission is separate from score availability.'])
    return summarize(report, [x['id'] for x in meta['cameras']['hidden']])
