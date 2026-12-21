"""Agent-side construction helpers; the independent judge revalidates all data."""
from copy import deepcopy
from .animation_capture import asset_digest
from .animation_sdk import Animation
from .reconstruction_capture import VERSION


def initial_context(contract, assets):
    """A public-only flat starting surface, never an inferred scene answer."""
    if contract['reconstruction']['context_mode'] == 'fixed':
        return None
    if contract.get('context') is not None:
        return deepcopy(contract['context'])
    bounds = contract['reconstruction']['context_bounds']
    x0, y0, z0 = bounds['min']; x1, y1, z1 = bounds['max']
    a, b, c = contract.get('road_plane_reference', [0, 0, 0])
    vertices = [[x, y, max(z0, min(z1, a*x + b*y + c))]
                for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    import math
    triangles = [[0, 1, 2], [0, 2, 3]]
    normals = []
    for tri in triangles:
        v0, v1, v2 = [vertices[i] for i in tri]
        u = [b-a for a, b in zip(v0, v1)]; v = [b-a for a, b in zip(v0, v2)]
        n = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
        length = math.sqrt(sum(x*x for x in n))
        normals.append([[x/length for x in n]] * 3)
    prior = next(iter(assets.values()))['scene']
    return {'version': 'mesh-capture-v1-dev',
            'meshes': [{'vertices': vertices, 'triangles': triangles, 'materials': [0, 0], 'normals': normals}],
            'materials': [{'color': [.3, .3, .3], 'roughness': .8, 'metallic': 0}],
            'lights': deepcopy(prior['lights']), 'environment': deepcopy(prior['environment']), 'cameras': []}


class Reconstruction:
    def __init__(self, interval, assets, context=None, *, landmark_bindings=None):
        self.assets = deepcopy(assets)
        for asset in self.assets.values():
            asset.setdefault('rig', None)
            asset['sha256'] = asset_digest(asset)
        self.animation = Animation(interval, self.assets)
        self.context = deepcopy(context)
        self.landmark_bindings = deepcopy(landmark_bindings)

    def to_capture(self):
        result = {'version': VERSION, 'assets': deepcopy(self.assets),
                'animation': self.animation.to_capture(), 'context': deepcopy(self.context)}
        if self.landmark_bindings is not None:
            from .reconstruction_flexible import VERSION as FLEXIBLE_VERSION
            result.update(version=FLEXIBLE_VERSION, landmark_bindings=deepcopy(self.landmark_bindings))
        return result

    def export(self, path, *, contract, templates):
        """Write the final data-only scene during development, with validation."""
        from pathlib import Path
        from .animation_capture import canonical_bytes
        from .reconstruction_capture import MAX_BYTES, validate_reconstruction
        capture = self.to_capture()
        validate_reconstruction(capture, contract, templates)
        data = canonical_bytes(capture)
        if len(data) > MAX_BYTES:
            raise ValueError('Export exceeds 512 MiB')
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path
