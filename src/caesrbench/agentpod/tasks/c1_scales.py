"""Re-set scales of individual C1 score leaves.

Rule: ``scale = max(3p, 0.05 m)`` where ``m`` is the error of the unchanged starter scene on that leaf, aggregated
as the leaf aggregates, and ``p`` the leaf's measurement resolution (none is stated for the listed leaves: p = 0).
Only the scale changes; the functional form ``2**(-(e/scale)**2)``, the aggregation, every other leaf and every
weight stay as in the frozen judge (``caesrbench.tasks.c1_scoring``).

The one table is ``c1_scales.json`` next to this file, pinned by :data:`TABLE_SHA256`. A leaf without an active
entry is untouched. Listed leaves:

- D1.2 ``camera_position``: from ``report.camera_diagnostics[i].center_error_normalized``; equal camera mean of
  ``2**(-(e/s)**2)`` (as ``c1_scoring.camera_quality``).
- D1.4 ``camera_position``: same form and fields (judge patch v2 reports). When the patch's half-turn rule ran
  (``alignment.half_turn_tie.selected`` = ``one``/``two``), the top-level ``camera_diagnostics`` are the selected
  solution's; the frozen recomputation must also equal ``half_turn_tie.leaves_<selected>.camera_position``.
- D2.5 ``dynamic_lidar``: from ``report.components.geometry.observations`` of the dynamic targets (the
  ``__context__`` rows feed ``static_lidar``, which is NOT listed and keeps its frozen 0.03 m: the two are split
  here although the judge uses one ``scales.geometry_m``). Point credit ``evaluation.credit(d, s)`` (0 beyond
  32 scale units, 0 for a missing prediction, as today); mean within each (target, scan time), mean over a
  target's scan times, then the target weights. The report does not store the target weights: equal weights are
  used and the frozen per-target scores and the frozen leaf must be reproduced with them, else refusal.

Before any new score is produced, the frozen leaf and the frozen total are recomputed from the report at the
frozen scale and must agree with the stored values within :data:`TOLERANCE` (they agree bit for bit on the 24
official D1.2/D2.5 reports; the tolerance only absorbs summation order). The task total is formed by the unchanged
``c1_scoring.aggregate``.

Uses: :func:`scored_fields` (the one call in ``c1_official._evaluate`` for new evaluations; writes
``<eval dir>/c1_rescale.json`` with the frozen-scale score), ``--rescale-records`` (existing records, offline;
the original record is saved byte for byte), ``--baseline`` (m and S from a starter-scene report).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

TABLE_PATH = Path(__file__).resolve().parent / 'c1_scales.json'
TABLE_SHA256 = 'a945f134cb3db203ae5abadc4bf9c16dacef35e725e694c17b00ed4dc7d24ecf'
SCHEMA = 'caesrbench-agentpod/c1-rescale/1'
RESULT_FILE = 'c1_rescale.json'
REPORT_NAME = 'report.json'
REPORT_MAX_BYTES = 256 << 20
TOLERANCE = 1e-9
COEF_P = 3.0
COEF_M = 0.05
RULE = 'max(3p, 0.05 m)'
LEAVES = {'D1.2': ('camera_position',), 'D1.4': ('camera_position',), 'D2.5': ('dynamic_lidar',)}
CONTEXT = '__context__'


class RescaleError(ValueError):
    pass


class NonFiniteBaseline(RescaleError):
    pass


# ------------------------------------------------------------------ table

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def proposed_scale(m: float, p: float) -> float:
    """``max(3p, 0.05 m)``; refuses a non-finite or non-positive m and a negative/non-finite p."""
    if not isinstance(m, (int, float)) or isinstance(m, bool) or not math.isfinite(m) or m <= 0:
        raise NonFiniteBaseline(f'baseline m must be finite and > 0, got {m!r}; no scale is produced')
    if not isinstance(p, (int, float)) or isinstance(p, bool) or not math.isfinite(p) or p < 0:
        raise RescaleError(f'resolution p must be finite and >= 0, got {p!r}')
    return max(COEF_P * float(p), COEF_M * float(m))


def validate_table(table: dict) -> dict:
    for key in ('schema', 'table_version', 'rule', 'decided', 'tasks'):
        if key not in table:
            raise RescaleError(f'c1 scale table lacks {key!r}')
    if table['rule'] != RULE:
        raise RescaleError(f'c1 scale table rule {table["rule"]!r} != {RULE!r}')
    for task, leaves in table['tasks'].items():
        for leaf, e in leaves.items():
            if leaf not in LEAVES.get(task, ()):
                raise RescaleError(f'{task} {leaf}: not a leaf this module can rescale')
            for key in ('active', 'old_scale', 'm', 'm_source', 'p', 'scale', 'rule', 'decided'):
                if key not in e:
                    raise RescaleError(f'{task} {leaf}: table entry lacks {key!r}')
            if e['rule'] != RULE:
                raise RescaleError(f'{task} {leaf}: rule {e["rule"]!r}')
            if e['active'] is not True:
                if e['active'] is not False:
                    raise RescaleError(f'{task} {leaf}: active must be true or false')
                continue
            if not e.get('m_source'):
                raise RescaleError(f'{task} {leaf}: active entry needs m_source')
            want = proposed_scale(e['m'], e['p'])
            if not (isinstance(e['scale'], (int, float)) and abs(e['scale'] - want) <= 1e-12 * max(1.0, want)):
                raise RescaleError(f'{task} {leaf}: scale {e["scale"]!r} != max(3p, 0.05 m) = {want!r}')
    return table


def load_table(path: Path = TABLE_PATH, sha256: str | None = TABLE_SHA256) -> dict:
    data = Path(path).read_bytes()
    if sha256 is not None and _sha256(data) != sha256:
        raise RescaleError(f'{Path(path).name}: sha256 {_sha256(data)} is not the pinned {sha256}')
    return validate_table(json.loads(data))


def active_entries(task: str, table: dict | None = None) -> dict:
    table = load_table() if table is None else table
    return {leaf: e for leaf, e in (table['tasks'].get(task) or {}).items() if e['active'] is True}


# ------------------------------------------------------------------ leaf recomputation (frozen forms)

def _camera_credit(e, s) -> float:
    # identical expression to caesrbench.tasks.c1_scoring.camera_quality.credit
    if not math.isfinite(float(e)) or e < 0:
        raise RescaleError('Invalid camera error')
    return float(2**(-(float(e)/s)**2))


def camera_position_quality(report: dict, scale: float) -> float:
    rows = report.get('camera_diagnostics')
    if not rows or len({r['id'] for r in rows}) != len(rows):
        raise RescaleError('complete unique camera_diagnostics required')
    values = [_camera_credit(r['center_error_normalized'], scale) for r in rows]
    return math.fsum(values)/len(values)


def _lidar_groups(report: dict):
    geo = (report.get('components') or {}).get('geometry') or {}
    targets = list(geo.get('targets') or {})
    obs = geo.get('observations')
    if not targets or not isinstance(obs, list) or CONTEXT in targets:
        raise RescaleError('D2.5 report lacks components.geometry targets/observations')
    grouped: dict = {}
    for o in obs:
        t = o['target_id']
        if t == CONTEXT:
            continue                                    # static_lidar's points: not this leaf
        if t not in targets:
            raise RescaleError(f'observation of unknown target {t!r}')
        if o['available'] is True:
            d = o['point_to_surface_m']
            if not isinstance(d, (int, float)) or not math.isfinite(d) or d < 0:
                raise RescaleError('available observation without a finite distance')
        elif o['available'] is False:
            d = None
        else:
            raise RescaleError('observation availability must be true/false')
        grouped.setdefault((t, o['time']), []).append(d)
    for t in targets:
        if not any(g[0] == t for g in grouped):
            raise RescaleError(f'target {t!r} has no observations')
    return geo, targets, grouped


def _lidar_aggregate(targets, grouped, value) -> tuple[float, dict]:
    """The frozen aggregation of supported_nominal_lidar.evaluate_nominal_lidar_geometry with equal target
    weights: per (target, time) mean, per target mean of the scan means, then sum of weight x target score."""
    import numpy as np
    per = {}
    for t in targets:
        scan = [float(np.mean([value(d) for d in ds])) for g, ds in grouped.items() if g[0] == t]
        per[t] = float(np.mean(scan))
    # The stored leaf equals numpy's sum of (score x 0.2) bit for bit on all 12 official D2.5 reports (a Python
    # sequential sum differs by up to 2.8e-17 on 6 of them), so the numpy form is used.
    w = 1.0/len(targets)
    return float(np.sum(np.asarray([per[t] for t in targets], dtype=float)*w)), per


def dynamic_lidar_quality(report: dict, scale: float, *, check_targets: bool = False) -> float:
    from caesrbench.tasks.d2_reconstruction.evaluation import credit
    geo, targets, grouped = _lidar_groups(report)
    score, per = _lidar_aggregate(targets, grouped, lambda d: credit(float(d), scale) if d is not None else 0.)
    if check_targets:
        for t in targets:
            if not abs(per[t] - float(geo['targets'][t]['score'])) <= TOLERANCE:
                raise RescaleError(f'target {t}: frozen target score not reproduced ({per[t]!r} vs '
                                   f'{geo["targets"][t]["score"]!r}); equal target weights cannot be assumed')
    return score


def _frozen_leaf_scale(task: str, leaf: str, report: dict) -> float:
    if leaf == 'camera_position':
        from caesrbench.tasks import c1_scoring
        return float(c1_scoring.policy(task)['camera_measurement']['position_normalized_scale'])
    return float(report['components']['geometry']['scale_m'])


def leaf_quality(task: str, leaf: str, report: dict, scale: float, *, check: bool = False) -> float:
    if leaf not in LEAVES.get(task, ()):
        raise RescaleError(f'{task} {leaf}: not rescalable')
    if leaf == 'camera_position':
        return camera_position_quality(report, scale)
    return dynamic_lidar_quality(report, scale, check_targets=check)


def _total(task: str, report: dict, qualities: dict) -> float:
    from caesrbench.tasks import c1_scoring
    cs = report['category_scoring']
    out = c1_scoring.aggregate(task, {k: dict(quality=v) for k, v in qualities.items()},
                               coverage_complete=cs['coverage_complete'], artifact_valid=cs['artifact_valid'])
    if out['score'] is None:
        raise RescaleError(f'{task}: incomplete category scoring; no total')
    return out['score']


def rescale_report(task: str, report: dict, table: dict | None = None) -> dict:
    """Pure: the task's leaf qualities and total, frozen and under the table. Raises :class:`RescaleError`
    when the frozen numbers cannot be reproduced from the report."""
    table = load_table() if table is None else table
    entries = active_entries(task, table)
    cs = report.get('category_scoring')
    if not isinstance(cs, dict) or cs.get('task_id', task) != task or not isinstance(cs.get('leaves'), dict):
        raise RescaleError(f'{task}: report has no category_scoring of this task')
    old_q = {k: v['quality'] for k, v in cs['leaves'].items()}
    old_total = _total(task, report, old_q)
    diffs = [abs(old_total - cs['score'])]
    new_q = dict(old_q)
    leaves = {}
    for leaf, e in entries.items():
        frozen = _frozen_leaf_scale(task, leaf, report)
        if frozen != e['old_scale']:
            raise RescaleError(f'{task} {leaf}: report scale {frozen!r} != table old_scale {e["old_scale"]!r}')
        q_frozen = leaf_quality(task, leaf, report, frozen, check=True)
        diffs.append(abs(q_frozen - old_q[leaf]))
        tie = (report.get('alignment') or {}).get('half_turn_tie') if leaf == 'camera_position' else None
        if isinstance(tie, dict) and tie.get('selected') is not None:
            # D1.4 judge patch v2: the top-level camera_diagnostics must be those of the selected solution
            sel = (tie.get(f'leaves_{tie["selected"]}') or {}).get(leaf)
            if not isinstance(sel, (int, float)):
                raise RescaleError(f'{task} {leaf}: half_turn_tie selected {tie["selected"]!r} without its leaves')
            diffs.append(abs(q_frozen - sel))
        new_q[leaf] = leaf_quality(task, leaf, report, e['scale'])
        leaves[leaf] = dict(old_scale=frozen, scale=e['scale'], m=e['m'], p=e['p'], old_quality=old_q[leaf],
                            frozen_recomputed=q_frozen, quality=new_q[leaf])
    if max(diffs) > TOLERANCE:
        raise RescaleError(f'{task}: frozen-scale numbers not reproduced from the report (max difference '
                           f'{max(diffs)!r} > {TOLERANCE})')
    new_total = _total(task, report, new_q) if entries else old_total
    return dict(schema=SCHEMA, task=task, table_version=table['table_version'], rule=RULE,
                decided=table['decided'], leaves=leaves, qualities_old=old_q, qualities_new=new_q,
                total_old=cs['score'], total_old_recomputed=old_total, total_new=new_total,
                max_abs_diff=max(diffs), tolerance=TOLERANCE)


# ------------------------------------------------------------------ baseline m

def baseline_m(task: str, leaf: str, report: dict) -> float:
    """The starter scene's error on the leaf, aggregated as the leaf aggregates: D1 camera_position the equal
    camera mean of ``center_error_normalized``; D2.5 dynamic_lidar the per-scan mean distance, mean over a
    target's scans, equal target mean (a missing prediction is +inf). Not finite -> :class:`NonFiniteBaseline`."""
    if leaf not in LEAVES.get(task, ()):
        raise RescaleError(f'{task} {leaf}: not rescalable')
    if leaf == 'camera_position':
        rows = report.get('camera_diagnostics') or []
        if not rows:
            raise RescaleError('no camera_diagnostics')
        m = math.fsum(float(r['center_error_normalized']) for r in rows)/len(rows)
    else:
        _geo, targets, grouped = _lidar_groups(report)
        m, _ = _lidar_aggregate(targets, grouped, lambda d: math.inf if d is None else float(d))
    if not math.isfinite(m):
        raise NonFiniteBaseline(f'{task} {leaf}: starter-scene aggregated error is {m!r} (missing predictions or '
                                'non-finite errors); no scale produced, fallback needs a decision')
    return m


