"""Fixed-denominator temporal rigid-pose scoring."""
import math
from hashlib import sha256
from pathlib import Path

import numpy as np
import trimesh

from .pose_config import METRIC_VERSION
from .state import rotation, validate_body, validate_state, validate_times


def _matches_time(value, expected):
    try:
        return type(value) in (int, float) and math.isfinite(value) and abs(value-expected) < 1e-8
    except (TypeError, ValueError, OverflowError):
        return False


class PoseScorer:
    def __init__(self, scene, public_root, configuration):
        self.scene = scene
        self.ids = [b['object_id'] for b in scene['bodies']]
        self.configuration = configuration
        if configuration.get('metric_version') != METRIC_VERSION:
            raise ValueError('Unknown pose metric version')
        if configuration.get('weights') != dict(position=.5, facing=.25, up=.25):
            raise ValueError('Unexpected pose metric weights')
        if configuration.get('position_half_credit_fraction') != .05 or configuration.get('orientation_half_credit_degrees') != 15.:
            raise ValueError('Unexpected pose metric tolerances')
        if set(configuration.get('objects', {})) != set(self.ids) or len(set(self.ids)) != len(self.ids):
            raise ValueError('Pose frame inventory does not match scene')
        self.frames = {}
        root = Path(public_root).resolve()
        for body in scene['bodies']:
            name = body['object_id']; c = configuration['objects'][name]
            path = (root/body['visual_mesh']).resolve()
            if not path.is_relative_to(root) or sha256(path.read_bytes()).hexdigest() != c['visual_mesh_sha256']:
                raise ValueError('Pose frame mesh hash mismatch')
            mesh = trimesh.load_mesh(path, process=False)
            diagonal = float(np.linalg.norm(np.ptp(mesh.vertices, axis=0))*body['scale'])
            if not np.isfinite(diagonal) or diagonal <= 0 or not np.isclose(c['bounding_box_diagonal_m'], diagonal, rtol=1e-12, atol=0):
                raise ValueError('Invalid pose normalization diagonal')
            com = np.asarray(c['center_of_mass_local_m'], dtype=float)
            facing = np.asarray(c['facing_local'], dtype=float)
            up = np.asarray(c['up_local'], dtype=float)
            if any(x.shape != (3,) or not np.isfinite(x).all() for x in (com,facing,up)):
                raise ValueError('Invalid local pose frame')
            if not np.allclose(com, body['com_local_m'], rtol=0, atol=1e-12):
                raise ValueError('COM does not match supplied physical model')
            if abs(np.linalg.norm(facing)-1)>1e-10 or abs(np.linalg.norm(up)-1)>1e-10 or abs(facing@up)>1e-10:
                raise ValueError('Facing/up must form an orthonormal frame')
            quaternions = np.asarray(c['symmetry_quaternions_xyzw'],dtype=float)
            if quaternions.ndim!=2 or quaternions.shape[1]!=4 or len(quaternions)<1 or len(quaternions)>256 or not np.isfinite(quaternions).all():
                raise ValueError('Invalid finite symmetry table')
            if np.max(np.abs(np.linalg.norm(quaternions,axis=1)-1))>1e-10 or not np.allclose(quaternions[0],[0,0,0,1],rtol=0,atol=1e-12):
                raise ValueError('Symmetry table must be unit quaternions, identity first')
            # Config is a trusted hash-frozen maintainer artifact, never a submission input.
            audit = c.get('symmetry_audit', {})
            declared = [x['quaternion_xyzw'] for x in audit.get('candidates', []) if x.get('accepted') is True]
            if declared != c['symmetry_quaternions_xyzw']:
                raise ValueError('Symmetry table differs from predeclared mesh audit')
            symmetries = np.asarray([rotation(q) for q in quaternions])
            if np.max(np.linalg.norm(symmetries@com-com, axis=1)) > 1e-8:
                raise ValueError('Declared symmetry does not preserve center of mass')
            self.frames[name] = dict(com=com, facing=symmetries@facing, up=symmetries@up,
                                     facing_base=facing, up_base=up, diagonal=diagonal)

    def body_components(self, name, prediction, reference):
        zero = dict(position=0., facing=0., up=0.)
        try:
            validate_body(prediction, name)
        except (ValueError, TypeError, KeyError, OverflowError):
            return zero
        frame = self.frames[name]
        pq,rq = rotation(prediction['quaternion_xyzw']), rotation(reference['quaternion_xyzw'])
        pred_com = np.asarray(prediction['position_m']) + pq@frame['com']
        ref_com = np.asarray(reference['position_m']) + rq@frame['com']
        distance = np.linalg.norm(pred_com-ref_com)/frame['diagonal']
        position = float(np.exp2(-(distance/.05)**2))
        def angular_weights(axis, base):
            dots = np.clip((axis@rq.T)@(pq@base), -1., 1.)
            # Roundoff at identical/antipodal vectors should not create tiny angle errors.
            dots[np.abs(dots-1)<1e-14] = 1.
            dots[np.abs(dots+1)<1e-14] = -1.
            degrees = np.rad2deg(np.arccos(dots))
            return np.exp2(-(degrees/15.)**2)
        facing = angular_weights(frame['facing'],frame['facing_base'])
        up = angular_weights(frame['up'],frame['up_base'])
        # One equivalent orientation for both vectors; np.argmax takes the first tie.
        best = int(np.argmax(facing+up))
        return dict(position=100*position, facing=100*float(facing[best]), up=100*float(up[best]))

    def body_score(self, name, prediction, reference):
        c = self.body_components(name,prediction,reference)
        return .5*c['position']+.25*c['facing']+.25*c['up']

    def score(self, reference, prediction, times):
        validate_times(times,self.scene['engine']['fixedTimeStep'])
        if not isinstance(reference,list) or len(reference)!=len(times):
            raise RuntimeError('Invalid trusted reference length')
        try:
            for ref,time in zip(reference,times):validate_state(ref,self.ids,time)
        except (ValueError,TypeError,KeyError,OverflowError) as exc:
            raise RuntimeError('Invalid trusted reference') from exc
        prediction = prediction if isinstance(prediction,list) else []
        rows = []
        for k,(ref,time) in enumerate(zip(reference,times)):
            pred = prediction[k] if k<len(prediction) else None
            envelope = isinstance(pred,dict) and set(pred)=={'time_s','bodies'} and _matches_time(pred.get('time_s'),time) and isinstance(pred.get('bodies'),list)
            mapping,duplicates = {},set()
            for body in pred['bodies'] if envelope else []:
                if not isinstance(body,dict) or not isinstance(body.get('object_id'),str):continue
                name=body['object_id']
                if name in mapping:duplicates.add(name)
                mapping[name]=body
            if set(mapping)-set(self.ids):mapping={}
            truth={b['object_id']:b for b in ref['bodies']}
            rows.append([self.body_components(name,mapping.get(name) if name not in duplicates else None,truth[name]) for name in self.ids])
        values=np.asarray([[[c[x] for x in ('position','facing','up')] for c in row] for row in rows])
        weights=np.array([.5,.25,.25]); overall=values@weights
        components=dict(zip(('position','facing','up'),map(float,values.mean(axis=(0,1)))))
        return dict(metric_version=METRIC_VERSION,score=float(overall.mean()),component_scores=components,
                    per_body={name:dict(score=float(overall[:,i].mean()),component_scores=dict(zip(('position','facing','up'),map(float,values[:,i].mean(axis=0))))) for i,name in enumerate(self.ids)},
                    body_time_scores=overall.tolist(),body_time_component_scores=rows,
                    weights=self.configuration['weights'],position_half_credit_fraction=.05,orientation_half_credit_degrees=15.)


def make_scorer(scene,public_root,configuration,*,samples=None):
    version=configuration.get('metric_version')
    if version==METRIC_VERSION:
        if samples is not None:raise ValueError('Surface samples do not apply to temporal_pose_v1')
        return PoseScorer(scene,public_root,configuration)
    raise ValueError(f'Unknown metric version: {version}')
