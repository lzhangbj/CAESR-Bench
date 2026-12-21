"""Delivered public hash manifest of the C4 tasks (D10.1-D10.5, D11.1-D11.5, D12.1-D12.5).

Rule (all task families): a hash list the agent can read under ``/public`` gives, for
every file that an override replaces in the development Pod, the sha256 of the DELIVERED file.
Every frozen C4 public package carries such a list: ``manifest.json`` (``package_manifest.json``
for D10.2 and D10.5; the name is the release's own pin ``static_config.c4_publication.public.manifest``),
a JSON object whose path -> sha256 map is under ``sha256`` (D10.1) or ``files`` (the other 14).
The overrides (``tasks/overrides/<task>/``: task texts, D10.1's ``agent_time.py``, the network
``file_client.py`` of D11/D12) are not in it, so this module derives the override
``tasks/overrides/<task>/<manifest>``: the frozen manifest with exactly the entries of the
delivered override files (the family module's own ``override_files(task)``, the manifest itself
excluded) replaced by the override's sha256; every other entry, every other key, key order and
the format (``json.dumps(indent=2)`` + newline, no key sorting) unchanged. An override file that
the frozen map does not list is not added (reported as ``unlisted``).

The trusted side (validation, judging, the ``public_sha256`` / ``public_manifest_sha256``
binding, the release pin ``manifest_sha256``) keeps using the release's frozen file; the target
Pods get no overrides and keep the frozen one.

D12 evaluation program Pod: its ``/public`` is the frozen tree with the
network client ``d12.CLIENT_PATHS[task]`` and the task documents ``EVAL_DOCUMENTS`` present in
``overrides/<task>/`` (TASK.md, INTERFACE.md, instruction_config.json). Its
manifest is derived by the same rule for that override set alone and kept in a directory of its
own, ``tasks/overrides/<task>.eval/manifest.json`` (not under ``overrides/<task>/``, every file of
which the development Pod delivers); :func:`program_overrides` is the program Pod's override map.

    python3 -B -m caesrbench.agentpod.tasks.c4_public_manifest [--check | --write]

``--check`` (default) exits 1 when a committed override manifest differs from the derived one;
``--write`` regenerates the 15 development files and the 5 D12 evaluation files. Run ``--write``
after changing any C4 override file.
Reads files only (release public packages and the overrides); no cluster, no release code.

D10 v2 (:mod:`c4_d10_cases`, either form): the same rule for the v2 release trees and the texts in
``tasks/overrides/D10.N.v2/``; the base is the v2 tree's own public manifest:

    python3 -B -m caesrbench.agentpod.tasks.c4_public_manifest --v2-releases DIR [--check | --write]

``DIR`` holds ``D10.N/`` and ``D10.N.descriptor.json`` (default: the directory pinned in
``c4_d10_cases.json``); only the five D10 manifests ``overrides/D10.N.v2/<manifest>`` are handled.
It also refuses a v2 ``instruction_config.json`` override whose non-text keys (for example
``contract_sha256``) differ from the v2 tree's own file: the override may only change texts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

TASKS = tuple(f'D{f}.{n}' for f in (10, 11, 12) for n in range(1, 6))
OVERRIDES = Path(__file__).resolve().parent / 'overrides'
_HEX64 = re.compile(r'[0-9a-f]{64}')


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _family(task_id: str):
    from caesrbench.agentpod.tasks import d10, d11, d12
    family = {'D10': d10, 'D11': d11, 'D12': d12}.get(task_id.split('.')[0])
    if family is None or task_id not in TASKS:
        raise KeyError(task_id)
    return family


def frozen_public(task_id: str) -> Path:
    """The frozen /public of ``task_id`` (the release package the development Pod gets)."""
    from caesrbench.agentpod.tasks.c4_release import release
    return release(task_id).public


def manifest_name(task_id: str) -> str:
    """The manifest's file name, from the release pin (and, for D10, the same as d10's)."""
    from caesrbench.agentpod.tasks.c4_release import release
    name = release(task_id).static_config['c4_publication']['public']['manifest']
    family = _family(task_id)
    expected = family.PUBLIC_MANIFESTS[task_id] if hasattr(family, 'PUBLIC_MANIFESTS') else 'manifest.json'
    if name != expected:
        raise ValueError(f'{task_id}: release manifest {name!r} is not the delivered name {expected!r}')
    return name


def hash_key(task_id: str) -> str:
    """Key of the path -> sha256 map (the release controller's own convention)."""
    return 'sha256' if task_id == 'D10.1' else 'files'


def override_path(task_id: str) -> Path:
    return OVERRIDES / task_id / manifest_name(task_id)


def delivered_overrides(task_id: str) -> dict:
    """``{relative path: host file}`` the family module delivers over /public, without the manifest."""
    name = manifest_name(task_id)
    return {k: Path(v) for k, v in _family(task_id).override_files(task_id).items() if k != name}


def frozen_manifest(task_id: str) -> tuple[str, dict]:
    """(text, parsed object) of the frozen manifest; refuses any other form."""
    return _manifest_of(task_id, frozen_public(task_id), manifest_name(task_id))


def _manifest_of(task_id: str, public: Path, name: str) -> tuple[str, dict]:
    text = (public / name).read_text()
    obj = json.loads(text)
    if not isinstance(obj, dict) or text != json.dumps(obj, indent=2) + '\n':
        raise ValueError(f'{task_id}: frozen manifest is not an indent-2 JSON object (no round trip)')
    files = obj.get(hash_key(task_id))
    if not isinstance(files, dict) or not files or not all(
            isinstance(k, str) and isinstance(v, str) and _HEX64.fullmatch(v) for k, v in files.items()):
        raise ValueError(f'{task_id}: frozen manifest key {hash_key(task_id)!r} is not a path -> sha256 map')
    return text, obj


def derive(task_id: str) -> tuple[str, dict, list]:
    """(text of the delivered manifest, {path: (frozen sha, delivered sha)} of the changed entries,
    sorted override paths that the frozen map does not list)."""
    return _derive_from(task_id, frozen_public(task_id), manifest_name(task_id), delivered_overrides(task_id))


def _derive_from(task_id: str, public: Path, name: str, overrides: dict) -> tuple[str, dict, list]:
    key = hash_key(task_id)
    _, obj = _manifest_of(task_id, public, name)
    files = obj[key]
    changed, unlisted = {}, []
    for rel, path in sorted(overrides.items()):
        if rel not in files:
            unlisted.append(rel)
            continue
        if _sha(public / rel) != files[rel]:
            raise ValueError(f'{task_id}: frozen {rel} does not match the frozen manifest')
        new = _sha(path)
        if new != files[rel]:
            changed[rel] = (files[rel], new)
            files[rel] = new            # in place: key order unchanged
    return json.dumps(obj, indent=2) + '\n', changed, unlisted


# --------------------------------------------------------------------------- D12 evaluation program Pod
EVAL_TASKS = tuple(t for t in TASKS if t.startswith('D12.'))
EVAL_SUFFIX = '.eval'
EVAL_MANIFEST = 'manifest.json'
# Task documents the program Pod receives from overrides/<task>/ when present there (D12
# efficiency score: the documents in that Pod state the same scoring rule).
EVAL_DOCUMENTS = ('TASK.md', 'INTERFACE.md', 'instruction_config.json')


def eval_override_dir(task_id: str) -> Path:
    """``overrides/<task>.eval/``: holds only the program Pod's manifest."""
    if task_id not in EVAL_TASKS:
        raise KeyError(task_id)
    return OVERRIDES / (task_id + EVAL_SUFFIX)


def eval_override_path(task_id: str) -> Path:
    return eval_override_dir(task_id) / EVAL_MANIFEST


def eval_delivered_overrides(task_id: str) -> dict:
    """The program Pod's override set without the manifest: the network client and the task documents
    :data:`EVAL_DOCUMENTS` that ``overrides/<task>/`` holds (the same files as the development Pod's)."""
    from caesrbench.agentpod.tasks import d12
    if task_id not in EVAL_TASKS:
        raise KeyError(task_id)
    client = d12.CLIENT_PATHS[task_id]
    root = Path(d12.OVERRIDES) / task_id
    docs = {rel: root / rel for rel in EVAL_DOCUMENTS if (root / rel).is_file()}
    return {client: root / client, **docs}


def program_overrides(task_id: str) -> dict:
    """``{relative path: host file}`` over the program Pod's frozen /public: the client and the
    manifest of ``overrides/<task>.eval/``. Refuses a missing (or linked) file."""
    out = {**eval_delivered_overrides(task_id), EVAL_MANIFEST: eval_override_path(task_id)}
    for rel, path in out.items():
        if path.is_symlink() or not path.is_file():
            hint = (' (run python3 -B -m caesrbench.agentpod.tasks.c4_public_manifest --write)'
                    if rel == EVAL_MANIFEST else '')
            raise FileNotFoundError(f'{task_id}: program Pod override {rel} missing: {path}{hint}')
    return out


def derive_eval(task_id: str) -> tuple[str, dict, list]:
    """As :func:`derive`, for the program Pod's override set (client and documents)."""
    name = manifest_name(task_id)
    if name != EVAL_MANIFEST:
        raise ValueError(f'{task_id}: release manifest {name!r} is not {EVAL_MANIFEST!r}')
    return _derive_from(task_id, frozen_public(task_id), name, eval_delivered_overrides(task_id))


def eval_extra_files(task_id: str) -> list:
    """Entries of ``overrides/<task>.eval/`` other than the manifest (must be none)."""
    d = eval_override_dir(task_id)
    return sorted(p.relative_to(d).as_posix() for p in d.rglob('*')
                  if p.relative_to(d).as_posix() != EVAL_MANIFEST) if d.is_dir() else []


def main_eval(args) -> int:
    bad = 0
    for task in EVAL_TASKS:
        target = eval_override_path(task)
        try:
            extra = eval_extra_files(task)
            if extra:
                print(f'{task}.eval: refused: entries other than {EVAL_MANIFEST}: {extra}')
                bad += 1
                continue
            text, changed, unlisted = derive_eval(task)
        except (OSError, KeyError, ValueError) as exc:
            print(f'{task}.eval: refused: {exc}')
            bad += 1
            continue
        if target.is_symlink():
            print(f'{task}.eval: refused: {target} is a link')
            bad += 1
            continue
        current = target.read_text() if target.is_file() else None
        state = 'ok' if current == text else ('missing' if current is None else 'differs')
        if args.write and current != text:
            target.parent.mkdir(exist_ok=True)
            target.write_text(text)
            state = 'written'
        elif current != text:
            bad += 1
        print(f'{task}.eval: {target.name} [{hash_key(task)}] {state}; entries replaced: {len(changed)} '
              f'{sorted(changed)}; unlisted overrides: {unlisted}')
    return 1 if bad else 0


# --------------------------------------------------------------------------- D10 v2
V2_TASKS = tuple(t for t in TASKS if t.startswith('D10.'))
# instruction_config.json keys a v2 override may change: c4_d10_cases.INSTRUCTION_TEXT_KEYS
def _text_keys() -> tuple:
    from caesrbench.agentpod.tasks.c4_d10_cases import INSTRUCTION_TEXT_KEYS
    return INSTRUCTION_TEXT_KEYS


def v2_release(task_id: str, releases):
    from caesrbench.agentpod.tasks.c4_release import release
    if task_id not in V2_TASKS:
        raise KeyError(task_id)
    return release(task_id, releases=Path(releases))


def v2_manifest_name(task_id: str, releases) -> str:
    from caesrbench.agentpod.tasks import d10
    name = v2_release(task_id, releases).static_config['c4_publication']['public']['manifest']
    if name != d10.PUBLIC_MANIFESTS[task_id]:
        raise ValueError(f'{task_id}: v2 release manifest {name!r} is not the delivered name '
                         f'{d10.PUBLIC_MANIFESTS[task_id]!r}')
    return name


def v2_override_path(task_id: str, releases) -> Path:
    from caesrbench.agentpod.tasks import d10
    return d10.override_dir(task_id, v2=True) / v2_manifest_name(task_id, releases)


def v2_delivered_overrides(task_id: str, releases) -> dict:
    from caesrbench.agentpod.tasks import d10
    name = v2_manifest_name(task_id, releases)
    return {k: Path(v) for k, v in d10.override_files(task_id, v2=True).items() if k != name}


def check_v2_instruction_config(task_id: str, releases) -> None:
    """A v2 instruction_config.json override changes texts only (not, e.g., contract_sha256)."""
    from caesrbench.agentpod.tasks import d10
    over = d10.override_dir(task_id, v2=True) / 'instruction_config.json'
    if not over.is_file():
        return
    base = v2_release(task_id, releases).public / 'instruction_config.json'
    a, b = json.loads(base.read_text()), json.loads(over.read_text())
    keys = sorted(k for k in set(a) | set(b) if k not in _text_keys() and a.get(k) != b.get(k))
    if keys or set(a) != set(b):
        raise ValueError(f'{task_id}: {over} differs from the v2 tree\'s instruction_config.json in '
                         f'non-text keys {keys or sorted(set(a) ^ set(b))}; update the override')


def derive_v2(task_id: str, releases) -> tuple[str, dict, list]:
    """As :func:`derive`, for the v2 release tree under ``releases`` and ``overrides/D10.N.v2/``."""
    check_v2_instruction_config(task_id, releases)
    return _derive_from(task_id, v2_release(task_id, releases).public, v2_manifest_name(task_id, releases),
                        v2_delivered_overrides(task_id, releases))


def main_v2(args) -> int:
    from caesrbench.agentpod.tasks import c4_d10_cases
    releases = Path(args.v2_releases) if args.v2_releases != '-' else c4_d10_cases.v2_releases_root()
    bad = 0
    for task in V2_TASKS:
        try:
            target = v2_override_path(task, releases)
            if not target.is_file():
                if not args.write:
                    print(f'{task} v2: {target.name} missing')
                    bad += 1
                    continue
                target.write_text(_manifest_of(task, v2_release(task, releases).public, target.name)[0])
            text, changed, unlisted = derive_v2(task, releases)
        except (OSError, KeyError, ValueError, RuntimeError) as exc:
            print(f'{task} v2: refused: {exc}')
            bad += 1
            continue
        current = target.read_text()
        state = 'ok' if current == text else 'differs'
        if args.write and current != text:
            target.write_text(text)
            state = 'written'
        elif current != text:
            bad += 1
        print(f'{task} v2: {target.name} [{hash_key(task)}] {state}; entries replaced: {len(changed)} '
              f'{sorted(changed)}; unlisted overrides: {unlisted}')
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--write', action='store_true', help='regenerate the override manifests')
    ap.add_argument('--check', action='store_true', help='compare only (default)')
    ap.add_argument('--v2-releases', metavar='DIR', nargs='?', const='-',
                    help='D10 v2: the five manifests of overrides/D10.N.v2/ from the v2 trees under DIR '
                         '(without DIR: the directory pinned in c4_d10_cases.json)')
    args = ap.parse_args(argv)
    if args.write and args.check:
        ap.error('--write and --check exclude each other')
    if args.v2_releases is not None:
        return main_v2(args)
    bad = 0
    for task in TASKS:
        target = override_path(task)
        if not target.is_file():
            if not args.write:
                print(f'{task}: {target.name} missing')
                bad += 1
                continue
            # d10 refuses a missing manifest override; start from the frozen bytes, derived below
            target.write_text(frozen_manifest(task)[0])
        text, changed, unlisted = derive(task)
        current = target.read_text()
        state = 'ok' if current == text else 'differs'
        if args.write and current != text:
            target.write_text(text)
            state = 'written'
        elif current != text:
            bad += 1
        print(f'{task}: {target.name} [{hash_key(task)}] {state}; entries replaced: {len(changed)} '
              f'{sorted(changed)}; unlisted overrides: {unlisted}')
    if main_eval(args):
        bad += 1
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
