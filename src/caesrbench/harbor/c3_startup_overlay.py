"""Standalone, source-bound D7.1 log preservation entry; no scientific changes.

Installed as harbor_c3_startup.py only by an explicit new native installation.
Original constructors, the 120-second connect deadline, and close run unchanged.
"""
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import sys

ORIGINAL_SHA256 = '68fc2d77e84e1d340556dd7736d27b890974806e2788e0aa3c96c03dc196d7ac'
PRIVATE = Path('/workspace/session/c3-private')
SOURCE = PRIVATE/'src/caesrbench/tasks/c3_common/blender_bridge.py'
MODULE = 'caesrbench.tasks.c3_common.blender_bridge'
MAX_LOG_BYTES = 1024 * 1024
MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_LOGS = 4


def open_directory(path):
    """Walk absolute directories by descriptors, refusing every linked ancestor."""
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Absolute run-owned directory required')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in path.parts[1:]:
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def bounded_log(path):
    parent = open_directory(Path(path).parent)
    try:
        fd = os.open(Path(path).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                    or before.st_uid != os.geteuid() or before.st_size > MAX_SOURCE_BYTES):
                raise ValueError('Renderer log is not a bounded owned regular file')
            offset = max(0, before.st_size - MAX_LOG_BYTES)
            data = os.pread(fd, min(before.st_size, MAX_LOG_BYTES), offset)
            return data, dict(source_bytes=before.st_size, offset=offset,
                truncated=offset > 0, captured_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def preserve(renderer, private=PRIVATE):
    """Only the exact original D7.1 temporary-directory layout is admissible."""
    private = Path(private)
    source = Path(renderer.out_dir)
    relative = source.relative_to(private/'tmp')
    if (len(relative.parts) != 3 or not re.fullmatch(r'd71_quick_[a-z0-9_]{8}', relative.parts[0])
            or relative.parts[1:] != ('observations', 'bridge')):
        raise ValueError('Unknown renderer output ownership')
    data, record = bounded_log(source/'blender.log')
    root = open_directory(private)
    try:
        try: os.mkdir('renderer-startup', mode=0o700, dir_fd=root)
        except FileExistsError: pass
        target = os.open('renderer-startup', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
        try:
            info = os.fstat(target)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError('Diagnostic directory is not private')
            # Exclusive slots bound total files and bytes, even after repeated closes.
            for index in range(MAX_LOGS):
                try:
                    fd = os.open(f'{index}.log', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=target)
                    break
                except FileExistsError: continue
            else: raise ValueError('Renderer diagnostic file bound')
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data); stream.flush(); os.fsync(stream.fileno())
            record.update(original_source_sha256=ORIGINAL_SHA256,
                source_relative=str(relative/'blender.log'), server_pid=os.getpid())
            fd = os.open(f'{index}.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=target)
            with os.fdopen(fd, 'w') as stream:
                json.dump(record, stream, sort_keys=True); stream.flush(); os.fsync(stream.fileno())
        finally: os.close(target)
    finally: os.close(root)
    return record


def wrap_close(original, capture=preserve):
    def close(self, *args, **kwargs):
        if not getattr(self, '_harbor_startup_log_attempted', False):
            self._harbor_startup_log_attempted = True
            try: capture(self)
            except Exception as exc:
                # Fixed classification only: no paths, environment, or arbitrary exception payload.
                try: print('HARBOR_RENDERER_LOG_CAPTURE_REFUSED='+type(exc).__name__, file=sys.stderr, flush=True)
                except Exception: pass  # A closed stderr must not suppress original close.
        return original(self, *args, **kwargs)
    return close


def install():
    parent = open_directory(SOURCE.parent)
    try:
        fd = os.open(SOURCE.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 1024*1024:
                raise ValueError('Original Blender bridge source bound')
            raw = stream.read()
    finally: os.close(parent)
    if hashlib.sha256(raw).hexdigest() != ORIGINAL_SHA256 or MODULE in sys.modules:
        raise ValueError('Original Blender bridge source identity differs or is preloaded')
    # Refuse bytecode overriding the verified source, including timestamp-valid caches.
    if (any(SOURCE.with_suffix(suffix).exists() for suffix in ('.pyc', '.pyo'))
            or any((SOURCE.parent/'__pycache__').glob('blender_bridge.*.py[co]'))):
        raise ValueError('Unattested Blender bridge bytecode')
    bridge = importlib.import_module(MODULE)
    if Path(bridge.__file__) != SOURCE:
        raise ValueError('Foreign Blender bridge import')
    bridge.BlenderRenderer.close = wrap_close(bridge.BlenderRenderer.close)


def main():
    if sys.argv[1:] != ['server', '--config', str(PRIVATE/'server.json')]:
        raise ValueError('Exact native D7.1 server entry required')
    config = json.loads((PRIVATE/'server.json').read_bytes())
    if config.get('task_id') != 'D7.1' or os.environ.get('TMPDIR') != str(PRIVATE/'tmp'):
        raise ValueError('Exact D7.1 original temporary ownership required')
    install()
    # runpy preserves argv and the original exception/traceback; there is no retry.
    runpy.run_module('caesrbench.tasks.c3_common.session', run_name='__main__')


if __name__ == '__main__':
    main()
