"""D54 publish-once static verification in a read-only controller namespace.

The host publisher is trusted. Each version is an independent copy; it must
never be edited after publication. Consumers cannot write it, including through
inherited descriptors. No receipt here authorizes a model, Pod, or submission.
"""
import argparse
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys

from .schema import ContractError, canonical_bytes, digest

SCHEMA = 'harbor-d54-published-release-v1'
LIMIT = 16 * 1024**2
VERIFIED_INDEX_LIMIT = 64 * 1024**2
_active = None


def _plain(value):
    path = Path(value)
    if not path.is_absolute() or path.resolve() != path or any(p.is_symlink() for p in (path, *path.parents)):
        raise ContractError('Published D54 paths must be absolute and unlinked')
    return path


def _sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _read(path, expected, *, limit=LIMIT):
    path = _plain(path)
    if not path.is_file() or path.stat().st_size > limit:
        raise ContractError('Bounded D54 publication metadata required')
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ContractError('D54 publication metadata exceeds its byte limit')
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ContractError('D54 publication metadata changed')
    return json.loads(raw)


def _write(path, value, *, limit=LIMIT):
    raw = canonical_bytes(value)
    if len(raw) > limit:
        raise ContractError('D54 publication metadata exceeds its byte limit')
    with path.open('xb') as stream:
        stream.write(raw)
    path.chmod(0o444)
    return hashlib.sha256(raw).hexdigest()


def _guard(root, controller, publisher_userns):
    # A flag, chmod, mtime, or an ordinary host path is never a seal.
    if os.stat('/proc/self/ns/user').st_ino == publisher_userns:
        raise ContractError('D54 consumer must enter a separate user namespace')
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
    if any(int(status[name].strip(), 16) for name in ('CapEff', 'CapPrm', 'CapBnd')):
        raise ContractError('Published D54 consumer must drop all capabilities')
    for path in (root, controller):
        if not os.statvfs(path).f_flag & os.ST_RDONLY:
            raise ContractError('Published D54 consumer requires a read-only mount')
    # Check every visible writable mount on this filesystem, including aliases.
    # Mount roots, rather than path names, identify bind-mount aliases.
    import re
    def decode(value): return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), value)
    mounts=[];mount_ids=set()
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        fields=line.split();mount_ids.add(int(fields[0]))
        mounts.append((fields[2],Path(decode(fields[3])),Path(decode(fields[4])),fields[5].split(',')))
    covering=max((m for m in mounts if root.is_relative_to(m[2])),key=lambda m:len(m[2].parts))
    storage=covering[1]/root.relative_to(covering[2])
    for device,source,target,options in mounts:
        if 'rw' in options and (target.is_relative_to(root) or
                device==covering[0] and (storage.is_relative_to(source) or source.is_relative_to(storage))):
            raise ContractError('D54 publication has a writable mount alias')
    if _plain(Path(__file__).parents[1]) != controller:
        raise ContractError('D54 controller is not executing from its published installation')
    # Also reject writable aliases into any protected inode exposed by inherited
    # descriptors. The launcher closes every non-stdio descriptor before bwrap.
    for entry in Path('/proc/self/fd').iterdir():
        try:
            descriptor=os.dup(int(entry.name))
        except OSError as exc:
            if exc.errno==errno.EBADF:continue
            raise
        try:
            # Pin the observed FD: the concurrent resource monitor can close or
            # reuse its directory FD while this owner thread checks the seal.
            pinned=Path('/proc/self/fd',str(descriptor));info=os.fstat(descriptor)
            target=Path(os.readlink(pinned))
            metadata=dict(line.split(':',1) for line in Path('/proc/self/fdinfo',str(descriptor)).read_text().splitlines())
            # In-namespace monitor directories follow the already checked mount
            # topology. An inherited host directory instead retains its old,
            # invisible mount and can bypass the consumer's readonly bind.
            if stat.S_ISDIR(info.st_mode) and int(metadata['mnt_id']) not in mount_ids:
                raise ContractError('D54 published consumer inherited a directory descriptor')
            if target.is_absolute() and target.is_relative_to(root):
                flags=int(metadata['flags'],8)
                if flags & os.O_ACCMODE != os.O_RDONLY or not os.statvfs(pinned).f_flag & os.ST_RDONLY:
                    raise ContractError('D54 publication has an inherited writable file alias')
        finally:os.close(descriptor)


