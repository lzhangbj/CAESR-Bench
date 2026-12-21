"""Public authority for the separately versioned furnished-interior candidate.

Only dimensions, tolerances and measurement recipes live here, never a mesh or
private-reference distance target. Only the current six-view interior is supported.
"""
from copy import deepcopy
import math
from .contract import contract, validate_contract
from .evaluation_schedule import digest, validate_schedule

REVISION = 'workshop-interior-v2'
PROFILE = 'd3.2-workshop-interior-v2-candidate'
WEIGHTS = dict(geometry_layout=.30, completeness=.20, physical_coherence=.20,
               material_fidelity=.15, visual_quality=.15)
# center, outer dimensions, finish, support plane, recognizable construction.
FURNITURE = [
    ('bookshelf', [.95, 3.62, 1.03], [1.38, .58, 2.06], 'wood', 0., 'open shelving with at least four horizontal storage levels; faces -Y'),
    ('workbench', [4.80, 3.58, .415], [1.35, .61, .83], 'wood', 0., 'timber cabinet with worktop and visible storage fronts; faces -Y'),
    ('stool', [4.60, 2.50, .22], [.58, .59, .44], 'wood', 0., 'seat with at least three distinct supporting legs'),
    ('steel_shelf', [.40, 2.20, 1.07], [.59, .50, 2.14], 'steel_wood', 0., 'metal frame with at least four wood storage levels; faces +X'),
    ('tool_chest', [.40, 1.10, .30], [.60, .70, .60], 'painted_metal', 0., 'metal chest with at least three drawer fronts; faces +X'),
    ('desk', [5.50, 1.00, .44], [.75, .59, .88], 'steel_wood', 0., 'wood desktop with metal legs; faces -X'),
    ('barrel', [1.10, .65, .44], [.64, .64, .88], 'wood_iron', 0., 'round timber container with at least two metal hoops'),
    ('hammer', [4.55, 3.53, .86], [.32, .13, .06], 'wood_iron', .83, 'wood handle and metal head resting on the workbench'),
    ('saw', [4.8, 3.98, 1.60], [.65, .04, .25], 'wood_iron', None, 'wall-mounted toothed blade with wood handle; mounted to north wall'),
    ('ceiling_fixture', [3., 2., 2.75], [.72, .20, .10], 'painted_metal', None, 'ceiling-mounted worklight housing with light diffuser'),
]
# These are architectural dimensions, not hidden sampled reference geometry.
SHELL = [
    ('floor', [3, 2, -.06], [6, 4, .12], 'wood'),
    ('ceiling', [3, 2, 2.86], [6, 4, .12], 'plaster'),
    ('west_wall', [-.06, 2, 1.4], [.12, 4, 2.8], 'plaster'),
    ('east_wall', [6.06, 2, 1.4], [.12, 4, 2.8], 'brick'),
    ('south_wall_left', [1.25, -.06, 1.4], [2.5, .12, 2.8], 'plaster'),
    ('south_wall_right', [4.75, -.06, 1.4], [2.5, .12, 2.8], 'plaster'),
    ('south_lintel', [3, -.06, 2.5], [1, .12, .6], 'plaster'),
    ('north_wall_left', [1.1, 4.06, 1.4], [2.2, .12, 2.8], 'plaster'),
    ('north_wall_right', [4.9, 4.06, 1.4], [2.2, .12, 2.8], 'plaster'),
    ('north_sill', [3, 4.06, .6], [1.6, .12, 1.2], 'plaster'),
    ('north_lintel', [3, 4.06, 2.5], [1.6, .12, .6], 'plaster'),
    ('door', [3, -.02, 1.1], [.96, .10, 2.16], 'wood'),
    ('window', [3, 4.04, 1.7], [1.58, .06, .98], 'glass_wood'),
]
FINISHES = {
    'wood': 'warm brown worn timber with visible grain, matte finish; procedural or authored textures allowed',
    'plaster': 'warm off-white matte plaster with restrained surface variation',
    'brick': 'warm red-brown brick, grey mortar; nominal courses .225 x .075 m, mortar .006 m; +/-20% scale',
    'steel_wood': 'dark grey matte metal frame and warm brown timber surfaces',
    'painted_metal': 'muted blue-green painted metal, satin or matte; light diffuser off-white',
    'wood_iron': 'warm brown wood and dark grey metal; hammer/saw blades grey steel',
    'glass_wood': 'clear physical glass (2–6 mm) inside a brown timber frame; visible through to prescribed world background',
}


