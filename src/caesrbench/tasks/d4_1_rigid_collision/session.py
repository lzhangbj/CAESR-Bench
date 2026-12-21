"""Shared provider, file-tool and scripted-agent helpers used across D4 tasks.

D4.1 execution is implemented by persistent_session.py. This module has no
standalone task runner; other task families also import its shared helpers.
"""
import argparse
import asyncio
import ast
import base64
import io
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

from caesrbench.agents.common_tools import FILE_TOOL, compile_action
from caesrbench.tasks.c2_common.agent import C2ControlledAgent as ControlledAgent
from .package import digest, inventory, snapshot, validate_receipt
from .state import read_json, write_json, validate_state
from .runtime import PERSISTENT_WORKSPACE_BYTES, PERSISTENT_WORKSPACE_ENTRIES

BACKEND = 'claude-local'
MODEL = 'claude-opus-5-5'
WORKSPACE_BYTES = PERSISTENT_WORKSPACE_BYTES
MAX_FILES = PERSISTENT_WORKSPACE_ENTRIES

TOOL_GUIDE = '''D4.1 development tools

Shared read_file/write_file/edit_file/list_files operate on /public (read only)
and persistent /work. Save main.py, submission.json and summary.md under
/work/submission. The submission command is ["/opt/python/bin/python",
"/submission/main.py"]. The public SDK is on PYTHONPATH during evaluation.

terminal supports Python argv only (python3 or /opt/python/bin/python). It sees
a READ-ONLY copy of persistent /work at /submission; its /work and /tmp are
scratch space discarded after each command. Use write_file/edit_file to persist
source and notes. There is no shell, pip, network, physics engine, subprocess
creation or background execution. NumPy/SciPy are available. For example:
["python3", "-c", "import numpy as np; print(np.eye(3))"].

Additional terminal commands, dispatched by the trusted public-only controller:
["d4-remove", "/work/path"] removes a persistent file or empty directory.
["d4-public-test", "003"] runs your current submission on public demo 003 and
returns its configured temporal score (center/facing/up in the current task) and saved state/error diagnostics.
["d4-preview", "003"] renders the latest successful public-test states using
Blender 4.5.3, with no dynamics. Returns PNG/video paths under /work/feedback.
["d4-video-frame", "/public/demos/003/response.mp4", "7"] extracts a numbered
video frame to a PNG under /work/feedback for inspect_image. Frame indices start
at zero. Only public demonstration videos or trusted preview videos are allowed.
inspect_image supports bounded RGB8 PNGs, including public initial/strip images,
preview images and extracted video frames; mode=native delivers pixels to the selected model.

public_check validates syntax/packaging only. It does not test physics. submit
freezes the executable package and ends development; hidden rollouts and scores
are produced afterwards and are never returned during development. Public tests,
previews, media tools and inference all count toward the active development clock.
'''


def provider_configuration(provider_settings=None):
    """Validate an explicit operator route; never substitute another provider."""
    settings = dict(provider_settings or {})
    unknown = set(settings) - {'provider', 'model', 'effort', 'credential_file'}
    if unknown:
        raise ValueError('Unsupported provider settings: '+', '.join(sorted(unknown)))
    provider = settings.get('provider', BACKEND)
    model = settings.get('model', MODEL if provider in ('claude', 'claude-local') else None)
    effort = settings.get('effort', 'high')
    if provider not in ('claude-local', 'claude', 'codex', 'gemini', 'fireworks'):
        raise ValueError('Unsupported provider; no provider substitution')
    if not isinstance(model, str) or not model or model.startswith('-') or len(model) > 200:
        raise ValueError('An explicit bounded model identifier is required')
    if effort not in ('low', 'medium', 'high', 'xhigh', 'max'):
        raise ValueError('Unsupported reasoning effort')
    credential = settings.get('credential_file')
    if provider in ('claude', 'claude-local') and credential is not None:
        raise ValueError('Claude account routing uses the selected scoped account, not credential_file')
    if provider in ('gemini', 'fireworks'):
        from caesrbench.agents.hosted import hosted_settings
        hosted_settings(provider, model, effort)
    return dict(provider=provider, model=model, effort=effort, credential_file=credential)


