"""Checks run at submit time besides the task's own format validation.

* **Bytecode** (every task with a submission): ``__pycache__`` directories and ``*.pyc``/``*.pyo``
  files are never part of a taken submission. :func:`drop_bytecode` removes them from the host
  copy right after the copy-out and lists them (``dropped_bytecode``: paths, count, bytes).
* **Python syntax gate** (opt-in per task, ``TaskSpec.submission_python``): the controller compiles
  the program files of ``/work/submission`` inside the agent container with the task's own
  interpreter (``compile(source, path, 'exec', dont_inherit=True)``; nothing is imported or run,
  no bytecode is written, ``-I -B -S``). The checker text (``guest/wb_syntax_check.py``) is read
  on the controller and passed with ``-c`` on every call; the interpreter must be an absolute
  path outside the writable locations that the agent user neither owns nor can write (nor its
  directory). Each checked file's sha256 is compared with the host copy; a difference means the
  submission changed while it was taken.
* **Submission check hook** (opt-in per task, ``TaskSpec.submission_check``): an argv run inside
  the agent container (cwd ``/work``), bounded in time and output; a non-zero exit rejects the
  submission with the last lines of its output.

Both run over a direct exec channel when the environment offers ``exec_argv`` (one ``kubectl
exec``, output streamed to the controller, no files in the Pod), otherwise through ``exec``.
"""
from __future__ import annotations

import fnmatch
import hashlib
import inspect
import json
import os
import re
import shlex
import shutil
import stat
from pathlib import Path, PurePosixPath

CHECKER_PATH = Path(__file__).resolve().parent / 'guest' / 'wb_syntax_check.py'
MARK = 'WB_SYNTAX_JSON '
SUBMISSION = '/work/submission'
DEFAULT_PATTERNS = ('**/*.py',)
SYNTAX_TIMEOUT = 120
MAX_FILES = 20000
MAX_FILE_BYTES = 4 << 20
HOOK_TIMEOUT = 180
HOOK_TAIL_LINES = 20
HOOK_TAIL_BYTES = 4000
SHOWN_ERRORS = 5
MARGIN = 20.0                    # host-side bound = the command's own limit plus this
WRITABLE = ('/work', '/tmp', '/var/tmp', '/dev/shm', '/logs')
CONF_NAME = 'syntax_check.conf'  # in the control directory, for caesrbench-check (convenience only)

_PY_KEYS = {'interpreter', 'files', 'warn_files', 'mandatory', 'timeout_sec', 'max_files', 'max_file_bytes'}
_HOOK_KEYS = {'argv', 'timeout_sec', 'tail_lines', 'name'}


def checker_text() -> str:
    """The checker program, read from the controller's own package on each call."""
    return CHECKER_PATH.read_text()


def _abs_path(value, what: str) -> str:
    if not isinstance(value, str) or not value.startswith('/') or '..' in PurePosixPath(value).parts \
            or any(c in value for c in '\n\0'):
        raise ValueError(f'{what} must be an absolute container path without "..": {value!r}')
    return value


def _int(opt: dict, key: str, default: int, lo: int, hi: int) -> int:
    v = opt.get(key, default)
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise ValueError(f'{key} must be an int from {lo} to {hi}')
    return v


def _patterns(value, what: str, allow_empty: bool) -> list[str]:
    if isinstance(value, str) or not isinstance(value, (list, tuple)) or (not value and not allow_empty):
        raise ValueError(f'{what} must be a{"" if allow_empty else " non-empty"} list of patterns')
    for p in value:
        if (not isinstance(p, str) or not p or p.startswith('/') or '\n' in p
                or any(seg in ('', '.', '..') for seg in p.split('/'))):
            raise ValueError(f'bad {what} pattern {p!r}')
    return list(value)


