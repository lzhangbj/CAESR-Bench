"""Current trajectory acceptance metric with exact frame schemas."""
import numpy as np
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"src"))
from caesrbench.tasks.d6_common.errors import InfrastructureError, real_array
THRESHOLDS={'full_path_max_m':.30,'full_heading_max_deg':1.5,'probe_path_rms_m':.12,'probe_heading_rms_deg':.6}


def frames(value):
    rows=value['frames']
    if not isinstance(rows,list) or not rows:raise ValueError('Empty frames')
    times=real_array([f['t'] for f in rows],shape=(len(rows),),name='time')
    position=real_array([f['chassis'] for f in rows],shape=(len(rows),3),name='chassis')
    yaw=real_array([f['yaw'] for f in rows],shape=(len(rows),),name='yaw')
    if not np.all(np.diff(times)>0):raise ValueError('Times must strictly increase')
    return times,position,yaw


def score(ref,pred,probe_start=32.,metric_version=None):
    from caesrbench.tasks.d6_common.metrics import check_version,vehicle,invalid
    unified=check_version(metric_version,'D6.3')
    if unified and probe_start!=32.:raise InfrastructureError('Unified metric freezes probe at 32 seconds')
    try:
        t,a,ay=frames(ref);keep=t>=probe_start
        if not keep.any():raise ValueError('Missing reference probe')
    except Exception as exc:raise InfrastructureError('Invalid reference trajectory') from exc
    try:
        pt,b,by=frames(pred)
        if pt.shape!=t.shape or not np.allclose(t,pt,atol=1e-6,rtol=0):raise ValueError('Time mismatch')
        d=np.linalg.norm(a[:,:2]-b[:,:2],axis=1)
        h=np.rad2deg(abs(np.angle(np.exp(1j*(ay-by)))))
        m=dict(full_path_max_m=float(d.max()),full_heading_max_deg=float(h.max()),probe_path_rms_m=float(np.sqrt(np.mean(d[keep]**2))),probe_heading_rms_deg=float(np.sqrt(np.mean(h[keep]**2))))
        if not all(np.isfinite(x) for x in m.values()):raise ValueError('Nonfinite error')
        row=dict(valid=True,passed=all(m[k]<=v for k,v in THRESHOLDS.items()),metrics=m)
        if unified:row.update(vehicle(d,h,t))
        return row
    except (KeyError,ValueError,TypeError,IndexError):
        row=dict(valid=False,passed=False,reason='invalid frames, exact shape, time, finite values or probe support')
        if unified:row.update(invalid('D6.3',2,weights=[.5,.5]))
        return row
