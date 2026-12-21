"""Hard check of the text a C4 Pod's ``/public`` will contain.

The second-version release trees still hold, in their own public directory, the documents the
release generates itself (``TASK.md``, ``INTERFACE.md``, ...). The release compares those files byte
for byte with its trusted generator (``c4_instructions.verify_documents``), so they cannot be
changed in the tree without patching trusted code. They state rules that no longer hold:

* D10, count-hidden form: "exactly three" changed quantities / records;
* D12: "there are no efficiency points", "action/reset counts are diagnostic records".

The agent must never see them. The harness therefore lays its override documents over ``/public``
and, here, REFUSES to assemble a Pod whose delivered text would still contain such a statement:
the named documents must come from the override directory, and every text file as delivered (tree
file, or the override that replaces it) is searched. Standard library only; reads files, runs nothing.
"""
from __future__ import annotations

import re
from pathlib import Path

TEXT_SUFFIXES = frozenset({'.md', '.txt', '.json', '.py', '.xml', '.yaml', '.yml', '.cfg', '.toml', '.csv'})
MAX_BYTES = 8 << 20

# D10 (count-hidden form): a statement of the number of changed quantities or of records. Not matched,
# deliberately: ``"record_count": null``, code that reads ``record_count``, the shared contract
# module's ``ticket_exact`` check, and "three changed-world recordings" / sequences / views / axes.
D10_COUNT = re.compile(
    r"exactly three|three (changed(?!-world)|distinct|records?\b|fields?\b|physical|canonical|unknown)"
    r"|changed_field_count|[\"']record_count[\"']\s*:\s*\d|record_count\s*=\s*\d|\bcount\s*=\s*3\b", re.I)
D10_REQUIRED = ('TASK.md', 'INTERFACE.md', 'instruction_config.json')

# D12: the accuracy-only rule that the efficiency score replaced.
D12_OLD_RULE = re.compile(
    r"no efficiency points|accuracy-only metric|counts are diagnostic|diagnostic records and do not affect", re.I)
D12_REQUIRED = ('TASK.md', 'INTERFACE.md')


class DeliveryError(ValueError):
    """The Pod's ``/public`` would contain a statement the agent must not be given."""


def delivered_files(public_root, overrides) -> dict:
    """``{relative path: host file}`` of ``/public`` as delivered: the tree, overrides laid over it."""
    root = Path(public_root)
    out = {p.relative_to(root).as_posix(): p for p in sorted(root.rglob('*'))
           if p.is_file() and not p.is_symlink()}
    out.update({str(rel): Path(path) for rel, path in dict(overrides or {}).items()})
    return out


def scan(public_root, overrides, pattern) -> list:
    """``[(relative path, line number, line)]`` of every match in the delivered text files."""
    hits = []
    for rel, path in delivered_files(public_root, overrides).items():
        if path.suffix.lower() not in TEXT_SUFFIXES or path.stat().st_size > MAX_BYTES:
            continue
        for number, line in enumerate(path.read_text(errors='ignore').splitlines(), 1):
            if pattern.search(line):
                hits.append((rel, number, line.strip()[:160]))
    return hits


def require(task_id: str, public_root, overrides, *, pattern, required, what: str) -> int:
    """Refuse unless ``required`` documents are overridden and no delivered text matches ``pattern``.
    Returns the number of delivered files."""
    overrides = dict(overrides or {})
    missing = [name for name in required if name not in overrides]
    if missing:
        raise DeliveryError(f'{task_id}: {what}: {missing} must come from the override directory')
    hits = scan(public_root, overrides, pattern)
    if hits:
        raise DeliveryError(f'{task_id}: {what}: {len(hits)} statement(s) would be delivered to the Pod, '
                            f'first: {hits[:3]}')
    return len(delivered_files(public_root, overrides))


def require_d10_count_hidden(task_id: str, public_root, overrides) -> int:
    return require(task_id, public_root, overrides, pattern=D10_COUNT, required=D10_REQUIRED,
                   what='the number of changed quantities must not be stated')


def require_d12_efficiency_rule(task_id: str, public_root, overrides) -> int:
    return require(task_id, public_root, overrides, pattern=D12_OLD_RULE, required=D12_REQUIRED,
                   what='the accuracy-only scoring rule must not be stated')