def normalize_python(opt) -> dict | None:
    """``TaskSpec.submission_python`` -> normalized dict or None (gate off).

    ``{'interpreter': '/abs/python', 'files': ['**/*.py'], 'warn_files': [], 'mandatory': True,
    'timeout_sec': 120, 'max_files': 20000, 'max_file_bytes': 4 MiB}``; only ``interpreter`` is
    required. Patterns are relative to /work/submission: ``*.py`` = top level only, ``**/*.py`` =
    the whole tree, a plain name = that file. A syntax error in a ``files`` file rejects the
    submission; one in a file matching only ``warn_files`` is shown as a warning. ``max_files``
    counts every file of both sets."""
    if opt is None:
        return None
    if not isinstance(opt, dict):
        raise TypeError('submission_python must be a dict or None')
    extra = set(opt) - _PY_KEYS
    if extra:
        raise ValueError(f'submission_python: unknown keys {sorted(extra)}')
    interp = _abs_path(opt.get('interpreter'), 'submission_python.interpreter')
    if any(interp == w or interp.startswith(w + '/') for w in WRITABLE):
        raise ValueError(f'submission_python.interpreter {interp} is in a writable location')
    mandatory = opt.get('mandatory', True)
    if not isinstance(mandatory, bool):
        raise ValueError('submission_python.mandatory must be a bool')
    return {'interpreter': interp,
            'files': _patterns(opt.get('files', list(DEFAULT_PATTERNS)), 'submission_python.files', False),
            'warn_files': _patterns(opt.get('warn_files', []), 'submission_python.warn_files', True),
            'mandatory': mandatory,
            'timeout_sec': _int(opt, 'timeout_sec', SYNTAX_TIMEOUT, 1, 1800),
            'max_files': _int(opt, 'max_files', MAX_FILES, 1, 200000),
            'max_file_bytes': _int(opt, 'max_file_bytes', MAX_FILE_BYTES, 1, 64 << 20)}


def _one_check(opt, i: int) -> dict:
    if isinstance(opt, (list, tuple)):
        opt = {'argv': list(opt)}
    if not isinstance(opt, dict):
        raise TypeError('submission_check: each command is a dict or an argv list')
    extra = set(opt) - _HOOK_KEYS
    if extra:
        raise ValueError(f'submission_check: unknown keys {sorted(extra)}')
    argv = opt.get('argv')
    if (not isinstance(argv, (list, tuple)) or not argv
            or not all(isinstance(a, str) and '\0' not in a for a in argv) or not argv[0]):
        raise ValueError('submission_check argv must be a non-empty list of strings')
    name = opt.get('name', PurePosixPath(argv[0]).name)
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9._+ -]{1,64}', name):
        raise ValueError('submission_check name must be a short plain name')
    return {'argv': list(argv), 'name': name,
            'timeout_sec': _int(opt, 'timeout_sec', HOOK_TIMEOUT, 1, 3600),
            'tail_lines': _int(opt, 'tail_lines', HOOK_TAIL_LINES, 1, 200)}


def normalize_check(opt) -> list[dict] | None:
    """``TaskSpec.submission_check`` -> list of commands, or None (off).

    One command: ``{'argv': ['/opt/python/bin/python3', '/public/check.py'], 'name': 'build',
    'timeout_sec': 180, 'tail_lines': 20}`` (only ``argv`` required) or just the argv list. Several,
    run in order (the first failure rejects): a list of such dicts or argv lists. ``argv[0]`` is an
    absolute path or a command found through the container's PATH; the command runs in /work."""
    if opt is None:
        return None
    if isinstance(opt, (list, tuple)) and opt and all(isinstance(a, str) for a in opt):
        cmds = [opt]
    elif isinstance(opt, dict):
        cmds = [opt]
    elif isinstance(opt, (list, tuple)) and opt:
        cmds = list(opt)
    else:
        raise ValueError('submission_check must be an argv list, a dict, or a non-empty list of those')
    out = [_one_check(c, i) for i, c in enumerate(cmds)]
    names = [c['name'] for c in out]
    if len(set(names)) != len(names):
        raise ValueError(f'submission_check names must differ: {names}')
    return out


# ---------------------------------------------------------------- bytecode
def is_bytecode(rel: str) -> bool:
    parts = [p for p in rel.split('/') if p not in ('', '.')]
    return '__pycache__' in parts or (bool(parts) and parts[-1].endswith(('.pyc', '.pyo')))