def baseline_scale(task: str, leaf: str, report: dict, p: float) -> dict:
    m = baseline_m(task, leaf, report)
    return dict(task=task, leaf=leaf, m=m, p=p, scale=proposed_scale(m, p), rule=RULE)


# ------------------------------------------------------------------ uses

def _load_report(path: Path) -> dict:
    from caesrbench.agentpod.evaluate_common import load_report
    return load_report(path, REPORT_MAX_BYTES)


def note_clause(table_version: str, old_total: float) -> str:
    return f'scales: {table_version} (score with the frozen scales: {old_total!r})'


_CLAUSE_RE = None


def carry_clause(base_note: str | None, new_note: str | None) -> str | None:
    """``--rejudge-scored`` rebuilds a record's note from the previous note: drop any earlier scales clause from
    ``base_note`` and append the clause of the new evaluation's note (if it has one)."""
    import re
    global _CLAUSE_RE
    if _CLAUSE_RE is None:
        _CLAUSE_RE = re.compile(r'scales: \S+ \(score with the frozen scales: [^)]*\)')
    parts = [p for p in str(base_note or '').split('; ') if p and not _CLAUSE_RE.fullmatch(p)]
    found = _CLAUSE_RE.search(str(new_note or ''))
    if found:
        parts.append(found.group(0))
    return '; '.join(parts) or None


