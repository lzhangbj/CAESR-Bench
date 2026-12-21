"""Public current dress scoring contract and complete native capture schedule.

No reference surface, simulation recipe, private path or learned weights enter
the public bundle. Retrospective v1 results are not qualification of this route.
"""
from .dress import REVISION, STORY_TIMES, validity_policy

VERSION = REVISION
APPEARANCE_TIMES = (.3, 1.1, 1.9, 2.7, 3.5, 4.7)
CAMERAS = ('oblique', 'top')
WEIGHTS_SHA256 = '1e928944af0fa4f37ab4f27f2ba4ffc7aade75ba7ae7748296d501550fdb5969'
GATES = ('topology', 'rest_dimensions', 'sketch_fidelity', 'print_content',
         'physical_integrity', 'motion', 'scenario_response')


def policy():
    return dict(version=VERSION, status='native_candidate_pending_qualification',
        geometry=dict(scale_m=1.2, band_fractions=[.0025, .005, .01], samples_per_direction=2048,
            distance='area-uniform samples to exact opposite triangles; bidirectional soft F; no alignment or retiming'),
        appearance=dict(profile='d1-shared-metrics-v1', weights_sha256=WEIGHTS_SHA256,
            support='reference projected garment mask; same gray fill outside; no predicted support, alignment or color fit',
            times=list(APPEARANCE_TIMES), cameras=list(CAMERAS)),
        geometry_times=[i/10 for i in range(51) if i/10 not in STORY_TIMES],
        weights=dict(geometry=.5, appearance=.5),
        aggregation=dict(scenarios='equal', temporal='half mean plus half worst-20-percent mean', tail_fraction=.2),
        minimum_total_score=75., minimum_scenario_component=.60, minimum_frame_quality=.50,
        required_legacy_gates=list(GATES), validity=validity_policy(),
        printing='validity gate only; no direct weighted credit',
        limitations=['Sparse sketches do not uniquely determine hidden folds or intermediate motion; the private simulation is one target realization.',
            'No unseen speed or stop-time generalization is tested.',
            'Finite samples do not prove continuous collision freedom or material correspondence.'],
        official_run=False, benchmark_eligible=False)


def evaluation_schedule(spec):
    """One 153-state capture supplies both validity and 36 scored RGB images."""
    from .dress import PROFILE
    from .evaluation_schedule import digest, validate_schedule
    if spec.get('profile') != PROFILE:
        raise ValueError('Current native dress-v2 contract required')
    queries = [dict(id=f's{s}_t{i:02d}', time=i/10, controls={'scenario':s})
               for s in range(3) for i in range(51)]
    views = {q['id']: list(CAMERAS) if q['time'] in APPEARANCE_TIMES else [] for q in queries}
    groups = [dict(id=f'scenario{s}', weight=1/3,
                   queries=[q['id'] for q in queries if q['controls']['scenario']==s]) for s in range(3)]
    geometry = [dict(g, queries=[q for q in g['queries']
                     if int(q.rsplit('t', 1)[1])/10 not in STORY_TIMES]) for g in groups]
    appearance = [dict(g, queries=[q for q in g['queries'] if views[q]]) for g in groups]
    return validate_schedule(dict(version='d3-evaluation-schedule-v1', revision=VERSION,
        task_id='D3.4', contract_sha256=digest(spec), queries=queries, render_views=views,
        metric_groups=dict(geometry=geometry, appearance=appearance, local_structure=groups)), spec)