class Publication:
    def __init__(self, descriptor):
        if type(descriptor) is not dict or set(descriptor) != {'path', 'sha256'}:
            raise ContractError('Exact D54 published-release descriptor required')
        self.descriptor = dict(descriptor)
        self.path = _plain(descriptor['path'])
        self.value = _read(self.path, descriptor['sha256'])
        if self.value.get('schema') != SCHEMA or self.path != Path(self.value['root'])/'release.json':
            raise ContractError('D54 publication identity/path changed')
        self.root = _plain(self.value['root'])
        self.controller = self.root/'controller/caesrbench'
        self.check()
        if (str(Path(sys.executable).resolve()) != self.value['interpreter']['path'] or
                _sha(Path(sys.executable).resolve()) != self.value['interpreter']['sha256']):
            raise ContractError('D54 published interpreter identity changed')
        self.data = _read(self.root/'verified.json', self.value['verified_sha256'], limit=VERIFIED_INDEX_LIMIT)
        self.collecting = False

    def check(self):
        _guard(self.root, self.controller, self.value['publisher_userns'])
        value = _read(self.path, self.descriptor['sha256'])
        if value != self.value:
            raise ContractError('D54 published version replaced')
        if list((self.root.stat().st_dev, self.root.stat().st_ino)) != value['storage_identity']:
            raise ContractError('D54 published storage replaced; publish a new version')

    def file(self, identity, root):
        path = Path(root)/identity.path
        if not path.is_absolute() or not path.is_relative_to(self.root):
            return False
        if '..' in path.parts:
            raise ContractError('D54 published member path is not canonical')
        expected = self.data['files'].get(str(path.relative_to(self.root)))
        if expected != identity.sha256:
            raise ContractError('D54 file differs from published closure')
        # Sidecars are small and always freshly hashed, even on a static hit.
        if path.name in {'runtime.json', 'facade-inputs.json', 'public_binding.json'}:
            identity._verify_bytes(Path(root))
        return True

    def result(self, name, key, compute):
        path = Path(key if isinstance(key, str) else key[0])
        if not path.is_relative_to(self.root):
            return compute()
        self.check()
        cache_key = digest([name, key])
        if cache_key not in self.data['results']:
            raise ContractError('D54 static inputs differ; publish a new release')
        return json.loads(canonical_bytes(self.data['results'][cache_key]))

    def claude_config(self, value):
        """Resolve the requested binary to this version's independently copied CLI.

        The source path is provenance, not the executed file. Model, route and
        authentication remain per-run inputs. Older releases retain full checks.
        """
        pin = self.data.get('native_claude')
        if pin is None or value.get('kind') != 'claude-native':
            return value
        self.check()
        binary = Path(value['binary']).resolve()
        installed = self.root/'cli/claude'
        if (str(binary) not in (pin['source'], str(installed)) or
                value['executable_sha256'] != pin['sha256']):
            raise ContractError('D54 Claude executable differs; publish a new version')
        self.claude(installed, pin['sha256'])
        return dict(value, binary=str(installed))

    def claude(self, binary, expected):
        pin = self.data.get('native_claude')
        if pin is None or Path(binary) != self.root/'cli/claude':
            return False
        self.check()
        path = _plain(binary)
        if (expected != pin['sha256'] or self.data['files'].get('cli/claude') != expected or
                _cli_identity(path) != pin['file_identity']):
            raise ContractError('D54 published Claude executable changed; publish a new version')
        return True


class _Collector:
    collecting = True
    def __init__(self, root=None):
        self.root = root
        self.data = {'results': {}}
    def file(self, identity, root):
        return False
    def result(self, name, key, compute):
        cache_key = digest([name, key])
        if cache_key not in self.data['results']:
            self.data['results'][cache_key] = compute()
        return json.loads(canonical_bytes(self.data['results'][cache_key]))


def activate(descriptor):
    global _active
    if _active is not None and not _active.collecting:
        if _active.descriptor != descriptor:
            raise ContractError('One published D54 version per controller process')
        _active.check()
    else:
        _active = Publication(descriptor)
    return _active


def check_config(config):
    if _active is None or _active.collecting:
        return
    _active.check()
    for key, value in _active.data['static_config'].items():
        if config.get(key) != value:
            raise ContractError('D54 per-run config changed published '+key)


def verified_claude(binary, expected):
    # Optional native-harness hook: no imports added to closed runtime payloads.
    return _active is not None and not _active.collecting and _active.claude(binary, expected)