def provider_preflight(provider_settings=None):
    """Resolve explicit route without executing it or touching credentials."""
    settings = provider_configuration(provider_settings)
    provider = settings['provider']
    binary = None if provider in ('gemini', 'fireworks') else shutil.which(provider)
    result = dict(backend=provider, model=settings['model'], effort=settings['effort'], binary=binary,
                  route_available=binary is not None, route_sha256=digest(binary) if binary else None,
                  model_calls=0, native_execution_tools=False, authentication_checked=False)
    if provider in ('gemini', 'fireworks'):
        from caesrbench.agents.hosted import hosted_config
        config = hosted_config(provider, settings['model'])
        result.update(route_available=True, endpoint=config.endpoint, model=config.model_id)
    elif provider == 'codex':
        from caesrbench.agents.providers.codex_account import preflight_controller_state
        preflight_controller_state()
        result['controller_state_preflight'] = 'private_tmp_passed'
    return result


class PersistentControlledAgent(ControlledAgent):
    """Adapt generic context recovery to persistent controller file tools."""
    def _recovery_action(self, feedback):
        state = self.recovery
        before = state['offset'] if state else 0
        action = super()._recovery_action(feedback)
        if action is not None and self.recovery is state:
            chunk = state['raw'][before:state['offset']].decode('utf-8')
            return compile_action('write_file', dict(path=state['path'], content=chunk, append=before > 0))
        return action


def create_agent(directory, provider_settings=None):
    settings = provider_configuration(provider_settings)
    route = provider_preflight(settings)
    if not route['route_available']:
        raise RuntimeError('Requested '+route['backend']+' route unavailable; no provider substitution')
    provider = settings['provider']
    model_settings = {}
    if provider in ('claude', 'claude-local'):
        from caesrbench.agents.providers.claude_account import ClaudeAccountModel
        model = ClaudeAccountModel(Path(directory)/'provider', Path(directory)/'unused-ledger.json',
            allow_live=True, binary=route['binary'], model=settings['model'], effort=settings['effort'],
            max_requests=None, call_seconds=None, account_seconds=None)
    elif provider == 'codex':
        from caesrbench.agents.providers.codex_account import CodexAccountModel
        model = CodexAccountModel(Path(directory)/'provider', allow_live=True,
            binary=route['binary'], model=settings['model'], effort=settings['effort'],
            credential_file=settings['credential_file'], max_requests=None, call_seconds=None,
            account_seconds=None)
    else:
        from caesrbench.agents.hosted import create_hosted_model
        model, model_settings = create_hosted_model(provider, settings['model'], settings['effort'],
            settings['credential_file'] or os.environ.get('CAESRBENCH_API_KEY_FILE'), allow_live=True, max_requests=None,
            diagnostics_path=Path(directory)/'provider_transport.jsonl')
    return PersistentControlledAgent(model, settings=model_settings, max_requests=None, max_context_bytes=None,
                           max_retries=None, explicit_submission=True), route


def _safe_path(root, relative):
    root = Path(root).resolve()
    p = Path(relative)
    if p.is_absolute() or '..' in p.parts or '\\' in str(p) or '\0' in str(p):
        raise ValueError('Invalid workspace path')
    target = root / p
    for part in [target, *target.parents]:
        if part == root.parent:
            break
        if part.is_symlink():
            raise ValueError('Symlinks are not supported')
    if not target.resolve().is_relative_to(root):
        raise ValueError('Path escapes public/workspace root')
    return target


def _size(root):
    total = count = 0
    for p in Path(root).rglob('*'):
        count += 1
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ValueError('Regular workspace files/directories required')
        if p.is_file():
            total += p.stat().st_size
    return total, count


def validate_submission(root):
    root = Path(root)
    if not root.is_dir():
        raise ValueError('Submission directory missing')
    files = inventory(root)
    if not {'main.py', 'submission.json', 'summary.md'} <= set(files):
        raise ValueError('Required main.py, submission.json and summary.md')
    size, count = _size(root)
    if size > WORKSPACE_BYTES or count > MAX_FILES:
        raise ValueError('Submission size/file limit exceeded')
    contract = read_json(root/'submission.json')
    if contract != dict(schema_version='1.0', command=['/opt/python/bin/python', '/submission/main.py']):
        raise ValueError('submission.json must declare schema_version 1.0 and the documented main.py command')
    if not (root/'summary.md').read_text().strip():
        raise ValueError('Nonempty summary.md required')
    for name in files:
        if name.endswith('.py'):
            try:
                ast.parse((root/name).read_text(), filename=name)
            except (SyntaxError, UnicodeError, RecursionError) as exc:
                raise ValueError('Invalid Python syntax in '+name+': '+str(exc)) from exc
    return dict(status='structurally_valid', files=files, bytes=size,
                physics_tested=False, hidden_feedback=False)


