"""Trusted startup policy. No model calls, scoring, or cross-run node blacklist."""
from dataclasses import asdict, dataclass
import json
import math
import time
from pathlib import Path


class StartupError(RuntimeError):
    def __init__(self, message, *, category='implementation', stage=None):
        super().__init__(message)
        self.category, self.stage = category, stage

    @property
    def retryable(self):
        return self.category in ('renderer_timeout', 'gpu_context')


@dataclass(frozen=True)
class StartupSpec:
    task_id: str
    profile: str
    adapter: str
    representative_case: str
    first_render: float
    subsequent_render: float
    scene: float = 120
    environment: float = 60
    initial_observation: float = 120
    transport: float = 120
    attempt_seconds: float = 1200
    total_seconds: float = 3000
    max_attempts: int = 3
    timeout_basis: str = 'bounded engineering ceiling; measured baseline pending'

    def __post_init__(self):
        for name in ('first_render','subsequent_render','scene','environment','initial_observation',
                     'transport','attempt_seconds','total_seconds'):
            value = getattr(self, name)
            if type(value) not in (int,float) or not math.isfinite(value) or value <= 0:
                raise ValueError('Positive finite startup limit required: '+name)
        if type(self.max_attempts) is not int or not 1 <= self.max_attempts <= 3:
            raise ValueError('Startup permits one to three attempts')

    def to_dict(self):
        return asdict(self)


# Explicit registration: a new profile cannot silently bypass startup checks.
PROFILE_TASKS = {'d71-mixer-quick-service-dev-v1': 'D7.1', 'd72-g1-getup-online-dev-v3': 'D7.2', 'd73-bdouble-checkpoints-online-dev-v4': 'D7.3', 'd74-fetch-recovery-online-dev-v2': 'D7.4', 'd75-g1-table-tennis-online-dev-v12': 'D7.5', 'd81-cable-assembly-offline-dev-v7': 'D8.1', 'd82-heavy-lift-offline-dev-v5': 'D8.2', 'd83-deadstick-offline-dev-v5': 'D8.3', 'd84-beam-installation-offline-dev-v4': 'D8.4', 'd85-tiago-vestibule-offline-dev-v4': 'D8.5', 'd91-inhand-policy': 'D9.1', 'd92-load-passage-policy': 'D9.2', 'd93-docking-policy': 'D9.3', 'd94-slung-load-policy': 'D9.4', 'd95-absolem-policy': 'D9.5'}

# Scene-dependent ceilings, deliberately not a claim of calibrated performance.
RENDER_LIMITS = {'D7.1': (300, 120), 'D7.2': (180, 60), 'D7.3': (240, 90), 'D7.4': (300, 120), 'D7.5': (180, 60), 'D8.0': (90, 30), 'D8.1': (240, 90), 'D8.2': (240, 90),
                 'D8.3': (180, 60), 'D8.4': (240, 90), 'D8.5': (240, 90),
                 'D9.0': (90, 30), 'D9.1': (120, 30), 'D9.2': (240, 90),
                 'D9.3': (180, 60), 'D9.4': (480, 120), 'D9.5': (240, 90)}


def startup_required(task_id):
    return task_id is not None and (task_id.startswith(('D8.', 'D9.')) or task_id in ('D7.1', 'D7.2', 'D7.3', 'D7.4', 'D7.5'))


def startup_spec(profile, task_id):
    if task_id == 'D7.0':
        return None
    if PROFILE_TASKS.get(profile) != task_id:
        raise StartupError('Unregistered C3 startup profile: '+str(profile), category='configuration')
    first, second = RENDER_LIMITS[task_id]
    adapter = 'd75' if task_id == 'D7.5' else 'd7_wrapped' if task_id in ('D7.1', 'D7.2', 'D7.4') else 'flight' if task_id == 'D8.3' else 'native' if task_id.endswith('.0') else 'mujoco_bridge'
    case = 'dev_1' if task_id.startswith('D9.') and not task_id.endswith('.0') else 'initial'
    return StartupSpec(task_id, profile, adapter, case, first, second,
                       initial_observation=first, attempt_seconds=1200+first, total_seconds=3000+3*first)


def write_report(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2, default=str, allow_nan=False)+'\n')
    temporary.replace(path)


class StartupJournal:
    def __init__(self, path, spec):
        self.path, self.spec = Path(path), spec
        self.report = dict(schema_version='c3-startup-v1', status='running', config=spec.to_dict(),
                           model_calls=0, rows=[], before_active_budget=True)
        self.begin('environment')

    def begin(self, stage):
        self.report.update(status='running', stage=stage, stage_started=time.monotonic(),
                           stage_limit_s=getattr(self.spec, stage, 60))
        write_report(self.path, self.report)

    def finish(self, **evidence):
        elapsed = time.monotonic()-self.report['stage_started']
        self.report['rows'].append(dict(stage=self.report['stage'], elapsed_s=elapsed, **evidence))
        write_report(self.path, self.report)

    def fail(self, exc):
        category = failure_category(exc, self.report.get('stage'))
        self.report.update(status='failed', error=str(exc), error_type=type(exc).__name__, category=category,
                           failure_elapsed_s=time.monotonic()-self.report['stage_started'])
        write_report(self.path, self.report)


def coverage(task_prefixes=('D8.', 'D9.')):
    from .wave1_profiles import PROFILES
    missing = [p for p, v in PROFILES.items() if startup_required(v['task_id']) and PROFILE_TASKS.get(p) != v['task_id']]
    if missing:
        raise StartupError('Missing startup adapters: '+', '.join(missing), category='configuration')
    return [startup_spec(p, t).to_dict() for p, t in PROFILE_TASKS.items() if t.startswith(task_prefixes)]


def failure_category(exc, stage=None):
    if isinstance(exc, StartupError):
        return exc.category
    if isinstance(exc, FileNotFoundError):
        return 'configuration'
    message = str(exc).lower()
    if stage in ('first_render', 'subsequent_render', 'initial_observation'):
        if isinstance(exc, TimeoutError):
            return 'renderer_timeout'
        if any(marker in message for marker in ('egl_bad_alloc', 'egl_not_initialized',
                'failed to create opengl context', 'unable to initialize egl', 'cuda_error_unknown')):
            return 'gpu_context'
        if 'd8.3 blender worker timeout waiting for' in message:
            return 'renderer_timeout'
    return 'implementation'


def configure_startup(config):
    """Populate trusted launch configuration; used by hosted and local services."""
    import uuid
    config = dict(config)
    profile = config.get('profile') or 'c3-drawer-pilot-v1'
    task_id = config.get('task_id') or PROFILE_TASKS.get(profile)
    if startup_required(task_id):
        spec = startup_spec(profile, task_id)
        supplied = config.get('startup')
        if supplied is not None and (supplied.get('profile') != profile or supplied.get('task_id') != task_id):
            raise StartupError('Startup configuration/profile mismatch', category='configuration')
        config['startup'] = supplied or spec.to_dict()
        config['task_id'] = task_id
        config.setdefault('startup_probe_id', uuid.uuid4().hex)
    return config
