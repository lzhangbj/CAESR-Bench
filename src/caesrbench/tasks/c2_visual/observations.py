"""Audit the authored visual-only public corpus before any agent is provisioned.

This supplements explicit package allowlists and human review of public code. It
is not a claim that arbitrary adversarial files can be classified semantically.
Numeric *inputs* are allowed; numeric demonstration responses are not.
"""
import json
from pathlib import Path

from .contract import digest, inventory, relative

SCHEMA = 'c2-visual-observations-v1'
ROLES = {
    'videos': {'.mp4', '.webm'},
    'images': {'.png', '.jpg', '.jpeg', '.webp'},
    'cameras': {'.json', '.npz'},
    'timestamps': {'.json', '.npz'},
    'controls': {'.json', '.npz'},
    'initial_conditions': {'.json', '.npz'},
}
FORBIDDEN_NAMES = (
    'trajectory', 'reference_states', 'response_states', 'groundtruth',
    'ground_truth', 'contact_trace', 'solver_diagnostics', 'reference_pressure',
)


def _check_numeric_file(path, *, initial=False, control=False):
    """Catch accidentally copied state histories, including misleading filenames."""
    if path.suffix == '.npz':
        import numpy as np
        with np.load(path, allow_pickle=False) as data:
            for key in data.files:
                a = data[key]
                lower = key.lower()
                if any(token in lower for token in FORBIDDEN_NAMES):
                    raise ValueError('Private response field in public archive: ' + str(path) + ':' + key)
                if not control and lower in ('positions', 'velocities', 'quaternions', 'orientations') and a.ndim >= 3:
                    raise ValueError('Temporal state array in public archive: ' + str(path) + ':' + key)
                if initial and lower in ('time_s', 'times_s') and (a.size != 1 or float(a.reshape(-1)[0]) != 0):
                    raise ValueError('Initial state must describe reset only: ' + str(path))
    elif path.suffix == '.json':
        value = json.loads(path.read_text())

        def visit(item):
            if isinstance(item, dict):
                for key, sub in item.items():
                    if any(token in key.lower() for token in FORBIDDEN_NAMES):
                        raise ValueError('Private response field in public JSON: ' + str(path) + ':' + key)
                    visit(sub)
            elif isinstance(item, list):
                if len(item) > 1 and all(isinstance(x, dict) and 'bodies' in x and 'time_s' in x for x in item):
                    raise ValueError('Temporal body states in public JSON: ' + str(path))
                for sub in item:
                    visit(sub)

        visit(value)


def audit_observations(public):
    public = Path(public)
    files = inventory(public)
    manifest_path = public / 'visual_observations.json'
    manifest = json.loads(manifest_path.read_text())
    if manifest.get('schema') != SCHEMA or manifest.get('numeric_response_public') is not False:
        raise ValueError('Missing explicit visual-only declaration')
    demos = manifest.get('demos')
    if not isinstance(demos, dict) or not demos:
        raise ValueError('Visual-only corpus needs demonstrations')
    dirs = {p.name for p in (public / 'demos').iterdir() if p.is_dir()}
    if set(demos) != dirs:
        raise ValueError('Observation/demo inventory differs')
    declared = set()
    initial_files = set()
    control_files = set()
    for demo_id, roles in demos.items():
        relative(demo_id)
        if '/' in demo_id or not isinstance(roles, dict) or set(roles) - set(ROLES):
            raise ValueError('Invalid demo observation roles')
        for mandatory in ('videos', 'cameras', 'timestamps', 'controls', 'initial_conditions'):
            if not roles.get(mandatory):
                raise ValueError('Demo lacks ' + mandatory + ': ' + demo_id)
        for role, paths in roles.items():
            if not isinstance(paths, list) or any(not isinstance(p, str) for p in paths):
                raise ValueError('Observation paths must be lists')
            for name in paths:
                relative(name)
                if name not in files or Path(name).suffix.lower() not in ROLES[role]:
                    raise ValueError('Missing or invalid observation file: ' + name)
                if name.startswith('demos/') and not name.startswith('demos/' + demo_id + '/'):
                    raise ValueError('Cross-demo observation reference: ' + name)
                declared.add(name)
                if role == 'initial_conditions':
                    initial_files.add(name)
                if role == 'controls':
                    control_files.add(name)
    unexpected = {name for name in files if name.startswith('demos/')} - declared
    if unexpected:
        raise ValueError('Unclassified demo files: ' + repr(sorted(unexpected)))
    for name in files:
        if any(token in Path(name).name.lower() for token in FORBIDDEN_NAMES):
            raise ValueError('Forbidden public response filename: ' + name)
        _check_numeric_file(public / name, initial=name in initial_files, control=name in control_files)
    return dict(passed=True, schema=SCHEMA, demos=len(demos),
                manifest_sha256=digest(manifest_path), public_files=len(files),
                numeric_response_public=False, feedback='submission outputs only; no truth errors')
