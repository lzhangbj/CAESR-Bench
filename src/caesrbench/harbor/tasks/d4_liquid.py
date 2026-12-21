"""Pure D4.4 score adapter over the pinned release's unchanged function bodies.

The legacy evaluate.py also imports a local sandbox and selects an author run
folder at import time. Only its three pure scoring definitions are compiled here,
with explicit, verified dependencies. No source text/AST rewriting, launcher,
module search-path change, submission execution or runtime provisioning occurs.
A trusted caller supplies the bound source bundle and reference/capture paths.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import shutil
import time
import zipfile

from caesrbench.harbor.schema import ContractError, TaskBinding
from caesrbench.harbor.tasks.d4 import RELEASE

SOURCE_PATHS = {
    'score': RELEASE + '/scripts/d4_4_pilot_v1/evaluate.py',
    'constants': RELEASE + '/scripts/d4_4_pilot_v1/common.py',
    'sdk': RELEASE + '/tasks/D4.4/public/sdk.py',
    'metrics': RELEASE + '/tasks/D4.4/public/metrics.py',
    'tail_config': RELEASE + '/tasks/D4.4/public/tail_metric.json',
    'corpus': RELEASE + '/tasks/D4.4/corpus.json',
    'native_metric': RELEASE + '/tasks/D4.4/public/c2_metric.py',
}
SHARED_PATHS = {
    'evaluation_support': 'src/caesrbench/tasks/c2_common/evaluation_support.py',
    'observable_metric': 'src/caesrbench/tasks/d4_common/observable_metric.py',
    'tail_metrics': 'src/caesrbench/tasks/d4_common/tail_metrics.py',
    'reporting': 'src/caesrbench/tasks/c2_common/reporting.py',
}


def _bound_files(binding):
    if binding.task_id != 'D4.4' or binding.entrypoints.get('score') != SOURCE_PATHS['score']:
        raise ContractError('Expected the bound r2 D4.4 scorer')
    inventory = {f.path: f for f in (*binding.public_files, *binding.private_files)}
    required = [*SOURCE_PATHS.values(), *(RELEASE + '/' + p for p in SHARED_PATHS.values())]
    if not set(required) <= inventory.keys():
        raise ContractError('D4.4 scoring dependency missing from binding')
    return inventory


def stage_sources(binding: TaskBinding, source_root: Path, destination: Path) -> dict:
    """Restore seven small source/metadata files; no reference arrays or runtime."""
    inventory = _bound_files(binding)
    source_root = Path(source_root).resolve()
    destination = Path(destination).absolute()
    if (any(p.is_symlink() for p in (destination, *destination.parents)) or
        destination.exists() or destination.is_relative_to(source_root) or source_root.is_relative_to(destination)):
        raise ContractError('Use a new, disjoint, unlinked source-bundle destination')
    for name in SOURCE_PATHS.values():
        inventory[name].verify(source_root)
    destination.mkdir(parents=True, mode=0o700)
    try:
        for name in SOURCE_PATHS.values():
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with (source_root / name).open('rb') as src, path.open('xb') as dst:
                shutil.copyfileobj(src, dst)
            inventory[name].verify(destination)
    except BaseException:
        shutil.rmtree(destination)
        raise
    return {'task_id': 'D4.4', 'runtime_ready': False,
            'sources': {role: {'path': name, 'sha256': inventory[name].sha256}
                        for role, name in SOURCE_PATHS.items()},
            'installed_dependencies': {role: {'path': name, 'sha256': inventory[RELEASE + '/' + name].sha256}
                                       for role, name in SHARED_PATHS.items()}}


def _definitions(source: bytes, path: str, names: tuple[str, ...], namespace: dict):
    """Compile original named definitions, excluding legacy top-level side effects."""
    tree = ast.parse(source, filename=path)
    nodes = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names]
    if [node.name for node in nodes] != list(names):
        raise ContractError('Pinned score definition layout changed: ' + path)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), path, 'exec', dont_inherit=True), namespace)


class LiquidScorer:
    """Task scorer only; references and outputs must already be trustedly staged.

    ReferenceError and scorer failures/timeout propagate as infrastructure faults.
    Only the original InvalidOutput class becomes a scored invalid candidate case.
    The inherited 300-second cooperative check is not a process supervisor.
    """
    def __init__(self, binding: TaskBinding, source_root: Path):
        import numpy as np
        from scipy.ndimage import gaussian_filter
        from caesrbench.tasks.c2_common import evaluation_support, reporting
        from caesrbench.tasks.d4_common import observable_metric, tail_metrics

        inventory = _bound_files(binding)
        source_root = Path(source_root).resolve()
        sources = {}
        for name in SOURCE_PATHS.values():
            inventory[name].verify(source_root)
            sources[name] = (source_root / name).read_bytes()
            # The compiled bytes themselves, not just an earlier path read, are bound.
            if hashlib.sha256(sources[name]).hexdigest() != inventory[name].sha256:
                raise ContractError('Score source changed during read')
        modules = dict(evaluation_support=evaluation_support,
                       reporting=reporting, observable_metric=observable_metric, tail_metrics=tail_metrics)
        for role, module in modules.items():
            if hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() != inventory[RELEASE + '/' + SHARED_PATHS[role]].sha256:
                raise ContractError('Installed scoring dependency differs: ' + role)
        # The frozen public c2_metric differs from the installed shared metric.
        # Compile that exact summary function and wire the unchanged D4 helpers to
        # it in an instance-local namespace. Never mutate shared module globals.
        metric_namespace = dict(__name__='caesrbench_d44_native_metric', np=np, math=math,
                                VERSION='c2-observable-v1', FRACTIONS=(.1, .25, .5, 1.),
                                discrete_tail=tail_metrics.summarize)
        _definitions(sources[SOURCE_PATHS['native_metric']], SOURCE_PATHS['native_metric'], ('summarize',), metric_namespace)
        observable_namespace = dict(__name__='caesrbench_d44_observable', np=np,
                                    VERSION='c2-observable-v1', _summarize=metric_namespace['summarize'],
                                    _aggregate=tail_metrics.aggregate)
        observable_bytes = Path(observable_metric.__file__).read_bytes()
        if hashlib.sha256(observable_bytes).hexdigest() != inventory[RELEASE + '/' + SHARED_PATHS['observable_metric']].sha256:
            raise ContractError('Observable source changed during read')
        _definitions(observable_bytes, SHARED_PATHS['observable_metric'],
                     ('phase_mean', 'summarize', 'invalid', 'aggregate'), observable_namespace)
        constants = ast.parse(sources[SOURCE_PATHS['constants']])
        volumes = [ast.literal_eval(node.value) for node in constants.body
                   if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'VOLUME' for t in node.targets)]
        if len(volumes) != 1 or volumes[0] != .1729796875:
            raise ContractError('Fixed nominal liquid volume changed')
        tail_config = json.loads(sources[SOURCE_PATHS['tail_config']])
        self.tail_fraction = tail_metrics.validate_fraction(tail_config['tail_fraction'])
        self._corpus_json = sources[SOURCE_PATHS['corpus']].decode()
        if self.corpus.get('task_id') != 'D4.4':
            raise ContractError('Wrong liquid corpus')
        reporting.aggregate([], self.corpus)
        self.volume = volumes[0]
        self._invalid = observable_namespace['invalid']
        self._invalid_output = evaluation_support.InvalidOutput
        self._reporting = reporting
        self._aggregate = observable_namespace['aggregate']
        self._coverage = evaluation_support.case_coverage
        self._np = np
        self.identities = {name: inventory[name].sha256 for name in
                           (*SOURCE_PATHS.values(), *(RELEASE + '/' + p for p in SHARED_PATHS.values()))}
        namespace = dict(__name__='caesrbench_d44_pure_scoring', Path=Path, json=json,
                         np=np, time=time, zipfile=zipfile, dataclass=dataclass,
                         gaussian_filter=gaussian_filter, VOLUME=self.volume,
                         numeric_npz=evaluation_support.numeric_npz,
                         reference_checked=evaluation_support.reference_checked,
                         InvalidOutput=evaluation_support.InvalidOutput,
                         observable_summary=observable_namespace['summarize'],
                         phase_mean=observable_namespace['phase_mean'],
                         liquid_region_errors=tail_metrics.liquid_region_errors)
        _definitions(sources[SOURCE_PATHS['metrics']], SOURCE_PATHS['metrics'], ('Grid', 'deposit'), namespace)
        _definitions(sources[SOURCE_PATHS['sdk']], SOURCE_PATHS['sdk'], ('safe_frame', 'validate_manifest'), namespace)
        namespace['FRAMES'] = 193
        _definitions(sources[SOURCE_PATHS['score']], SOURCE_PATHS['score'],
                     ('reference_frame', 'validate_reference', 'score'), namespace)
        self._score = namespace['score']
        self._validate_reference = namespace['validate_reference']

    @property
    def corpus(self):
        return json.loads(self._corpus_json)

    def score(self, output: Path, reference: Path) -> dict:
        try:
            # Explicit fraction: no legacy PUBLIC/author-run-directory lookup.
            return self._score(Path(output), Path(reference), tail_fraction=self.tail_fraction)
        except self._invalid_output as exc:
            return dict(valid=False, **self._invalid(20, self.tail_fraction),
                        failure_kind='submission_invalid', error=str(exc))

    def score_cases(self, captures: dict[str, Path], references: dict[str, Path]) -> dict:
        """Same native case scoring/aggregation, one fixed corpus, no development.

        A subset is diagnostic and cannot produce a complete-corpus primary score.
        To score a missing candidate capture as invalid, include its declared case
        with the missing output path. Omitting the case means incomplete coverage.
        """
        corpus = self.corpus
        self._reporting.aggregate([], corpus)  # Original fixed 6+6 partition gate.
        if set(references) != set(corpus['cases']):
            raise ContractError('Reference mapping must cover the bound 12-case corpus')
        groups = {name: group for group, members in corpus['case_groups'].items() for name in members}
        coverage = self._coverage(corpus['cases'], list(captures), groups)
        names = coverage['requested_cases']
        # Preserve evaluate() ordering: validate all requested references before
        # any candidate error can be turned into a zero.
        for name in names:
            self._validate_reference(Path(references[name]))
        rows = [dict(self.score(captures[name], references[name]), case=name, group=groups[name]) for name in names]
        group_scores = {g: float(self._np.mean([r['score'] for r in rows if r['group'] == g]))
                        for g in sorted({r['group'] for r in rows})}
        weights = [1 / len(group_scores) / sum(r['group'] == row['group'] for r in rows) for row in rows]
        mean = float(self._np.mean(list(group_scores.values())))
        report = dict(**self._aggregate(rows, weights), **coverage,
                      tail_fraction=self.tail_fraction, overall_score=mean if coverage['complete_corpus'] else None,
                      valid_count=sum(r['valid'] for r in rows), cases=len(rows), mean_score=mean, groups=group_scores,
                      results=[{k: v for k, v in row.items() if k != 'rows'} for row in rows])
        return self._reporting.attach_scores(report, corpus, task_id='D4.4')