def _cli_identity(path):
    info = path.stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
        info.st_ctime_ns, info.st_mode, info.st_nlink]


def _publish_claude(config, root):
    harness = config.get('harness')
    if harness is None:
        return None
    if harness.get('kind') != 'claude-native':
        return None
    source = _plain(Path(harness['binary']).resolve())
    expected = harness['executable_sha256']
    if not source.is_file() or not os.access(source, os.X_OK) or _sha(source) != expected:
        raise ContractError('Native CLI executable identity changed')
    target = root/'cli/claude'; target.parent.mkdir()
    with source.open('rb') as incoming, target.open('xb') as outgoing:
        shutil.copyfileobj(incoming, outgoing, 1024**2)
    target.chmod(0o555)
    if _sha(target) != expected or _sha(source) != expected or target.stat().st_nlink != 1:
        raise ContractError('D54 Claude executable changed during independent copy')
    return dict(source=str(source), sha256=expected, file_identity=_cli_identity(target))


def _copy_tree(source, target):
    source = _plain(source)
    target.mkdir(parents=True)
    for path in sorted(source.rglob('*')):
        relative = path.relative_to(source)
        if '__pycache__' in relative.parts:
            continue
        info = path.lstat()
        destination = target/relative
        if stat.S_ISDIR(info.st_mode):
            destination.mkdir()
        elif stat.S_ISREG(info.st_mode):
            before = _sha(path)
            with path.open('rb') as incoming, destination.open('xb') as outgoing:
                shutil.copyfileobj(incoming, outgoing, 1024**2)
            destination.chmod(0o444 | (info.st_mode & 0o111))
            if _sha(destination) != before or _sha(path) != before or destination.stat().st_nlink != 1:
                raise ContractError('D54 publication source changed during independent copy')
        else:
            raise ContractError('D54 publication refuses symlinks and special members')


STATIC_KEYS = ('package_root', 'binding', 'profile', 'runtime', 'manifest', 'public', 'context', 'inputs')


def validate_static(config):
    """Original D54 scientific closure, without constructing an execution grant."""
    if type(config) is not dict or set(config) != set(STATIC_KEYS):
        raise ContractError('Exact D54 static publication configuration required')
    from .tasks.d5_publication import validate_static as validate_task
    from .schema import TaskBinding, TaskProfile
    from .d5_time_policy import profiles as current_profiles
    from .c2_public import PreparedC2Public
    from .d54_development_context import D54DevelopmentContext
    from .d54_development_remote_inputs import D54FacadeStaticInputs
    from .d54_native_runtime import D54RoleRuntime
    from .d54_native_inputs import verify_runtime, static_capacity_bytes
    from .d54_development_instruction import build
    validate_task(config)
    binding = TaskBinding.from_dict(_read(config['binding']['path'], config['binding']['sha256']))
    profile = TaskProfile.from_dict(config['profile'])
    if binding.task_id != 'D5.4' or profile.sha256 != current_profiles()['D5.4'].sha256:
        raise ContractError('Exact D54 static task/profile required')
    runtime = config['runtime']; inputs = config['inputs']; public = config['public']
    verify_runtime(binding, D54RoleRuntime(Path(runtime['directory']), runtime['receipt_sha256']))
    context = D54DevelopmentContext(canonical_bytes(_read(config['context']['path'], config['context']['sha256'])).decode())
    static = D54FacadeStaticInputs(Path(inputs['directory']), inputs['receipt_sha256']).verify()
    public = PreparedC2Public(Path(public['path']), public['sha256'])
    if tuple(binding.public_files) != public.public_files('tasks/D5.4/public'):
        raise ContractError('D54 facade public inputs differ from canonical public package')
    if static['context_sha256'] != context.sha256 or static['binding_sha256'] != binding.sha256:
        raise ContractError('D54 static inputs differ from genuine binding/context')
    stage = next(s for s in profile.stages if s.stage_id == 'development')
    visible = binding.stage_files('development')
    if (stage.data['active_seconds'] != 3600 or visible['private'] or visible['metadata']
            or set(visible['public']) != set(binding.public_files)
            or len(binding.case_ids) != 12 or len(set(binding.case_ids)) != 12):
        raise ContractError('D54 original case set/public development boundary required')
    build(public)
    static_capacity_bytes(binding, config['package_root'])