def scored_fields(task: str, eval_dir, stored_score: float, note: str | None, clip=lambda s: s) -> dict:
    """The record fields of a finished C1 evaluation (``c1_official._evaluate``). No active entry for the task:
    the stored score unchanged. Otherwise the score under the table, ``<eval_dir>/c1_rescale.json`` with the
    frozen-scale score, and the note clause; a failure is an ``infra_error`` naming the frozen score."""
    def join(*parts):
        text = '; '.join(p for p in parts if p)
        return clip(text) if text else None
    try:
        table = load_table()
        if not active_entries(task, table):
            return dict(status='scored', score=stored_score, note=note)
        out = rescale_report(task, _load_report(Path(eval_dir) / REPORT_NAME), table)
        if abs(out['total_old'] - stored_score) > TOLERANCE:
            raise RescaleError(f'evaluation score {stored_score!r} != report score {out["total_old"]!r}')
    except (RescaleError, OSError, KeyError, TypeError, ValueError) as exc:
        return dict(status='infra_error', score=None,
                    note=join(note, f'rescale failed: {type(exc).__name__}: {str(exc)[:160]}; '
                                    f'score with the frozen scales {stored_score!r}'))
    _write_json(Path(eval_dir) / RESULT_FILE, out)
    return dict(status='scored', score=out['total_new'], note=join(note, note_clause(out['table_version'],
                                                                                   stored_score)))


