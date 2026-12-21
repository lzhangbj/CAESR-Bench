"""Declared agent interface for the C3 .1–.5 tasks: actions, instruments, cameras and rates.

One `InterfaceSpec` per task is the single source for action validation (gateway
and public SDK), the observation schema, `interface.json` in the public package and
the camera calibration file. It holds only public quantities (C3 Section 3.2):
actuator names with bounds and response limits, own-body instruments with sizes
and units, cameras with mounting body, resolution, field of view and sensor period.
No simulator import; the public SDK copy of this file runs inside the agent sandbox.
"""
import json
import math
from numbers import Real
from dataclasses import asdict, dataclass, field


def _finite(x):
    if type(x) not in (float, int) or isinstance(x, bool):
        return False
    try:
        return math.isfinite(x)
    except OverflowError:
        return False


@dataclass(frozen=True)
class ActionField:
    name: str
    size: int
    low: tuple
    high: tuple
    unit: str
    description: str = ''
    rate_limit: float | None = None      # per-second slew limit applied by the actuator (public response limit)
    response_tau_s: float | None = None  # first-order response time constant, if the actuator declares one
    allowed_values: tuple | None = None  # optional discrete numeric alphabet

    def __post_init__(self):
        if self.size < 1 or len(self.low) != self.size or len(self.high) != self.size:
            raise ValueError('action field bounds must match size: ' + self.name)
        if any(not (_finite(lo) and _finite(hi) and lo < hi) for lo, hi in zip(self.low, self.high)):
            raise ValueError('action field bounds must be finite with low < high: ' + self.name)
        if self.allowed_values is not None:
            if not self.allowed_values or any(not _finite(x) for x in self.allowed_values):
                raise ValueError('allowed values must be finite numbers: ' + self.name)
            if len(set(self.allowed_values)) != len(self.allowed_values):
                raise ValueError('allowed values must be unique: ' + self.name)
            if any(not lo <= x <= hi for x in self.allowed_values for lo,hi in zip(self.low,self.high)):
                raise ValueError('allowed value outside bounds: ' + self.name)


@dataclass(frozen=True)
class InstrumentField:
    name: str
    size: int
    unit: str
    description: str = ''
    kind: str = 'float'   # 'float' | 'int' | 'bool'


@dataclass(frozen=True)
class CameraSpec:
    name: str
    width: int
    height: int
    fovy_deg: float
    mount_body: str            # body the camera is rigidly attached to ('world' for a fixture camera)
    every_ticks: int = 1       # sensor period in control ticks
    depth: bool = True
    description: str = ''

    def intrinsics(self):
        """Pinhole intrinsics from the vertical field of view (square pixels, centred principal point)."""
        fy = 0.5 * self.height / math.tan(math.radians(self.fovy_deg) / 2)
        return {'fx': fy, 'fy': fy, 'cx': self.width / 2, 'cy': self.height / 2,
                'width': self.width, 'height': self.height, 'model': 'pinhole, no distortion',
                'depth': 'camera-axis depth in metres (Z pass), float32' if self.depth else None}


