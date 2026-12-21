#!/usr/bin/env python3
"""Public format check of a D9 policy-program submission (delivered as /public/public_check.py).

Usage: ``python3 /public/public_check.py [DIR]`` (default ``/work/submission``). Prints one JSON
line; exit 0 when the format is valid, 1 when it is not. Format only: nothing in the submission
is run, the simulator is not contacted, and it is neither acceptance nor a score.
``caesrbench-submit`` is the authoritative check.

Standard library plus the public files next to this script: ``task.json`` (``profile``) and
``contract.json`` (``submission_limits``: ``entries``, ``file_bytes``, ``tree_bytes``; the
original constants of ``c3_common.submission_limits`` -- 20000 entries, 256 MiB per file,
1 GiB in total -- are used where the contract does not publish a value).

It ports the static rules of the original validator (``policy_runner.validate_manifest`` then
``wave1_lifecycle.freeze_tree``), check for check:
- the directory is a real directory (not a link);
- ``submission.json``: a file; JSON object with ``schema_version == "c3-policy-v2"`` and
  ``profile`` equal to task.json's; ``command`` a non-empty list of strings without NUL whose
  first element is not empty; its last element starts with ``/submission/``, contains no
  ``..`` and names a file of the tree; ``summary.md`` is a file;
- D9.2 (profile ``d92-load-passage-policy``): the optional ``observation`` object has only
  ``camera_every_ticks`` (an int 1..3000, default 1) and ``cameras`` (a list of distinct names
  among head_left, head_right, wrist_left, wrist_right; constant of
  ``d9_2_load_passage.observation_options``, also stated in the task's INTERFACE.md);
- the tree: every path passes ``artifact_transport.safe_name`` (no backslash or NUL, at most 64
  components of at most 255 bytes, at most 4096 bytes); top-level ``freeze_receipt.json`` is
  reserved; at most ``entries`` entries (files and directories); regular files and directories
  only (no symbolic links, no hard links, no special files); each file at most ``file_bytes``,
  all files together at most ``tree_bytes``.
A top-level ``freeze_receipt.json`` makes the original validator first verify it as a frozen
tree; it is rejected either way (reserved name), so this check rejects it at once.

Places where this check is looser than the original validator (it never rejects what the
original validator accepts):
- ``submission.json`` is parsed from bytes (``json.loads`` also detects UTF-16/32); the
  original reads it as text in the simulator's locale (UTF-8);
- directories named ``__pycache__`` (and what they hold) are not counted or checked here: the
  harness leaves them out when it moves the submission to the simulator for validation;
- the original validator runs on the harness's copy of /work/submission, read with the
  simulator's own limits and contract; this check reads the directory in place with the public
  copies (generated from the same source);
- a file changing while it is read is not detected.
Where the harness copy differs from the directory in place (so ``caesrbench-submit`` can
accept what this check reports): the copy taken by ``caesrbench-submit`` drops symbolic links
and keeps one copy of hard-linked files, so a link that nothing needs is silently left out
there, while this check reports it as the original validator would. Do not rely on links: an
entry point or ``summary.md`` that is a link is missing in the copy.
"""
import json
import os
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOTE = 'format only; caesrbench-submit is the authoritative check'
D92_PROFILE = 'd92-load-passage-policy'
D92_CAMERAS = ('head_left', 'head_right', 'wrist_left', 'wrist_right')
# c3_common.submission_limits (POLICY_ENTRIES, POLICY_FILE_BYTES, POLICY_BYTES)
DEFAULT_LIMITS = {'entries': 20000, 'file_bytes': 256 * 1024 ** 2, 'tree_bytes': 1024 ** 3}


class Invalid(ValueError):
    pass


def _load_public(root=HERE):
    root = Path(root)
    task = json.loads((root / 'task.json').read_text())
    contract = {}
    if (root / 'contract.json').is_file():
        contract = json.loads((root / 'contract.json').read_text())
    published = contract.get('submission_limits') or {}
    limits = {}
    for key, default in DEFAULT_LIMITS.items():
        value = published.get(key)
        limits[key] = int(value) if isinstance(value, int) and not isinstance(value, bool) and value > 0 else default
    return dict(profile=task['profile'], task_id=task.get('task_id'), **limits)


