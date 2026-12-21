#!/usr/bin/env python3
"""Public format check of a D8 fixed-action submission (delivered as /public/public_check.py).

Usage: ``python3 /public/public_check.py [DIR]`` (default ``/work/submission``). Prints one
JSON line; exit 0 when the format is valid, 1 when it is not. Format only: it does not
connect to the simulator, it is neither acceptance nor a score. ``caesrbench-submit`` is the
authoritative check, and the replay on a fresh simulator is the only scored run.

Standard library plus the public files next to this script: ``task.json`` (profile),
``interface.json`` (action schema, read with the public ``c3_interface.spec_from_dict``),
``contract.json`` (``final_max_actions``, ``submission_limits``) and ``budget.json``
(``final_case_ticks``, used only when the contract has no action cap).

It is a port of the original validator (``c3_common.d8_submission.Submission.read`` with the
task's action schema and final action cap), check for check:
- ``submission.json``: ordinary regular file (no symlink), at most ``metadata_bytes``; JSON
  object with ``schema_version == "c3-plan-v2"`` and ``profile`` equal to task.json's;
- ``actions`` (default ``actions.json``): an ordinary basename (no ``/``, ``\\``, leading dot),
  not ``submission.json``/``summary.md``/``freeze.json``; regular file (no symlink), at most
  ``action_file_bytes``; JSON object with numeric ``control_dt_s`` equal to the interface's,
  ``columns`` exactly the interface's action columns, ``actions`` a list of 1..cap rows;
- each row: a list of exactly the action width whose cells are int/float (not bool, not
  string), finite and inside the published per-field bounds (and allowed values, if declared),
  exactly as the SDK's ``InterfaceSpec.validate_action`` checks it;
- ``summary.md``, when present (also a dangling link): regular file of at most
  ``summary_bytes``.
Rate limits and response constants are not checked: the original validator does not check them.

D8.1 (``task.json`` ``task_id == "D8.1"``) has its own validator
(``tasks/d8_1_cable_assembly/submission.py``: ``_read``/``read_plan``/``Reader``), ported here as
:class:`_D81Reader` and :func:`_d81_plan` (same parser, same order of checks): the plan is read
with a bounded streaming parser (64 KiB per JSON token), keys only ``control_dt_s``, ``columns``,
``actions``, ``episode_id`` and no duplicates, NaN/Infinity rejected while parsing, no trailing
data, ``control_dt_s``/``columns`` equal to the interface's, at least one and at most cap rows,
each row exactly the action width of JSON numbers passing ``validate_action``. The action file
has no size limit (``contract.json`` ``action_file_bytes: null``); ``submission.json``, the
reserved names and ``summary.md`` are checked as for the other tasks. D8.1 parses
``submission.json`` from text (``read_text()``); this script parses its bytes (``json.loads``
also accepts UTF-16/32 there): looser, never stricter.

Known places where this check is looser than ``caesrbench-submit`` (it never rejects what the
original validator accepts):
- the harness copies /work/submission before validating: links inside it are not copied and
  the whole copy is limited (1 GiB, 100000 entries). This script does not apply those copy
  limits to other files in the directory; it only checks the files the validator reads;
- the original validator runs with the simulator's own copy of the action schema and cap;
  this script uses the public copies (they are generated from the same source).
"""
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOTE = ('format only; caesrbench-submit is the authoritative check and the replay on a fresh '
        'simulator is the only scored run')
RESERVED = ('submission.json', 'summary.md', 'freeze.json')


class Invalid(ValueError):
    pass


def _limit(limits, key, default):
    """A declared null limit is unbounded (as in the contract); a missing key uses the original constant."""
    if key not in limits:
        return default
    return float('inf') if limits[key] is None else int(limits[key])


def _load_public(root=HERE):
    root = Path(root)
    spec_mod = importlib.util.spec_from_file_location('wb_public_c3_interface', str(root / 'c3_interface.py'))
    mod = importlib.util.module_from_spec(spec_mod)
    saved, sys.dont_write_bytecode = sys.dont_write_bytecode, True    # never write next to the public files
    try:
        spec_mod.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = saved
    spec = mod.spec_from_dict(json.loads((root / 'interface.json').read_text()))
    task = json.loads((root / 'task.json').read_text())
    contract = {}
    if (root / 'contract.json').is_file():
        contract = json.loads((root / 'contract.json').read_text())
    limits = contract.get('submission_limits') or {}
    cap = contract.get('final_max_actions')
    if cap is None:
        cap = json.loads((root / 'budget.json').read_text())['final_case_ticks']
    return dict(spec=spec, profile=task['profile'], task_id=task.get('task_id'), max_rows=int(cap),
                metadata_bytes=_limit(limits, 'metadata_bytes', 65536),
                summary_bytes=_limit(limits, 'summary_bytes', 65536),
                action_bytes=_limit(limits, 'action_file_bytes', 16 * 1024 ** 2))


