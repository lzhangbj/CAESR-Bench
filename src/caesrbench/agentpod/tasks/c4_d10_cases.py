"""Which D10 release and hidden cases a D10 run uses (D10 "v2").

Two sources:

* ``v2`` (the default): a second release tree per task, ``<directory>/releases/D10.N/`` with its
  descriptor ``<directory>/releases/D10.N.descriptor.json``, built outside git by copying the
  frozen release and re-pinning it (the release's own code accepts it as it accepts the frozen
  one). Its form is the pin file's ``"cases"``:

  - ``1`` (the default form): ONE changed world per task. The
    tree's own ``private/`` case file is the chosen case (index ``case``, 1-3, of the three new
    cases; not secret) in the release's one-case format; the session form is the frozen
    release's single-case form in every respect. No case tables.
  - ``3`` (the earlier v2 form, kept working but unused by default): THREE hidden cases in the
    release's case-file format (one case per file), ``<directory>/case-tables/D10.N/case_<k>.json``
    for k = 1, 2, 3; one agent session shows the three cases; the task score is the mean of the
    three case scores.
* ``release``: the frozen release (:func:`c4_release.release`) and its single published case,
  with the behaviour from before v2 in every respect.

``c4_d10_cases.json`` (tracked) names the directory, the form ``cases`` and pins, per task, the
sha256 of the v2 ``release.json`` (as in its descriptor) and, for ``cases: 1``, the chosen ``case``
index, for ``cases: 3`` the sha256 of the three case tables. The trees and tables are private
files on the evaluation host: never in git, never in a Pod (the agent Pod receives only the v2
tree's public package). Source: the argument, else ``$CAESRBENCH_C4_D10_CASE_SOURCE``, else
``v2``. There is no silent fallback: a task that is not pinned, or whose tree or tables are not on
this machine, is an error.

    python3 -B -m caesrbench.agentpod.tasks.c4_d10_cases [--check | --write [--case D10.N=K ...]] [--task D10.N ...]
    python3 -B -m caesrbench.agentpod.tasks.c4_d10_cases --sync-instruction-config [--check] [--task D10.N ...]

``--check`` (default) compares the pins with the trees on disk; ``--write`` computes the pins
from the trees on disk (the descriptor-checked ``release.json``, for ``cases: 3`` also the three
tables) and writes them into ``c4_d10_cases.json``. With ``cases: 1`` the ``case`` index is not
derivable from the tree: ``--write`` takes it from ``--case D10.N=K`` (repeatable), else keeps the
one already pinned, and refuses a task with neither. Hashes only; no private file is parsed or
printed here.

``--sync-instruction-config`` rewrites, in ``tasks/overrides/D10.N.v2/instruction_config.json``,
exactly the non-text keys (every key outside :data:`INSTRUCTION_TEXT_KEYS`, e.g.
``contract_sha256``, which the v2 tree changes: count-hidden trees, every task) from the built v2 tree's own
public ``instruction_config.json``; the text keys (what the v2 form says to the agent) are kept.
It refuses when the two files do not have the same keys. With ``--check`` it only reports.

Order once the v2 trees and case tables exist (each step reads what the one before wrote):

1. ``python3 -B -m caesrbench.agentpod.tasks.c4_d10_cases --write --case D10.1=K1 ... --case D10.5=K5``
2. ``python3 -B -m caesrbench.agentpod.tasks.c4_d10_cases --sync-instruction-config``
3. ``python3 -B -m caesrbench.agentpod.tasks.c4_public_manifest --v2-releases --write``
4. the final checks: ``c4_d10_cases --check``, ``c4_d10_cases --sync-instruction-config --check``,
   ``c4_public_manifest --v2-releases --check`` (and ``c4_public_manifest --check`` for the frozen
   releases); then commit the changed pins, overrides and manifests.

Keys of ``instruction_config.json``: the release's own ``c4_instructions.verify_documents`` checks
the identity keys ``version``, ``task_id``, ``module``, ``contract_sha256`` and ``submission_path``
of the trusted tree's file (the override is delivered to the Pod only and never verified by the
release); ``install`` and ``documents`` read the remaining configuration keys. The override owns
the text keys (``submission_path`` among them: in the three-case form it states the three v2 paths
to the agent); every other key must equal the tree's.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod.tasks import c4_release

SOURCE_ENV = 'CAESRBENCH_C4_D10_CASE_SOURCE'
SOURCES = ('v2', 'release')
DEFAULT_SOURCE = 'v2'
SCHEMA = 'caesrbench-agentpod/c4-d10-v2/1'
TASKS = tuple(f'D10.{n}' for n in range(1, 6))
CASES = (1, 2, 3)
FORMS = (1, 3)                 # the pin file's "cases": one changed world, or the three-case form
PIN_FILE = Path(__file__).resolve().with_name('c4_d10_cases.json')
WORKSPACE = site_config.WORKSPACE
REPO = Path(__file__).resolve().parents[4]
_HEX64 = re.compile(r'[0-9a-f]{64}')
# instruction_config.json keys whose values are statements to the agent (TASK.md/INTERFACE.md text,
# the stated submission path, the public input sources); a v2 override owns them
INSTRUCTION_TEXT_KEYS = ('title', 'supplied', 'boundaries', 'interface_sections', 'quickstart',
                         'quickstart_shell', 'evidence_sources', 'submission_path')


class D10CaseError(ValueError):
    pass


def workspace() -> Path:
    return WORKSPACE if WORKSPACE.is_dir() else REPO


def source_setting(source: str | None = None) -> str:
    value = source if source is not None else (os.environ.get(SOURCE_ENV) or DEFAULT_SOURCE)
    if value not in SOURCES:
        raise D10CaseError(f'D10 case source {value!r}: must be one of {SOURCES}')
    return value


def pins() -> dict:
    data = json.loads(PIN_FILE.read_text())
    if data.get('schema') != SCHEMA:
        raise D10CaseError(f'{PIN_FILE.name}: unknown schema')
    d = data.get('directory')
    if not isinstance(d, str) or not d or d.startswith('/') or '..' in Path(d).parts:
        raise D10CaseError(f'{PIN_FILE.name}: directory must be a relative path without ..')
    if not isinstance(data.get('tasks'), dict):
        raise D10CaseError(f'{PIN_FILE.name}: tasks must be an object')
    if data.get('cases') not in FORMS or isinstance(data.get('cases'), bool):
        raise D10CaseError(f'{PIN_FILE.name}: cases must be one of {FORMS}')
    return data


def base_dir(data: dict | None = None) -> Path:
    return workspace() / (data or pins())['directory']


def v2_releases_root(data: dict | None = None) -> Path:
    """Directory holding the v2 release trees and their descriptors."""
    return base_dir(data) / 'releases'


def case_tables_root(data: dict | None = None) -> Path:
    """Directory holding ``D10.N/case_<k>.json`` (private)."""
    return base_dir(data) / 'case-tables'


def table_path(task_id: str, k: int, data: dict | None = None) -> Path:
    return case_tables_root(data) / task_id / f'case_{k}.json'


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class Selection:
    """What a D10 run of ``task_id`` uses. ``cases``: 1 (``release``, and ``v2`` with ``"cases": 1``:
    the tree's own single private case; ``case`` is the chosen index for v2, else None) or 3.
    ``tables`` is None unless ``cases == 3``, then three ``{'case': k, 'path', 'sha256'}`` (the
    ``case_table`` argument of ``c4_entry.published`` is ``{'path', 'sha256'}`` of one of them)."""
    task_id: str
    source: str
    release: c4_release.Release
    tables: tuple | None
    cases: int = 1
    case: int | None = None

    @property
    def v2(self) -> bool:
        return self.source == 'v2'

    def case_table(self, k: int) -> dict:
        t = self.tables[k - 1]
        return {'path': t['path'], 'sha256': t['sha256']}

    def forbidden_roots(self) -> list:
        """Host paths no Pod material may come from, beyond the release's own private/controller."""
        return [] if self.tables is None else [Path(self.tables[0]['path']).parent.parent]


def _valid_case(k) -> bool:
    return isinstance(k, int) and not isinstance(k, bool) and k in CASES


def _pin(task_id: str, data: dict) -> dict:
    if task_id not in TASKS:
        raise D10CaseError(f'{task_id} is not a D10 task')
    pin = data['tasks'].get(task_id)
    if not isinstance(pin, dict):
        raise D10CaseError(f'{task_id}: no pinned v2 release in {PIN_FILE.name} '
                           f'(run python3 -B -m caesrbench.agentpod.tasks.c4_d10_cases --write once the '
                           'trees exist, or select the frozen release with source release)')
    ok = isinstance(pin.get('release_sha256'), str) and bool(_HEX64.fullmatch(pin['release_sha256']))
    if data['cases'] == 1:
        ok = ok and set(pin) == {'release_sha256', 'case'} and _valid_case(pin['case'])
    else:
        tables = pin.get('case_tables')
        ok = (ok and set(pin) <= {'release_sha256', 'case_tables', 'case'}
              and isinstance(tables, dict) and set(tables) == {f'case_{k}' for k in CASES}
              and all(isinstance(v, str) and _HEX64.fullmatch(v) for v in tables.values()))
    if not ok:
        raise D10CaseError(f'{task_id}: malformed pin in {PIN_FILE.name} (cases: {data["cases"]})')
    return pin


def selection(task_id: str, source: str | None = None) -> Selection:
    """The checked release of ``task_id`` (for ``v2`` with ``cases: 1`` the chosen index, with
    ``cases: 3`` the three pinned case tables)."""
    src = source_setting(source)
    if src == 'release':
        return Selection(task_id, src, c4_release.release(task_id), None)
    data = pins()
    pin = _pin(task_id, data)
    root = v2_releases_root(data)
    if not (root / f'{task_id}.descriptor.json').is_file():
        raise FileNotFoundError(f'{task_id}: the v2 release tree is not on this machine ({root})')
    rel = c4_release.release(task_id, releases=root)
    if rel.release_sha256 != pin['release_sha256']:
        raise D10CaseError(f'{task_id}: v2 release.json differs from its pin in {PIN_FILE.name}')
    if data['cases'] == 1:
        return Selection(task_id, src, rel, None, cases=1, case=pin['case'])
    tables = []
    for k in CASES:
        path = table_path(task_id, k, data)
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(f'{task_id}: the private case table {path} is not on this machine')
        tables.append({'case': k, 'path': str(path), 'sha256': pin['case_tables'][f'case_{k}']})
    return Selection(task_id, src, rel, tuple(tables), cases=3, case=None)


def computed_pin(task_id: str, data: dict | None = None, case: int | None = None) -> dict:
    """The pin of ``task_id`` computed from the trees on disk (descriptor-checked release.json).
    ``cases: 1``: ``case`` is the chosen index (else the one already pinned; required)."""
    data = data or pins()
    rel = c4_release.release(task_id, releases=v2_releases_root(data))
    if data['cases'] == 1:
        if case is None:
            case = (data['tasks'].get(task_id) or {}).get('case')
        if not _valid_case(case):
            raise D10CaseError(f'{task_id}: no case index (give --case {task_id}=K, K in {CASES})')
        return {'release_sha256': rel.release_sha256, 'case': case}
    tables = {}
    for k in CASES:
        path = table_path(task_id, k, data)
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(f'{task_id}: {path} missing or not a regular file')
        tables[f'case_{k}'] = _sha256(path)
    return {'release_sha256': rel.release_sha256, 'case_tables': tables}


def instruction_config_override(task_id: str) -> Path:
    from caesrbench.agentpod.tasks import d10
    return d10.override_dir(task_id, v2=True) / 'instruction_config.json'


def sync_instruction_config(task_id: str, data: dict | None = None, *, write: bool = True) -> list:
    """Copy the non-text keys of the v2 tree's public ``instruction_config.json`` into the override
    (key order and text keys kept). Returns the keys whose value changed (written unless ``write``
    is false). Refuses when the key sets differ: a key the override lacks or adds cannot be synced
    without deciding its text. A task without an override (the tree's own file is delivered, as in
    the frozen form) has nothing to sync: ``[]``. With the count-hidden trees all five
    tasks have an override (D10.2/D10.5: only texts that stated the number of changed fields)."""
    data = data or pins()
    tree = json.loads((c4_release.release(task_id, releases=v2_releases_root(data)).public
                       / 'instruction_config.json').read_text())
    path = instruction_config_override(task_id)
    if not path.exists():
        return []
    over = json.loads(path.read_text())
    if set(tree) != set(over):
        raise D10CaseError(f'{task_id}: {path} and the v2 tree\'s instruction_config.json have different keys '
                           f'{sorted(set(tree) ^ set(over))}; edit the override first')
    new = {k: (v if k in INSTRUCTION_TEXT_KEYS else tree[k]) for k, v in over.items()}
    if any(new[k] != over[k] for k in INSTRUCTION_TEXT_KEYS if k in over):
        raise D10CaseError(f'{task_id}: a text key would change')          # never: text keys are kept
    changed = [k for k in over if new[k] != over[k]]
    if changed and write:
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_text(json.dumps(new, indent=2, ensure_ascii=False) + '\n')
        os.replace(tmp, path)
    return changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--write', action='store_true', help='compute the pins from the trees on disk and write them')
    ap.add_argument('--check', action='store_true', help='compare only (default)')
    ap.add_argument('--sync-instruction-config', action='store_true',
                    help='rewrite the non-text keys of overrides/D10.N.v2/instruction_config.json from the v2 tree')
    ap.add_argument('--task', action='append', choices=TASKS, help='only these tasks (default all five)')
    ap.add_argument('--case', action='append', default=[], metavar='D10.N=K',
                    help='cases: 1 with --write: the chosen case index K (1-3) of D10.N (repeatable)')
    args = ap.parse_args(argv)
    if args.write and args.check:
        ap.error('--write and --check exclude each other')
    if args.sync_instruction_config and args.write:
        ap.error('--sync-instruction-config writes by itself; --write is for the pins')
    chosen = {}
    for item in args.case:
        task, _, k = item.partition('=')
        if task not in TASKS or not k.isdigit() or int(k) not in CASES or task in chosen:
            ap.error(f'--case {item!r}: expected D10.N=K with K in {CASES}, once per task')
        chosen[task] = int(k)
    if chosen and not args.write:
        ap.error('--case is only for --write')
    data = pins()
    if chosen and data['cases'] != 1:
        ap.error(f'--case is for the single-case form; {PIN_FILE.name} has cases: {data["cases"]}')
    if args.sync_instruction_config:
        bad = 0
        for task in args.task or TASKS:
            try:
                changed = sync_instruction_config(task, data, write=not args.check)
            except (OSError, ValueError, c4_release.ReleaseError) as exc:
                print(f'{task}: instruction_config refused: {exc}')
                bad += 1
                continue
            if changed and args.check:
                bad += 1
            if not instruction_config_override(task).exists():
                print(f'{task}: instruction_config: no override (the tree\'s own file is delivered)')
                continue
            print(f'{task}: instruction_config {"differs" if changed and args.check else "written" if changed else "ok"}'
                  f'; non-text keys changed: {changed}')
        return 1 if bad else 0
    bad = 0
    for task in args.task or TASKS:
        try:
            pin = computed_pin(task, data, chosen.get(task))
        except (OSError, ValueError, c4_release.ReleaseError) as exc:
            print(f'{task}: cannot compute: {exc}')
            bad += 1
            continue
        state = 'ok' if data['tasks'].get(task) == pin else 'differs'
        if args.write and state != 'ok':
            data['tasks'][task] = pin
            state = 'written'
        elif state != 'ok':
            bad += 1
        extra = f'; case {pin["case"]}' if 'case' in pin else ''
        print(f'{task}: {state}; release.json {pin["release_sha256"][:12]}{extra}')
    if args.write:
        tmp = PIN_FILE.with_name(PIN_FILE.name + '.tmp')
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
        os.replace(tmp, PIN_FILE)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