def drop_bytecode(root: Path) -> dict:
    """Remove ``__pycache__`` trees and ``*.pyc``/``*.pyo`` files from the host copy ``root``
    (links are never followed). Returns ``{paths, count, bytes}`` (files; a ``__pycache__``
    directory also counts its files)."""
    root = Path(root)
    paths: list[str] = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        for d in list(dirnames):
            p = here / d
            if d == '__pycache__' and not p.is_symlink():
                for sub, _, files in os.walk(p, followlinks=False):
                    for f in files:
                        fp = Path(sub) / f
                        try:
                            total += fp.lstat().st_size
                        except OSError:
                            pass
                        paths.append(fp.relative_to(root).as_posix())
                shutil.rmtree(p)
                dirnames.remove(d)
        for f in filenames:
            p = here / f
            if f.endswith(('.pyc', '.pyo')):
                try:
                    st = p.lstat()
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    total += st.st_size
                    paths.append(p.relative_to(root).as_posix())
                    p.unlink()
    paths.sort()
    return {'paths': paths, 'count': len(paths), 'bytes': total}


# ---------------------------------------------------------------- running in the container
# The interpreter is used only when the agent user cannot have changed it: absolute, not in a
# writable location, and, for the named path and its resolved target, either on a read-only mount
# (the materials: their files belong to the agent uid but cannot change) or neither it nor its
# directory owned or writable by the running user (the agent's uid). ``timeout`` bounds the check inside the Pod.
LAUNCH_SH = r'''py=$1; t=$2; shift 2
case "$py" in /*) ;; *) echo "WB_PY_REFUSED interpreter path is not absolute"; exit 90;; esac
if [ ! -f "$py" ] || [ ! -x "$py" ]; then echo "WB_PY_MISSING $py"; exit 91; fi
r=$(readlink -f -- "$py" 2>/dev/null) || r=$py
ro() {
  awk -v p="$1" '{ m = $5; pre = (m == "/") ? "/" : m "/"
    if ((p == m || index(p, pre) == 1) && length(m) >= best) { best = length(m); o = $6 } }
    END { exit (o ~ /(^|,)ro(,|$)/) ? 0 : 1 }' /proc/self/mountinfo 2>/dev/null
}
for p in "$py" "$r"; do
  case "$p" in /work|/work/*|/tmp|/tmp/*|/var/tmp|/var/tmp/*|/dev/shm|/dev/shm/*|/logs|/logs/*)
    echo "WB_PY_REFUSED $p is in a writable location"; exit 92;; esac
  if [ "$(id -u)" != 0 ]; then
    d=$(dirname -- "$p")
    if { [ -O "$p" ] || [ -w "$p" ] || [ -O "$d" ] || [ -w "$d" ]; } && ! ro "$p"; then
      echo "WB_PY_REFUSED $p can be changed by the agent user"; exit 92
    fi
  fi
done
cd / || exit 93
if command -v timeout >/dev/null 2>&1; then exec timeout -k 5 "$t" "$py" -I -B -S "$@"; fi
exec "$py" -I -B -S "$@"
'''
# The hook: argv under ``timeout`` in /work, stdout+stderr merged, only the last lines kept (also
# bounded in bytes); our exit-status line always comes last.
HOOK_SH = r'''t=$1; n=$2; shift 2
cd /work || exit 93
if command -v timeout >/dev/null 2>&1; then T="timeout -k 5 $t"; else T=; fi
{ $T "$@" 2>&1 </dev/null; printf '\nWB_HOOK_RC=%s\n' "$?"; } | tail -n "$n" | tail -c 8192
'''


def syntax_argv(opt: dict, root: str = SUBMISSION) -> list[str]:
    return ['sh', '-c', LAUNCH_SH, 'wb-syntax', opt['interpreter'], str(opt['timeout_sec']),
            '-c', checker_text(), root, json.dumps({'files': opt['files'], 'warn': opt['warn_files']}),
            str(opt['max_files']),
            str(opt['max_file_bytes'])]


def hook_argv(opt: dict) -> list[str]:
    return ['sh', '-c', HOOK_SH, 'wb-hook', str(opt['timeout_sec']), str(opt['tail_lines'] + 2),
            *opt['argv']]


async def run_argv(env, argv: list[str], timeout: float, bounded) -> tuple[int, str, str, str]:
    """``(rc, stdout, stderr, channel)``; ``bounded(awaitable, seconds, what)`` limits the wait."""
    # ``timeout`` inside the container is the limit; the transport gets a little more so that the
    # in-container limit is what is reported, and the wait on the host is bounded once more.
    fn = getattr(env, 'exec_argv', None)
    if callable(fn):
        aw, channel = fn(argv, timeout_sec=int(timeout) + 10), 'direct'
    else:
        aw, channel = env.exec(shlex.join(argv), timeout_sec=int(timeout) + 10), 'exec'
    res = await bounded(aw if inspect.isawaitable(aw) else _done(aw), float(timeout) + 10 + MARGIN,
                        'submission check')
    return res.return_code, res.stdout or '', res.stderr or '', channel