def _clean(rows, spec, max_rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= max_rows:
        raise Invalid('Invalid action count (1..%d rows required)' % max_rows)
    for i, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != spec.action_size or any(type(x) not in (int, float) for x in row):
            raise Invalid('Expected finite numeric action row at index %d (%d numbers)' % (i, spec.action_size))
        try:
            spec.validate_action(spec.action_dict(row))
        except ValueError as exc:
            raise Invalid('row %d: %s' % (i, exc)) from None
    return len(rows)


class _D81Reader:
    """Port of ``d8_1_cable_assembly.submission.Reader`` (bounded streaming JSON reader)."""

    def __init__(self, f, spec, max_rows):
        self.f, self.spec, self.max_rows = f, spec, max_rows
        self.buf, self.pos, self.eof = '', 0, False
        self.decoder = json.JSONDecoder(parse_constant=self._nonfinite)

    @staticmethod
    def _nonfinite(x):
        raise ValueError('Nonfinite number')

    def more(self):
        if len(self.buf) - self.pos > 65536:
            raise ValueError('JSON token exceeds bounded parser capacity')
        self.buf = self.buf[self.pos:]
        self.pos = 0
        chunk = self.f.read(65536)
        self.buf += chunk
        self.eof = not chunk

    def peek(self):
        while True:
            while self.pos < len(self.buf) and self.buf[self.pos].isspace():
                self.pos += 1
            if self.pos < len(self.buf):
                return self.buf[self.pos]
            if self.eof:
                return ''
            self.more()

    def take(self, c):
        if self.peek() != c:
            raise ValueError('Expected ' + c)
        self.pos += 1

    def value(self):
        self.peek()
        while True:
            try:
                v, end = self.decoder.raw_decode(self.buf, self.pos)
            except json.JSONDecodeError:
                if self.eof:
                    raise ValueError('Invalid JSON value') from None
                self.more()
                continue
            if end == len(self.buf) and not self.eof:
                self.more()
                continue
            if end < len(self.buf) and self.buf[end] not in ' \t\r\n,:]}':
                if not self.eof:
                    self.more()
                    continue
                raise ValueError('Invalid JSON token')
            self.pos = end
            return v

    def rows(self):
        rows = []
        self.take('[')
        if self.peek() == ']':
            self.take(']')
            return rows
        while True:
            if len(rows) >= self.max_rows:
                raise ValueError('More than %d actions' % self.max_rows)
            self.take('[')
            row = []
            for i in range(self.spec.action_size):
                if i:
                    self.take(',')
                x = self.value()
                if type(x) not in (int, float):
                    raise ValueError('Action positions must be JSON numbers')
                row.append(x)
            self.take(']')
            rows.append(self.spec.validate_action(self.spec.action_dict(row)))
            if self.peek() == ']':
                self.take(']')
                return rows
            self.take(',')


def _d81_plan(path, spec, max_rows):
    """Port of ``d8_1_cable_assembly.submission.read_plan``; returns the row count."""
    result = {}
    with open(path, 'r', encoding='utf-8') as f:
        r = _D81Reader(f, spec, max_rows)
        r.take('{')
        while True:
            k = r.value()
            if not isinstance(k, str) or k not in ('control_dt_s', 'columns', 'actions', 'episode_id') or k in result:
                raise Invalid('Unknown/duplicate plan field (allowed once each: control_dt_s, columns, actions, '
                              'episode_id)')
            r.take(':')
            result[k] = r.rows() if k == 'actions' else r.value()
            if r.peek() == '}':
                r.take('}')
                break
            r.take(',')
        if r.peek():
            raise Invalid('Trailing JSON data')
    if result.get('control_dt_s') != spec.control_dt_s or result.get('columns') != spec.action_columns:
        raise Invalid('Wrong period/columns: control_dt_s must be %r and columns exactly %r'
                      % (spec.control_dt_s, spec.action_columns))
    if not result.get('actions'):
        raise Invalid('At least one action required')
    return len(result['actions'])


def check(directory, pub=None):
    """Return (rows, profile); raise on any format problem."""
    pub = pub or _load_public()
    spec, directory = pub['spec'], Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise Invalid('Submission must be a regular directory: %s' % directory)

    def read(name, limit, content=True):
        if not isinstance(name, str) or Path(name).name != name or name.startswith('.') or '\\' in name:
            raise Invalid('Ordinary basename required: %r' % (name,))
        p = directory / name
        if p.is_symlink() or not p.is_file():
            raise Invalid('Invalid submission file (missing, not a regular file, or a link): %s' % name)
        if p.stat().st_size > limit:
            raise Invalid('Invalid submission file (larger than %s bytes): %s' % (limit, name))
        return p.read_bytes() if content else p

    meta = json.loads(read('submission.json', pub['metadata_bytes']))
    if not isinstance(meta, dict) or meta.get('schema_version') != 'c3-plan-v2' or meta.get('profile') != pub['profile']:
        raise Invalid('Wrong schema/profile: submission.json needs schema_version "c3-plan-v2" and profile %r'
                      % pub['profile'])
    name = meta.get('actions', 'actions.json')
    if name in RESERVED:
        raise Invalid('Reserved action filename')
    if pub['task_id'] == 'D8.1':
        rows = _d81_plan(read(name, pub['action_bytes'], content=False), spec, pub['max_rows'])
        if (directory / 'summary.md').exists() or (directory / 'summary.md').is_symlink():
            read('summary.md', pub['summary_bytes'])
        return rows, pub['profile']
    plan = json.loads(read(name, pub['action_bytes']))
    if (not isinstance(plan, dict) or type(plan.get('control_dt_s')) not in (int, float)
            or plan.get('control_dt_s') != spec.control_dt_s or plan.get('columns') != spec.action_columns):
        raise Invalid('Wrong action format/period/columns: control_dt_s must be %r and columns exactly %r'
                      % (spec.control_dt_s, spec.action_columns))
    rows = _clean(plan.get('actions'), spec, pub['max_rows'])
    if (directory / 'summary.md').exists() or (directory / 'summary.md').is_symlink():
        read('summary.md', pub['summary_bytes'])
    return rows, pub['profile']


def main(argv):
    directory = argv[1] if len(argv) > 1 else '/work/submission'
    try:
        rows, profile = check(directory)
    except Exception as exc:  # noqa: BLE001 -- the original validator rejects on any error
        print(json.dumps({'valid': False, 'reason': ('%s: %s' % (type(exc).__name__, exc))[:600]}))
        return 1
    print(json.dumps({'valid': True, 'rows': rows, 'profile': profile, 'correctness_evaluated': False,
                      'note': NOTE}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
