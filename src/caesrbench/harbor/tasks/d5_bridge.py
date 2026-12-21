"""D5's public artifact SPI over the original task adapter and native reporting.

Only authenticated Mapping snapshots from artifact.read_reports are consumed.
No directory or retired capture is read by the decoder. Runtime deployment,
registration authority, resource leases and receipt issuance remain shared.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import replace
import re
from pathlib import Path

from caesrbench.harbor.results import CaseReport
from caesrbench.harbor.schema import ContractError, FileIdentity, canonical_bytes
from .d5 import sha256
from .d5_artifact import D5Artifact, _unique, d54_stage_execution
from .d5_data import project_stage

IMPLEMENTATION_FILES = tuple('src/caesrbench/harbor/tasks/'+name for name in
    ('d5.py', 'd5_artifact.py', 'd5_bridge.py', 'd5_data.py', 'd5_group.py')) + (
    'src/caesrbench/harbor/d5_integration.py', 'src/caesrbench/harbor/d5_time_policy.py',)
SUPPORTED = frozenset(('D5.1', 'D5.3', 'D5.4'))
GAPS = {
    'D5.2': 'D5.2 requires one global gate, accepted params, fixed-plugin fanout and a shared resource lease; case_key=None is not a global gate',
    'D5.5': 'D5.5 requires resource_group_adapter and an explicit model_free_fixture resource_group_factory; production member projection and lease supervision remain unavailable',
}


def _mapping(value, name):
    if not isinstance(value, Mapping):
        raise ContractError(name+' must be a trusted Mapping')
    return value


def _hash(value, name):
    if not isinstance(value, str) or re.fullmatch('[0-9a-f]{64}', value) is None:
        raise ContractError(name+' must be a SHA-256 identity')
    return value


class D5RegisteredAdapter:
    """Actual task adapter for ArtifactRegistry; typed helpers remain at .task.

    Construction rebuilds identities from the current installed implementation.
    It does not rewrite a package, historical evidence or the catalog. Callers
    must install these declared source bytes before binding.verify/dispatch.
    """
    def __init__(self, root, manifest, *, profiles=None):
        self.task = D5Artifact(root, manifest, profiles=profiles)
        for task_id, binding in list(self.task._bindings.items()):
            code = tuple(FileIdentity(path, sha256(Path(__file__).parents[1] /
                         Path(path).relative_to('src/caesrbench/harbor')))
                         for path in IMPLEMENTATION_FILES)
            stage_inputs = dict(binding.stage_inputs)
            stage_inputs['judge'] = tuple(sorted(set(stage_inputs['judge']) | {f.path for f in code}))
            rebuilt = replace(binding, private_files=_unique((*binding.private_files, *code)),
                              stage_inputs=stage_inputs)
            rebuilt.validate_identity(self.task.profiles[task_id])
            self.task._bindings[task_id] = rebuilt

    def bindings(self):
        return self.task.bindings()

    def validate_submission(self, binding, artifact):
        return self.task.validate_submission(binding, artifact)

    def prepare_public(self, binding, destination):
        """Generate from a complete selected release; never rewrite its files."""
        from caesrbench.harbor.c2_public import prepare_public
        self.task._row(binding)
        return prepare_public(self.task.root, destination, self.task.profiles[binding.task_id])

    def bind_public(self, binding, package):
        """Consume a canonical shared publication, preserving native paths.

        Caller installs package.public at the returned binding's public prefix
        in a NEW installation before dispatch. This method never writes the
        source release, canonical package or a session deadline.
        """
        from caesrbench.harbor.c2_public import replace_public_binding
        row = self.task._row(binding)
        rebuilt = replace_public_binding(binding, self.task.profiles[binding.task_id], package,
            source_public_prefix=row['public_root'], target_public_prefix=row['public_root'])
        self.task._bindings[binding.task_id] = rebuilt
        return rebuilt

    def resource_group_adapter(self, binding, accepted, development):
        """D5.5's existing shared bridge, with task-owned judge projection."""
        from .d5_group import D55RegisteredBridge
        self.task._row(binding)
        return D55RegisteredBridge(self.task, binding, accepted, development)

    def _supported(self, binding):
        self.task._row(binding)
        binding.validate_identity(self.task.profiles[binding.task_id])
        if binding.task_id not in SUPPORTED:
            raise ContractError(GAPS[binding.task_id])

    def post_submit_stages(self, binding, accepted_receipt):
        """Public SPI: only binding and accepted.verify(), no release or results."""
        self._supported(binding)
        accepted = _mapping(accepted_receipt, 'Accepted receipt')
        expected = dict(schema_version='harbor-artifact-acceptance-v0.1', task_id=binding.task_id,
            binding_sha256=binding.sha256, profile_sha256=binding.profile_sha256)
        if any(accepted.get(k) != v for k, v in expected.items()):
            raise ContractError('Accepted receipt identity mismatch')
        if accepted.get('writer_cleanup_confirmed') is not True:
            raise ContractError('Accepted writers are not quiescent')
        # The shared caller verifies files and release authority. No mutable
        # receipt-to-directory cache or hidden AcceptedArtifact is reconstructed.
        canonical_bytes(dict(accepted))
        return tuple(project_stage(binding, plan) for plan in self.task.stage_plans(binding))

    def _lifecycle(self, binding, reports, lifecycle):
        self._supported(binding)
        _mapping(reports, 'Reports')
        _mapping(lifecycle, 'Lifecycle')
        expected = dict(schema_version='harbor-artifact-lifecycle-v1', task_id=binding.task_id,
            binding_sha256=binding.sha256, profile_sha256=binding.profile_sha256)
        if any(lifecycle.get(k) != v for k, v in expected.items()):
            raise ContractError('Lifecycle identity mismatch')
        accepted = _hash(lifecycle.get('accepted_receipt_sha256'), 'Lifecycle acceptance')
        selected = lifecycle.get('selected_case_ids')
        if (not isinstance(selected, (list, tuple)) or not selected
                or any(not isinstance(case, str) for case in selected)
                or len(set(selected)) != len(selected) or not set(selected) <= set(binding.case_ids)):
            raise ContractError('Invalid selected case scope')
        cases = _mapping(lifecycle.get('cases'), 'Lifecycle cases')
        if set(reports) != set(selected) or set(cases) != set(selected):
            raise ContractError('Missing or extra report/lifecycle case')
        development = _mapping(lifecycle.get('development_cleanup'), 'Development cleanup')
        if lifecycle.get('cleanup_confirmed') is not True or development.get('cleanup_confirmed') is not True:
            raise ContractError('Lifecycle cleanup not confirmed')
        for case in selected:
            row = _mapping(cases[case], 'Case lifecycle')
            stages = _mapping(row.get('stages'), 'Case stages')
            if row.get('cleanup_confirmed') is not True or set(stages) != {'execution', 'judge'}:
                raise ContractError('Incomplete case lifecycle')
            for name in ('execution', 'judge'):
                stage = _mapping(stages[name], 'Stage receipt')
                identity = dict(task_id=binding.task_id, profile_sha256=binding.profile_sha256,
                    binding_sha256=binding.sha256, accepted_receipt_sha256=accepted,
                    case_id=case, stage_id=name, schema_version=binding.runtime_contract_version)
                if any(stage.get(k) != v for k, v in identity.items()):
                    raise ContractError('Lifecycle stage identity mismatch')
                if stage.get('cleanup_confirmed') is not True:
                    raise ContractError('Stage cleanup not confirmed')
                if stage.get('status') not in (('completed', 'candidate_failed') if name=='execution' else ('completed',)):
                    raise ContractError('Infrastructure/unknown stage cannot supply a candidate score')
                allowed = {f.path: f.sha256 for group in binding.stage_files(name).values() for f in group}
                if stage.get('static_inputs') != allowed:
                    raise ContractError('Lifecycle static input identity mismatch')
                if name == 'execution':
                    if stage.get('upstream_receipt_sha256') is not None or stage.get('development_cleanup') != development:
                        raise ContractError('Execution release provenance mismatch')
                else:
                    # The shared reader authenticated the full upstream hash
                    # before pruning. Do not reimplement receipt serialization.
                    _hash(stage.get('upstream_receipt_sha256'), 'Judge upstream')
                    _hash(_mapping(stage.get('outputs'), 'Judge outputs').get('report.json'), 'Judge report')
            if binding.task_id == 'D5.4':
                execution = stages['execution']
                evidence = _mapping(execution.get('execution_evidence'), 'D5.4 supervisor evidence')
                outcome = d54_stage_execution(evidence.get('native_status'),
                    support_healthy=evidence.get('support_healthy'), learner_cleanup=evidence.get('learner_cleanup'),
                    support_cleanup=evidence.get('support_cleanup'))
                if outcome.status == 'infrastructure_error' or outcome.status != execution['status']:
                    raise ContractError('D5.4 learner/support health or attribution mismatch')
        return selected

    def decode_result(self, binding, reports, lifecycle_receipt):
        """Shared reports[case][judge][report.json] -> exactly case -> CaseReport.

        Reader-authenticated lifecycle controls failure/cleanup. A native report
        cannot promote a failed process to success or supply cleanup authority.
        The original helper retains its fixed core12/group/tail semantics.
        """
        selected = self._lifecycle(binding, reports, lifecycle_receipt)
        rows, originals = [], {}
        for case in selected:
            by_stage = _mapping(reports[case], 'Case reports')
            judge = _mapping(by_stage.get('judge'), 'Judge reports')
            if set(by_stage) != {'judge'} or set(judge) != {'report.json'}:
                raise ContractError('Unexpected native report output selection')
            native = deepcopy(dict(_mapping(judge['report.json'], 'Native report')))
            if (native.get('case'), native.get('metric_version')) != (case, 'c2-observable-v1:'+binding.task_id):
                raise ContractError('Native case/metric identity mismatch')
            if native.get('task_id', binding.task_id) != binding.task_id:
                raise ContractError('Native task identity mismatch')
            canonical_bytes(native)
            originals[case] = native
            row = deepcopy(native)
            stages = lifecycle_receipt['cases'][case]['stages']
            helper = self.task._helper(binding, 'caesrbench.tasks.c2_common.reporting')
            infra = (row.get('status') in helper.INFRA or
                row.get('failure_category', row.get('error_category')) in helper.INFRA)
            if stages['execution']['status'] == 'candidate_failed' and not infra:
                # Original candidate-zero rule, while raw native diagnostics
                # remain unchanged in CaseReport.raw_report below.
                row.update(valid=False, failure_category='candidate')
            rows.append(row)
        converted = self.task.convert_report(binding, dict(task_id=binding.task_id,
            corpus_version='c2-core12-v1', metric_version='c2-observable-v1:'+binding.task_id,
            cases=rows), cleanup_confirmed=True)
        result = {}
        for data in converted['shared_result_gate']['cases']:
            case = data['case_id']
            stage = lifecycle_receipt['cases'][case]['stages']['judge']
            data.update(raw_report=originals[case], evidence=[dict(
                accepted_receipt_sha256=lifecycle_receipt['accepted_receipt_sha256'],
                binding_sha256=binding.sha256, judge_output_sha256=stage['outputs']['report.json'])])
            result[case] = CaseReport.from_dict(data)
        return result

    def aggregate_results(self, binding, case_reports):
        """Explicit original core12 aggregation, separate from diagnostic reward.

        Missing cases or any unscorable case leave primary_score=None. This is
        task aggregation only, never a promotion of shared diagnostic evidence.
        """
        self._supported(binding)
        helper = self.task._helper(binding, 'caesrbench.tasks.c2_common.reporting')
        _, corpus = self.task._contract(binding)
        rows, failed = [], False
        for case, report in _mapping(case_reports, 'Case reports').items():
            if not isinstance(report, CaseReport):
                raise ContractError('Validated CaseReport required')
            data = CaseReport.from_dict(report.data).data
            if (data['task_id'], data['case_id']) != (binding.task_id, case):
                raise ContractError('Aggregation case identity mismatch')
            failed |= data['cleanup_confirmed'] is not True or data['status'] not in ('evaluated', 'task_failed')
            values = data['scores']
            for tail in helper.TAILS:
                if values.get('tail_'+str(tail), {}).get('unit') != 'percent':
                    raise ContractError('Native tail units must remain percent')
            rows.append(dict(case=case, valid=data['status']!='task_failed',
                **{'score_tail_'+str(t):values['tail_'+str(t)]['value'] for t in helper.TAILS},
                **({'failure_category':'infrastructure'} if data['status'] not in ('evaluated', 'task_failed') else {})))
        return helper.aggregate(rows, corpus, infrastructure_failed=failed)

    def public_package_request(self, binding):
        """Task-owned C2 generator inputs; this is NOT a new runtime protocol."""
        self.task._row(binding)
        contract, _ = self.task._contract(binding)
        row = self.task.manifest['tasks'][binding.task_id]
        return dict(task_id=binding.task_id, binding_sha256=binding.sha256,
            source_release=self.task.manifest['release_id'], public_root=row['public_root'],
            public_files=[dict(path=f.path, sha256=f.sha256) for f in binding.public_files],
            source_contract=contract, source_development_seconds=contract['lifecycle']['development_seconds'],
            target_development_seconds=3600, submission_bytes=5*1024**3,
            target_profile_sha256=binding.profile_sha256,
            target_stage_budgets={s.stage_id:s.data['active_seconds'] for s in self.task.profiles[binding.task_id].stages},
            source_identities=[dict(path=f.path, sha256=f.sha256) for f in
                (binding.selector, binding.release_manifest, *binding.private_files)
                if f.path in {binding.selector.path, binding.release_manifest.path,
                    row['task_root']+'/maintenance_manifest.json', row['task_root']+'/admission.json',
                    'src/caesrbench/tasks/c2_common/contract.py', 'src/caesrbench/tasks/c2_common/admission.py',
                    'src/caesrbench/tasks/d5_common/contracts.py'}],
            preserve=['metric', 'corpus', 'case partition', 'native submission ABI', 'solver clocks/frame counts'],
            versioned_generator_required=False, versioned_generator_available=True,
            operational_public_package=False)