def _write_json(path: Path, data) -> None:
    import os
    import tempfile
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    with os.fdopen(fd, 'w') as fh:
        json.dump(data, fh, indent=2)
        fh.write('\n')
    os.replace(tmp, path)


def plan_records(records_root: Path, tasks, workspace: Path, table: dict | None = None) -> list:
    """One row per record file of the listed tasks: what --rescale-records would do. Refuses (RescaleError) when a
    scored record's report is missing or its frozen score cannot be reproduced."""
    table = load_table() if table is None else table
    rows = []
    for task in tasks:
        if not active_entries(task, table):
            raise RescaleError(f'{task}: no active entry in {table["table_version"]}; nothing to rescale')
        for rpath in sorted(Path(records_root).glob(f'*/{task}/*.json')):
            if rpath.is_symlink():
                raise RescaleError(f'{rpath}: symlink')
            raw = rpath.read_bytes()
            rec = json.loads(raw)
            if rec.get('status') != 'scored':
                rows.append(dict(path=rpath, raw=raw, rec=rec, action='skip', why=f'status {rec.get("status")}'))
                continue
            if note_clause(table['table_version'], 0.0).split(' (')[0] in str(rec.get('note') or ''):
                raise RescaleError(f'{rpath}: already rescaled with {table["table_version"]}')
            if not rec.get('eval_dir'):
                raise RescaleError(f'{rpath}: scored record without eval_dir')
            rep = Path(workspace) / rec['eval_dir'] / REPORT_NAME
            if not rep.is_file() or rep.is_symlink():
                raise RescaleError(f'{rpath}: report {rep} missing')
            out = rescale_report(task, _load_report(rep), table)
            if abs(out['total_old'] - rec['score']) > TOLERANCE:
                raise RescaleError(f'{rpath}: record score {rec["score"]!r} != report score {out["total_old"]!r}')
            rows.append(dict(path=rpath, raw=raw, rec=rec, action='rescale', out=out))
    return rows


