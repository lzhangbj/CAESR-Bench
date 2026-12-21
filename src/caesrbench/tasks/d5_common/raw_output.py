"""Public D5.5 raw-output validation, shared with the scoring adapter."""
import numpy as np
try: from caesrbench.tasks.c2_common.evaluation_support import numeric_npz
except ImportError: from evaluation_support import numeric_npz
RAW_FIELDS={'time':(), 'positions':lambda s:len(s)==2 and 0<s[0]<=250000 and s[1]==3,
 'velocities':lambda s:len(s)==2 and 0<s[0]<=250000 and s[1]==3,
 'body_positions':(3,3),'body_quaternions_xyzw':(3,4),
 'body_velocities':(3,3),'body_angular_velocities':(3,3)}
RAW_OPTIONAL={key:lambda s:len(s)==1 and 0<s[0]<=250000 for key in ('density','pressure_rho2','pressure_rho2_v')}
RAW_OPTIONAL.update(dt=(),paddle_positions=(2,3))
def raw_state(path,t):
    raw=numeric_npz(path,RAW_FIELDS,optional_shapes=RAW_OPTIONAL,preserve_dtype=True,dtype_kinds='fi')
    if not np.isfinite(t) or abs(float(raw['time'])-t)>1e-8:raise ValueError('raw clock mismatch')
    if raw['velocities'].shape!=raw['positions'].shape:raise ValueError('raw fluid sample count mismatch')
    if np.max(abs(np.linalg.norm(raw['body_quaternions_xyzw'],axis=1)-1))>1e-6:raise ValueError('nonunit quaternion')
    if np.any(raw['positions']<[-1.6,-.8,-.2]) or np.any(raw['positions']>[1.6,.8,3.8]):raise ValueError('fluid observation domain')
    return raw
