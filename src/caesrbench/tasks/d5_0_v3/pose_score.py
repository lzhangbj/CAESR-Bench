"""Fixed-denominator, symmetry-aware temporal surface RMS scoring."""
import json
from hashlib import sha256
from pathlib import Path
import numpy as np
try:
    from .pose_config import METRIC_VERSION
    from .state import rotation, validate_body, validate_state, validate_times
    from .surface_geometry import METHOD, moments, rms_errors, mesh_triangles
except ImportError:
    from pose_config import METRIC_VERSION
    from state import rotation, validate_body, validate_state, validate_times
    from surface_geometry import METHOD, moments, rms_errors, mesh_triangles

class PoseScorer:
    def __init__(self, scene, public_root, configuration):
        self.scene, self.configuration = scene, configuration
        self.ids = [b['object_id'] for b in scene['bodies']]
        if configuration.get('metric_version') != METRIC_VERSION:
            raise ValueError('Unknown surface metric version')
        if configuration.get('symmetry_selection') != 'minimum_whole_body_surface_rms_first_on_tie' or configuration.get('invalid_state') != 'zero_entire_frame':
            raise ValueError('Inconsistent geometric metric semantics')
        if configuration.get('surface_half_credit_fraction') != .05:
            raise ValueError('Unexpected geometric tolerance')
        if set(configuration.get('objects',{})) != set(self.ids) or len(set(self.ids)) != len(self.ids):
            raise ValueError('Incorrect geometry inventory')
        self.frames = {}
        root = Path(public_root).resolve()
        def checked(rel, digest):
            path = (root/rel).resolve()
            if not path.is_relative_to(root) or sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError('Geometry/sample hash mismatch')
            return path
        for body in scene['bodies']:
            name = body['object_id']; c = configuration['objects'][name]
            mesh = checked(body['visual_mesh'], c['visual_mesh_sha256'])
            vertices, _ = mesh_triangles(mesh, body['scale'])
            diagonal = float(np.linalg.norm(np.ptp(vertices, axis=0)))
            if diagonal <= 0 or not np.isclose(diagonal,c['bounding_box_diagonal_m'],rtol=1e-12,atol=0):
                raise ValueError('Invalid size scale')
            sample = json.loads(checked(c['surface_samples'], c['surface_samples_sha256']).read_text())
            if (sample.get('method') != METHOD or sample.get('units') != 'm' or
                sample.get('schema') != 'd50-surface-quadrature-v1' or
                sample.get('mesh_sha256') != c['visual_mesh_sha256'] or sample.get('scale') != body['scale']):
                raise ValueError('Invalid sample contract')
            points = np.asarray(sample['points_m'],dtype=float); weights = np.asarray(sample['weights'],dtype=float)
            if (points.shape != (c['sample_count'],3) or weights.shape != (len(points),) or
                not np.isfinite(points).all() or not np.isfinite(weights).all() or
                np.any(weights <= 0) or not np.isclose(weights.sum(),1,rtol=0,atol=1e-12)):
                raise ValueError('Invalid area quadrature')
            qs = np.asarray(c['symmetry_quaternions_xyzw'])
            if (qs.ndim != 2 or qs.shape[1] != 4 or not 1 <= len(qs) <= 256 or
                not np.isfinite(qs).all() or np.max(np.abs(np.linalg.norm(qs,axis=1)-1)) > 1e-10 or
                not np.allclose(qs[0],[0,0,0,1],atol=1e-12,rtol=0)):
                raise ValueError('Invalid symmetries')
            declared = [x['quaternion_xyzw'] for x in c['symmetry_audit']['candidates'] if x['accepted']]
            if declared != c['symmetry_quaternions_xyzw']:
                raise ValueError('Unbound symmetry audit')
            self.frames[name] = dict(diagonal=diagonal, mean=moments(points,weights)[0],
                second=moments(points,weights)[1], symmetries=np.asarray([rotation(q) for q in qs]))

    def body_geometry(self, name, prediction, reference):
        try:
            validate_body(prediction,name)
        except (ValueError,TypeError,KeyError,OverflowError):
            return dict(score=0.,rms_m=None,normalized_rms=None)
        frame = self.frames[name]
        errors = rms_errors(rotation(prediction['quaternion_xyzw']),prediction['position_m'],
            rotation(reference['quaternion_xyzw']),reference['position_m'],frame['symmetries'],frame['mean'],frame['second'])
        error = float(errors.min()); normalized = error/frame['diagonal']
        return dict(score=float(100*np.exp2(-(normalized/.05)**2)),rms_m=error,normalized_rms=normalized)

    def body_score(self,name,prediction,reference):
        return self.body_geometry(name,prediction,reference)['score']

    def score(self,reference,prediction,times):
        validate_times(times,1/960)
        if not isinstance(reference,list) or len(reference)!=len(times):
            raise RuntimeError('Invalid reference length')
        prediction = prediction if isinstance(prediction,list) else []
        rows=[]
        for k,(ref,time) in enumerate(zip(reference,times)):
            validate_state(ref,self.ids,time)
            pred = prediction[k] if k<len(prediction) else None
            try:
                validate_state(pred,self.ids,time)
                mapping={b['object_id']:b for b in pred['bodies']}
            except (ValueError,TypeError,KeyError,OverflowError):
                mapping={}
            truth={b['object_id']:b for b in ref['bodies']}
            rows.append([self.body_geometry(name,mapping.get(name),truth[name]) for name in self.ids])
        scores=np.array([[c['score'] for c in row] for row in rows])
        return dict(metric_version=METRIC_VERSION,score=float(scores.mean()),
                    per_body={name:dict(score=float(scores[:,i].mean())) for i,name in enumerate(self.ids)},
                    body_time_geometry=rows,surface_half_credit_fraction=.05)