def publish(config, destination):
    """Publish an already prepared D54 config; full validation, no dispatch.

    The old configuration remains usable. Only static descriptors move; run
    authorization, routes, controls, claims and outputs are never published.
    """
    if type(config) is not dict or not set(STATIC_KEYS) <= set(config):
        raise ContractError('Complete D54 static publication inputs required')
    root = _plain(destination)
    if root.exists():
        raise ContractError('D54 release versions must use a fresh destination')
    sources = dict(package=config['package_root'], runtime=config['runtime']['directory'],
        public=config['public']['path'], inputs=config['inputs']['directory'],
        controller=str(Path(__file__).parents[1]))
    if any(root.is_relative_to(_plain(p)) or _plain(p).is_relative_to(root) for p in sources.values()):
        raise ContractError('D54 publication must be independent of all sources')
    root.mkdir(parents=True, mode=0o700)
    updated = json.loads(canonical_bytes(config)); updated.pop('published_release', None)
    for name, source in sources.items():
        _copy_tree(source, root/('controller/caesrbench' if name == 'controller' else name))
    cli = _publish_claude(config, root)
    if cli is not None:
        _write(root/'cli/provenance.json', cli)
        updated['harness']['binary'] = str(root/'cli/claude')
    updated['package_root'] = str(root/'package')
    for name in ('runtime', 'inputs'):
        updated[name]['directory'] = str(root/name)
    updated['public']['path'] = str(root/'public')
    for name in ('binding', 'manifest', 'context'):
        value = _read(config[name]['path'], config[name]['sha256'])
        sha = _write(root/(name+'.json'), value)
        updated[name] = dict(path=str(root/(name+'.json')), sha256=sha)
    # Full original make_job validates the relocated scientific closure and
    # factory in the exact installed controller that fresh consumers will use.
    pending = root/'publish-input.json'; _write(pending, updated)
    env = dict(os.environ, PYTHONPATH=str(root/'controller'), PYTHONDONTWRITEBYTECODE='1')
    subprocess.run([sys.executable, '-B', '-m', 'caesrbench.harbor.d54_published_release', '_finish', str(root)],
        env=env, check=True, close_fds=True)
    pending.unlink()
    for path in sorted(root.rglob('*'), reverse=True):
        if path.is_dir(): path.chmod(0o555)
    root.chmod(0o555)
    return dict(path=str(root/'release.json'), sha256=_sha(root/'release.json'))


def _finish(root):
    global _active
    from .d54_development_provider import make_job
    config = json.loads((root/'publish-input.json').read_bytes())
    _active = _Collector(root)
    try:
        if set(config) == set(STATIC_KEYS):
            validate_static(config)
        else:
            make_job(config)
        data = _active.data
    finally:
        _active = None
    files = {str(p.relative_to(root)): _sha(p) for p in sorted(root.rglob('*'))
        if p.is_file() and p.name != 'publish-input.json'}
    data.update(files=files, static_config={key: config[key] for key in STATIC_KEYS})
    if set(config) == set(STATIC_KEYS):
        data['static_validation'] = 'd54-static-publication-v1'
    if (root/'cli/provenance.json').is_file():
        data['native_claude'] = _read(root/'cli/provenance.json', files['cli/provenance.json'])
    sha = _write(root/'verified.json', data, limit=VERIFIED_INDEX_LIMIT)
    _write(root/'release.json', dict(schema=SCHEMA, root=str(root), verified_sha256=sha,
        storage_identity=[root.stat().st_dev, root.stat().st_ino], publisher_userns=os.stat('/proc/self/ns/user').st_ino,
        installation_kind='independent-complete-controller-source-copy',
        interpreter=dict(path=str(Path(sys.executable).resolve()),sha256=_sha(Path(sys.executable).resolve())),
        source_bytes=sum(p.stat().st_size for p in root.rglob('*') if p.is_file()),
        model_calls=0, pods=0, qualification_passed=False))