@dataclass(frozen=True)
class InterfaceSpec:
    task_id: str
    profile: str
    control_dt_s: float
    physics_dt_s: float
    actions: tuple
    instruments: tuple
    cameras: tuple
    own_base_pose: bool = False
    notes: tuple = ()
    schema_version: str = 'c3-interface-v2'
    batch_max_actions: int = 20
    accept_real_action_scalars: bool = False

    def __post_init__(self):
        if type(self.batch_max_actions) is not int or self.batch_max_actions<1:raise ValueError('Positive batch length required')
        action_names = [a.name for a in self.actions]
        names = [i.name for i in self.instruments] + [c.name for c in self.cameras]   # observation namespace
        if len(set(action_names)) != len(action_names) or len(set(names)) != len(names):
            raise ValueError('action names must be unique; instrument and camera names must be unique')
        names += action_names
        for reserved in ('schema_version', 'episode_id', 'tick', 'time_s', 'cameras', 'feedback', 'budget'):
            if reserved in names:
                raise ValueError('reserved field name: ' + reserved)
        if not self.actions:
            raise ValueError('at least one action field is required')

    # -- actions ----------------------------------------------------------------
    @property
    def action_size(self):
        return sum(a.size for a in self.actions)

    @property
    def action_columns(self):
        cols = []
        for a in self.actions:
            cols += [a.name] if a.size == 1 else [f'{a.name}[{i}]' for i in range(a.size)]
        return cols

    def validate_action(self, action):
        """Return the flat float row for a well-formed action dict, else raise ValueError with the schema."""
        expected = {a.name for a in self.actions}
        if not isinstance(action, dict) or set(action) != expected:
            raise ValueError('Action requires exactly the fields %s; got %s' % (sorted(expected), sorted(action) if isinstance(action, dict) else type(action).__name__))
        row = []
        def finite(x):
            if not self.accept_real_action_scalars:
                return _finite(x)
            if isinstance(x, bool) or not isinstance(x, Real):
                return False
            try:
                return math.isfinite(float(x))
            except (OverflowError, ValueError):
                return False
        for a in self.actions:
            v = action[a.name]
            if a.size == 1 and finite(v):
                v = [v]
            if not isinstance(v, list) or len(v) != a.size or not all(finite(x) for x in v):
                raise ValueError('%s: expected %d finite numbers (%s)' % (a.name, a.size, a.unit))
            for x, lo, hi in zip(v, a.low, a.high):
                if not lo <= x <= hi:
                    raise ValueError('%s: value %r outside the published range [%g, %g] %s' % (a.name, x, lo, hi, a.unit))
                if a.allowed_values is not None and x not in a.allowed_values:
                    raise ValueError('%s: expected one of %s' % (a.name, a.allowed_values))
            row += [float(x) for x in v]
        return row

    def action_dict(self, row):
        values = list(row)
        if len(values) != self.action_size:
            raise ValueError('%d action values required' % self.action_size)
        out, i = {}, 0
        for a in self.actions:
            out[a.name] = values[i] if a.size == 1 else values[i:i + a.size]
            i += a.size
        self.validate_action(out)
        return out

    # -- observations -------------------------------------------------------------
    def validate_instruments(self, obs):
        for f in self.instruments:
            if f.name not in obs:
                raise KeyError('Missing instrument %r; available: %s' % (f.name, sorted(obs)))
            v = obs[f.name]
            if f.kind == 'bool':
                ok = (f.size == 1 and type(v) is bool) or (isinstance(v, list) and len(v) == f.size and all(type(x) is bool for x in v))
            elif f.kind == 'int':
                ok = (f.size == 1 and type(v) is int) or (isinstance(v, list) and len(v) == f.size and all(type(x) is int for x in v))
            else:
                ok = (f.size == 1 and _finite(v)) or (isinstance(v, list) and len(v) == f.size and all(_finite(x) for x in v))
            if not ok:
                raise ValueError('%s: expected %d %s value(s) (%s)' % (f.name, f.size, f.kind, f.unit))
        return obs

    def camera(self, name):
        for c in self.cameras:
            if c.name == name:
                return c
        raise KeyError('Unknown camera %r; declared: %s' % (name, [c.name for c in self.cameras]))

    def observation_schema(self):
        return {
            'schema_version': 'c3-observation-v2',
            'units': 'SI; angles in radians unless a unit says degrees' + ('; depth is camera-axis depth in metres' if any(c.depth for c in self.cameras) else '; RGB only'),
            'instruments': {f.name: {'size': f.size, 'unit': f.unit, 'kind': f.kind, 'description': f.description} for f in self.instruments},
            'cameras': {c.name: {'rgb': {'dtype': 'uint8', 'shape': [c.height, c.width, 3]},
                                 'depth_m': {'dtype': 'float32', 'shape': [c.height, c.width]} if c.depth else None,
                                 'every_ticks': c.every_ticks, 'sensor_rate_hz': 1.0 / (self.control_dt_s * c.every_ticks),
                                 'fields': ['rgb'] + (['depth_m'] if c.depth else []) + ['tick', 'time_s', 'fresh'],
                                 'note': 'tick/time_s are the frame time; fresh is true when rendered at this tick; '
                                         'intermediate observations of a batch carry no arrays (omitted: true)'}
                        for c in self.cameras},
            'lifecycle_fields': ['schema_version', 'episode_id', 'tick', 'time_s', 'feedback', 'budget'],
            'feedback': {'terminated': 'physical terminal condition reached (episode must end)',
                         'termination_reason': 'name of the terminal condition or null',
                         'note': 'sub-goal flags and success are not observable during the episode; the terminal result reports them'},
            'sdk_reply_fields': ['ok', 'error', 'terminal', 'observation', 'observations'],
        }

    def action_schema(self):
        return {'schema_version': 'c3-action-v2', 'control_dt_s': self.control_dt_s,
                'fields': [{**{k:v for k,v in asdict(a).items() if k != 'allowed_values' or v is not None},
                            'low': list(a.low), 'high': list(a.high)} for a in self.actions],
                'columns': self.action_columns,
                'semantics': 'Targets address actuators with the published bounds, rate limits and response dynamics; '
                             'they never set body poses directly. Out-of-range values are rejected (recoverable protocol error).'}

    def to_dict(self):
        return {
            **({'accept_real_action_scalars': True} if self.accept_real_action_scalars else {}),
            'schema_version': self.schema_version, 'task_id': self.task_id, 'profile': self.profile,
            'control_dt_s': self.control_dt_s, 'physics_dt_s': self.physics_dt_s,
            'physics_substeps': int(round(self.control_dt_s / self.physics_dt_s)),
            'batch_max_actions': self.batch_max_actions,
            'own_base_pose_instrument': self.own_base_pose,
            'action': self.action_schema(), 'observation': self.observation_schema(),
            'cameras': [{**asdict(c), 'intrinsics': c.intrinsics()} for c in self.cameras],
            'notes': list(self.notes),
        }

    def to_json(self):
        return json.dumps(self.to_dict(), indent=2) + '\n'