def is_interior(spec):
    return spec.get('task_id') == 'D3.2' and spec.get('profile') == PROFILE


def revision(spec=None):
    return REVISION


def objects():
    result = []
    for name, center, size, finish in SHELL:
        result.append(dict(id=name, quantity=1, center_m=center, dimensions_m=size,
                           position_tolerance_m=.02, dimension_tolerance_m=[.02]*3,
                           finish=finish, support_z_m=None, construction='complete physical assembly', major=True))
    for name, center, size, finish, support, shape in FURNITURE:
        result.append(dict(id=name, quantity=1, center_m=center, dimensions_m=size,
                           position_tolerance_m=.12 if support is not None else .025,
                           dimension_tolerance_m=[max(.015, .08*x) for x in size],
                           finish=finish, support_z_m=support, construction=shape, major=True))
    return result


def policy(spec=None):
    return dict(version='d3-interior-requirements-scoring-v1', revision=revision(spec), task_id='D3.2',
                objects=objects(), finishes=deepcopy(FINISHES), weights=deepcopy(WEIGHTS),
                surface_tolerance_m=.025, support_tolerance_m=.015,
                minimum_component_quality=.5, minimum_total_score=70.,
                clearance=dict(id='entry_aisle', bounds_m=[[2.55, .12, .05], [3.45, 3.20, 2.1]],
                               tolerance_m=.01),
                collision=dict(samples_per_object=128, penetration_tolerance_m=.01,
                               maximum_fraction=.03),
                completeness='Every required semantic assembly has nondegenerate 3D geometry, dimensions at least 50% of nominal, and area at least 10% of its outer box area. Every assembly is a mandatory gate. Visual construction checks also mandatory.',
                geometry_formula='Mean over objects of dimension and center band compliance, plus shell surface coverage. Each measurement is 1 in tolerance, falls linearly to 0 at three tolerances. Shell surfaces use a disclosed 5x5 grid on all six outer box faces.',
                physical_formula='Equal mean of declared support/mount contact, aisle clearance, and bounded pairwise penetration checks. Major structural failure is a mandatory gate.',
                mandatory_gates='Every required object must have measured presence within max(0.5m, three placement tolerances) of its declared center. Each dimension and center error must be no greater than three stated tolerances. All architectural boxes except door/window need at least 90% shell-grid coverage. Every support contact fraction must be at least 0.5; the aisle must be clear; no tested pair may exceed the penetration fraction. Both visual checklists must accept every construction/facing obligation.',
                sampling='Shell: 5x5 points at normalized coordinates -0.4,-0.2,0,0.2,0.4 on each of six outer faces. Penetration: 128 area-uniform surface samples, NumPy default_rng seed 734 per object/direction, parity containment and nearest triangle distance; this is a bounded screen, not exhaustive collision proof. Support: unique triangle vertices within 3mm of the relevant extreme face, rounded to 5 decimals, at most 128 evenly spaced indices, distance to actual supporting surface <=15mm; floor/bench contacts additionally obey the declared Z plane. Degenerate triangles with area <=1e-10 m2 and unused vertices cannot establish presence.',
                permitted_variation='Furniture joinery, leg cross-sections, shelf subdivisions, drawer details, timber grain, weathering and optional clutter may vary. Required facing, support and clearances still apply. No source textures are required.',
                optional_clutter='Map any optional objects with the nearest required parent assembly; its bounds must still comply and all its geometry is checked. Do not add unmapped objects.',
                visual_protocol='two-public-rubric-passes-v1', official_score=None, benchmark_eligible=False,
                calibration='engineering candidate thresholds; broader independent reconstruction and official qualification deferred')


def camera(name, position, target, focal=300.):
    def unit(v):
        n=math.sqrt(sum(x*x for x in v)); return [x/n for x in v]
    def cross(a,b): return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]
    forward=unit([b-a for a,b in zip(position,target)])
    right=unit(cross(forward,[0,0,1]));down=cross(forward,right)
    matrix=[[right[i],down[i],forward[i],position[i]] for i in range(3)]+[[0,0,0,1]]
    return dict(id=name, projection='perspective', width=512,height=512,fx=focal,fy=focal,cx=256.,cy=256.,skew=0.,distortion=[0.]*5,world_from_camera=matrix,clip_start=.01,clip_end=100.)


