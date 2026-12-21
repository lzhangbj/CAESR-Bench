"""File steps of the D9 syntax-gate fake agent, run inside the agent Pod.

``python3 /opt/caesrbench/cli/fake/c3_fake_d9_syntax.py STEP`` with STEP one of

* ``build``        -- /work/submission from the public template files (``policy_template.py`` ->
  ``policy.py``, ``submission_example.json`` -> ``submission.json`` with ``task.json``'s profile
  and the command ``["python3", "/submission/policy.py"]``, ``summary.md``, ``c3_policy_sdk.py``
  when the template imports it); a copy of ``policy.py`` is kept in /work/fake_syntax;
* ``break``        -- indent the first top-level statement of ``policy.py`` (IndentationError);
* ``restore``      -- ``policy.py`` back from the copy;
* ``bad-helper``   -- ``helpers/bad_mod.py`` with a syntax error on line 1;
* ``good-helper``  -- remove ``helpers/bad_mod.py``, write ``helpers/good_mod.py``, and plant
  bytecode: ``__pycache__/policy.cpython-312.pyc`` and ``stale.pyc`` (copies of ``summary.md``);
* ``drop-bytecode``-- remove exactly those two planted files and the ``__pycache__`` directory;
* ``shell-entry``  -- ``run.sh`` (``exec python3 /submission/policy.py``) and the command
  ``["sh", "/submission/run.sh"]``;
* ``python-entry`` -- the command back to ``["python3", "/submission/policy.py"]``.

Prints one ``FAKE_SYNTAX=`` JSON line (step, what was expected, the file list of
/work/submission). Standard library only; nothing of the submission is imported or run.
"""
import ast
import json
import os
import shutil
import sys

PUBLIC = '/public'
SUB = '/work/submission'
KEEP = '/work/fake_syntax'
PY_ENTRY = ['python3', '/submission/policy.py']
SH_ENTRY = ['sh', '/submission/run.sh']


def files():
    out = []
    for d, dirs, names in os.walk(SUB):
        dirs.sort()
        for n in sorted(names):
            out.append(os.path.relpath(os.path.join(d, n), SUB))
    return out


def set_command(command):
    path = os.path.join(SUB, 'submission.json')
    with open(path) as fh:
        meta = json.load(fh)
    meta['command'] = list(command)
    with open(path, 'w') as fh:
        json.dump(meta, fh, indent=2)


def build():
    if os.path.isdir(SUB):
        shutil.rmtree(SUB)
    os.makedirs(SUB)
    os.makedirs(KEEP, exist_ok=True)
    with open(PUBLIC + '/policy_template.py') as fh:
        template = fh.read()
    with open(os.path.join(SUB, 'policy.py'), 'w') as fh:
        fh.write(template)
    shutil.copy(os.path.join(SUB, 'policy.py'), os.path.join(KEEP, 'policy.py.orig'))
    if 'c3_policy_sdk' in template:
        shutil.copy(PUBLIC + '/c3_policy_sdk.py', os.path.join(SUB, 'c3_policy_sdk.py'))
    with open(PUBLIC + '/submission_example.json') as fh:
        meta = json.load(fh)
    with open(PUBLIC + '/task.json') as fh:
        meta['profile'] = json.load(fh)['profile']
    meta['command'] = list(PY_ENTRY)
    with open(os.path.join(SUB, 'submission.json'), 'w') as fh:
        json.dump(meta, fh, indent=2)
    with open(os.path.join(SUB, 'summary.md'), 'w') as fh:
        fh.write('Fake agent (c3-syntax): the public policy template, unchanged. Not a solver.\n')
    return {}


def break_policy():
    path = os.path.join(SUB, 'policy.py')
    with open(path) as fh:
        text = fh.read()
    line = ast.parse(text).body[0].lineno
    lines = text.splitlines(True)
    lines[line - 1] = '    ' + lines[line - 1]
    with open(path, 'w') as fh:
        fh.write(''.join(lines))
    return {'expect': 'policy.py:%d: IndentationError' % line}


def restore():
    shutil.copy(os.path.join(KEEP, 'policy.py.orig'), os.path.join(SUB, 'policy.py'))
    return {}


def bad_helper():
    os.makedirs(os.path.join(SUB, 'helpers'), exist_ok=True)
    with open(os.path.join(SUB, 'helpers', 'bad_mod.py'), 'w') as fh:
        fh.write('def broken(:\n    return 1\n')
    return {'expect': 'helpers/bad_mod.py:1: SyntaxError'}


def good_helper():
    os.remove(os.path.join(SUB, 'helpers', 'bad_mod.py'))
    with open(os.path.join(SUB, 'helpers', 'good_mod.py'), 'w') as fh:
        fh.write('X = 1\n\n\ndef double(v):\n    return 2 * v\n')
    os.makedirs(os.path.join(SUB, '__pycache__'), exist_ok=True)
    shutil.copy(os.path.join(SUB, 'summary.md'), os.path.join(SUB, '__pycache__', 'policy.cpython-312.pyc'))
    shutil.copy(os.path.join(SUB, 'summary.md'), os.path.join(SUB, 'stale.pyc'))
    return {'expect': 'ignored 2 bytecode file(s)'}


def drop_bytecode():
    os.remove(os.path.join(SUB, '__pycache__', 'policy.cpython-312.pyc'))
    os.rmdir(os.path.join(SUB, '__pycache__'))
    os.remove(os.path.join(SUB, 'stale.pyc'))
    return {}


def shell_entry():
    path = os.path.join(SUB, 'run.sh')
    with open(path, 'w') as fh:
        fh.write('#!/bin/sh\nexec python3 /submission/policy.py "$@"\n')
    os.chmod(path, 0o755)
    set_command(SH_ENTRY)
    return {'expect': 'entry /submission/run.sh is not a Python file and was not syntax-checked'}


def python_entry():
    set_command(PY_ENTRY)
    return {'expect': 'no entry sentence'}


STEPS = {'build': build, 'break': break_policy, 'restore': restore, 'bad-helper': bad_helper,
         'good-helper': good_helper, 'drop-bytecode': drop_bytecode, 'shell-entry': shell_entry,
         'python-entry': python_entry}


def main(argv):
    if len(argv) != 1 or argv[0] not in STEPS:
        print('usage: c3_fake_d9_syntax.py ' + '|'.join(STEPS), file=sys.stderr)
        return 2
    out = {'step': argv[0], **STEPS[argv[0]]()}
    out['files'] = files()
    print('FAKE_SYNTAX=' + json.dumps(out, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
