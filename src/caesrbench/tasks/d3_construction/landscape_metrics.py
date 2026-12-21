"""Public-only landscape compliance and bounded structured visual review.

Consumes trusted numeric captures. No private geometry or beauty render participates
in any measurement. All observations retain requirement IDs and mandatory failures.
"""
from pathlib import Path
import math
import numpy as np
from .evaluation import load_capture, sample_surface
from .evaluation_schedule import digest, schedule_coverage
from .landscape_policy import requirements, validate_landscape, schedule, policy_digest
from .static_spatial import AxisRayQueries, SpatialBudgetExceeded

EPS = 1e-6


def _inside(values, low, high):
    v = np.asarray(values)
    return (v >= np.asarray(low) - EPS) & (v <= np.asarray(high) + EPS)


def _grid(low, high, counts):
    return [[float(x), float(y)] for x in np.linspace(low[0], high[0], counts[0])
            for y in np.linspace(low[1], high[1], counts[1])]


def numeric_checks(state, register=None):
    p = (register or requirements())['policy']
    rows = []
    # The qualified 2M-triangle landscape envelope needs more than the generic
    # 1B projected triangle tests. Keep a finite 16B work ceiling, independently
    # bounded by the isolated judge's 1,800-second / 32 GiB allocation.
    rays = AxisRayQueries({'actual': state}, max_triangle_tests=16_000_000_000)
    clouds = {}

    def row(req, name, component, passed, value):
        rows.append(dict(requirement_id=req, measurement=name, component=component,
                         quality=float(bool(passed)), passed=bool(passed), observed=value))

    def profile(region, uv, axis=2, interval=(-2., 5.)):
        return rays.profiles('actual', [region], axis, uv, interval)

    def cloud(region):
        if region not in clouds:
            clouds[region] = sample_surface(state[region], p['geometry_samples'], p['seed'])
        return clouds[region]

    def bounds(region):
        mesh = state[region]
        # Unused vertices and zero-area triangles cannot manufacture extents.
        tri = mesh['vertices'][mesh['triangles']]
        area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) / 2
        good = tri[area > 1e-12]
        if not len(good):
            raise ValueError('Degenerate semantic surface: ' + region)
        return good.min(axis=(0, 1)), good.max(axis=(0, 1)), float(area.sum())

    expected = {'terrain', 'soil_base', 'groundcover'} | {o['id'] for o in p['objects']}
    if set(state) != expected:
        return dict(complete=True, passed=False, rows=[], failure='semantic_inventory_mismatch',
                    components=dict(geometry_layout=0., required_content=0., physical_coherence=0.))
    try:
        site = p['site']
        lo, hi, _ = bounds('terrain')
        target = np.array(site['terrain_xy_m'])
        row('terrain', 'site_extent', 'geometry_layout',
            np.all(np.abs(np.array([lo[:2], hi[:2]]) - target) <= site['extent_tolerance_m'] + EPS),
            [lo.tolist(), hi.tolist()])
        samples = site['terrain_samples']
        h = profile('terrain', [s['xy_m'] for s in samples])
        errors = [abs(float(z) - s['height_m']) if ok else None
                  for s, z, ok in zip(samples, h['high'], h['occupied'])]
        row('terrain', 'public_contours_sections', 'geometry_layout',
            all(e is not None and e <= s['tolerance_m'] + EPS for e, s in zip(errors, samples)), errors)
        grid = _grid(target[0] + .03, target[1] - .03, site['coverage_grid'])
        ground = profile('terrain', grid)
        row('terrain', 'surface_coverage', 'required_content', ground['occupied'].mean() >= site['minimum_coverage'],
            float(ground['occupied'].mean()))
        pts = cloud('terrain')
        xy = np.array([s['xy_m'] for s in samples]); z = np.array([s['height_m'] for s in samples])
        tol = np.array([s['tolerance_m'] for s in samples])
        distance = np.linalg.norm(pts[:, None, :2] - xy[None, :, :], axis=2)
        lower = np.max(z - tol - site['interpolation_max_slope'] * distance, axis=1)
        upper = np.min(z + tol + site['interpolation_max_slope'] * distance, axis=1)
        permitted = _inside(pts[:, 2], lower, upper) & _inside(pts[:, 2], *site['height_range_m'])
        row('terrain', 'bounded_interpolation', 'geometry_layout', permitted.all(), float(permitted.mean()))
        lo, hi, _ = bounds('soil_base')
        base = np.array(site['soil_bounds_m'])
        # Soil includes the perimeter skirt up to the terrain; upper Z is not slab thickness.
        actual = np.r_[lo, hi[:2]]; wanted = np.r_[base[0], base[1, :2]]
        row('soil', 'base_extent', 'geometry_layout', np.all(np.abs(actual - wanted) <= site['soil_tolerance_m'] + EPS), actual.tolist())
        bottom = profile('soil_base', grid)
        row('soil', 'base_surface', 'required_content',
            bottom['occupied'].all() and np.all(np.abs(bottom['low'] - base[0, 2]) <= site['soil_tolerance_m'] + EPS),
            float(bottom['occupied'].mean()))
        side_checks = []
        for axis in (0, 1):
            other = 1 - axis
            for side in (0, 1):
                coordinates = np.linspace(target[0, other] + .03, target[1, other] - .03, 17)
                terrain_xy = [[float(target[side, axis]), float(v)] if axis == 0 else [float(v), float(target[side, axis])] for v in coordinates]
                tops = profile('terrain', terrain_xy)
                for level in (0., .5, 1.):
                    # Check vertical boundary from slab top to just below submitted ground.
                    zs = base[1, 2] + level * (tops['high'] - .04 - base[1, 2])
                    uv = [[float(v), float(z)] for v, z in zip(coordinates, zs)]
                    hit = profile('soil_base', uv, axis=axis,
                                  interval=(target[side, axis] - .08, target[side, axis] + .08))
                    side_checks.extend((hit['occupied'] & tops['occupied']).tolist())
        row('soil', 'skirt_continuity', 'physical_coherence', np.mean(side_checks) >= .95, float(np.mean(side_checks)))
        for obj in p['objects']:
            name = obj['id']; lo, hi, area = bounds(name); dims = hi - lo
            pts = cloud(name)
            eig = np.linalg.eigvalsh(np.cov(pts.T))
            voxels = len(np.unique(np.floor(pts / obj['voxel_size_m']), axis=0))
            present = area >= obj['minimum_surface_area_m2'] and eig[0] >= obj['minimum_covariance_eigenvalue_m2'] and voxels >= obj['minimum_occupied_voxels']
            row(name, 'nonempty_3d_content', 'required_content', present,
                dict(area_m2=area, covariance_eigenvalues_m2=eig.tolist(), occupied_surface_voxels=voxels))
            center = (lo + hi)[:2] / 2
            row(name, 'placement', 'geometry_layout', np.all(np.abs(center - obj['center_xy_m']) <= np.array(obj['placement_half_width_m']) + EPS), center.tolist())
            desired = np.array(obj['dimensions_m']); t = obj['dimension_relative_tolerance']
            row(name, 'dimensions', 'geometry_layout', _inside(dims, desired * (1 - t), desired * (1 + t)).all(), dims.tolist())
            uv = _grid(lo[:2] + .02, hi[:2] - .02, (9, 9))
            hits = profile(name, uv); terrain = profile('terrain', uv)
            both = hits['occupied'] & terrain['occupied']; gaps = hits['low'][both] - terrain['high'][both]
            support_fraction = float(both.sum() / max(1, hits['occupied'].sum()))
            foot = pts[np.argsort(pts[:, 2], kind='stable')[:64]]
            foot_ground = profile('terrain', foot[:, :2].tolist())
            foot_gaps = foot[:, 2][foot_ground['occupied']] - foot_ground['high'][foot_ground['occupied']]
            contact = bool((len(gaps) and _inside(gaps, *obj['support_gap_m']).any()) or
                           (len(foot_gaps) and _inside(foot_gaps, *obj['support_gap_m']).any()))
            embed = bool(len(gaps) and gaps.min() >= obj['support_gap_m'][0] - .20 - EPS)
            row(name, 'support_embedment', 'physical_coherence', contact and embed and support_fraction >= .8,
                dict(supported_fraction=support_fraction, signed_gaps_m=gaps.tolist(), foot_gaps_m=foot_gaps.tolist()))
            planting = obj['planting']
            if planting:
                heights = hits['high'][both] - terrain['high'][both]
                coverage = float(both.mean()); height = float(np.quantile(heights, planting['height_quantile'])) if len(heights) else 0.
                spread = float(np.quantile(pts[:, 2], .95) - np.quantile(pts[:, 2], .05))
                row(name, 'planting_coverage_height', 'required_content',
                    coverage >= planting['minimum_coverage'] and bool(_inside(height, *planting['height_range_m'])) and spread >= planting['minimum_vertical_span_m'],
                    dict(coverage=coverage, height_quantile_m=height, vertical_span_m=spread))
        gc = p['groundcover']; pts = cloud('groundcover')
        occupied_voxels = len(np.unique(np.floor(pts / gc['voxel_size_m']), axis=0))
        for i, zone in enumerate(gc['zones']):
            low, high = np.array(zone[:2]), np.array(zone[2:])
            counts = np.maximum(2, np.ceil((high - low) / gc['grid_spacing_m']).astype(int))
            uv = _grid(low, high, counts)
            hits = profile('groundcover', uv); terrain = profile('terrain', uv)
            both = hits['occupied'] & terrain['occupied']; heights = hits['high'][both] - terrain['high'][both]
            coverage = float(both.mean()); height = float(np.quantile(heights, .75)) if len(heights) else 0.
            selected = pts[((pts[:, :2] >= low) & (pts[:, :2] <= high)).all(axis=1)]
            spread = float(np.ptp(selected[:, 2])) if len(selected) else 0.
            # Relative vertical thickness prevents a sloping flat carpet from passing.
            thickness = hits['high'][both] - hits['low'][both]
            if 'local_3d' in gc:
                from .landscape_planting import local_structure
                structure=local_structure(pts,zone,gc['local_3d'])
                structure_ok=structure['passed'];structure_observed={'local_3d':structure}
            else:
                structure_ok=bool(len(thickness) and np.quantile(thickness, .75) >= gc['minimum_vertical_span_m'])
                structure_observed={'thickness_passed':structure_ok}
            row('groundcover', 'planting_zone_' + str(i + 1), 'required_content',
                bool(_inside(coverage, *gc['coverage_range'])) and bool(_inside(height, *gc['height_range_m'])) and structure_ok and occupied_voxels >= gc['minimum_occupied_voxels'],
                dict(coverage=coverage, height_quantile_m=height, vertical_span_m=spread, occupied_surface_voxels=occupied_voxels, **structure_observed))
        trail = site['trail']
        uv = [[x + d, y] for x, y in trail['centerline_xy_m'] for d in np.linspace(-trail['half_width_m'], trail['half_width_m'], 5)]
        ground = profile('terrain', uv); blocked = ~ground['occupied']
        for name in expected - {'terrain', 'soil_base'}:
            hit = profile(name, uv)
            blocked |= hit['occupied'] & (hit['high'] > ground['high'] + trail['maximum_obstacle_height_m'])
        row('trail', 'corridor_clearance', 'physical_coherence', float((~blocked).mean()) >= trail['minimum_clear_fraction'], float((~blocked).mean()))
    except SpatialBudgetExceeded as exc:
        return dict(complete=False, passed=False, rows=rows, failure=str(exc), components={})
    except ValueError as exc:
        return dict(complete=True, passed=False, rows=rows, failure=str(exc),
                    components=dict(geometry_layout=0., required_content=0., physical_coherence=0.))
    components = {key: float(np.mean([r['quality'] for r in rows if r['component'] == key]))
                  for key in ('geometry_layout', 'required_content', 'physical_coherence')}
    return dict(complete=True, passed=all(r['passed'] for r in rows), rows=rows,
                components=components, triangle_tests=rays.tests)


