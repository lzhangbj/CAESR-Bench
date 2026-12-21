"""Maintainer scoring only: full public index match, pose-preserving area error."""
import argparse
import json
import zipfile
import zlib
from pathlib import Path
import numpy as np
from caesrbench.tasks.d6_common.errors import InfrastructureError, reference_json, reference_npz, real_array


def weights(rest, triangles):
    x, t = np.asarray(rest), np.asarray(triangles, dtype=int)
    area = np.linalg.norm(np.cross(x[t[:,1]]-x[t[:,0]],x[t[:,2]]-x[t[:,0]]),axis=1)/2
    w = np.zeros(len(x))
    for j in range(3): np.add.at(w,t[:,j],area/3)
    return w/w.sum()


def read_prediction(path, shape):
    """Bound untrusted NPZ before allocation; no pickle or huge declared shapes."""
    result = {}
    if Path(path).stat().st_size > int(np.prod(shape))*8+8192:
        raise ValueError('Prediction archive exceeds size limit')
    with zipfile.ZipFile(path) as archive:
        if sorted(archive.namelist()) != ['frame_ids.npy', 'x_m.npy']:
            raise ValueError('Unexpected or duplicate prediction members')
        for name, expected in [('x_m', shape), ('frame_ids', (shape[0],))]:
            info = archive.getinfo(name+'.npy')
            if info.flag_bits & 1 or info.file_size > int(np.prod(expected))*8+4096:
                raise ValueError('Prediction member exceeds size limit')
            with archive.open(info) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1, 0):
                    actual, fortran, dtype = np.lib.format.read_array_header_1_0(stream, max_header_size=4096)
                elif version == (2, 0):
                    actual, fortran, dtype = np.lib.format.read_array_header_2_0(stream, max_header_size=4096)
                else:
                    raise ValueError('Unsupported NPY version')
                if actual != expected or dtype.itemsize>8 or dtype.kind not in ('f' if name=='x_m' else 'iu'):
                    raise ValueError('Invalid prediction shape or dtype')
                count=int(np.prod(expected))*dtype.itemsize
                raw=stream.read(count+1)
                if len(raw)!=count:
                    raise ValueError('Truncated or trailing prediction data')
                result[name]=np.frombuffer(raw,dtype=dtype).reshape(expected,order='F' if fortran else 'C')
    return result['x_m'],result['frame_ids']


def score(inputs, prediction, truth, metric_version=None):
    from caesrbench.tasks.d6_common.metrics import check_version,membrane,invalid
    unified=check_version(metric_version,'D6.5')
    d=reference_json(inputs)
    t=reference_npz(truth)
    try:
        target=real_array(t['x_m'],name='reference trajectory');expected=t['frame_ids']
        rest=real_array(d['mesh']['rest'],name='rest geometry')
        if rest.ndim!=2 or rest.shape[1]!=3 or target.shape!=(len(expected),len(rest),3):raise ValueError('Reference shape')
        if expected.dtype.kind not in 'iu' or not np.array_equal(expected,np.arange(len(expected))):raise ValueError('Reference frames')
        selected=d['evaluation_frames']
        if not selected or any(type(i) is not int or i<0 or i>=len(expected) for i in selected) or len(set(selected))!=len(selected):raise ValueError('Reference selection')
        w=weights(rest,d['mesh']['triangles'])
        if not np.isfinite(w).all() or (w<0).any() or not np.isclose(w.sum(),1):raise ValueError('Reference area')
        phase_frames={phase:[i for i in selected if d['phase_by_frame'][str(i)]==phase] for phase in ('loaded','unloading','unloaded')}
        if any(not fi for fi in phase_frames.values()) or sum(map(len,phase_frames.values()))!=len(selected):raise ValueError('Reference phases')
        case_id=d['id']
    except Exception as exc:raise InfrastructureError('Invalid trusted material reference/controls') from exc
    def failed(reason):
        row=dict(case_id=case_id,valid=False,score=0.,failure=reason)
        if unified:row.update(invalid('D6.5',len(w),weights=w),legacy_score=0.)
        return row
    try:
        x,ids=read_prediction(prediction,target.shape)
    except (ValueError,KeyError,OSError,IndexError,zipfile.BadZipFile,EOFError,zlib.error,NotImplementedError,RuntimeError) as exc:
        return failed(type(exc).__name__+': '+str(exc))
    if ids.dtype.kind not in 'iu' or not np.array_equal(ids,expected): return failed('missing, duplicate, reordered or extra frames')
    if x.dtype.kind!='f' or x.shape!=target.shape or not np.isfinite(x).all(): return failed('invalid shape/nonfinite coordinates')
    phases={}; all_err=[]
    for phase in ('loaded','unloading','unloaded'):
        fi=phase_frames[phase]
        if not fi: return failed('empty required phase')
        with np.errstate(over='ignore',invalid='ignore'):
            err=np.linalg.norm(x[fi]-target[fi],axis=2)*1000
            rms=float(np.sqrt(np.mean(err**2@w)))
        if not np.isfinite(rms) or not np.isfinite(err).all():return failed('overflowing position error')
        phases[phase]=dict(rms_mm=rms,normalized_rms=rms/160,max_point_mm=float(err.max()))
        all_err.append(err)
    rms=float(np.sqrt(np.mean([p['rms_mm']**2 for p in phases.values()])))
    row=dict(case_id=d['id'],valid=True,score=float(100*np.exp(-rms/8)),rms_mm=rms,
        normalized_rms=rms/160,max_point_mm=max(p['max_point_mm'] for p in phases.values()),phases=phases)
    if unified:
        # Only declared evaluation frames enter the metric, even if an unscored
        # preparation frame contains extreme (but finite) predicted geometry.
        errors=np.zeros((len(target),len(w)))
        for phase,err in zip(('loaded','unloading','unloaded'),all_err):errors[phase_frames[phase]]=err
        row['legacy_score']=row['score'];row.update(membrane(errors,phase_frames,w))
    return row



def aggregate(rows):
    expected={f'{p}{i}' for p in ('N','C') for i in range(1,7)}
    if len(rows)!=12 or {r['case_id'] for r in rows}!=expected: raise ValueError('Exactly N1-N6 and C1-C6 required')
    by={r['case_id']:r for r in rows}
    normal=float(np.mean([by[f'N{i}']['score'] for i in range(1,7)]))
    pairs={f'C{i}/C{i+1}':float(np.mean([by[f'C{i}']['score'],by[f'C{i+1}']['score']])) for i in (1,3,5)}
    challenging=float(np.mean(list(pairs.values())))
    result=dict(score=(normal+challenging)/2,ordinary_score=normal,challenge_score=challenging,
        challenge_pairs=pairs,valid_cases=sum(r['valid'] for r in rows),cases=rows,
        scope='Development pilot on public review instances; not sealed qualification')
    if any('metric_version' in r for r in rows):
        from caesrbench.tasks.d6_common.metrics import aggregate_cases
        summary=aggregate_cases('D6.5',[dict(r,case=r['case_id']) for r in rows],sorted(expected))
        result.update({k:v for k,v in summary.items() if k!='cases'})
        result['legacy_score']=float(np.mean([r['legacy_score'] for r in rows]))
    return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--inputs',required=True);p.add_argument('--prediction',required=True)
    p.add_argument('--truth',required=True);p.add_argument('--out',required=True);p.add_argument('--metric-version');a=p.parse_args()
    result=score(a.inputs,a.prediction,a.truth,a.metric_version);Path(a.out).write_text(json.dumps(result,indent=2));print(json.dumps(result))
if __name__=='__main__':main()