def _safe_name(name):
    parts = name.split('/')
    if (not name or len(name.encode()) > 4096 or '\\' in name or '\0' in name or name.startswith('/')
            or len(parts) > 64 or any(len(p.encode()) > 255 for p in parts)
            or any(p in ('', '.', '..') for p in parts)):
        raise Invalid('artifact path bounds: %r' % name)
    return name


def _observation(options):
    if not isinstance(options, dict) or set(options) - {'camera_every_ticks', 'cameras'}:
        raise Invalid('Unknown observation options')
    period = options.get('camera_every_ticks', 1)
    names = options.get('cameras', list(D92_CAMERAS))
    if type(period) is not int or not 1 <= period <= 3000:
        raise Invalid('camera_every_ticks must be 1..3000')
    if (not isinstance(names, list) or any(not isinstance(n, str) or n not in D92_CAMERAS for n in names)
            or len(set(names)) != len(names)):
        raise Invalid('Invalid camera names')


def _manifest(directory, profile):
    """Port of ``policy_runner.validate_manifest`` (without the frozen-receipt branch)."""
    if not (directory / 'submission.json').is_file():
        raise Invalid('submission.json is required')
    try:
        meta = json.loads((directory / 'submission.json').read_bytes())
    except RecursionError:
        raise Invalid('submission.json nesting exceeds parser limits') from None
    if not isinstance(meta, dict):
        raise Invalid('submission.json must be an object')
    if meta.get('schema_version') != 'c3-policy-v2' or meta.get('profile') != profile:
        raise Invalid('submission.json must declare schema_version c3-policy-v2 and profile %s' % profile)
    cmd = meta.get('command')
    if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) and '\0' not in c for c in cmd) or not cmd[0]:
        raise Invalid('command must be a list of strings')
    entry = cmd[-1]
    if not entry.startswith('/submission/') or '..' in entry:
        raise Invalid('the entry point must live under /submission')
    if not (directory / Path(entry).relative_to('/submission')).is_file():
        raise Invalid('entry point missing: ' + entry)
    if not (directory / 'summary.md').is_file():
        raise Invalid('summary.md is required')
    if profile == D92_PROFILE:
        _observation(meta.get('observation', {}))
    return meta


def _tree(directory, limits):
    """Port of the static rules of ``wave1_lifecycle.freeze_tree``; returns (files, bytes)."""
    files = total = entries = 0
    for root, directories, names in os.walk(directory, followlinks=False):
        directories[:] = [d for d in directories if d != '__pycache__']
        for name in sorted(directories + names):
            path = Path(root) / name
            rel = _safe_name(path.relative_to(directory).as_posix())
            if rel == 'freeze_receipt.json':
                raise Invalid('Reserved receipt path in submission')
            info = path.lstat()
            entries += 1
            if entries > limits['entries']:
                raise Invalid('Too many submission entries (more than %d)' % limits['entries'])
            if (stat.S_ISLNK(info.st_mode) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
                    or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)):
                raise Invalid('Submission contains a link or special file: ' + rel)
            if stat.S_ISDIR(info.st_mode):
                continue
            if info.st_size > limits['file_bytes'] or total + info.st_size > limits['tree_bytes']:
                raise Invalid('Submission exceeds the byte limit (%d per file, %d in total)'
                              % (limits['file_bytes'], limits['tree_bytes']))
            total += info.st_size
            files += 1
    return files, total


def check(directory, pub=None):
    """Return (files, bytes, profile); raise on any format problem."""
    pub = pub or _load_public()
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise Invalid('Submission root must be a real directory: %s' % directory)
    receipt = directory / 'freeze_receipt.json'
    if receipt.exists() or receipt.is_symlink():
        raise Invalid('Reserved receipt path in submission')
    _manifest(directory, pub['profile'])
    files, total = _tree(directory, pub)
    return files, total, pub['profile']


def main(argv):
    directory = argv[1] if len(argv) > 1 else '/work/submission'
    try:
        files, total, profile = check(directory)
    except Exception as exc:  # noqa: BLE001 -- the original validator rejects on any error
        print(json.dumps({'valid': False, 'reason': ('%s: %s' % (type(exc).__name__, exc))[:600]}))
        return 1
    print(json.dumps({'valid': True, 'files': files, 'bytes': total, 'profile': profile,
                      'correctness_evaluated': False, 'note': NOTE}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