def review_binding(record, spec):
    """The trusted review can never be replayed against a different submission."""
    return dict(contract_sha256=digest(spec), capture_sha256=digest(record),
                rubric_sha256=digest(spec['landscape_requirements']['visual_rubric']),
                views={q['query']['id'] + '/' + r['camera']: r['sha256']
                       for q in record['queries'] for r in q['renders']})


def visual_checks(review, record, spec):
    rubric = spec['landscape_requirements']['visual_rubric']
    incomplete = dict(complete=False, passed=False, components=dict(material_fidelity=None, visual_quality=None))
    if review is None:
        return dict(incomplete, reason='missing_trusted_visual_review')
    if not isinstance(review, dict) or review.get('version') != 'd3-landscape-review-v1' or review.get('binding') != review_binding(record, spec):
        raise ValueError('Visual review binding/schema mismatch')
    passes = review.get('passes', [])
    if len(passes) != rubric['review_protocol']['repetitions']:
        return dict(incomplete, reason='missing_review_repetition')
    values = {c['id']: [] for c in rubric['criteria']}; ids = set(); mandatory = False
    for repetition in passes:
        pass_id = repetition.get('id')
        if not isinstance(pass_id, str) or not pass_id or pass_id in ids:
            raise ValueError('Visual review pass identity')
        ids.add(pass_id)
        if not all(isinstance(repetition.get(k), str) and repetition[k].strip() for k in ('reviewer', 'backend_version')):
            raise ValueError('Visual reviewer provenance required')
        rows = repetition.get('judgments', [])
        if len(rows) != len(values) or {r.get('criterion_id') for r in rows} != set(values):
            return dict(incomplete, reason='visual_criterion_inventory')
        for row in rows:
            if type(row.get('mandatory_failure')) is not bool:
                raise ValueError('Visual mandatory-failure declaration required')
            mandatory |= row['mandatory_failure']
            if row.get('status') != 'measured' or row.get('quality') is None:
                return dict(incomplete, reason='unresolved_visual_judgment')
            quality = row['quality']
            if type(quality) not in (int, float) or not math.isfinite(quality) or not 0 <= quality <= 1:
                raise ValueError('Visual quality range')
            cited = row.get('views', [])
            if not cited or not set(cited) <= set(review['binding']['views']):
                raise ValueError('Visual observations must cite submitted views')
            if not isinstance(row.get('rationale'), str) or not row['rationale'].strip():
                raise ValueError('Visual observation rationale required')
            values[row['criterion_id']].append(quality)
    disagreement = max(max(v) - min(v) for v in values.values())
    if disagreement > rubric['review_protocol']['maximum_quality_disagreement']:
        return dict(incomplete, reason='visual_review_disagreement', maximum_disagreement=disagreement)
    components = {name: sum(c['weight'] * float(np.mean(values[c['id']])) for c in rubric['criteria'] if c['component'] == name)
                  for name in ('material_fidelity', 'visual_quality')}
    return dict(complete=True, passed=not mandatory, components=components,
                maximum_disagreement=disagreement, same_reviewer=len({r['reviewer'] for r in passes}) == 1,
                judgments=passes)


