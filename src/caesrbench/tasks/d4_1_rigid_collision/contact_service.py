"""Geometry-only JSONL service. Run outside the submission sandbox.

Every query rebuilds the collision world; no persistent contact manifold survives.
This protocol restriction alone does NOT sandbox a locally executing submission.
"""
import argparse
import json
import sys

from .bullet_backend import World
from .state import read_json, vector, validate_body

MAX_REQUEST_BYTES = 65536
MAX_QUERIES = 20000


class GeometryService:
    def __init__(self, scene, assets):
        self.scene = scene
        self.world = World(scene, assets)
        self.calls = 0

    def close(self):
        self.world.close()

    def query(self, payload):
        self.calls += 1
        if self.calls > MAX_QUERIES:
            raise ValueError('Geometry query limit exceeded')
        names = {b['object_id'] for b in self.scene['bodies']}
        if not isinstance(payload, dict) or set(payload) != names:
            raise ValueError('Expected poses for exactly the registered bodies')
        bodies = []
        for name in sorted(names):
            pose = payload[name]
            if not isinstance(pose, dict) or set(pose) != {'position_m', 'quaternion_xyzw'}:
                raise ValueError('Only position and quaternion may be queried')
            b = dict(object_id=name, **pose, linear_velocity_m_s=[0., 0., 0.], angular_velocity_rad_s=[0., 0., 0.])
            validate_body(b, name)
            bodies.append(b)
        self.world.reset(dict(time_s=0., bodies=bodies))
        return self.world.contacts()

    def dispatch(self, request):
        if not isinstance(request, dict) or set(request) != {'query_id', 'method', 'payload'}:
            raise ValueError('Invalid request envelope')
        if request['method'] != 'query_contacts':
            raise ValueError('Only query_contacts is available')
        if not isinstance(request['query_id'], str) or len(request['query_id']) > 128:
            raise ValueError('Invalid query_id')
        return {'query_id': request['query_id'], 'status': 'ok', 'output': self.query(request['payload'])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--scene', required=True)
    parser.add_argument('--assets', required=True)
    args = parser.parse_args()
    service = GeometryService(read_json(args.scene), args.assets)
    try:
        while True:
            line = sys.stdin.buffer.readline(MAX_REQUEST_BYTES + 1)
            if not line:
                break
            if len(line) > MAX_REQUEST_BYTES:
                raise ValueError('Oversized request; closing stream')
            request = None
            try:
                request = json.loads(line)
                response = service.dispatch(request)
            except (ValueError, TypeError, KeyError) as e:
                response = dict(query_id=request.get('query_id') if isinstance(request, dict) else None,
                                status='error', error=str(e))
            print(json.dumps(response, allow_nan=False), flush=True)
    finally:
        service.close()


if __name__ == '__main__':
    main()