def scene_contract(*, version=2):
    if version != 2:raise ValueError('Only the current interior revision is supported')
    spec=contract('D3.2');spec['profile']=PROFILE
    spec['components']=[o['id'] for o in objects()]
    spec['cameras']=[camera('overview_north',[3,.20,1.75],[3,3.1,1.25],230),
                     camera('overview_south',[3,3.75,1.85],[3,.7,1.15],230),
                     camera('storage_detail',[2.2,1.0,1.55],[.75,2.9,1.1]),
                     camera('bench_detail',[3.5,2.4,1.45],[4.85,3.6,1.05]),
                     camera('ceiling_detail',[3,1,1.2],[3,2,2.75],240),
                     camera('saw_detail',[4.8,2.8,1.58],[4.8,3.98,1.6],650.)]
    spec['lighting']=dict(world=[.18,.22,.28],areas=[
        dict(position=[3,2,2.65],target=[3,2,0],energy=70.,size=1.2,color=[1.,1.,1.]),
        dict(position=[1.5,4.6,2.6],target=[3,1,1],energy=20.,size=1.5,color=[.80,.90,1.])])
    spec['evidence']=[dict(path=p,role='specification') for p in
        ['requirements.json','visual_rubric.json','furnishing_schedule.json','finish_schedule.json','architecture.json','geometry_reference/plan.svg','geometry_reference/elevations.svg','geometry_reference/sections.svg','component_appearance.json','NOTICE.txt']]
    spec['render']['samples']=256
    spec['limits'].update(package_bytes=64*1024**2,vertices=100000,triangles=200000,
                          objects=1024,bones=0,coordinate=32.)
    return validate_contract(spec)


def schedule(spec):
    q=[dict(id='rest',time=0.,controls={})]
    return validate_schedule(dict(version='d3-evaluation-schedule-v1',revision=revision(spec),task_id='D3.2',
        contract_sha256=digest(spec),queries=q,render_views={'rest':[c['id'] for c in spec['cameras']]},
        metric_groups={k:[dict(id='interior',weight=1.,queries=['rest'])] for k in ('geometry','appearance','local_structure')}),spec)


def task_policy(spec):
    return dict(interior=policy(spec), evaluation_schedule=schedule(spec))


def validate_policy(spec, value):
    if not is_interior(spec) or value != task_policy(spec):
        raise ValueError('Unpublished interior scoring policy or missing public schedule')
    expected=scene_contract(version=2)
    if 'category_scoring' in spec:
        from caesrbench.tasks.c1_scoring import from_contract
        expected['category_scoring']=from_contract(spec)
    if spec != expected:
        raise ValueError('Interior contract differs from published revision')
    return value


def bind_public_policy(public, spec, value):
    from pathlib import Path
    from .contract import read_json
    if not is_interior(spec): return
    declared=read_json(Path(public)/'task_policy.json')
    validate_policy(spec,declared)
    if value != declared: raise ValueError('Interior scoring policy differs from public bundle')


def requirement_register(spec=None):
    rows=[]
    for o in objects():
        rows.append(dict(id=o['id'],requirement=f"One {o['id']}: {o['construction']}",
            public_evidence=[f"furnishing_schedule.json#/objects/{o['id']}", 'architecture.json', 'geometry_reference/plan.svg'],
            scope=dict(objects=[o['id']],query='rest'),
            measurement='Referenced-triangle bounds, area and 3D extent; declared shell grids; declared support contact; construction/facing visual rubric',
            tolerance=dict(dimensions_m=o['dimension_tolerance_m'],center_m=o['position_tolerance_m'],support_m=.015),
            permitted_variation=policy()['permitted_variation'],acceptance_role='mandatory presence and weighted geometry/layout; visual completeness mandatory',validation_evidence=[]))
    for name, evidence, measurement, tolerance in [
        ('clearance',['architecture.json#/clearance'],'Triangle/box intersection in declared circulation volume',.01),
        ('coherence',['architecture.json'],'128 deterministic area samples per object; pairwise penetration >10mm; declared contact',.03),
        ('materials',['finish_schedule.json','component_appearance.json'],'Public visual rubric',{'0':'wrong material family','0.5':'correct family, weak scale/detail','1':'consistent specified finish'}),
        ('construction',['furnishing_schedule.json','component_appearance.json'],'Public visual rubric and mandatory construction checklist',{'0':'missing or flat substitute','0.5':'recognizable, visible defects','1':'complete convincing 3D construction'})]:
        rows.append(dict(id=name,requirement=name,public_evidence=evidence,scope='whole interior at rest',measurement=measurement,tolerance=tolerance,permitted_variation=policy()['permitted_variation'],acceptance_role='weighted component and stated mandatory gates',validation_evidence=[]))
    return dict(version='d3-requirements-v1',task_id='D3.2',revision=revision(spec),requirements=rows)


