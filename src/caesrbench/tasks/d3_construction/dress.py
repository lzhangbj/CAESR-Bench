"""Public supplied-scenario dress reconstruction contract; no reference mesh."""
import hashlib
import json
import math

PROFILE='d3.4-dress-reconstruction-v2-candidate'
REVISION='d3-dress-reference-reconstruction-v2'
VALIDITY_REVISION='d3-dress-scenarios-v1'
SCENARIOS=[dict(id=0,name='slow_early',speed_rad_s=.8,stop_s=1.4),dict(id=1,name='medium',speed_rad_s=1.6,stop_s=2.2),dict(id=2,name='fast_late',speed_rad_s=2.4,stop_s=3.)]
STORY_TIMES=[0.,.8,1.6,2.6,5.]


def is_dress(spec):return isinstance(spec,dict) and spec.get('profile') == PROFILE


def angle(t,scenario):
    speed=SCENARIOS[scenario]['speed_rad_s'];stop=SCENARIOS[scenario]['stop_s'];r=.4
    if t<=0:return 0.
    if t<r:return speed*t*t/(2*r)
    if t<stop-r:return speed*(t-r/2)
    if t<stop:
        u=t-(stop-r);return speed*(stop-1.5*r+u-u*u/(2*r))
    return speed*(stop-r)


def validity_policy():
    """Physical/drawing requirements retained as vetoes by reconstruction v2."""
    return dict(version=VALIDITY_REVISION,status='validity_requirements',benchmark_eligible=False,
        weights=dict(drawings=.45,printing=.15,deformation=.20,motion=.20),
        minimum_total_score=75.,minimum_component_quality=.60,minimum_drawing_quality=.65,
        drawing='Each drawing: .75 tolerant silhouette/outline quality + .25 symmetric hem-line distance credit. Silhouette quality is .7 tolerant IoU + .3 outline credit. Masks dilate by 2 pixels for tolerant IoU. Outline has 2 pixel tolerance and 8 pixel exponential scale; hem has 3 pixel tolerance and 12 pixel scale. Equal storyboard panels per scenario; shape drawings form an equally weighted fourth group.',
        maximum_edge_strain=.20,edge_rms_scale=.08,maximum_area_change=.15,
        maximum_crossing_curve_m=.0012,maximum_crossing_pairs=100000,
        crossing='At every state, measure union length of transverse self-intersection segments over the entire garment. Require <=0.0012 m (0.1% of the 1.2 m nominal height); unresolved pair budgets fail. Ordinary two-face edge adjacency, coplanar/tangent contact and between-sample crossings are excluded. Subdividing triangles does not reduce curve length.',
        attachment_tolerance_m=.025,attachment_credit_scale_m=.015,
        maximum_vertex_speed_m_s=5.,maximum_vertex_acceleration_m_s2=60.,
        minimum_nonrigid_rms_m=.02,minimum_scenario_difference_m=.01,
        maximum_settling_rms_speed_m_s=.12,settling_credit_scale_m_s=.10,
        print_uv_tolerance=.05,minimum_print_fraction=.95,
        topology='Exactly one connected orientable manifold open surface with two simple boundary loops (neck and hem); constant indexed triangle topology across all states (triangulate before baking animation; a dynamic triangulation modifier is not a guarantee); no extra collision objects. No solidify shell in scored geometry.',
        printing='Pack supplied PNG unchanged; direct unanimated Image Texture to Principled Base Color to Material Output. Use fixed cylindrical UV placement in neutral pose: u=atan2(y,x)/(2*pi)+.5 modulo one, v=(z-.15)/1.2. UV-warp/project modifiers and animated UVs are unsupported. This constrains content and placement, not arbitrary shader equivalence.',
        deformation='Quality exp(-area-weighted RMS edge strain/.08) relative to each submitted scenario neutral pose; no reference-vertex correspondence. Maximum absolute edge strain .20 and area change .15 are mandatory at every state.',
        motion='Half mean attachment credit exp(-RMS nearest-support-polyline error/.015), half settling credit exp(-RMS vertex speed over t=4.5..5/.10). Nonrigid response, scenario distinction, speed/acceleration bounds and consistent neutral states are mandatory.',
        query_domain='Only scenario IDs 0,1,2, corresponding exactly to the three supplied speed/stop profiles; 0..5 seconds. No unseen scenario testing.',
        limitations=['Finite 0.1-second samples do not prove continuous collision freedom; coplanar/grazing self-contact is not a strict crossing',
            'Sparse single-view motion drawings underdetermine depth and unobserved wrinkles',
            'Packed shape-key animation is accepted; this version does not establish unseen-parameter generalization or require a live solver',
            'No body, floor or other physical collider is in this first scene; attachments are prescribed kinematic constraints'])