def validate_policy(spec, task_policy):
    validate_landscape(spec)
    policy = task_policy or {}
    if set(policy) - {'evaluation_schedule', 'visual_review'} or policy.get('evaluation_schedule') != schedule(spec):
        raise ValueError('Landscape requires its published schedule; no legacy metric overrides')


def validate_capture(record, states, spec):
    measured = schedule_coverage(record, schedule(spec), spec)
    if not measured['complete']:
        raise ValueError('Landscape capture coverage: ' + str(measured['reasons']))
    if record.get('blender') not in ('4.5.3', '4.5.3 LTS') or record.get('render_policy') != spec['render']:
        raise ValueError('Landscape capture runtime/render policy mismatch')
    if any(set(s) != set(spec['components']) for s in states.values()):
        raise ValueError('Landscape capture semantic inventory')
    return measured


from caesrbench.tasks.c1_scoring_adapters import category_d3


@category_d3
def evaluate_landscape(actual_dir, *, contract, task_policy):
    validate_policy(contract, task_policy)
    record, states = load_capture(actual_dir)
    coverage = validate_capture(record, states, contract)
    numerical = numeric_checks(states['static_scene'], contract['landscape_requirements'])
    visual = visual_checks(task_policy.get('visual_review'), record, contract)
    p = contract['landscape_requirements']['policy']
    components = {**numerical['components'], **visual['components']}
    complete = numerical['complete'] and visual['complete']
    score = 100 * sum(p['weights'][k] * components[k] for k in p['weights']) if complete else None
    passed = bool(complete and numerical['passed'] and visual['passed'] and score >= p['minimum_total_score'] and min(components.values()) >= p['minimum_component_quality'])
    return dict(task_id='D3.1', revision=p['revision'], official_score=None, benchmark_eligible=False,
                scoring_coverage=coverage, task_diagnostics=numerical, visual_assessment=visual,
                candidate_scoring=dict(version=p['version'], scoring_policy_sha256=policy_digest(contract),
                    complete=complete, candidate_score=score, candidate_success=passed,
                    components=components, mandatory_gates_passed=numerical['passed'] and visual['passed']),
                evaluation_schedule_sha256=digest(schedule(contract)),
                limitations=p['limitations'])
