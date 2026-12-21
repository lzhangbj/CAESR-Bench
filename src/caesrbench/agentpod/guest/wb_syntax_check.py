"""Python syntax check of a submission directory. Standard library only.

    python -I -B -S wb_syntax_check.py ROOT PATTERNS_JSON MAX_FILES MAX_FILE_BYTES [--human]

PATTERNS_JSON: a list of patterns, or ``{"files": [...], "warn": [...]}`` (a syntax error in a file
matching only a ``warn`` pattern is reported as a warning, ``warn: true``).

Every regular file under ROOT whose relative path matches one of the glob patterns is read
(patterns are relative to ROOT, segments separated by ``/``: ``*``, ``?`` and ``[...]`` match within
one segment, a ``**`` segment matches any number of segments, also none; so ``*.py`` matches only
files directly in ROOT, ``**/*.py`` every ``.py`` file of the tree, ``estimator.py`` that file) and compiled with ``compile(source, path, 'exec',
dont_inherit=True)``: nothing is imported or executed and no bytecode is written. Symbolic links
and ``__pycache__`` directories are not followed or read. Without ``--human`` one line
``WB_SYNTAX_JSON {...}`` is printed: ``status`` (``ok``, ``errors``, ``too_many_files``,
``bad_args``), ``checked``, ``files`` (the failing files: ``path``, ``bytes``, ``sha256``, ``ok``,
``warn``, ``error``: ``{type, line, column, message}``), ``digest`` (:func:`tree_digest` of every
checked file) and ``hashes`` (``{path: sha256}``, up to :data:`HASH_LIST_MAX` files). With ``--human`` the result is printed for people.

The controller passes this file's text with ``-c`` on every call (never a file the agent can
change); ``caesrbench-check`` runs the copy in /opt/caesrbench/bin as a convenience.
"""
import fnmatch
import hashlib
import json
import os
import stat
import sys

MARK = 'WB_SYNTAX_JSON '


def _error(exc):
    line = getattr(exc, 'lineno', None)
    col = getattr(exc, 'offset', None)
    msg = getattr(exc, 'msg', None) or str(exc) or type(exc).__name__
    return {'type': type(exc).__name__, 'line': line if isinstance(line, int) else None,
            'column': col if isinstance(col, int) else None, 'message': str(msg)[:300]}


def match(rel, pattern):
    """True when the relative path ``rel`` matches ``pattern`` (see the module docstring)."""
    return _match(rel.split('/'), pattern.split('/'))


