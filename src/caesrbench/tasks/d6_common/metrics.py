"""D6 adapters for the shared C2 observable metric, with frozen task policies.

All reductions average observable distances BEFORE the common rational curve.
Legacy RMS gates remain diagnostics, independent of this continuous score.
"""
import json
from pathlib import Path
import numpy as np
from caesrbench.tasks.c2_common.metric import summarize, aggregate, VERSION
from .errors import InfrastructureError


def version(task):
    return VERSION+':'+task


POLICIES = {
    'D6.1': dict(units='1024 material points plus 256 points per active tool',
        temporal_operator='mean within H/Q, equal nonempty phases per unit',
        phases=['first release <= t < last release','t >= last release'],
        phase_weights=[.5,.5],tool_mask='strictly between release and capture; average available H/Q',
        initial_frame='excluded',scale_m=.005,spatial_weights='equal pooled points; ceil(N*f)',
        invalid_granularity='affected fixed unit zero; never drop missing scheduled frames',
        corpus='12 ordinary / 12 challenge, equal split weights; fixed denominator'),
    'D6.2': dict(units='2673 fixed material-coordinate surface points',
        temporal_operator='mean distance in each disjoint phase, then weighted mean',
        phase_frames=[[1,32],[33,64],[65,96],[97,128],[129,160],[161,192],[193,223],[224,224]],
        phase_weights=[1/12]*4+[1/9]*3+[1/3],
        phase_roles=['history']*4+['probe']*3+['residual'],initial_frame='excluded',
        scale_mm=2.,spatial_weights='six fixed reference-coordinate regions equal; equal points within region',
        invalid_granularity='whole case zero',corpus='fixed selected inventory; equal cases; original group gates separate'),
    'D6.3': dict(units=['planar chassis distance m','wrapped heading distance deg'],
        temporal_operator='mean distance in history/probe, then equal phase mean',
        phases=['0 < t < 32','t >= 32'],phase_weights=[.5,.5],initial_frame='excluded',
        scales=[.12,.6],spatial_weights='two equal response channels; exact weight-mass tail',
        invalid_granularity='whole case zero',corpus='eight equal cases per independent trial; original four gates separate'),
    'D6.4': dict(units='fixed column/beam sites and floor corners from existing geometry',
        temporal_operator='mean distance in mainshock/aftershock, then equal phase mean',
        phases=['0 < t < 12','t >= 12'],phase_weights=[.5,.5],initial_frame='excluded',
        scale_m=.02,spatial_weights='columns/beams/floors each 1/3; equal sites within group; one global weighted tail',
        invalid_granularity='whole case zero',corpus='six equal private cases; ordinary/combination/history-pair diagnostics retained; demos separate'),
    'D6.5': dict(units='corresponding reference mesh nodes',
        temporal_operator='mean distance in each declared evaluation phase, then equal phase mean',
        phases=['loaded','unloading','unloaded'],phase_weights=[1/3]*3,
        initial_frame='only declared evaluation_frames; preparation excluded',scale_mm=8.,
        spatial_weights='fixed reference rest-area lumped node weights; exact weight-mass tail',
        invalid_granularity='whole case zero',corpus='ordinary/challenge each 1/2; three equal A/B challenge pairs'),
}
for _task, _policy in POLICIES.items():
    _policy.update(metric_version=version(_task),core_version=VERSION,
        curve='100/(1+error/scale)',tail_fraction=.25,auxiliary_tail_fractions=[.1,.5,1.],
        time_sampling='fixed task output samples; arithmetic phase means; no playback-fps weighting',
        hidden_state_scored=False,scale_basis='existing task error scale; not fitted to agent scores')


def load_version(public, task):
    path=Path(public)/'metric_config.json'
    if not path.exists():return None
    try:
        if json.loads(path.read_text())!=POLICIES[task]:raise ValueError('Policy mismatch')
    except Exception as exc:raise InfrastructureError('Invalid frozen metric policy: '+str(path)) from exc
    return version(task)


def check_version(value,task):
    if value not in (None,version(task)):raise InfrastructureError('Unknown metric version for '+task)
    return value is not None


def phase_errors(errors, masks, phase_weights):
    errors=np.asarray(errors,dtype=float)
    masks=[np.asarray(m,dtype=bool) for m in masks]
    if errors.ndim!=2 or not np.isfinite(errors).all() or (errors<0).any():raise ValueError('Invalid observable errors')
    if any(m.shape!=(len(errors),) or not m.any() for m in masks):raise InfrastructureError('Missing fixed phase')
    if (np.sum(masks,axis=0)>1).any():raise InfrastructureError('Overlapping scored phases')
    w=np.asarray(phase_weights,dtype=float)
    if w.shape!=(len(masks),) or (w<=0).any() or not np.isclose(w.sum(),1):raise InfrastructureError('Phase weights')
    rows=np.stack([errors[m].mean(axis=0) for m in masks])
    return w@rows,rows