def rescale_records(records_root: Path, tasks, superseded: Path, workspace: Path, *, dry_run: bool,
                    table: dict | None = None, now: str | None = None, out=sys.stdout) -> list:
    import datetime as _dt
    table = load_table() if table is None else table
    rows = plan_records(records_root, tasks, workspace, table)
    print('| record | leaf q old -> new | score old -> new |', file=out)
    print('|---|---|---|', file=out)
    for r in rows:
        if r['action'] != 'rescale':
            print(f'| {r["path"].relative_to(records_root)} | skip ({r["why"]}) | - |', file=out)
            continue
        lv = '; '.join(f'{k} {v["old_quality"]:.4g} -> {v["quality"]:.4g}' for k, v in r['out']['leaves'].items())
        print(f'| {r["path"].relative_to(records_root)} | {lv} | {r["rec"]["score"]:.4f} -> '
              f'{r["out"]["total_new"]:.4f} |', file=out)
    if dry_run:
        print('dry run: nothing written', file=out)
        return rows
    for r in rows:
        if r['action'] != 'rescale':
            continue
        dest = Path(superseded) / r['path'].relative_to(records_root)
        if dest.exists():
            raise RescaleError(f'{dest} exists; refusing to overwrite a saved original')
    from caesrbench.agentpod.tasks import c1_official as co
    checker = co.load_checker()
    stamp = now or _dt.datetime.now(_dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
    for r in rows:
        if r['action'] != 'rescale':
            continue
        dest = Path(superseded) / r['path'].relative_to(records_root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(r['raw'])
        if dest.read_bytes() != r['raw']:
            raise RescaleError(f'{dest}: saved copy differs from the original')
        rec = dict(r['rec'])
        clause = note_clause(table['table_version'], r['rec']['score'])
        rec['note'] = co._short('; '.join(x for x in (rec.get('note'), clause) if x))
        if clause not in rec['note']:
            raise RescaleError(f'{r["path"]}: note too long to carry the scales clause')
        rec['score'] = r['out']['total_new']
        rec['updated_utc'] = stamp
        if checker is not None:
            parts = (r['path'].parent.parent.name, r['path'].parent.name, r['path'].name)
            problems = checker.validate_record(rec, parts, dry_run=rec.get('model_slug') == co.DRYRUN_SLUG)
            if problems:
                raise RescaleError(f'{r["path"]}: checker problems {problems}')
        co._write_atomic(r['path'], rec)
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='python3 -m caesrbench.agentpod.tasks.c1_scales', description=__doc__.split('\n')[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--rescale-records', action='store_true')
    mode.add_argument('--baseline', nargs=2, metavar=('TASK', 'LEAF'),
                      help='print m and max(3p, 0.05 m) from --report (a starter-scene evaluation)')
    mode.add_argument('--show', action='store_true', help='print the table')
    ap.add_argument('--tasks', nargs='+', default=['D1.2', 'D2.5'])
    ap.add_argument('--records-root', type=Path)
    ap.add_argument('--superseded', type=Path)
    ap.add_argument('--workspace', type=Path, default=Path.cwd(), help='root the records\' eval_dir is relative to')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--report', type=Path, help='--baseline: report.json or its evaluation directory')
    ap.add_argument('--p', type=float, default=0.0, help='--baseline: measurement resolution (default 0)')
    a = ap.parse_args(argv)
    try:
        if a.show:
            print(json.dumps(load_table(), indent=2))
        elif a.baseline:
            rp = a.report / REPORT_NAME if a.report and a.report.is_dir() else a.report
            if rp is None:
                ap.error('--baseline needs --report')
            print(json.dumps(baseline_scale(a.baseline[0], a.baseline[1], _load_report(rp), a.p), indent=2))
        else:
            if a.records_root is None or a.superseded is None:
                ap.error('--rescale-records needs --records-root and --superseded')
            rescale_records(a.records_root, a.tasks, a.superseded, a.workspace, dry_run=a.dry_run)
    except RescaleError as exc:
        print(f'refused: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