def policy(spec=None):
    from .dress_reconstruction_policy import policy as reconstruction_policy
    if spec is not None and spec.get('profile')!=PROFILE:
        raise ValueError('Current native dress-v2 policy required')
    return reconstruction_policy()


def policy_digest(spec=None):return hashlib.sha256(json.dumps(policy(spec),sort_keys=True,allow_nan=False).encode()).hexdigest()


def validate(value,spec):
    from .contract import number,identifier
    revision=REVISION
    if set(value)!={'version','scenarios','drawings','rest','support_polyline_m','texture'} or value['version']!=revision:raise ValueError('Dress contract fields')
    if spec['components']!=['dress'] or spec['canonical_rig'] is not None or spec['controls']!={'scenario':dict(min=0,max=2,default=0,unit='normalized')}:raise ValueError('Dress inventory')
    if spec['timeline']!=dict(fps=30.,origin_frame=1.,interval=[0.,5.]):raise ValueError('Dress timeline')
    if value['scenarios']!=SCENARIOS:raise ValueError('Only supplied dress scenarios are admitted')
    if not 3<=len(value['support_polyline_m'])<=128:raise ValueError('Support curve')
    for v in value['support_polyline_m']:
        if len(v)!=3:raise ValueError('Support coordinate')
        for x in v:number(x,-2,2)
    if set(value['rest'])!={'size_m','area_m2','size_tolerance_m','area_relative_tolerance'}:raise ValueError('Dress dimensions')
    for k in ['size_m','size_tolerance_m']:
        if len(value['rest'][k])!=3:raise ValueError('Dimension vector')
        for n in value['rest'][k]:number(n,.001,3)
    number(value['rest']['area_m2'],.01,10);number(value['rest']['area_relative_tolerance'],.001,.5)
    if set(value['texture'])!={'file','sha256'} or value['texture']['file']!='artwork/dress.png' or len(value['texture']['sha256'])!=64:raise ValueError('Dress texture')
    if len(value['drawings'])!=18:raise ValueError('15 storyboard and three shape drawings required')
    cameras={c['id'] for c in spec['cameras']};seen=set()
    for d in value['drawings']:
        if set(d)!={'id','kind','query','camera','polygons','hem'} or d['kind'] not in ('shape','storyboard'):raise ValueError('Dress drawing fields')
        identifier(d['id']);identifier(d['query'])
        if d['id'] in seen or d['camera'] not in cameras:raise ValueError('Drawing identity')
        seen.add(d['id'])
        for polygons in [d['polygons'],[d['hem']]]:
            if not 1<=len(polygons)<=32:raise ValueError('Drawing paths')
            for poly in polygons:
                if not 3<=len(poly)<=4096:raise ValueError('Drawing path length')
                for xy in poly:
                    if len(xy)!=2:raise ValueError('Only 2D paths')
                    for x in xy:number(x,0,512)
    return value


def validate_queries(queries):
    for q in queries:
        if set(q['controls'])!={'scenario'} or q['controls']['scenario'] not in (0,1,2):raise ValueError('Use exactly one supplied dress scenario')