def phase_aggregate(result,times,control,scored_body_ids=None):
    boundaries=np.asarray(control['times_s'],dtype=float)
    if boundaries.ndim!=1 or len(boundaries)<3 or boundaries[0]!=0 or np.any(np.diff(boundaries)<=0):
        raise ValueError('Invalid phase boundaries')
    if abs(boundaries[1]-float(control['conditioning_prefix_s']))>1e-9:
        raise ValueError('Conditioning interval mismatch')
    ids=list(result['per_body']); selected_ids=ids if scored_body_ids is None else scored_body_ids
    if not selected_ids or len(set(selected_ids))!=len(selected_ids) or not set(selected_ids)<=set(ids):
        raise ValueError('Invalid scored body set')
    indices=[ids.index(k) for k in selected_ids]
    rows=result['body_time_geometry']; values=np.array([[r[i]['score'] for i in indices] for r in rows])
    tt=np.asarray(times); weights=np.zeros(len(tt)); phases=[]
    masses=[.05]+[.95/(len(boundaries)-2)]*(len(boundaries)-2)
    for i,(lo,hi,mass) in enumerate(zip(boundaries[:-1],boundaries[1:],masses)):
        mask=(tt>lo+1e-9)&(tt<=hi+1e-9)
        if not mask.any():raise ValueError('Phase has no scheduled frames')
        weights[mask]=mass/mask.sum()
        phases.append(dict(index=i,start_s=float(lo),end_s=float(hi),weight=mass,
            scheduled_frames=int(mask.sum()),score=float(values[mask].mean())))
    if not np.isclose(weights.sum(),1,atol=1e-12):raise ValueError('Incomplete phase coverage')
    result['unweighted_time_score']=float(values.mean())
    result['score']=float(weights@values.mean(axis=1)); result['phases']=phases
    result['scored_body_ids']=selected_ids
    result['per_body']={}
    for j,name in enumerate(ids):
        valid=np.array([row[j]['rms_m'] is not None for row in rows])
        # Error means describe valid frames only. Scores always retain the fixed denominator.
        total=float(weights[valid].sum())
        result['per_body'][name]=dict(score=float(weights@np.array([row[j]['score'] for row in rows])),
            scored=name in selected_ids,valid_time_weight=total,
            mean_rms_m=float(sum(weights[k]*rows[k][j]['rms_m'] for k in np.where(valid)[0])/total) if total else None,
            mean_normalized_rms=float(sum(weights[k]*rows[k][j]['normalized_rms'] for k in np.where(valid)[0])/total) if total else None)
    result['phase_policy']='conditioning_0.05_remaining_control_intervals_equal_0.95'
    return result

def make_scorer(scene,public_root,configuration,*,samples=None):
    if samples is not None:raise ValueError('Use only trusted packaged quadrature')
    return PoseScorer(scene,public_root,configuration)
