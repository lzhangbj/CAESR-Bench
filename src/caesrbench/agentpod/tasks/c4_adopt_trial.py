"""Adopt the submit-source trial records of D10.1-D11.5 as the official records (the
submit-source form is the official form of these ten tasks).

    python3 -B -m caesrbench.agentpod.tasks.c4_adopt_trial --repo REPO --model-slug SLUG [--budget 3600] \\
        --check | --apply [--superseded-dir DIR]

For each of D10.1..D11.5: source ``REPO/results/records-trial/20261113-submit-source/<budget>/<TASK>/<SLUG>.json``,
target ``REPO/results/records/<budget>/<TASK>/<SLUG>.json``.

``--apply``: the source must exist with status ``scored`` (else that task is reported and left alone). A
target that is not already the adopted record is first moved to ``DIR/<budget>/<TASK>/<SLUG>.json`` (DIR
default ``REPO/results/records-superseded/20261113-submit-source-switch``; a file already there is never
overwritten: the task is refused). The target then becomes the source record with exactly one change: the
sentence :data:`SENTENCE` (commit = first 9 hex of the record's ``commit``) appended to ``note`` (``"; "``
between when the note is not empty), written atomically in the source file's JSON layout. Applying twice
changes nothing. Exit 0 only when all ten tasks are adopted.

``--check``: per task ``adopted`` / ``not adopted yet`` / ``mismatch`` (naming the fields), whether the
record's ``run_dir`` and ``eval_dir`` are recorded and whether those directories exist here (not
required: evidence may be pruned or on another machine). Exit 0 only if all ten are adopted and identical.

Reads and writes only record JSON files of the named slug and the ten tasks (never D12, never another
slug); no Pods, no cluster. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

TASKS = tuple(f'D{f}.{n}' for f in (10, 11) for n in range(1, 6))
TRIAL_RECORDS = 'results/records-trial/20261113-submit-source'
OFFICIAL_RECORDS = 'results/records'
SUPERSEDED_DEFAULT = 'results/records-superseded/20261113-submit-source-switch'
SENTENCE = 'run as the submit-source trial on commit {commit}, adopted as the official record'
SLUG_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,80}')


def adoption_sentence(record: dict) -> str:
    commit = record.get('commit')
    if not isinstance(commit, str) or not re.fullmatch(r'[0-9a-f]{9,40}', commit):
        raise ValueError(f'the record has no commit hash ({commit!r})')
    return SENTENCE.format(commit=commit[:9])


def adopted_record(source: dict) -> dict:
    """The source record with the adoption sentence appended to its note."""
    note = source.get('note') or ''
    sentence = adoption_sentence(source)
    return dict(source, note=f'{note}; {sentence}' if note else sentence)


def json_layout(text: str, obj) -> dict:
    """The json.dumps arguments (and trailing newline) that reproduce ``text`` exactly; c4_official's
    writer (indent 2, sorted keys, newline) when none does."""
    for indent in (2, 4, 1, None):
        for sort_keys in (True, False):
            for ensure_ascii in (True, False):
                kw = {'indent': indent, 'sort_keys': sort_keys, 'ensure_ascii': ensure_ascii}
                body = json.dumps(obj, **kw)
                for nl in ('\n', ''):
                    if body + nl == text:
                        return dict(kw, newline=nl)
    return {'indent': 2, 'sort_keys': True, 'ensure_ascii': True, 'newline': '\n'}


def dump(obj, layout: dict) -> str:
    kw = {k: v for k, v in layout.items() if k != 'newline'}
    return json.dumps(obj, **kw) + layout['newline']


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def copy_exclusive(src: Path, dest: Path) -> None:
    """Copy ``src`` to ``dest`` (bytes and times); fails if ``dest`` exists."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = src.read_bytes()
    with open(dest, 'xb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    st = src.stat()
    os.utime(dest, ns=(st.st_atime_ns, st.st_mtime_ns))


def load(path: Path):
    try:
        text = path.read_text()
        return text, json.loads(text)
    except (OSError, ValueError):
        return None, None


def paths(repo: Path, budget: int, task: str, slug: str, superseded: Path) -> tuple[Path, Path, Path]:
    tail = Path(str(budget)) / task / f'{slug}.json'
    return repo / TRIAL_RECORDS / tail, repo / OFFICIAL_RECORDS / tail, superseded / tail


def source_problem(src: dict | None) -> str | None:
    if not isinstance(src, dict):
        return 'no readable source record'
    if src.get('status') != 'scored':
        return f'source status {src.get("status")!r}, not scored'
    try:
        adoption_sentence(src)
    except ValueError as exc:
        return str(exc)
    return None


def apply_task(repo: Path, budget: int, task: str, slug: str, superseded: Path) -> tuple[bool, str]:
    spath, tpath, dpath = paths(repo, budget, task, slug, superseded)
    stext, src = load(spath)
    problem = source_problem(src) if spath.is_file() else 'no source record'
    if problem:
        return False, f'not adopted: {problem} ({spath})'
    want = adopted_record(src)
    if tpath.exists():
        _, tgt = load(tpath)
        if tgt == want:
            return True, 'adopted (already; nothing changed)'
        if dpath.exists():
            return False, f'refused: {dpath} exists (never overwritten); the target is left as it is'
        copy_exclusive(tpath, dpath)
        moved = f'; previous record moved to {dpath}'
    else:
        moved = ''
    write_atomic(tpath, dump(want, json_layout(stext, src)))
    return True, f'adopted{moved}'


def check_task(repo: Path, budget: int, task: str, slug: str) -> tuple[bool, str]:
    spath, tpath, _ = paths(repo, budget, task, slug, repo)
    _, src = load(spath)
    problem = source_problem(src) if spath.is_file() else 'no source record'
    if problem:
        return False, f'not adopted yet: {problem}'
    if not tpath.is_file():
        return False, 'not adopted yet: no official record'
    _, tgt = load(tpath)
    if not isinstance(tgt, dict):
        return False, 'mismatch: the official record is not readable JSON'
    want = adopted_record(src)
    if tgt != want:
        sentence = adoption_sentence(src)
        if sentence not in str(tgt.get('note') or ''):
            return False, 'not adopted yet: another record is in place'
        fields = sorted(k for k in set(tgt) | set(want) if tgt.get(k, KeyError) != want.get(k, KeyError))
        return False, f'mismatch: {", ".join(fields)}'
    missing = [k for k in ('run_dir', 'eval_dir') if not (isinstance(tgt.get(k), str) and tgt[k])]
    if missing:
        return False, f'mismatch: {", ".join(missing)} not recorded'
    present = {k: (repo / tgt[k]).exists() for k in ('run_dir', 'eval_dir')}
    return True, 'adopted; evidence here: ' + ', '.join(f'{k} {"present" if v else "absent"}'
                                                        for k, v in present.items())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--repo', type=Path, required=True)
    ap.add_argument('--model-slug', required=True)
    ap.add_argument('--budget', type=int, default=3600)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--apply', action='store_true')
    ap.add_argument('--superseded-dir', type=Path)
    args = ap.parse_args(argv)
    if not SLUG_RE.fullmatch(args.model_slug):
        print(f'REFUSED: --model-slug {args.model_slug!r}', file=sys.stderr)
        return 2
    if args.budget <= 0:
        print(f'REFUSED: --budget {args.budget}', file=sys.stderr)
        return 2
    if args.check and args.superseded_dir is not None:
        print('REFUSED: --superseded-dir is for --apply', file=sys.stderr)
        return 2
    repo = args.repo.resolve()
    if not (repo / 'results').is_dir():
        print(f'REFUSED: {repo} has no results/ directory', file=sys.stderr)
        return 2
    superseded = args.superseded_dir or Path(SUPERSEDED_DEFAULT)
    superseded = (superseded if superseded.is_absolute() else repo / superseded).resolve()
    ok_all = True
    for task in TASKS:
        if args.apply:
            ok, msg = apply_task(repo, args.budget, task, args.model_slug, superseded)
        else:
            ok, msg = check_task(repo, args.budget, task, args.model_slug)
        ok_all = ok_all and ok
        print(f'{task} {args.model_slug} {args.budget}: {msg}', flush=True)
    return 0 if ok_all else 1


if __name__ == '__main__':
    sys.exit(main())