async def _done(value):
    return value


def conf_text(opt: dict) -> str:
    """The ``caesrbench-check`` configuration (one value per line)."""
    return '\n'.join([opt['interpreter'], json.dumps({'files': opt['files'], 'warn': opt['warn_files']}),
                      str(opt['max_files']),
                      str(opt['max_file_bytes'])]) + '\n'


# ---------------------------------------------------------------- interpreting the results
def _match(parts, pats):
    if not pats:
        return not parts
    if pats[0] == '**':
        return any(_match(parts[i:], pats[1:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], pats[0]) and _match(parts[1:], pats[1:])


def pattern_match(rel: str, pattern: str) -> bool:
    """Same semantics as the checker (``*.py`` top level, ``**/*.py`` whole tree)."""
    return _match(rel.split('/'), pattern.split('/'))


def error_line(f: dict) -> str:
    e = f.get('error') or {}
    where = f['path'] + (f":{e['line']}" if e.get('line') else '')
    return f"{where}: {e.get('type', 'Error')}: {' '.join(str(e.get('message', '')).split())}"


def _failed_check(rec: dict, opt: dict, why: str) -> dict:
    """The check itself did not work (not the agent's fault). Mandatory: ``status = 'error'`` and
    the submission is not accepted; otherwise ``status = 'skipped'`` with the reason."""
    if opt['mandatory']:
        rec.update(status='error', checked=0, error=why,
                   reject=(f'the Python syntax check could not be run ({why}); this is not a problem in your '
                           'submission: run caesrbench-submit again'))
    else:
        rec.update(status='skipped', checked=0, error=why, reason=f'the check could not be run: {why}',
                   reject=None)
    return rec


def host_digest(host_files: list[dict], opt: dict) -> tuple[str, dict]:
    """Digest and ``{path: sha256}`` of the host copy's files the check covers (both pattern sets),
    computed exactly as the checker's ``tree_digest``."""
    pats = opt['files'] + opt['warn_files']
    pairs = {f['path']: f.get('sha256') for f in host_files
             if 'sha256' in f and any(pattern_match(f['path'], p) for p in pats)}
    h = hashlib.sha256()
    for path, digest in sorted(pairs.items()):
        h.update(('%s\0%s\n' % (path, digest or '')).encode('utf-8', 'surrogateescape'))
    return h.hexdigest(), pairs


def _shown(bad: list[dict]) -> str:
    more = len(bad) - SHOWN_ERRORS
    return '; '.join(error_line(f) for f in bad[:SHOWN_ERRORS]) + (f' (and {more} more)' if more > 0 else '')


def syntax_outcome(opt: dict, rc: int, out: str, err: str, host_files: list[dict], channel: str,
                   seconds: float) -> dict:
    """The record of one check. ``status``: ``passed``, ``failed`` (syntax errors in ``files``),
    ``changed`` (the files differ from the host copy), ``limit`` (file count or time), ``error``
    (the check itself did not work, mandatory) or ``skipped`` (same, not mandatory). ``reject``: the
    reason shown to the agent, or None; ``warning``: the line about files matching only
    ``warn_files`` that do not compile, or None."""
    rec: dict = {'interpreter': opt['interpreter'], 'files_patterns': opt['files'],
                 'warn_patterns': opt['warn_files'], 'channel': channel, 'mandatory': opt['mandatory'],
                 'seconds': round(seconds, 3), 'rc': rc, 'warning': None}
    line = next((l for l in out.splitlines() if l.startswith(MARK)), None)
    data = None
    if line is not None:
        try:
            data = json.loads(line[len(MARK):])
        except ValueError:
            data = None
    if data is None or not isinstance(data, dict):
        if rc == 124:
            rec.update(status='limit', limit='time', checked=0,
                       reject=(f"the Python syntax check did not finish within its time limit of "
                               f"{opt['timeout_sec']} s"))
            return rec
        refused = next((l for l in out.splitlines() if l.startswith(('WB_PY_REFUSED', 'WB_PY_MISSING'))), None)
        why = (refused or (err.strip().splitlines() or [f'no result (exit {rc})'])[-1])[:300]
        return _failed_check(rec, opt, why)
    if data.get('status') == 'too_many_files':
        rec.update(status='limit', limit='files', checked=0, count=data.get('count'),
                   reject=(f"{data.get('count')} files match the Python syntax check, more than its file-count "
                           f"limit of {opt['max_files']}"))
        return rec
    if data.get('status') not in ('ok', 'errors') or not isinstance(data.get('digest'), str):
        return _failed_check(rec, opt, f"checker status {data.get('status')!r}")
    files = [f for f in data.get('files') or [] if isinstance(f, dict) and isinstance(f.get('path'), str)]
    rec['checked'] = int(data.get('checked') or 0)
    rec['checked_warn_only'] = int(data.get('checked_warn_only') or 0)
    rec['files'] = files                       # the failing files only
    # Compare with the host copy: the same set of covered files with the same content.
    digest, host = host_digest(host_files, opt)
    if digest != data['digest']:
        seen = data.get('hashes') if isinstance(data.get('hashes'), dict) else None
        changed = (sorted(p for p in set(host) | set(seen) if host.get(p) != seen.get(p)) if seen is not None
                   else [])
        rec.update(status='changed', changed=changed[:50])
        named = (' (' + ', '.join(changed[:5]) + (' ...' if len(changed) > 5 else '') + ')') if changed else ''
        rec['reject'] = (f'the submission changed while it was being taken{named}; stop every process that '
                         'writes to /work/submission and run caesrbench-submit again')
        return rec
    bad = [f for f in files if not f.get('ok') and not f.get('warn')]
    warn = [f for f in files if not f.get('ok') and f.get('warn')]
    rec['errors_total'], rec['warnings_total'] = len(bad), len(warn)
    if warn:
        rec['warning'] = (f'WARNING: {len(warn)} Python file(s) outside the checked set do not compile: '
                          + _shown(warn))
    strict = rec['checked'] - rec['checked_warn_only']
    rec['checked_strict'] = strict
    if bad:
        too_large = [f for f in bad if (f.get('error') or {}).get('type') == 'TooLarge']
        rec.update(status='failed')
        if too_large and len(too_large) == len(bad):
            rec['limit'] = 'file_size'
        rec['reject'] = (f'Python syntax check failed: {len(bad)} of {strict} file(s) do not compile: '
                         + _shown(bad))
        return rec
    rec.update(status='passed', reject=None)
    return rec


def hook_outcome(opt: dict, rc: int, out: str, err: str, channel: str, seconds: float) -> dict:
    """The record of one hook command; ``reject`` as in :func:`syntax_outcome`
    (``<name> check failed (exit N): <last lines>``)."""
    rec: dict = {'name': opt['name'], 'argv0': opt['argv'][0], 'channel': channel, 'seconds': round(seconds, 3)}
    lines = out.splitlines()
    m = None
    while lines and m is None:
        m = re.fullmatch(r'WB_HOOK_RC=(\d+)', lines[-1].strip())
        if m is None and lines[-1].strip():
            break
        lines.pop()
    if m is None:
        if rc == 124:
            rec.update(status='limit', rc=rc, reject=(f"{opt['name']} check did not finish within its time limit "
                                                      f"of {opt['timeout_sec']} s"))
            return rec
        why = ((err.strip().splitlines() or [f'no exit status (exit {rc})'])[-1])[:300]
        rec.update(status='error', rc=rc, error=why,
                   reject=(f"{opt['name']} check could not be run ({why}); this is not a problem in your "
                           'submission: run caesrbench-submit again'))
        return rec
    code = int(m.group(1))
    while lines and not lines[-1].strip():
        lines.pop()
    tail = [l.rstrip() for l in lines[-opt['tail_lines']:]]
    text = ' | '.join(l for l in tail if l.strip())
    if len(text) > HOOK_TAIL_BYTES:
        text = '...' + text[-HOOK_TAIL_BYTES:]
    rec.update(rc=code, output_tail=tail)
    if code == 0:
        rec.update(status='passed', reject=None)
    elif code == 124:
        rec.update(status='limit', reject=(f"{opt['name']} check did not finish within its time limit of "
                                           f"{opt['timeout_sec']} s" + (f': {text}' if text else '')))
    else:
        rec.update(status='failed', reject=(f"{opt['name']} check failed (exit {code})"
                                            + (f': {text}' if text else '')))
    return rec