def _trusted_command(argv, *, seconds, cwd=None, env=None):
    if seconds <= 0:
        raise TimeoutError('Development deadline reached')
    process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True)
    try:
        stdout, stderr = process.communicate(timeout=seconds)
        if process.returncode:
            raise RuntimeError('Trusted media tool failed: '+stderr[-4000:].decode(errors='replace'))
        return stdout
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


class DevelopmentTools:
    """Public-only tools. No private package path or reference state is stored here."""
    def __init__(self, public, runtime, workspace, evidence, *, deadline, public_timeout=300):
        self.public, self.runtime, self.workspace, self.evidence = map(Path, (public, runtime, workspace, evidence))
        self.deadline = deadline
        self.public_timeout = public_timeout
        self.sequence = 0
        self.tests = {}
        self.trusted_videos = {}
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.evidence.mkdir(parents=True, exist_ok=True)

    def remaining(self):
        return max(0., self.deadline-time.monotonic())

    def path(self, name, *, write=False):
        if not isinstance(name, str):
            raise ValueError('Path string required')
        if name == '/public' or name.startswith('/public/'):
            if write:
                raise ValueError('Public evidence is read only')
            return _safe_path(self.public, name.removeprefix('/public').lstrip('/'))
        if name == '/work' or name.startswith('/work/'):
            return _safe_path(self.workspace, name.removeprefix('/work').lstrip('/'))
        if name.startswith('/'):
            raise ValueError('Only /public and /work paths are exposed')
        return _safe_path(self.workspace, name)

    def save(self, name, data, *, append=False):
        p = self.path(name, write=True)
        total, count = _size(self.workspace)
        old = p.stat().st_size if p.is_file() else 0
        new = old+len(data) if append else len(data)
        missing_dirs = sum(not q.exists() for q in p.parents if q.is_relative_to(self.workspace))
        if total-old+new > WORKSPACE_BYTES or count+missing_dirs+(not p.exists()) > MAX_FILES:
            raise ValueError('Persistent workspace quota exceeded')
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open('ab' if append else 'wb') as f:
            f.write(data)
        return p

    def file_tool(self, request):
        kind = request['kind']
        args = {k: v for k, v in request.items() if k != 'kind'}
        compile_action(kind, args)  # Revalidate direct/scripted requests too.
        p = self.path(request['path'], write=kind in ('write_file', 'edit_file'))
        if kind == 'write_file':
            data = request['content'].encode()
            self.save(request['path'], data, append=request.get('append', False))
            return dict(written_bytes=len(data), total_bytes=p.stat().st_size)
        if kind == 'edit_file':
            if p.stat().st_size > 8*1024**2:
                raise ValueError('Edit tool file too large; use chunked source files')
            content = p.read_text()
            if content.count(request['old']) != 1:
                raise ValueError('edit_file requires exactly one match')
            self.save(request['path'], content.replace(request['old'], request['new'], 1).encode())
            return dict(replacements=1, total_bytes=p.stat().st_size)
        if kind == 'list_files':
            names = sorted(q.name for q in p.iterdir())
            start, limit = request.get('offset', 0), request.get('limit', 128)
            return dict(entries=names[start:start+limit], total_entries=len(names),
                        next_offset=start+limit if start+limit < len(names) else None)
        if kind == 'read_file':
            offset, limit = request.get('offset', 0), request.get('limit', 32768)
            with p.open('rb') as f:
                f.seek(offset); data = f.read(limit)
            return dict(text=data.decode(errors='replace'), offset=offset, read_bytes=len(data),
                        total_bytes=p.stat().st_size,
                        next_offset=offset+len(data) if offset+len(data)<p.stat().st_size else None)
        if kind == 'inspect_image':
            from caesrbench.perception.png import decode_rgb_data, MAX_IMAGE_BYTES
            from PIL import Image
            if p.stat().st_size > 16*1024**2:
                raise ValueError('Image transport source exceeds 16 MiB')
            if request.get('frame', 0) != 0:
                raise ValueError('Use d4-video-frame for video frame extraction')
            width, height, pixels = decode_rgb_data(p.read_bytes(), max_bytes=16*1024**2, max_side=2048)
            im = Image.frombytes('RGB', (width, height), pixels)
            crop = request.get('crop')
            if crop:
                x, y, w, h = crop
                if x+w > width or y+h > height:
                    raise ValueError('Image crop outside source')
                im = im.crop((x, y, x+w, y+h))
            im.thumbnail((request.get('max_side', 2048),)*2)
            while True:
                stream = io.BytesIO(); im.save(stream, format='PNG'); data = stream.getvalue()
                if len(data) <= MAX_IMAGE_BYTES:
                    break
                im = im.resize((max(1, im.width*3//4), max(1, im.height*3//4)))
            return dict(mime_type='image/png', data=base64.b64encode(data).decode(),
                        inspection=dict(path=request['path'], source_size=[width, height],
                                        delivered_size=list(im.size), crop=crop, frame=0))
        raise ValueError('Unsupported file operation')

    def public_test(self, demo):
        from .runtime import run_case
        if demo not in [p.name for p in (self.public/'demos').iterdir() if p.is_dir()]:
            raise ValueError('Unknown public demonstration')
        source = self.workspace/'submission'
        validate_submission(source)
        directory = self.evidence/f'test-{self.sequence:05d}'
        shutil.copytree(source, directory/'submission')
        episode = self.public/'demos'/demo
        times = read_json(episode/'output_times_s.json')
        result = run_case(self.runtime, self.public, directory/'submission',
                          read_json(episode/'initial_state.json'), times,
                          timeout=min(self.public_timeout, self.remaining()))
        write_json(directory/'execution.json', result)
        repo = Path(__file__).resolve().parents[4]
        environment = {**os.environ, 'PYTHONPATH': str(repo/'src'),
                       'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1'}
        _trusted_command([sys.executable, '-m', 'caesrbench.tasks.d4_1_rigid_collision.public_score',
                          '--public', str(self.public.resolve()), '--demo', demo,
                          '--execution', str((directory/'execution.json').resolve()),
                          '--output', str((directory/'metrics.json').resolve())],
                         seconds=min(300, self.remaining()), cwd=repo, env=environment)
        metrics = read_json(directory/'metrics.json')
        relative = f'/work/feedback/public-test-{self.sequence:05d}'
        self.save(relative+'/execution.json', (directory/'execution.json').read_bytes())
        self.save(relative+'/metrics.json', (directory/'metrics.json').read_bytes())
        self.tests[demo] = directory
        return dict(demo=demo, score=metrics['score'], error=result['error'],
                    execution=relative+'/execution.json', metrics=relative+'/metrics.json',
                    hidden_feedback=False, metric_version=metrics.get('metric_version', 'legacy_soft_surface_v1'),
                    component_scores=metrics.get('component_scores'))

    def preview(self, demo):
        if demo not in self.tests:
            raise ValueError('Run d4-public-test for this demo first')
        execution = read_json(self.tests[demo]/'execution.json')
        episode = self.public/'demos'/demo
        times = read_json(episode/'output_times_s.json')
        ids = [b['object_id'] for b in read_json(self.public/'scene.json')['bodies']]
        if execution['error'] or len(execution['states']) != len(times):
            raise ValueError('Preview requires a complete successful public rollout')
        for state, stamp in zip(execution['states'], times):
            validate_state(state, ids, stamp)
        directory = self.evidence/f'preview-{self.sequence:05d}'
        directory.mkdir()
        shutil.copyfile(episode/'initial_state.json', directory/'initial_state.json')
        write_json(directory/'response_states.json', execution['states'])
        repo = Path(__file__).resolve().parents[4]
        command = [sys.executable, str(repo/'scripts/blender.py'), '--', '--background',
                   '--factory-startup', '--disable-autoexec', '--python', str(repo/'scripts/d4_1/render.py'),
                   '--', '--public', str(self.public.resolve()), '--episodes', str(directory.resolve()),
                   '--samples', '8', '--resolution', '256']
        _trusted_command(command, seconds=min(180, self.remaining()), cwd=repo)
        video = directory/'response.mp4'
        _trusted_command(['ffmpeg', '-v', 'error', '-y', '-threads', '1', '-framerate', '12',
                          '-i', str(directory/'frames/%03d.png'), '-c:v', 'libx264', '-threads', '1',
                          '-crf', '18', '-pix_fmt', 'yuv420p', str(video)], seconds=min(30, self.remaining()))
        prefix = f'/work/feedback/preview-{self.sequence:05d}'
        self.save(prefix+'/response.mp4', video.read_bytes())
        self.trusted_videos[prefix+'/response.mp4'] = digest(video)
        for frame in ('000', '012', '023'):
            self.save(prefix+'/'+frame+'.png', (directory/'frames'/f'{frame}.png').read_bytes())
        self.save(prefix+'/render_receipt.json', (directory/'render_receipt.json').read_bytes())
        shutil.rmtree(directory/'frames')
        return dict(video=prefix+'/response.mp4', images=[prefix+'/'+f+'.png' for f in ('000', '012', '023')],
                    blender='4.5.3', dynamics_provided=False)

    def video_frame(self, name, frame):
        if type(frame) is not int or not 0 <= frame < 24:
            raise ValueError('Frame must be an integer in 0..23')
        source = self.path(name)
        public_video = source.is_relative_to(self.public/'demos') and source.name == 'response.mp4'
        if not public_video and self.trusted_videos.get(name) != digest(source):
            raise ValueError('Only public or unmodified trusted preview videos are allowed')
        target = self.evidence/f'frame-{self.sequence:05d}.png'
        _trusted_command(['ffmpeg', '-v', 'error', '-y', '-threads', '1', '-i', str(source),
                          '-vf', f'select=eq(n\\,{frame})', '-frames:v', '1', '-threads', '1',
                          '-pix_fmt', 'rgb24', str(target)], seconds=min(30, self.remaining()))
        destination = f'/work/feedback/frame-{self.sequence:05d}.png'
        self.save(destination, target.read_bytes())
        return dict(path=destination, source=name, frame=frame)

    def execute(self, action):
        self.sequence += 1
        started = time.monotonic()
        try:
            if self.remaining() <= 0:
                raise TimeoutError('Development deadline reached')
            if action.get('type') == 'checkpoint':
                value = validate_submission(self.workspace/'submission')
            elif action.get('type') == 'exec':
                argv = action['argv']
                if not isinstance(argv, list) or not argv or any(not isinstance(v, str) or '\0' in v for v in argv):
                    raise ValueError('String argv required')
                if len(argv) == 4 and argv[:3] == ['python3', '-c', FILE_TOOL]:
                    value = self.file_tool(json.loads(argv[3]))
                elif argv[0] == 'd4-remove' and len(argv) == 2:
                    target = self.path(argv[1], write=True)
                    if target == self.workspace:
                        raise ValueError('Cannot remove workspace root')
                    if target.is_dir():
                        target.rmdir()
                    else:
                        target.unlink()
                    value = dict(removed=argv[1])
                elif argv[0] == 'd4-public-test' and len(argv) == 2:
                    value = self.public_test(argv[1])
                elif argv[0] == 'd4-preview' and len(argv) == 2:
                    value = self.preview(argv[1])
                elif argv[0] == 'd4-video-frame' and len(argv) == 3:
                    value = self.video_frame(argv[1], int(argv[2]))
                elif argv[0] in ('python3', '/opt/python/bin/python'):
                    from .runtime import execute_python
                    arguments = argv[1:]
                    if arguments[:1] == ['-c'] and len(arguments) >= 2:
                        script = 'import sys\nsys.argv='+repr(['-c', *arguments[2:]])+'\n'+arguments[1]
                    elif arguments[:1] == ['-m'] and len(arguments) >= 2:
                        script = 'import sys,runpy\nsys.argv='+repr(arguments[1:])+'\nrunpy.run_module('+repr(arguments[1])+',run_name="__main__")'
                    elif arguments and not arguments[0].startswith('-'):
                        source = self.path(arguments[0])
                        if not source.is_relative_to(self.workspace):
                            raise ValueError('Executable scripts must be workspace files')
                        guest = '/submission/'+source.relative_to(self.workspace).as_posix()
                        script = ('import sys,runpy\nsys.path.insert(0,'+repr(str(Path(guest).parent))+')\n'
                                  'sys.argv='+repr([guest, *arguments[1:]])+'\nrunpy.run_path('+repr(guest)+',run_name="__main__")')
                    else:
                        raise ValueError('Use python3 -c CODE, -m MODULE, or /work/path.py')
                    result = execute_python(self.runtime, self.public, self.workspace, script,
                                            timeout=min(120, self.remaining()), max_output_bytes=1048576)
                    return self._record(action, result, started)
                else:
                    raise ValueError('Unsupported command; read /public/DEVELOPMENT.md')
            else:
                raise ValueError('Unsupported development action')
            result = dict(exit_code=0, stdout=json.dumps(value, allow_nan=False), stderr='')
        except (ValueError, KeyError, TypeError, OSError, RuntimeError, TimeoutError, subprocess.TimeoutExpired) as exc:
            result = dict(exit_code=1, stdout='', stderr=f'{type(exc).__name__}: {exc}')
        return self._record(action, result, started)

    def _record(self, action, result, started):
        result = {**result, 'runtime_seconds': time.monotonic()-started}
        write_json(self.evidence/f'action-{self.sequence:05d}.json', dict(action=action, result=result))
        return result


class ScriptedAgent:
    """Controller rehearsal actions; never claimed as model performance."""
    def __init__(self, fixture=None, *, mode='working', media=True):
        self.mode = mode
        self.actions = [compile_action('read_file', dict(path='/public/DEVELOPMENT.md'))]
        if mode != 'incomplete':
            if mode == 'working':
                if fixture is None:
                    raise ValueError('Working rehearsal requires a maintainer fixture')
                files = {str(p.relative_to(fixture)): p.read_text() for p in Path(fixture).rglob('*') if p.is_file()}
            else:
                files = dict({'main.py': 'raise RuntimeError("rehearsal crash")\n' if mode == 'crash' else 'while True: pass\n',
                              'submission.json': json.dumps(dict(schema_version='1.0', command=['/opt/python/bin/python', '/submission/main.py'])),
                              'summary.md': 'Scripted failure rehearsal; no model performance claim.\n'})
            for name, value in files.items():
                # Exercise the same transport window available to live agents.
                for offset in range(0, len(value), 8192):
                    self.actions.append(compile_action('write_file', dict(path='/work/submission/'+name,
                        content=value[offset:offset+8192], append=offset>0)))
            self.actions += [compile_action('edit_file', dict(path='/work/submission/summary.md',
                             old=files['summary.md'], new=files['summary.md']+'Controller rehearsal.\n')),
                             dict(type='exec', argv=['python3', '-c', 'import numpy as np; print(float(np.eye(3).trace()))']),
                             dict(type='checkpoint')]
            if mode == 'working':
                self.actions.append(dict(type='exec', argv=['d4-public-test', '003']))
                if media:
                    self.actions += [dict(type='exec', argv=['d4-preview', '003']),
                        dict(type='exec', argv=['d4-video-frame', '/public/demos/003/response.mp4', '7']),
                        compile_action('inspect_image', dict(path='/public/demos/003/initial.png', mode='native'))]
        self.actions += [dict(type='finish', explicit=True), dict(type='stop')]
        self.index = 0

    async def next_action(self, context, feedback):
        if self.mode == 'working' and feedback:
            if feedback.get('exit_code') not in (None, 0):
                raise RuntimeError('Working rehearsal tool failed: '+str(feedback.get('stderr')))
            previous = self.actions[self.index-1] if self.index else {}
            if previous.get('argv', [])[:1] == ['d4-public-test']:
                response = json.loads(feedback['stdout'])
                if response.get('error') is not None:
                    raise RuntimeError('Working rehearsal public rollout failed: '+str(response['error']))
        action = self.actions[self.index]; self.index += 1
        return action

    def audit_record(self):
        return dict(kind='scripted_model_free_rehearsal', provider_requests=0, live_provider_requests=0,
                    actions=self.index)

    def freeze(self):
        pass
