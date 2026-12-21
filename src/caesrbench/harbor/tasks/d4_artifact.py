"""D4 artifact identities, task argv and authenticated report consumption.

This module creates no Pod, deadline, acceptance or stage receipt. Native source
bytes are selected from the existing D4 audit; public-source contracts remain
historical until the shared versioned exporter supplies their replacements.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import shutil

from caesrbench.harbor import RUNTIME_CONTRACT_VERSION
from caesrbench.harbor.adapters import StageInvocation
from caesrbench.harbor.lifecycle import AcceptedArtifact
from caesrbench.harbor.pipeline import ReleasedDevelopment, StageHandoff
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, FileIdentity, TaskBinding, TaskProfile, canonical_bytes
from caesrbench.harbor.tasks.d4 import (RELEASE, TASKS, _file, _native_rows,
                                      gate_native_report, validate_submission)
from caesrbench.harbor.tasks.d4_liquid import SOURCE_PATHS, SHARED_PATHS

_BATCH_ENTRY = 'src/caesrbench/harbor/tasks/d4_batch_entry.py'
_LIQUID_JUDGE = 'src/caesrbench/harbor/tasks/d4_liquid_judge.py'
LIQUID_PYTHON = (
    'caesrbench/__init__.py', 'caesrbench/harbor/__init__.py',
    'caesrbench/harbor/schema.py', 'caesrbench/harbor/adapters.py', 'caesrbench/harbor/registry.py',
    'caesrbench/harbor/results.py', 'caesrbench/harbor/verification.py',
    'caesrbench/harbor/artifact_data.py',
    'caesrbench/harbor/tasks/d4.py', 'caesrbench/harbor/tasks/d4_liquid.py',
    'caesrbench/tasks/__init__.py', 'caesrbench/tasks/c2_common/__init__.py',
    'caesrbench/tasks/c2_common/metric.py', 'caesrbench/tasks/c2_common/evaluation_support.py',
    'caesrbench/tasks/c2_common/reporting.py', 'caesrbench/tasks/d4_common/__init__.py',
    'caesrbench/tasks/d4_common/observable_metric.py', 'caesrbench/tasks/d4_common/tail_metrics.py',
)


@dataclass
class D4ArtifactPlan:
    """Task-local installation recipe; not a lifecycle or backend protocol.

    origins contains explicit source file mappings; generated contains trusted
    per-case inputs/metadata. Only invocation inputs may be exposed to a stage.
    Runtime payloads are external manifest-bound dependencies, as for D4.1.
    """
    binding: TaskBinding
    profile: TaskProfile
    corpus: dict
    config: dict
    origins: dict[str, tuple[str, str]]
    generated: dict[str, bytes]

    @classmethod
    def installed(cls, root: Path, profile: TaskProfile):
        """Reload a materialized task plan without the original author checkout."""
        from caesrbench.harbor.verification import published_result
        from caesrbench.harbor.schema import digest
        root = Path(root).resolve()
        binding_data = json.loads((root / 'binding.json').read_text())
        def original():
            plan = cls._installed_uncached(root, profile)
            return dict(binding=plan.binding.to_dict(), corpus=plan.corpus, config=plan.config)
        value = published_result('d4.installed-plan-v1',
                                 [str(root), digest(binding_data), profile.sha256], original)
        return cls(TaskBinding.from_dict(value['binding']), profile, value['corpus'], value['config'], {}, {})

    @classmethod
    def _installed_uncached(cls, root, profile):
        root = Path(root)
        binding = TaskBinding.from_dict(json.loads((root / 'binding.json').read_text()))
        binding.validate_identity(profile)
        binding.verify(root, profile)
        public_receipts = [f for f in binding.private_files if f.path == 'public_binding.json']
        if public_receipts:
            from caesrbench.harbor.c2_public import PreparedC2Public, verify_public
            verify_public(PreparedC2Public(root, public_receipts[0].sha256), profile)
        if not {'metadata/adapter_config.json', 'metadata/corpus.json'} <= {f.path for f in binding.private_files}:
            raise ContractError('Installed D4 plan metadata must be bound private files')
        config = json.loads((root / 'metadata/adapter_config.json').read_text())
        corpus = json.loads((root / 'metadata/corpus.json').read_text())
        if tuple(corpus['cases']) != binding.case_ids or corpus['task_id'] != binding.task_id:
            raise ContractError('Installed corpus differs from bound identity')
        return cls(binding, profile, corpus, config, {}, {})

    def with_public(self, package):
        """Consume a canonical shared C2 package without changing frozen bytes.

        The private publication receipt is itself bound. Session deadlines belong
        to a separate shared session copy, never this installable identity.
        """
        from caesrbench.harbor.c2_public import replace_public_binding, verify_public
        verify_public(package, self.profile)
        binding = replace_public_binding(self.binding, self.profile, package,
                                         source_public_prefix='public')
        receipt = FileIdentity('public_binding.json', package.receipt_sha256)
        if any(f.path == receipt.path for f in binding.private_files):
            raise ContractError('D4 public package has already been bound')
        binding = replace(binding, private_files=(*binding.private_files, receipt))
        origins = {p:v for p,v in self.origins.items() if not p.startswith('public/')}
        origins.update({f.path: ('public', f.path.removeprefix('public/')) for f in binding.public_files})
        generated = {p:v for p,v in self.generated.items() if not p.startswith('public/')}
        generated[receipt.path] = (package.directory / receipt.path).read_bytes()
        receipt.verify(package.directory)
        binding.validate_identity(self.profile)
        return replace(self, binding=binding, origins=origins, generated=generated)

    @classmethod
    def prepared_d41(cls, prepared, binding: TaskBinding, profile: TaskProfile):
        """Reuse the shared prepared D4.1 binding/public export, without rebuilding it."""
        from caesrbench.harbor.d41 import validate_d41_binding
        prepared.verify()
        binding.validate_identity(profile)
        validate_d41_binding(prepared, binding)
        contract = prepared.contract
        if contract['execution']['profile_sha256'] != profile.sha256 or tuple(contract['cases']) != binding.case_ids:
            raise ContractError('Prepared D4.1 identity mismatch')
        config = dict(contract['config'], tail_fraction=contract['config']['tail_metric']['tail_fraction'])
        return cls(binding, profile, contract['corpus'], config, {}, {})

    def _accepted(self, accepted: AcceptedArtifact):
        self.binding.validate_identity(self.profile)
        if self.corpus['task_id'] != self.binding.task_id or tuple(self.corpus['cases']) != self.binding.case_ids:
            raise ContractError('Plan corpus no longer matches the binding')
        if not isinstance(accepted, AcceptedArtifact):
            raise ContractError('Explicit AcceptedArtifact required')
        receipt = accepted.verify()
        if (receipt['task_id'], receipt['profile_sha256'], receipt.get('binding_sha256')) != (
                self.binding.task_id, self.profile.sha256, self.binding.sha256):
            raise ContractError('D4 acceptance identity mismatch')
        return receipt

    def _handoff(self, accepted, handoff, stage):
        if not isinstance(handoff, StageHandoff):
            raise ContractError('Explicit StageHandoff required')
        r = handoff.verify()
        if (r['task_id'], r['binding_sha256'], r['profile_sha256'], r['accepted_receipt_sha256'], r['stage_id']) != (
                self.binding.task_id, self.binding.sha256, self.profile.sha256, accepted.receipt_sha256, stage):
            raise ContractError('D4 handoff identity mismatch')
        if r['case_id'] not in self.binding.case_ids:
            raise ContractError('Handoff case outside original corpus')
        if stage == 'judge' and r['status'] != 'completed':
            raise ContractError('Judge failure cannot become candidate zero')
        return r

    def validate_submission(self, directory):
        return validate_submission(self.binding.task_id, directory)

    @property
    def per_case_cloth(self):
        return (self.binding.task_id == "D4.3" and
                self.config.get("dispatch_schema") == "d43-per-case-v1")

    def task_limits(self):
        """Independent task constraints for shared enforcement; never observed."""
        result = dict(submission_bytes=5*1024**3, submission_entries=None,
                      submission_entries_status='not_enforced',
                      capture_bytes=self.config.get('capture_bytes'),
                      capture_bytes_status='bounded' if self.config.get('capture_bytes') is not None else 'unknown',
                      observed=False)
        if self.binding.task_id == 'D4.3':
            result.update(capture_bytes=8*1024**2, capture_bytes_status='bounded', scoring_inputs_upload_bytes=256*1024**2,
                          scoring_results_download_bytes=16*1024**2, batch_cases=12, batch_seconds=2280)
        if self.per_case_cloth:
            result.pop('batch_cases')
            result.pop('batch_seconds')
            result.update(dispatch_schema='d43-per-case-v1', execution_seconds=180,
                          judge_seconds=300, case_chain_slots=2, post_pods=24)
        if self.binding.task_id == 'D4.4':
            result.update(scratch_file_bytes=512*1024**2, scratch_entries=30000,
                          monitored_descendant_processes=128, frame_bytes=32*1024**2,
                          scratch_scope='outside submission tree; workspace total from target profile')
        return result

    def static_destinations(self, invocation: StageInvocation) -> dict[str, str]:
        """Exact task namespace for the shared factory, not a mount operation.

        Dynamic accepted artifacts/captures/job/failures are never added to the
        static identities. The factory must stage them from verified receipts.
        """
        stage, task = invocation.stage_id, self.binding.task_id
        if stage not in ('execution', 'judge'):
            raise ContractError('Unsupported D4 invocation stage')
        allowed = {f.path: f for members in self.binding.stage_files(stage).values() for f in members}
        result = {}
        for f in invocation.inputs:
            if allowed.get(f.path) != f:
                raise ContractError('Invocation input is outside the bound stage')
            p = f.path
            if p.startswith('public/'):
                prefix = '/stage/package/public/' if stage == 'judge' and task in ('D4.1','D4.2','D4.5') else '/public/'
                target = prefix + p[len('public/'):]
            elif p.startswith('stage_code/'):
                target = '/stage/code/' + p[len('stage_code/'):]
            elif p.startswith('native/'):
                target = '/stage/native/' + p[len('native/'):]
            elif p.startswith('python/'):
                target = '/stage/python/' + p[len('python/'):]
            elif p.startswith('source/'):
                target = '/stage/source/' + p[len('source/'):]
            elif p.startswith('private/cases/'):
                case, suffix = p[len('private/cases/'):].split('/', 1)
                if task in ('D4.1','D4.2','D4.5'):
                    target = ('/stage/episode/' if stage == 'execution' else '/stage/package/private/cases/' + case + '/') + suffix
                elif task == 'D4.3':
                    target = '/stage/input.npz' if stage == 'execution' else '/stage/score_inputs/' + case + '/truth.npz'
                else:
                    target = '/stage/request.json' if stage == 'execution' else '/stage/reference/' + case + '/' + suffix.removeprefix('reference/')
            elif p == 'metadata/source_binding.json':
                target = '/stage/source_binding.json'
            else:
                target = '/stage/' + p
            if target in result.values():
                raise ContractError('Two static inputs collide in the guest namespace')
            result[p] = target
        return result

    def inputs(self, stage, cases):
        if not cases or len(set(cases)) != len(cases) or not set(cases) <= set(self.binding.case_ids):
            raise ContractError('Expected distinct bound cases')
        grouped = self.binding.stage_files(stage)
        files = [f for members in grouped.values() for f in members]
        # Static binding declares the corpus-wide union; a case invocation gets
        # only that case's declared inputs. No reference ever enters execution.
        return tuple(f for f in files if not f.path.startswith('private/cases/') or
                     f.path.split('/')[2] in cases)

    def execution(self, accepted: AcceptedArtifact, development: ReleasedDevelopment, case: str,
                  *, seconds: float) -> StageInvocation:
        self._accepted(accepted)
        if not isinstance(development, ReleasedDevelopment):
            raise ContractError('Explicit ReleasedDevelopment required')
        development.verify(self.binding, accepted)
        return self.execution_invocation(case, seconds=seconds)

    def execution_invocation(self, case: str, *, seconds: float) -> StageInvocation:
        """Pure command plan; public controller owns acceptance and deadlines."""
        limit = next(s.data['active_seconds'] for s in self.profile.stages if s.stage_id == 'execution')
        if type(seconds) not in (int, float) or not 0 < seconds <= limit:
            raise ContractError('Execution allowance must be within the shared remaining budget')
        files = self.inputs('execution', (case,))
        task = self.binding.task_id
        entry = '/stage/code/' + Path(self.binding.entrypoints['execution']).name
        if task in ('D4.1', 'D4.2', 'D4.5'):
            argv = ('python3', entry, '--public', '/public', '--submission', '/stage/submission',
                    '--episode', '/stage/episode', '--output', '/work/capture', '--seconds', str(seconds))
        else:
            argv = ('python3', entry, '--task', task, '--submission', '/stage/submission',
                    '--input', '/stage/input.npz' if task == 'D4.3' else '/stage/request.json',
                    '--output', ('/work/capture/prediction.npz' if self.per_case_cloth else '/work/prediction.npz') if task == 'D4.3' else '/work/output')
            if task == 'D4.4':
                # Original public starter imports sdk from /public; the frozen
                # liquid sandbox also exposes its qualified /opt/packages tree.
                argv = ('env', 'PYTHONPATH=/public:/opt/packages', *argv)
        return StageInvocation('execution', argv, files, tuple(self.config['capture_files']), case)

    def judge(self, accepted: AcceptedArtifact, executions: tuple[StageHandoff, ...]) -> StageInvocation:
        self._accepted(accepted)
        receipts = [self._handoff(accepted, h, 'execution') for h in executions]
        cases = tuple(r['case_id'] for r in receipts)
        return self.judge_invocation(cases)

    def judge_invocation(self, cases: tuple[str, ...]) -> StageInvocation:
        """Pure command plan; job/capture must later come from trusted handoffs."""
        files = self.inputs('judge', cases)
        task = self.binding.task_id
        if (task != 'D4.3' or self.per_case_cloth) and len(cases) != 1:
            raise ContractError('One independent judge per execution case')
        entry = '/stage/code/' + Path(self.binding.entrypoints['judge']).name
        if task in ('D4.1', 'D4.2', 'D4.5'):
            argv = ('python3', entry, '--package', '/stage/package', '--captures', '/stage/captures',
                    '--output', '/work/results', '--execution-failures', '/stage/failures.json')
        elif task == 'D4.3':
            argv = ('python3', entry)  # Native defaults: /stage/score_inputs -> /work/results.
        else:
            argv = ('env', 'PYTHONPATH=/stage/python', 'python3', entry, '--source-root', '/stage/source', '--source-binding',
                    '/stage/source_binding.json', '--references', '/stage/reference', '--captures',
                    '/stage/captures', '--job', '/stage/job.json', '--output', '/work/results')
        return StageInvocation('judge', argv, files, ('report.json',), cases[0] if len(cases) == 1 else None)

    def judge_job(self, accepted, executions):
        """Native judge job/failure data from verified execution receipts only.

        D4.3 batch plan can be made now; dispatching it still needs a shared
        multi-case handoff. This function does not manufacture that handoff.
        """
        self._accepted(accepted)
        rows = [self._handoff(accepted, h, 'execution') for h in executions]
        self.inputs('judge', tuple(r['case_id'] for r in rows))
        if (self.binding.task_id != 'D4.3' or self.per_case_cloth) and len(rows) != 1:
            raise ContractError('One independent judge per execution case')
        failures = {}
        for handoff, r in zip(executions, rows):
            failures.update(self._capture_failures(handoff, r))
        return dict(names=[r['case_id'] for r in rows], failures=failures,
                    expected_cases=list(self.binding.case_ids), case_groups=self.corpus['case_groups'],
                    tail_fraction=self.config['tail_fraction'])

    @staticmethod
    def _capture_failures(handoff, verified_receipt):
        r = verified_receipt
        failures = dict(r.get('execution_evidence', {}).get('capture_failures', {}))
        if (not set(failures) <= {r['case_id']} or
                any(not isinstance(v, str) or not v for v in failures.values())):
            raise ContractError('Execution failure evidence differs from handoff case')
        if 'failures.json' in r['outputs']:
            raw = (handoff.directory / 'outputs/failures.json').read_bytes()
            if hashlib.sha256(raw).hexdigest() != r['outputs']['failures.json']:
                raise ContractError('Capture failures changed during read')
            failed = json.loads(raw)
            if (not isinstance(failed, dict) or not set(failed) <= {r['case_id']}
                    or any(not isinstance(v, str) or not v for v in failed.values())):
                raise ContractError('Trusted capture failure inventory differs from handoff case')
            failures.update(failed)
        if r['status'] == 'candidate_failed':
            failures[r['case_id']] = 'execution_failure'
        return failures

    def decode_handoffs(self, accepted: AcceptedArtifact, development: ReleasedDevelopment,
                        executions: tuple[StageHandoff, ...], judges: tuple[StageHandoff, ...]) -> dict:
        """Read reports from verified outputs, never trust guest cleanup fields.

        The versioned cloth case path consumes independent handoffs. Historical
        batch plans continue to require their original multi-case receipt.
        """
        self._accepted(accepted)
        development.verify(self.binding, accepted)
        execution = {}
        for h in executions:
            r = self._handoff(accepted, h, 'execution')
            if r['case_id'] in execution:
                raise ContractError('Duplicate execution case')
            execution[r['case_id']] = (h, r)
        if self.binding.task_id == 'D4.3' and not self.per_case_cloth and (len(executions) > 1 or len(judges) > 1):
            raise ContractError('D4.3 full batch requires shared multi-case receipt support; do not split judges')
        rows, lifecycle, seen = [], {}, set()
        for h in judges:
            r = self._handoff(accepted, h, 'judge')
            case = r['case_id']
            if case in seen or case not in execution:
                raise ContractError('Duplicate judge or missing execution')
            seen.add(case)
            upstream, er = execution[case]
            if r['upstream_receipt_sha256'] != upstream.receipt_sha256:
                raise ContractError('Judge upstream receipt mismatch')
            if 'report.json' not in r['outputs']:
                raise ContractError('Judge handoff lacks report.json')
            raw = (h.directory / 'outputs/report.json').read_bytes()
            if hashlib.sha256(raw).hexdigest() != r['outputs']['report.json']:
                raise ContractError('Report changed during read')
            report = json.loads(raw)
            if self.per_case_cloth and report.get('dispatch_schema') != 'd43-per-case-v1':
                raise ContractError('Expected versioned single-case cloth report')
            native = _native_rows(report)
            if len(native) != 1 or native[0].get('case') != case:
                raise ContractError('Report case does not match authenticated handoff')
            if case in self._capture_failures(upstream, er) and native[0].get('valid') is not False:
                raise ContractError('Confirmed execution failure must remain invalid in native judge')
            # Preserve infrastructure status from the original report as well as
            # enforcing receipts. The existing gate performs native aggregation.
            if report.get('status') in ('infrastructure_error', 'infrastructure_failure'):
                native[0] = dict(native[0], status=report['status'])
            rows.extend(native)
            lifecycle[case] = dict(status='evaluated', cleanup_confirmed=r['cleanup_confirmed'],
                evidence=[{'receipt_sha256': h.receipt_sha256, 'upstream_receipt_sha256': upstream.receipt_sha256}])
        result = gate_native_report(self.binding.task_id, {'cases': rows}, self.corpus, case_lifecycle=lifecycle)
        result.update(binding_sha256=self.binding.sha256, accepted_receipt_sha256=accepted.receipt_sha256,
                      qualification='not_assessed; trusted task report conversion only')
        return result


def compile_plan(row: dict, source_root: Path, *, implementation_root: Path,
                 profile: TaskProfile | None = None, dispatch_schema: str | None = None) -> D4ArtifactPlan:
    """Compile existing source audit into v0.2 identities and exact allowlists.

    Uses target round2 by default. Tests may supply a separately constructed,
    explicitly named recording-only profile; no real profile is modified here.
    Source-root is explicit; only small metadata is read during compilation.
    materialize() separately verifies/copies the selected byte inventory.
    """
    old = TaskBinding.from_dict(row['binding'])
    task = old.task_id
    if task not in TASKS:
        raise ContractError('Expected D4 task')
    profile = profile or load_profiles(revision='round2')[task]
    if dispatch_schema is not None:
        if task != 'D4.3' or dispatch_schema != 'd43-per-case-v1':
            raise ContractError('Unknown D4 dispatch schema')
        stages_by_id = {s.stage_id: s.data for s in profile.stages}
        if (len(old.case_ids or ()) not in (0, 12) or profile.data['case_count'] != 12 or
                any(stages_by_id[n]['active_seconds'] != seconds for n, seconds in
                    [('development', 3600), ('execution', 180), ('judge', 300)]) or
                any(stages_by_id[n]['concurrency'] != 2 for n in ('execution', 'judge'))):
            raise ContractError('D4.3 per-case v1 requires 12 cases, 3600/180/300 seconds and two chains')
    files = row['files']
    for identity in (old.selector, old.release_manifest, *old.public_files, *old.private_files):
        if files.get(identity.path, {}).get('sha256') != identity.sha256:
            raise ContractError('Source audit and original binding disagree')
    origins, generated, roles = {}, {}, {}
    identities = {}
    def add(name, role, source=None, data=None, implementation=False, manifest_sha=None):
        if name in identities:
            raise ContractError('Duplicate installed D4 path')
        if data is not None:
            generated[name] = data
            sha = hashlib.sha256(data).hexdigest()
        elif implementation:
            sha = hashlib.sha256((implementation_root / source).read_bytes()).hexdigest()
            origins[name] = ('implementation', source)
        else:
            sha = manifest_sha if manifest_sha is not None else files[source]['sha256']
            origins[name] = ('source', source)
        roles[name] = role
        identities[name] = FileIdentity(name, sha)
        return name
    def read(source):
        path = _file(source_root, source, materialize_release_link=True)
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != files[source]['sha256']:
            raise ContractError('D4 metadata source drift: ' + source)
        return json.loads(raw)
    base = RELEASE + '/tasks/' + task
    corpus = read(base + '/corpus.json')
    if corpus != row['corpus'] or corpus['task_id'] != task:
        raise ContractError('D4 corpus changed')
    config_source = old.entrypoints['config']
    config = read(config_source)
    add('metadata/corpus.json', 'private', base + '/corpus.json')
    add('metadata/config.json', 'private', config_source)
    selector = add('metadata/selector.json', 'private', old.selector.path)
    release = add('metadata/release.json', 'private', old.release_manifest.path)
    for path, item in files.items():
        if item['role'] == 'public':
            if not path.startswith(row['public_root'] + '/'):
                raise ContractError('Public source outside expected boundary')
            add('public/' + path[len(row['public_root'])+1:], 'public', path)
        elif item['role'] == 'runtime_metadata':
            name = 'runtime/' + ('runtime_manifest.json' if path == row['runtime']['manifest'] else
                                  path[len(RELEASE)+1:].replace('/', '__'))
            add(name, 'runtime', path)
    runtime = tuple(n for n in identities if n.startswith('runtime/'))
    public = tuple(n for n in identities if roles[n] == 'public')
    execution, judging, native = [], [], []
    cases = tuple(corpus['cases'])
    execution_case, judge_case = [], []
    if task in ('D4.1', 'D4.2', 'D4.5'):
        for name in sorted(set(config['simulation_files'] + config['scoring_files'])):
            add('stage_code/' + name, 'runtime', base + '/stage_code/' + name)
        execution = ['stage_code/' + n for n in config['simulation_files']]
        judging = ['stage_code/' + n for n in config['scoring_files']]
        for case in cases:
            prefix = base + '/package/private/cases/' + case + '/'
            for path in files:
                if path.startswith(prefix):
                    suffix = path[len(prefix):]
                    name = add('private/cases/' + case + '/' + suffix, 'private', path)
                    judge_case.append(name)
                    if suffix in config['input_files']:
                        execution_case.append(name)
            if not all('private/cases/' + case + '/' + n in execution_case for n in config['input_files']):
                raise ContractError('Missing case input')
        entries = {'execution': 'stage_code/' + config['rollout_entry'], 'judge': 'stage_code/' + config['score_entry']}
        config = dict(config, tail_fraction=row['contract']['tail_metric']['tail_fraction'])
    else:
        execution = [add('stage_code/d4_batch_entry.py', 'runtime', _BATCH_ENTRY, implementation=True)]
        entries = {'execution': execution[0]}
        if task == 'D4.3':
            native_manifest = read(row['public_root'] + '/native_manifest.json')
            native = [add('native/' + name, 'runtime', RELEASE + '/assets/native/D4.3/' + name,
                          manifest_sha=sha) for name, sha in native_manifest['files'].items()]
            mapping = {'score_worker.py':'scripts/d4_3_pilot/score_worker.py',
                       'protocol.py':'src/caesrbench/tasks/d4_3_cloth/protocol.py',
                       'evaluation_support.py':'src/caesrbench/tasks/c2_common/evaluation_support.py',
                       'observable_metric.py':'src/caesrbench/tasks/d4_common/observable_metric.py',
                       'tail_metrics.py':'src/caesrbench/tasks/d4_common/tail_metrics.py',
                       'c2_metric.py':'src/caesrbench/tasks/c2_common/metric.py'}
            judging = [add('stage_code/' + n, 'runtime', RELEASE + '/' + src) for n, src in mapping.items()]
            entries['judge'] = 'stage_code/score_worker.py'
            if dispatch_schema == 'd43-per-case-v1':
                entry = add('stage_code/d43_case_judge.py', 'runtime',
                            'src/caesrbench/harbor/tasks/d43_case_judge.py', implementation=True)
                judging.append(entry)
                entries['judge'] = entry
                config = dict(config, dispatch_schema=dispatch_schema)
            for case in cases:
                execution_case.append(add('private/cases/' + case + '/input.npz', 'private', base + '/inputs/' + case + '/input.npz'))
                judge_case.append(add('private/cases/' + case + '/truth.npz', 'private', base + '/truth/' + case + '/truth.npz'))
            config = dict(config, capture_files=['prediction.npz'], tail_fraction=row['contract']['tail_metric']['tail_fraction'])
        else:
            definitions = read(base + '/private/cases.json')
            by_case = {c['id']: c for c in definitions}
            if len(by_case) != len(definitions) or set(by_case) != set(cases):
                raise ContractError('Liquid input/corpus differs')
            for case in cases:
                request = dict(control={k:v for k,v in by_case[case].items() if k in ('left','right')},
                               duration_s=8, dt_s=1/1200, output_hz=24)
                execution_case.append(add('private/cases/' + case + '/request.json', 'private', data=canonical_bytes(request)))
                prefix = base + '/private/reference/' + case + '/'
                for path in files:
                    if path.startswith(prefix):
                        judge_case.append(add('private/cases/' + case + '/reference/' + path[len(prefix):], 'private', path))
            judging = [add('stage_code/d4_liquid_judge.py', 'runtime', _LIQUID_JUDGE, implementation=True)]
            entries['judge'] = judging[0]
            judging.extend(add('python/' + path, 'runtime', 'src/' + path, implementation=True)
                           for path in LIQUID_PYTHON)
            for source in SOURCE_PATHS.values():
                judging.append(add('source/' + source, 'runtime' if source.endswith('.py') else 'private', source))
            for source in SHARED_PATHS.values():
                judging.append(add('source/' + RELEASE + '/' + source, 'runtime', RELEASE + '/' + source))
            needed = {*SOURCE_PATHS.values(), *(RELEASE + '/' + p for p in SHARED_PATHS.values())}
            score_binding = TaskBinding(task, old.profile_sha256, old.source_commit, old.selector,
                old.release_manifest, tuple(f for f in old.public_files if f.path in needed),
                tuple(f for f in old.private_files if f.path in needed), {'score': SOURCE_PATHS['score']})
            judging.append(add('metadata/source_binding.json', 'private', data=canonical_bytes(score_binding.to_dict())))
            config = dict(config, capture_files=['output/manifest.json', *(f'output/{i:04d}.npz' for i in range(193))],
                          tail_fraction=row['contract']['tail_metric']['tail_fraction'])
    stages = {s.stage_id: () for s in profile.stages}
    # Controller-only task implementation identity. No guest allowlist includes
    # these helpers; rebuilding after integration must bind the actual bridge.
    for name in ('d4_artifact.py', 'd4_adapter.py'):
        add('controller/' + name, 'runtime', 'src/caesrbench/harbor/tasks/' + name, implementation=True)
    add('metadata/adapter_config.json', 'private', data=canonical_bytes(config))
    stages.update(development=(*public, *execution, *native),
                  execution=(*public, *execution, *native, *runtime, *execution_case),
                  judge=(*public, *judging, *runtime, *judge_case, 'metadata/corpus.json'))
    grouped = lambda role: tuple(f for n,f in sorted(identities.items()) if roles[n] == role)
    binding = TaskBinding(task, profile.sha256, old.source_commit, identities[selector], identities[release],
        grouped('public'), grouped('private'), entries, runtime_files=grouped('runtime'), case_ids=cases,
        stage_inputs=stages, runtime_contract_version=RUNTIME_CONTRACT_VERSION)
    binding.validate_identity(profile)
    return D4ArtifactPlan(binding, profile, corpus, config, origins, generated)


def materialize(plan: D4ArtifactPlan, destination: Path, *, source_root: Path, implementation_root: Path,
                public_package=None):
    """Optional task-only export; does not copy/install external runtime payloads."""
    destination = Path(destination).absolute()
    if destination.exists() or any(p.is_symlink() for p in (destination, *destination.parents)):
        raise ContractError('Use an absent unlinked installation destination')
    roots = [Path(source_root).resolve(), Path(implementation_root).resolve()]
    if any(role == 'public' for role, _ in plan.origins.values()):
        from caesrbench.harbor.c2_public import verify_public
        if public_package is None:
            raise ContractError('Explicit verified C2 public package required for materialization')
        verify_public(public_package, plan.profile)
        expected = next(f for f in plan.binding.private_files if f.path == 'public_binding.json')
        if expected.sha256 != public_package.receipt_sha256:
            raise ContractError('D4 materialization public receipt mismatch')
        roots.append(public_package.directory.resolve())
    for root in roots:
        if destination.is_relative_to(root) or root.is_relative_to(destination):
            raise ContractError('Installation overlaps source tree')
    destination.mkdir(parents=True, mode=0o700)
    try:
        for f in (*plan.binding.public_files, *plan.binding.private_files, *plan.binding.runtime_files):
            target = destination / f.path
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            mode = 0o600
            if f.path in plan.generated:
                target.write_bytes(plan.generated[f.path])
            else:
                role, source = plan.origins[f.path]
                root = public_package.public if role == 'public' else source_root if role == 'source' else implementation_root
                path = _file(root, source, materialize_release_link=role == 'source')
                shutil.copyfile(path, target)
                if role == 'public':
                    mode |= path.stat().st_mode & 0o111
            target.chmod(mode)
            f.verify(destination)
        plan.binding.verify(destination, plan.profile)
        (destination / 'binding.json').write_bytes(canonical_bytes(plan.binding.to_dict()))
        if public_package is not None:
            D4ArtifactPlan.installed(destination, plan.profile)
    except BaseException:
        shutil.rmtree(destination)
        raise