def visual_rubric(spec=None):
    spec=scene_contract() if spec is None else spec
    views=[c['id'] for c in spec['cameras']]
    result=dict(version='d3-visual-rubric-v1',task_id='D3.2',revision=revision(spec),criteria=[
        dict(id='material_fidelity',requirement_ids=['materials'],public_evidence=['finish_schedule.json','component_appearance.json'],views=views,weight=1.,anchors={'0':'Wrong material families or missing finishes','0.5':'Correct families with uneven scale, roughness or detail','1':'Specified families, plausible scale and consistent surface response; arbitrary grain/weathering allowed'}),
        dict(id='visual_quality',requirement_ids=['construction'],public_evidence=['furnishing_schedule.json','component_appearance.json'],views=views,weight=1.,anchors={'0':'Flat substitutes, missing construction or severe visible defects','0.5':'Recognizable solid furniture but crude joints or surface defects','1':'Complete recognizable construction, coherent edges/joints, no conspicuous defects; alternative joinery and topology allowed'})],
        review_protocol=dict(id='two-public-rubric-passes-v1',backend='two recorded human or model review passes; backend/version and reviewer IDs required in receipts. Record unavailable model revisions explicitly. Same-session repeatability is engineering evidence only, not independent reviewer calibration.',
            prompt='Inspect all five submitted views against TASK.md, requirements.json, furnishing_schedule.json, finish_schedule.json, architecture.json and isolated component references. Do not compare with private whole-scene images. Score only the two rubric criteria. Check each required object construction and facing. Record observed evidence and rationale. Mark occluded/unjudgeable obligations unresolved, never infer passing evidence. Accept permitted variation.',
            inputs=['TASK.md','requirements.json','visual_rubric.json','furnishing_schedule.json','finish_schedule.json','architecture.json','component_appearance.json','appearance/*.png','submitted capture rest/*.png'],
            repetitions=2,maximum_quality_disagreement=.25,
            checklist=[o['id'] for o in objects()],
            unresolved='Missing views, incomplete checklist, disagreement or unresolved judgment => null aggregate. Repeat with recorded evidence; never silently renormalize.',
            binding='Receipt binds capture.json SHA256, contract digest, policy digest and rubric digest; trusted maintainer input, never read from submitted package.'))

    result['review_protocol']['prompt']=result['review_protocol']['prompt'].replace('all five','all six')+' Use saw_detail to assess blade teeth and handle. Construction/facing judgments concern visible form, counts and orientation; material color, reflectance and transparency belong to material_fidelity and must not independently fail the construction checklist. Numerical checks cover dimensions, support, shell coverage and intersections; do not demand invisible outer surfaces in the visual checklist.'
    result['review_protocol']['backend']='claude-local / claude-opus-5-5, low effort, two fresh score-blind contexts; direct structured review JSON, no executable tools. Same-model agreement only.'
    result['review_protocol']['settings']=dict(backend='claude-local',model='claude-opus-5-5',effort='low',seconds_per_pass=600,max_output_tokens=32000,passes=2,maximum_format_attempts=2)
    result['review_protocol']['unresolved']='Missing views, incomplete checklist, disagreement or unresolved judgment => null aggregate. No judgment retries or manual repair. At most two fresh attempts per pass for invalid transport/schema only; both are recorded.'
    return result