def _match(parts, pats):
    if not pats:
        return not parts
    if pats[0] == '**':
        return any(_match(parts[i:], pats[1:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], pats[0]) and _match(parts[1:], pats[1:])


def _depth(patterns):
    """Deepest directory level a pattern can reach (None: unbounded, a ``**`` pattern)."""
    if any('**' in p.split('/') for p in patterns):
        return None
    return max((len(p.split('/')) for p in patterns), default=0)


def _walk(root, max_depth=None):
    """Relative posix paths of regular files, sorted; no links followed, no __pycache__; directories
    deeper than ``max_depth`` path segments are not entered."""
    out = []
    stack = ['']
    while stack:
        rel = stack.pop()
        if max_depth is not None and rel and len(rel.split('/')) >= max_depth:
            continue
        try:
            names = sorted(os.listdir(os.path.join(root, rel) if rel else root))
        except OSError:
            continue
        for name in names:
            r = rel + '/' + name if rel else name
            try:
                st = os.lstat(os.path.join(root, r))
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                if name != '__pycache__':
                    stack.append(r)
            elif stat.S_ISREG(st.st_mode):
                out.append(r)
    return sorted(out)


HASH_LIST_MAX = 5000      # up to this many checked files, every path and sha256 is reported


def tree_digest(pairs):
    """sha256 over the sorted ``(path, sha256)`` pairs (``None`` -> empty), as the controller computes it."""
    h = hashlib.sha256()
    for path, digest in sorted(pairs):
        h.update(('%s\0%s\n' % (path, digest or '')).encode('utf-8', 'surrogateescape'))
    return h.hexdigest()


def check(root, patterns, max_files, max_bytes, warn_patterns=()):
    """Compile every file matching ``patterns`` (errors reject) or only ``warn_patterns`` (errors
    are warnings, ``warn: true``). Reports every failing file, the digest of all checked files and,
    for at most :data:`HASH_LIST_MAX` files, each file's sha256 (``hashes``)."""
    allp = list(patterns) + list(warn_patterns)
    names = [r for r in _walk(root, _depth(allp)) if any(match(r, p) for p in allp)]
    if len(names) > max_files:
        return {'status': 'too_many_files', 'checked': 0, 'count': len(names), 'max_files': max_files,
                'files': []}
    files, pairs = [], []
    for rel in names:
        rec = {'path': rel}
        if not any(match(rel, p) for p in patterns):
            rec['warn'] = True
        data = b''
        try:
            fd = os.open(os.path.join(root, rel), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
            h = hashlib.sha256()
            size = 0
            with os.fdopen(fd, 'rb') as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b''):
                    h.update(chunk)
                    size += len(chunk)
                    if size <= max_bytes:
                        data += chunk
        except OSError as exc:
            rec.update(ok=False, sha256=None,
                       error={'type': 'OSError', 'line': None, 'column': None, 'message': exc.strerror or str(exc)})
            files.append(rec)
            pairs.append((rel, None))
            continue
        rec['bytes'] = size
        rec['sha256'] = h.hexdigest()
        pairs.append((rel, rec['sha256']))
        if size > max_bytes:
            rec.update(ok=False, error={'type': 'TooLarge', 'line': None, 'column': None,
                                        'message': 'file larger than the per-file limit of %d bytes' % max_bytes})
        else:
            try:
                compile(data, rel, 'exec', dont_inherit=True)
                rec['ok'] = True
            except (SyntaxError, ValueError, UnicodeError, OverflowError, RecursionError, MemoryError) as exc:
                rec.update(ok=False, error=_error(exc))
        files.append(rec)
    bad = [f for f in files if not f['ok']]
    out = {'status': 'errors' if bad else 'ok', 'checked': len(files),
           'checked_warn_only': sum(1 for f in files if f.get('warn')),
           'files': bad, 'digest': tree_digest(pairs)}
    if len(files) <= HASH_LIST_MAX:
        out['hashes'] = dict(pairs)
    return out


def human(res, root):
    if res['status'] == 'too_many_files':
        print('Python syntax check: %d files match, more than the file-count limit of %d.'
              % (res['count'], res['max_files']))
        return 1
    bad = [f for f in res['files'] if not f['ok'] and not f.get('warn')]
    warn = [f for f in res['files'] if not f['ok'] and f.get('warn')]
    for f in bad:
        e = f['error']
        where = f['path'] + (':%d' % e['line'] if e.get('line') else '')
        print('%s: %s: %s' % (where, e['type'], e['message']))
    for f in warn:
        e = f['error']
        where = f['path'] + (':%d' % e['line'] if e.get('line') else '')
        print('WARNING (not checked strictly) %s: %s: %s' % (where, e['type'], e['message']))
    if bad:
        print('Python syntax check FAILED: %d of %d file(s) under %s do not compile; caesrbench-submit '
              'would reject this submission.' % (len(bad), res['checked'] - res.get('checked_warn_only', 0), root))
        return 1
    print('Python syntax check passed (%d file(s) under %s). This checks syntax only: it does not '
          'run your program.' % (res['checked'] - res.get('checked_warn_only', 0), root))
    return 0


def main(argv):
    flags = [a for a in argv if a == '--human']
    args = [a for a in argv if a != '--human']
    try:
        root, spec, max_files, max_bytes = args[0], json.loads(args[1]), int(args[2]), int(args[3])
        if isinstance(spec, list):
            spec = {'files': spec, 'warn': []}
        patterns, warn = spec.get('files'), spec.get('warn', [])
        if not all(isinstance(x, list) and all(isinstance(p, str) for p in x) for x in (patterns, warn)):
            raise ValueError('patterns')
    except (IndexError, ValueError):
        print(MARK + json.dumps({'status': 'bad_args'}))
        return 2
    res = check(root, patterns, max_files, max_bytes, warn)
    if flags:
        return human(res, root)
    sys.stdout.write(MARK + json.dumps(res, sort_keys=True, ensure_ascii=True) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
