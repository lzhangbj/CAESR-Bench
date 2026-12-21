"""External material-point metric. No candidate self-reported score is trusted."""
import numpy as np
try:
    from caesrbench.tasks.c2_common.evaluation_support import numeric_npz, ReferenceError
except ModuleNotFoundError:
    from evaluation_support import numeric_npz, ReferenceError


def validate_reference(reference):
    try:
        times = np.asarray(reference['times_s'])
        cloth = np.asarray(reference['cloth'])
        body = np.asarray(reference['object_vertices'])
        if (times.ndim != 1 or len(times) < 2 or times[0] != 0 or
                not np.isfinite(times).all() or np.any(np.diff(times) <= 0)):
            raise ValueError('reference clock')
        for value in (cloth, body):
            if (value.ndim != 3 or value.shape[0] != len(times) or value.shape[2] != 3 or
                    value.shape[1] < 1 or value.dtype.kind not in 'fi' or not np.isfinite(value).all()):
                raise ValueError('reference material points')
        grip = np.asarray(reference['grip'])
        faces = np.asarray(reference['object_faces'])
        if (grip.ndim != 1 or grip.dtype.kind not in 'iu' or np.any(grip < 0) or
                np.any(grip >= cloth.shape[1]) or len(np.unique(grip)) >= cloth.shape[1]):
            raise ValueError('reference grip')
        if (faces.ndim != 2 or faces.shape[1] != 3 or not len(faces) or faces.dtype.kind not in 'iu'
                or np.any(faces < 0) or np.any(faces >= body.shape[1])):
            raise ValueError('reference surface topology')
        if 'targets' in reference:
            targets = np.asarray(reference['targets'])
            if targets.shape != (len(times), len(grip), 3) or not np.isfinite(targets).all():
                raise ValueError('reference targets')
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise ReferenceError('D5.2 invalid reference: ' + str(exc)) from exc
    return reference


def load_trajectory(path, reference=None):
    # Full fixed driver format. Optional unscored fields retain their own bounds;
    # scoring uses only trusted reference topology and the three required arrays.
    if reference is None:
        shapes = dict(times_s=(151,), cloth=(151, 2745, 3),
                      object_vertices=lambda s: len(s)==3 and s[0]==151 and 0<s[1]<=10000 and s[2]==3,
                      grip=lambda s:len(s)==1 and 0<s[0]<2745,
                      object_faces=lambda s:len(s)==2 and 0<s[0]<=20000 and s[1]==3)
    else:
        shapes = {key: reference[key].shape for key in ('times_s', 'cloth', 'object_vertices')}
    nframes, ncloth = shapes['cloth'][:2]
    point_shape = lambda s:len(s)==3 and s[0]==nframes and 0<s[1]<=10000 and s[2]==3
    optional = dict(cloth_velocity=(nframes,ncloth,3), object_velocity=point_shape,
                    cloth_faces=lambda s:len(s)==2 and 0<s[0]<=20000 and s[1]==3,
                    rest_cloth=(ncloth,3), targets=point_shape, object_transform=(nframes,4,4),
                    grip=lambda s:len(s)==1 and 0<s[0]<ncloth,
                    object_faces=lambda s:len(s)==2 and 0<s[0]<=20000 and s[1]==3)
    optional = {key: shape for key, shape in optional.items() if key not in shapes}
    return numeric_npz(path, shapes, optional_shapes=optional, max_bytes=96*1024**2,
                       preserve_dtype=True)

def validate(output, reference):
    for key in ('times_s', 'cloth', 'object_vertices'):
        if key not in output:
            raise ValueError('Missing output: '+key)
        a = np.asarray(output[key])
        if a.shape != reference[key].shape or a.dtype.kind not in 'fi' or not np.isfinite(a).all():
            raise ValueError('Invalid output: '+key)
    if not np.array_equal(output['times_s'], reference['times_s']):
        raise ValueError('Output clock mismatch')

def score(output, reference, metric_version=None):
    validate_reference(reference)
    validate(output, reference)
    keep = np.ones(reference['cloth'].shape[1], dtype=bool)
    keep[np.asarray(reference['grip'], dtype=int)] = False
    surface = np.unique(reference['object_faces'])
    cloth = np.linalg.norm(output['cloth'][1:, keep] - reference['cloth'][1:, keep], axis=-1)
    body = np.linalg.norm(output['object_vertices'][1:, surface] - reference['object_vertices'][1:, surface], axis=-1)
    def stats(a):
        return dict(mean_m=float(a.mean()), p95_m=float(np.quantile(a, .95)), max_m=float(a.max()))
    com = np.linalg.norm(output['object_vertices'][1:, surface].mean(1) - reference['object_vertices'][1:, surface].mean(1), axis=-1)
    a=output['object_vertices'][1:,surface];b=reference['object_vertices'][1:,surface]
    a=a-a.mean(1,keepdims=True);b=b-b.mean(1,keepdims=True)
    u,_,vt=np.linalg.svd(np.einsum('tni,tnj->tij',a,b))
    fix=np.tile(np.eye(3),(len(a),1,1));fix[:,2,2]=np.linalg.det(u@vt)
    rotation=u@fix@vt
    angles=np.arccos(np.clip((np.trace(rotation,axis1=1,axis2=2)-1)/2,-1,1))*180/np.pi
    phases={}
    if 'targets' in reference:
        velocity=np.diff(reference['targets'].mean(1),axis=0)/np.diff(reference['times_s'])[:,None]
        speed=np.linalg.norm(velocity,axis=1)
        for name,mask in [('fast_pull',speed>=.25),('moving',speed>1e-5),('pause',speed<=1e-5),('lateral_positive',velocity[:,1]>1e-5),('lateral_negative',velocity[:,1]<-1e-5)]:
            if mask.any():phases[name]=dict(frames=int(mask.sum()),cloth=stats(cloth[mask]),object_surface=stats(body[mask]))
    result = dict(cloth=stats(cloth), object_surface=stats(body),
                equal_group_mean_m=float((cloth.mean()+body.mean())/2),
                surface_centroid=stats(com),
                orientation_degrees=dict(mean=float(angles.mean()),p95=float(np.quantile(angles,.95)),max=float(angles.max())),phases=phases,
                per_frame_equal_mean_m=((cloth.mean(1)+body.mean(1))/2).tolist())
    if metric_version is not None:
        if metric_version != 'c2-observable-v1:D5.2': raise ValueError('Unknown D5.2 metric')
        try: from caesrbench.tasks.c2_common.metric import summarize
        except ImportError: from c2_metric import summarize
        errors = np.r_[cloth.mean(axis=0),body.mean(axis=0)]
        weights = np.r_[np.full(cloth.shape[1],.5/cloth.shape[1]),np.full(body.shape[1],.5/body.shape[1])]
        result.update(summarize(errors,.01,weights=weights))
        result.update(metric_version=metric_version,raw_error_units='m',temporal_operator='mean_future_distance',
                      passed=bool(result['equal_group_mean_m']<=.01 and result['cloth']['p95_m']<=.03
                                  and result['object_surface']['p95_m']<=.03))
    import json
    try:
        json.dumps(result, allow_nan=False)
    except ValueError as exc:
        raise ValueError('Nonfinite D5.2 metric') from exc
    return result