def _run_namespace(command):
    """Forward exact launcher-PID cancellation to the pinned controller only.

    bwrap itself does not forward TERM/INT. Its separate session prevents a
    terminal/group signal from killing it before our forwarding handler runs.
    Keep its actual child alive long
    enough to perform the supervisor's original bounded cleanup, then preserve
    its exit status. This wrapper creates no activity or cleanup deadline.
    """
    from caesrbench.runtime.cpu_isolation import pidfd_open, _pidfd_syscall

    def send(descriptor, signum):
        if hasattr(signal, 'pidfd_send_signal'):
            signal.pidfd_send_signal(descriptor, signum)
        else:
            _pidfd_syscall(424, descriptor, signum, 0, 0)

    # Fail before starting any controller if the required ownership primitive
    # is unavailable (some Python builds need the existing Linux fallback).
    probe = pidfd_open(os.getpid())
    try: send(probe, 0)
    finally: os.close(probe)
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    pending = None
    forwarded = False
    target = None
    incoming = outgoing = None

    def forward():
        nonlocal forwarded
        if pending is not None and target is not None and not forwarded:
            forwarded = True
            try: send(target, pending)
            except ProcessLookupError: pass  # Already exited; never signal a reused PID.

    def cancel(signum, _frame):
        nonlocal pending
        if pending is None: pending = signum
        forward()

    try:
        for sig in previous: signal.signal(sig, cancel)
        incoming, outgoing = os.pipe()
        process = subprocess.Popen([command[0], '--info-fd', str(outgoing), *command[1:]],
            close_fds=True, pass_fds=(outgoing,), start_new_session=True)
        os.close(outgoing); outgoing = None
        with os.fdopen(incoming, 'rb') as stream:
            incoming = None
            raw = stream.read(65537)
        if raw:
            if len(raw) > 65536: raise ContractError('Oversized bwrap controller identity')
            child = json.loads(raw).get('child-pid')
            if type(child) is not int or child <= 0:
                raise ContractError('Missing bwrap controller PID')
            try:
                target = pidfd_open(child)
                # Opening the pidfd fixes the target; this subsequent parent
                # check rejects PID reuse between bwrap's receipt and the open.
                parent = int(Path('/proc', str(child), 'stat').read_text().rsplit(')', 1)[1].split()[1])
                if parent != process.pid:
                    os.close(target); target = None
            except (ProcessLookupError, FileNotFoundError):
                if target is not None: os.close(target); target = None
            forward()  # Includes a signal received before --info-fd was ready.
        status = process.wait()
        if status < 0: status = 128 - status
        return status or (128 + pending if pending is not None else 0)
    finally:
        for sig, handler in previous.items(): signal.signal(sig, handler)
        for descriptor in (incoming, outgoing, target):
            if descriptor is not None: os.close(descriptor)


def launch(descriptor, argv, *, writable):
    """Execute a trusted controller command in the immutable namespace.

    Writable directories are explicit existing run-parent/claim/cache paths;
    no ancestor of the release can be writable. Credentials stay read-only.
    """
    root = _plain(descriptor['path']).parent
    _read(root/'release.json', descriptor['sha256'])
    directories = [_plain(path) for path in writable]
    for path in directories:
        if not path.is_dir() or root.is_relative_to(path) or path.is_relative_to(root):
            raise ContractError('Writable D54 path overlaps publication or is not a directory')
    for fd in range(3):
        try: info = os.fstat(fd)
        except OSError: continue
        if stat.S_ISDIR(info.st_mode):
            raise ContractError('D54 launcher rejects directory stdio')
        if stat.S_ISREG(info.st_mode):
            target = Path(os.readlink('/proc/self/fd/'+str(fd)))
            if target.is_relative_to(root):
                raise ContractError('D54 launcher rejects publication file stdio')
    command = ['bwrap', '--unshare-user', '--ro-bind', '/', '/', '--dev', '/dev', '--cap-drop', 'ALL']
    for path in directories:
        command += ['--bind', str(path), str(path)]
    command += ['--setenv', 'PYTHONPATH', str(root/'controller'), '--setenv', 'PYTHONDONTWRITEBYTECODE', '1', '--', *argv]
    return _run_namespace(command)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('publish'); p.add_argument('--config', required=True); p.add_argument('--destination', required=True)
    p = commands.add_parser('_finish'); p.add_argument('root')
    p = commands.add_parser('launch'); p.add_argument('--release', required=True); p.add_argument('--sha256', required=True)
    p.add_argument('--writable', action='append', default=[]); p.add_argument('argv', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command == 'publish':
        print(json.dumps(publish(json.loads(Path(args.config).read_bytes()), args.destination), sort_keys=True))
    elif args.command == '_finish':
        _finish(_plain(args.root))
    else:
        argv = args.argv[1:] if args.argv[:1] == ['--'] else args.argv
        if not argv: parser.error('launch requires a trusted command')
        raise SystemExit(launch(dict(path=args.release, sha256=args.sha256), argv, writable=args.writable))


if __name__ == '__main__':
    sys.modules['caesrbench.harbor.d54_published_release'] = sys.modules[__name__]
    main()
