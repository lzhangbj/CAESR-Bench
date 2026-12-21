"""Independent observable-trajectory scoring; never trusts candidate contact diagnostics.

This module contains geometry checks, not a contact response or reference solver.
"""
from dataclasses import asdict, dataclass
import hashlib
import json
import numpy as np
from .support import ComponentConfig
from .validation import validate_observables


@dataclass(frozen=True)
class MetricConfig:
    version: str = 'd5.3-observable-v0.2'
    chain_rms_m: float = .005
    shaft_site_rms_m: float = .004
    idler_center_rms_m: float = .002
    shaft_marker_radius_m: float = .13
    event_half_width_s: float = .25
    rolling_window_s: float = .5
    max_penetration_m: float = .002
    max_link_strain: float = .01
    time_tolerance_s: float = 1e-10

    def fingerprint(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def physical_checks(data, c, metric):
    x = np.asarray(data['x']); angle = np.asarray(data['angle']); idler = np.asarray(data['idler'])
    length = np.linalg.norm(np.roll(x, -1, axis=1) - x, axis=-1)
    strain = float(np.max(np.abs(length / c.pitch - 1)))
    penetration = 0.
    for j in range(3):
        center = np.empty((len(x), 2))
        center[:, 0] = [-c.spacing, c.spacing, 0][j]
        center[:, 1] = c.height if j < 2 else idler[:, 0]
        dist = np.linalg.norm(x - center[:, None, :], axis=-1)
        penetration = max(penetration, float(np.max((c.root_radius if j < 2 else c.idler_radius) + c.roller - dist)))
        if j < 2:
            # Check all lobes, independently of any candidate contact selection.
            for k in range(c.teeth):
                theta = angle[:, j] + 2 * np.pi * k / c.teeth
                origin = center + c.radius * np.stack([np.cos(theta), np.sin(theta)], axis=-1)
                dist = np.linalg.norm(x - origin[:, None, :], axis=-1)
                penetration = max(penetration, float(np.max(c.tooth_radius + c.roller - dist)))
    i, j = np.triu_indices(c.nodes, 2)
    mask = ~((i == 0) & (j == c.nodes - 1)); i = i[mask]; j = j[mask]
    a = x[:, i]; b = x[:, (i + 1) % c.nodes]; u = x[:, j]; v = x[:, (j + 1) % c.nodes]
    ab_u = _cross(b-a, u-a); ab_v = _cross(b-a, v-a)
    uv_a = _cross(v-u, a-u); uv_b = _cross(v-u, b-u)
    strict = (ab_u * ab_v < 0) & (uv_a * uv_b < 0)
    # Include collinear/touching intersections; adjacent shared endpoints are excluded above.
    def on_segment(point, start, end, cross):
        return (np.abs(cross) <= 1e-12) & np.all(point >= np.minimum(start,end)-1e-12, axis=-1) & np.all(point <= np.maximum(start,end)+1e-12, axis=-1)
    touching = on_segment(u,a,b,ab_u) | on_segment(v,a,b,ab_v) | on_segment(a,u,v,uv_a) | on_segment(b,u,v,uv_b)
    crossings = int(np.count_nonzero(strict | touching))
    roller_distance = float(np.min(np.linalg.norm(x[:, i] - x[:, j], axis=-1)))
    return {'max_penetration_m': penetration, 'max_link_strain': strain,
            'nonadjacent_segment_intersections': crossings, 'min_nonadjacent_roller_distance_m': roller_distance,
            'passed': bool(penetration <= metric.max_penetration_m and strain <= metric.max_link_strain and crossings == 0 and roller_distance >= 2*c.roller)}


def event_windows(times, controls, half_width):
    controls = np.asarray(controls, dtype=float)
    if controls.ndim != 2 or controls.shape[1] != 3 or len(controls) < 2 or not np.isfinite(controls).all() or np.any(np.diff(controls[:,0]) <= 0):
        raise ValueError('invalid evaluation controls')
    if controls[0,0] > times[0] or controls[-1,0] < times[-1]:
        raise ValueError('evaluation controls do not cover reference')
    return [(float(t), (times > 0) & (times >= t-half_width) & (times <= t+half_width))
            for t in controls[1:,0] if times[0] < t <= times[-1]]


def score_trajectory(prediction, reference, controls, component=None, metric=None):
    c = component or ComponentConfig(); m = metric or MetricConfig()
    if m.version not in ('d5.3-observable-v0.2','c2-observable-v1:D5.3'):raise ValueError('Unknown metric version')
    times = np.asarray(reference['time'], dtype=float)
    if times.ndim != 1 or len(times)<2 or not np.isfinite(times).all() or times[0] != 0 or np.any(np.diff(times)<=0):
        raise ValueError('invalid reference clock')
    validate_observables(reference, times, c.nodes, m.time_tolerance_s)
    reference = {key:np.asarray(reference[key], dtype=float) for key in ['time','x','angle','idler']}
    windows = event_windows(times, controls, m.event_half_width_s)
    if not windows or any(not mask.any() for _, mask in windows):
        raise ValueError('empty event window in reference schedule')
    try:
        validate_observables(prediction, times, c.nodes, m.time_tolerance_s)
    except (ValueError, TypeError, OverflowError) as error:
        result={'status':'invalid_output','reason':str(error),'passed':False,'valid':False,'score':0.,'metric_sha256':m.fingerprint(),'metric_version':m.version}
        if m.version=='c2-observable-v1:D5.3':
            result.update(whole_mean=0.,**{f'score_tail_{f}':0. for f in (10,25,50,100)})
        return result
    prediction = {key:np.asarray(prediction[key], dtype=float) for key in ['time','x','angle','idler']}
    geometry = physical_checks(prediction, c, m)
    # Every contiguous half-second window, independent of controls/candidate response.
    rolling_bounds = [(i, int(np.searchsorted(times, times[i]+m.rolling_window_s, side='left')))
                      for i in range(1,len(times)) if times[i]+m.rolling_window_s <= times[-1]+1e-10]
    if not rolling_bounds:
        raise ValueError('reference too short for fixed rolling windows')
    # Include the ending window, even when time-grid rounding differs.
    rolling_bounds.append((int(np.searchsorted(times,times[-1]-m.rolling_window_s,side='right')),len(times)))
    squared = {
        'chain': np.mean(np.sum((prediction['x']-reference['x'])**2, axis=-1), axis=1),
        'input_shaft': (2*m.shaft_marker_radius_m*np.sin((prediction['angle'][:,0]-reference['angle'][:,0])/2))**2,
        'output_shaft': (2*m.shaft_marker_radius_m*np.sin((prediction['angle'][:,1]-reference['angle'][:,1])/2))**2,
        'idler_center': (prediction['idler'][:,0]-reference['idler'][:,0])**2,
    }
    thresholds = {'chain':m.chain_rms_m, 'input_shaft':m.shaft_site_rms_m,
                  'output_shaft':m.shaft_site_rms_m, 'idler_center':m.idler_center_rms_m}
    groups = {}
    for name, values in squared.items():
        full = float(np.sqrt(np.mean(values[times>0])))
        events = [{'center_s': t, 'rms_m': float(np.sqrt(np.mean(values[mask])))} for t,mask in windows]
        worst = max(events, key=lambda row:row['rms_m'])
        cumulative = np.concatenate([[0.],np.cumsum(values)])
        rolling = [float(np.sqrt(max(0.,(cumulative[j]-cumulative[i])/(j-i)))) for i,j in rolling_bounds]
        rolling_index = int(np.argmax(rolling)); rolling_max = rolling[rolling_index]
        ratio = max(full,worst['rms_m'],rolling_max)/thresholds[name]
        groups[name] = {'full_rms_m':full,'worst_event_rms_m':worst['rms_m'],'worst_event_center_s':worst['center_s'],
                        'p95_frame_error_m':float(np.percentile(np.sqrt(values[times>0]),95)),
                        'threshold_m':thresholds[name],'normalized_error':ratio,'events':events,
                        'worst_rolling_rms_m':rolling_max,
                        'worst_rolling_start_s':float(times[rolling_bounds[rolling_index][0]])}
    severity = max(row['normalized_error'] for row in groups.values())
    result = {'status': 'ok' if geometry['passed'] else 'physical_invalid',
            'score': float(100/(1+severity**2)) if geometry['passed'] else 0.,
            'passed': bool(geometry['passed'] and severity <= 1), 'groups':groups,
            'physical':geometry,'metric_sha256':m.fingerprint(),
            'scored_frames':int(np.count_nonzero(times>0))}

    if m.version == 'c2-observable-v1:D5.3':
        try: from caesrbench.tasks.c2_common.metric import summarize
        except ImportError: from .c2_metric import summarize
        # Each chain material point is a unit; each shaft marker and idler is one.
        point_sq=np.sum((prediction['x']-reference['x'])**2,axis=-1)
        masks=[times>0]+[mask for _,mask in windows]
        masks += [(np.arange(len(times))>=i)&(np.arange(len(times))<j) for i,j in rolling_bounds]
        point_errors=np.sqrt(np.max(np.stack([point_sq[mask].mean(axis=0) for mask in masks]),axis=0))
        errors=np.r_[point_errors,*[groups[g]['normalized_error']*thresholds[g] for g in ('input_shaft','output_shaft','idler_center')]]
        scales=np.r_[np.full(c.nodes,m.chain_rms_m),m.shaft_site_rms_m,m.shaft_site_rms_m,m.idler_center_rms_m]
        weights=np.r_[np.full(c.nodes,.25/c.nodes),.25,.25,.25]
        legacy=result['score'];result.update(summarize(errors,scales,weights=weights,valid=geometry['passed']))
        result.update(metric_version=m.version,legacy_score=legacy,raw_error_units='m',
                      temporal_operator='max_full_event_rolling_RMS_per_unit')
    return result
