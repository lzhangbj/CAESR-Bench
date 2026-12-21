"""D3.1 metadata validation using the fixed original component, in isolation.

The private receipt carries only these pinned source bytes, so session copies
need no mutable external source directory. No candidate code or ambient imports.
"""
import hashlib
import importlib.abc
import importlib.util
import json
import os
import tempfile
from pathlib import Path
import subprocess
import sys

VERSION = 'd31-component-schedule-v1'
PREFIX = 'components/d31-d32/runtime/src/caesrbench/'
# Original d3-source-lock SHA5012add0404387e71bcb529670f9d9490e2ebdd838d63396287358efc8dc4d5d.
PINS = {'__init__.py': 'ab17d39f4ad9e69e96c34d1bd59cec8cf2d7a806c3d92e9187a83f97a06025c6', 'tasks/d3_construction/__init__.py': '6fa858ffc55acd7ae964d6f0cd6d355ecbba9bb8a70f209a3a7c7a1849e2ba90', 'tasks/d3_construction/evaluation_schedule.py': '2f536fbd686a74f6dadd6fb1606bfba82bc8d4ff40e83e4c038d86f0861aba77', 'tasks/d3_construction/contract.py': '7a9d7287ee3bc4615dca7f2d29375099e0304451ae66f07b1e7a9f517d365b78', 'tasks/c1_scoring.py': 'df7882d30bbd61813df4c2d5c417c07e496876b8e6f67681a5792aa260a34f87', 'tasks/d3_construction/landscape_policy.py': '01cfdb376dcabfe5b13bd6597d35a329edb98feaa846db8e4bc87990971778d4', 'tasks/d3_construction/reference_appearance_policy.py': '699b00f2c5f04155589f283c60c676ebb9495b8acc0ba33098bb1614b9a1b73c', 'tasks/d3_construction/reference_orientation.py': '588947a55cb6de4bb421392ed37d114b192599fa145923ec4390c9d4d8442836', 'domains/construction_camera.py': '0a3405bedd74f4573456d04099d6fd9d5a7da1858496d390c4ddedf8bd84f7fe', 'domains/mesh_scene.py': '06aa1e9b1fe462b78b3c8678b5965303dea8c959eb7fdf73170ebc1a4d81fd6c', 'domains/camera_projection.py': '5f5627fa199238ca85da9b93f5c695b74371062edb7557b8b361d685c2d0aa90', 'domains/scene_limits.py': '436044ededb5fae225f586a76c12a9b57c6312660982ebf517e9758340c1eb2d', 'tasks/d3_construction/reference_appearance_scoring.py': 'ee912408d6e22fbe36099c315542d2118a1c00ee03b784712f8e64bbe48bc67f', 'tasks/d3_construction/landscape_requirements_v2.json': '0574fcfc85bb4d9bfbb78d5baa892a64f703b73d13efef9391f2a4ec8e84f974'}


def bundle(root):
    result = dict(version=VERSION, files={n:(Path(root)/PREFIX/n).read_text() for n in PINS})
    checked(result)
    return result


def checked(value):
    if set(value) != {'version', 'files'} or value['version'] != VERSION or set(value['files']) != set(PINS):
        raise ValueError('D3.1 fixed component source required')
    for name, pin in PINS.items():
        raw = value['files'][name].encode()
        if len(raw) > 1024**2 or hashlib.sha256(raw).hexdigest() != pin:
            raise ValueError('D3.1 component source pin mismatch: '+name)
    return value['files']


def validate(schedule, contract, source):
    checked(source)
    if contract.get('task_id') != 'D3.1':
        raise ValueError('D3.1 component validator task mismatch')
    proc = subprocess.run([sys.executable, '-I', '-S', '-B', str(Path(__file__).resolve())],
        input=json.dumps(dict(source=source, schedule=schedule, contract=contract)),
        capture_output=True, text=True, timeout=30, env={k:os.environ[k] for k in ('TMPDIR',) if k in os.environ})
    if proc.returncode:
        raise ValueError('D3.1 component schedule validation failed: '+proc.stderr[-3000:])
    if json.loads(proc.stdout) != {'passed': True}:
        raise ValueError('D3.1 component validation response')


class _Pinned(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, files, root):
        self.files, self.root = files, root
    def find_spec(self, fullname, path=None, target=None):
        if fullname != 'caesrbench' and not fullname.startswith('caesrbench.'):
            return None
        rel = fullname.removeprefix('caesrbench').lstrip('.').replace('.', '/')
        package = (rel+'/' if rel else '')+'__init__.py'
        module = rel+'.py'
        if package in self.files or any(n.startswith(rel+'/') for n in self.files) or not rel:
            return importlib.util.spec_from_loader(fullname, self, is_package=True)
        if module in self.files:
            return importlib.util.spec_from_loader(fullname, self, is_package=False)
        raise ImportError('Unpinned component import: '+fullname)
    def create_module(self, spec):
        return None
    def exec_module(self, module):
        rel = module.__name__.removeprefix('caesrbench').lstrip('.').replace('.', '/')
        name = ((rel+'/' if rel else '')+'__init__.py') if module.__spec__.submodule_search_locations is not None else rel+'.py'
        if module.__spec__.submodule_search_locations is not None:
            module.__path__ = []
        module.__file__ = str(self.root/name)
        if name in self.files:
            exec(compile(self.files[name], module.__file__, 'exec'), module.__dict__)


if __name__ == '__main__':
    raw = sys.stdin.read(2*1024**2+1)
    if len(raw) > 2*1024**2:
        raise ValueError('D3.1 metadata input byte bound')
    value = json.loads(raw)
    files = checked(value['source'])
    with tempfile.TemporaryDirectory(prefix='d31-metadata-') as temporary:
        root = Path(temporary)
        for name, content in files.items():
            if name.endswith('.json'):
                target = root/name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
        sys.meta_path.insert(0, _Pinned(files, root))
        from caesrbench.tasks.d3_construction.evaluation_schedule import validate_schedule
        if value['contract'].get('task_id') != 'D3.1':
            raise ValueError('D3.1 task required')
        validate_schedule(value['schedule'], value['contract'])
        print(json.dumps({'passed': True}))