def result(task,errors,scales,*,weights=None,unit_valid=None):
    row=summarize(errors,scales,weights=weights,unit_valid=unit_valid)
    row.update(metric_version=version(task),temporal_operator=POLICIES[task]['temporal_operator'])
    return row


def invalid(task,count=1,*,weights=None):
    row=summarize(np.zeros(count),1.,weights=weights,valid=False)
    row.update(metric_version=version(task),raw_unit_errors=None,unit_scales=None)
    return row


def region_weights(xy):
    xy=np.asarray(xy)
    masks=[]
    for i,(lo,hi) in enumerate(zip(np.linspace(.018,.18,4)[:-1],np.linspace(.018,.18,4)[1:])):
        for j,(yl,yh) in enumerate([(-.035,0),(0,.035)]):
            masks.append((xy[:,0]>=lo-1e-12)&(xy[:,0]<hi-1e-12 if i<2 else xy[:,0]<=hi+1e-12)&
                         (xy[:,1]>=yl-1e-12)&(xy[:,1]<yh-1e-12 if j==0 else xy[:,1]<=yh+1e-12))
    if not all(m.any() for m in masks) or not np.all(np.sum(masks,axis=0)==1):raise InfrastructureError('Reference region partition')
    weights=np.zeros(len(xy))
    for mask in masks:weights[mask]=1/(6*mask.sum())
    return weights,masks


def sheet(errors_mm,xy):
    policy=POLICIES['D6.2'];index=np.arange(len(errors_mm))
    masks=[(index>=lo)&(index<=hi) for lo,hi in policy['phase_frames']]
    e,phases=phase_errors(errors_mm,masks,policy['phase_weights']);w,regions=region_weights(xy)
    row=result('D6.2',e,2.,weights=w)
    row.update(phase_mean_errors_mm=[float(v@w) for v in phases],
        region_mean_errors_mm=[float(e[m].mean()) for m in regions],raw_error_units='mm')
    return row


def vehicle(path_m,heading_deg,times):
    values=np.column_stack([path_m,heading_deg]);t=np.asarray(times)
    e,phases=phase_errors(values,[(t>0)&(t<32),t>=32],[.5,.5])
    row=result('D6.3',e,[.12,.6],weights=[.5,.5])
    row.update(phase_mean_errors=phases.tolist(),raw_error_units=['m','deg'])
    return row


def structure(errors_by_group,times,*,aftershock_only=False):
    groups=['columns','beams','floors'];t=np.asarray(times)
    values=np.concatenate([errors_by_group[g] for g in groups],axis=1)
    masks=[t>=12] if aftershock_only else [(t>0)&(t<12),t>=12]
    e,phases=phase_errors(values,masks,[1.] if aftershock_only else [.5,.5])
    weights=np.concatenate([np.full(errors_by_group[g].shape[1],1/(3*errors_by_group[g].shape[1])) for g in groups])
    row=result('D6.4',e,.02,weights=weights)
    row.update(phase_mean_errors_m=[float(p@weights) for p in phases],raw_error_units='m',groups={})
    start=0
    for g in groups:
        end=start+errors_by_group[g].shape[1]
        row['groups'][g]=result('D6.4',e[start:end],.02)
        start=end
    return row


def structure_weights(mechanics):
    counts=[12*9*4,(len(mechanics['members'])-12)*9*4,np.asarray(mechanics['floors']).size]
    if any(n<=0 for n in counts):raise InfrastructureError('Invalid fixed structural groups')
    return np.concatenate([np.full(n,1/(3*n)) for n in counts])


def membrane(errors_mm,phase_frames,node_weights):
    ids=np.arange(len(errors_mm));names=['loaded','unloading','unloaded']
    e,phases=phase_errors(errors_mm,[np.isin(ids,phase_frames[p]) for p in names],[1/3]*3)
    row=result('D6.5',e,8.,weights=node_weights)
    row.update(phase_mean_errors_mm={p:float(v@node_weights) for p,v in zip(names,phases)},raw_error_units='mm')
    return row


def aggregate_cases(task,rows,expected,weights=None):
    if any(r.get('metric_version')!=version(task) for r in rows):raise InfrastructureError('Mixed or missing metric versions')
    report=aggregate(rows,expected,weights)
    report['metric_version']=version(task)
    return report