def spec_from_dict(d):
    """Rebuild a spec (public SDK side) from interface.json."""
    actions = tuple(ActionField(name=a['name'], size=a['size'], low=tuple(a['low']), high=tuple(a['high']), unit=a['unit'],
                                description=a.get('description', ''), rate_limit=a.get('rate_limit'), response_tau_s=a.get('response_tau_s'),
                                allowed_values=tuple(a['allowed_values']) if a.get('allowed_values') is not None else None)
                    for a in d['action']['fields'])
    instruments = tuple(InstrumentField(name=k, size=v['size'], unit=v['unit'], description=v.get('description', ''), kind=v.get('kind', 'float'))
                        for k, v in d['observation']['instruments'].items())
    cameras = tuple(CameraSpec(name=c['name'], width=c['width'], height=c['height'], fovy_deg=c['fovy_deg'], mount_body=c['mount_body'],
                               every_ticks=c.get('every_ticks', 1), depth=c.get('depth', True), description=c.get('description', ''))
                    for c in d['cameras'])
    return InterfaceSpec(task_id=d['task_id'], profile=d['profile'], control_dt_s=d['control_dt_s'], physics_dt_s=d['physics_dt_s'],
                         actions=actions, instruments=instruments, cameras=cameras,
                         own_base_pose=d.get('own_base_pose_instrument', False), notes=tuple(d.get('notes', ())),batch_max_actions=d.get('batch_max_actions',20),
                         accept_real_action_scalars=d.get('accept_real_action_scalars',False))