def published_installed_adapter(root, binding, profile, manifest, public, construct):
    """Recreate a fresh task object from publication-validated immutable data.

    The original constructor runs during collection and for unpublished inputs.
    No session, candidate, authorization or mutable adapter object is cached.
    """
    from caesrbench.harbor.verification import _publication, published_result
    publication = _publication()
    if (publication is None or getattr(publication, 'root', None) is None
            or not Path(root).is_relative_to(publication.root)):
        return construct()
    from caesrbench.harbor.schema import TaskProfile, TaskBinding, digest
    key = [str(Path(root)), binding.sha256, profile.sha256, digest(manifest),
           str(public.directory), public.receipt_sha256]
    import json
    import zlib
    from caesrbench.harbor.schema import canonical_bytes, FileIdentity
    # Full five-task bindings exceed the shared 64 MiB index. Keep this bounded
    # immutable JSON snapshot as a catalogued member, not an embedded index value.
    plain_limit, stored_limit = 256 * 1024**2, 32 * 1024**2
    member = 'static-adapters/' + digest(key) + '.json.z'
    def collect():
        registered = construct()
        task = registered.task
        if task._bindings[binding.task_id] != binding:
            raise ContractError('Installed adapter snapshot binding mismatch')
        snapshot = dict(manifest=task.manifest, references=task._references,
                        bindings={k: v.to_dict() for k, v in task._bindings.items()},
                        profiles={k: v.data for k, v in task.profiles.items()})
        raw = canonical_bytes(snapshot)
        if len(raw) > plain_limit:
            raise ContractError('Installed adapter snapshot exceeds plaintext bound')
        stored = zlib.compress(raw)
        if len(stored) > stored_limit:
            raise ContractError('Installed adapter snapshot exceeds stored bound')
        target = publication.root/member
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(stored)
        target.chmod(0o444)
        import hashlib
        return dict(path=member, sha256=hashlib.sha256(stored).hexdigest(),
                    stored_bytes=len(stored), plain_bytes=len(raw))
    descriptor = published_result('d5.installed-adapter-v1', key, collect)
    if (set(descriptor) != {'path', 'sha256', 'stored_bytes', 'plain_bytes'}
            or descriptor['path'] != member
            or type(descriptor['stored_bytes']) is not int
            or type(descriptor['plain_bytes']) is not int
            or not 0 < descriptor['stored_bytes'] <= stored_limit
            or not 0 < descriptor['plain_bytes'] <= plain_limit):
        raise ContractError('Invalid bounded installed adapter snapshot')
    FileIdentity(member, descriptor['sha256']).verify(publication.root)
    with (publication.root/member).open('rb') as stream:
        stored = stream.read(stored_limit + 1)
    if len(stored) != descriptor['stored_bytes']:
        raise ContractError('Installed adapter stored size changed')
    decoder = zlib.decompressobj()
    raw = decoder.decompress(stored, descriptor['plain_bytes'] + 1)
    if (len(raw) != descriptor['plain_bytes'] or not decoder.eof
            or decoder.unused_data or decoder.unconsumed_tail):
        raise ContractError('Installed adapter plaintext size/stream changed')
    value = json.loads(raw)
    del raw, stored, decoder
    restored = TaskBinding.from_dict(value['bindings'][binding.task_id])
    selected = TaskProfile.from_dict(value['profiles'][binding.task_id])
    if restored != binding or selected.sha256 != profile.sha256:
        raise ContractError('Published installed adapter identity differs')
    task = object.__new__(D5Artifact)
    task.root = Path(root)
    task.manifest = value['manifest']
    task.profiles = {k: selected if k == binding.task_id else TaskProfile.from_dict(v)
                     for k, v in value['profiles'].items()}
    task._bindings = {k: restored if k == binding.task_id else TaskBinding.from_dict(v)
                      for k, v in value['bindings'].items()}
    task._references = value['references']
    registered = object.__new__(D5RegisteredAdapter)
    registered.task = task
    return registered
