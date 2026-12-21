"""D3 bridge to the published artifact SPI and versioned C1 public packages.

StageDataPlan binds exact static/accepted/predecessor projections and trusted
ConfigFile templates. The shared resolver owns deployment and authentication;
component pairing executes inside the existing appearance capture budget.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
from types import MappingProxyType
from typing import Mapping

from caesrbench.harbor.adapters import StageInvocation, ValidationResult
from caesrbench.harbor.artifact import BackendRequest, static_mounts
from caesrbench.harbor.artifact_data import DataInput, InputPath, ReceiptValue, ConfigFile, StageDataPlan, plan_data
from caesrbench.harbor.c1_public import PreparedC1Public, prepare_public, verify_public, replace_public_binding, validate_d3_schedule
from caesrbench.harbor.c1_public import D34_SEPARATE_VERSION, D32_SEPARATE_VERSION
from caesrbench.harbor.schema import ContractError, FileIdentity, canonical_bytes
from .d3 import TASKS, source_case_report
from .d3_artifact import PreparedD3, DECLARATION, NUMERIC, REPORT, execution_stages, export_task

ADAPTER = 'adapter/d3_adapter.py'
CAPTURE = 'adapter/d3_capture.py'
PUBLIC_RECEIPT = 'public_binding.json'


def d34_trusted_source(prepared, public):
    """Bind separate-policy anchors to the actual installed release/reference."""
    from caesrbench.harbor.c1_public import _verify_d34_policy
    from caesrbench.harbor.schema import digest
    trusted=_verify_d34_policy(public,prepared.profile,public.receipt())
    binding=prepared.binding
    reference={f.path.removeprefix('release/'):f.sha256 for f in binding.private_files
               if f.path.startswith('release/cases/D3.4/private/reference_capture/')}
    if trusted.source_release_sha256 != binding.release_manifest.sha256:
        raise ContractError('Separate D3.4 original release binding differs')
    if (digest(reference)!=trusted.reference_inventory_sha256
            or reference.get('cases/D3.4/private/reference_capture/capture.json')!=trusted.reference_capture_file_sha256):
        raise ContractError('Separate D3.4 original reference inventory differs')
    return trusted


def d32_trusted_source(prepared,public):
    from caesrbench.harbor.d32_public import verify
    receipt=public.receipt();trusted=verify(public,prepared.profile,receipt)
    binding=prepared.binding
    if binding.task_id!='D3.2' or trusted.source_release_sha256!=binding.release_manifest.sha256:
        raise ContractError('D3.2 original release binding differs')
    reference={f.path.removeprefix('release/'):f.sha256 for f in binding.private_files
        if f.path.startswith('release/components/d31-d32/references/D3.2/private/')}
    if reference!=receipt['component_reference_files']:
        raise ContractError('D3.2 original component reference binding differs')
    selection=json.loads((prepared.root/'release/task-selection.json').read_bytes())
    selected=next(r for r in selection['tasks'] if r['task']=='D3.2')
    if selected['grading_identity']!=receipt['component_grading_identity']:
        raise ContractError('D3.2 component grading identity differs')
    runtime={f.path:f.sha256 for f in binding.runtime_files}
    changes={r['target']:r for r in receipt['derived_sources']}
    for target,change in changes.items():
        original='components/d31-d32/runtime/src/caesrbench/'+change['source']
        if (receipt['component_source_files'].get(original)!=change['original_sha256']
                or runtime.get('release/components/d31-d32/runtime/src/caesrbench/'+target)!=change['derived_sha256']):
            raise ContractError('D3.2 derived worker/inspector source differs')
    for name,pin in receipt['component_source_files'].items():
        relative=name.removeprefix('components/d31-d32/runtime/src/caesrbench/')
        if relative in changes:
            change=changes[relative]
            if change['source']!=relative or change['original_sha256']!=pin:
                raise ContractError('D3.2 derived worker original source differs')
            pin=change['derived_sha256']
        if runtime.get('release/'+name)!=pin:
            raise ContractError('D3.2 component science/runtime source differs')
    return trusted


@dataclass(frozen=True)
class D3GuestPaths:
    """Task's named-path request to a reviewed backend; no default guest aliases."""
    blender: str
    python: str
    accepted_artifact: str
    configs: Mapping[str, str]
    outputs: Mapping[str, str]
    captures: Mapping[str, str]

    def __post_init__(self):
        for name in ('configs', 'outputs', 'captures'):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))
        for value in (self.blender, self.python, self.accepted_artifact,
                      *self.configs.values(), *self.outputs.values(), *self.captures.values()):
            if not isinstance(value, str) or not value.startswith('/') or '\x00' in value or '..' in PurePosixPath(value).parts:
                raise ContractError('Explicit absolute guest paths without traversal required')


def export_adapter(package, task, destination, *, public_package=None, release_root=None, guest_paths=None):
    """Rebuild a new identity; old exports and frozen source bytes are untouched."""
    if public_package is None and release_root is None:
        raise ContractError('Supply published PreparedC1Public or explicit frozen release_root for shared generation')
    prepared = export_task(package, task, destination)
    root, profile = prepared.root, prepared.profile
    try:
        if public_package is None:
            # The original minimal D3 lock lacks the additional runtime/__init__.py
            # requested by the shared D3.1/2 checker generator. Never guess a source root.
            import tempfile
            with tempfile.TemporaryDirectory(prefix='d3-c1-public-', dir=root.parent) as temporary:
                generated = prepare_public(Path(release_root), Path(temporary) / 'generated', profile)
                return _install_public(prepared, generated, guest_paths)
        return _install_public(prepared, public_package, guest_paths)
    except BaseException:
        shutil.rmtree(root)
        raise


def _install_public(prepared, public_package, guest_paths):
    verify_public(public_package, prepared.profile)
    task, root = prepared.binding.task_id, prepared.root
    old_prefix = f'release/cases/{task}/public'
    binding = replace_public_binding(prepared.binding, prepared.profile, public_package,
                                     source_public_prefix=old_prefix)
    shutil.copytree(public_package.public, root / 'public')
    shutil.copyfile(public_package.directory / PUBLIC_RECEIPT, root / PUBLIC_RECEIPT)
    shutil.rmtree(root / old_prefix)  # only this new export, never the frozen source
    (root / ADAPTER).write_bytes(Path(__file__).read_bytes())
    (root / CAPTURE).write_bytes(Path(__file__).with_name('d3_capture.py').read_bytes())
    declaration = json.loads((root / DECLARATION).read_text())
    declaration.pop('source_public_is_operational_target')
    declaration.update(public_version='harbor-c1-public-v1', canonical_public_prepared=True,
        public_receipt_sha256=public_package.receipt_sha256, target_validator='public/interface/blender_submission.py')
    declaration['blockers'] = [v for v in declaration['blockers'] if not v.startswith((
        'Shared versioned C1 public generator', 'Shared StageInvocation factory',
        'Fixed-component declared capture merge'))]
    declaration.update(data_interface='StageDataPlan/DataInput/ConfigFile',
        declared_pairing='original pinned pure functions inside appearance capture budget' if task in TASKS[:2] else None)
    if task == 'D3.4':
        declaration['capture_limit_change']['task_entry_guard'] = 'adapter/d3_numeric.py:evaluate; load_capture max_bytes=256 MiB'
        declaration['blockers'] = [v for v in declaration['blockers'] if not v.startswith('Shared rebuilt runtime must apply')]
        declaration['blockers'].append('Verify independent D3.4 task-entry parser guard in installed runtime')
    (root / DECLARATION).write_bytes(canonical_bytes(declaration))
    declaration_identity = FileIdentity(DECLARATION, hashlib.sha256((root / DECLARATION).read_bytes()).hexdigest())
    capture_identity = FileIdentity(CAPTURE, hashlib.sha256((root / CAPTURE).read_bytes()).hexdigest())
    binding = replace(binding,
        entrypoints={stage: NUMERIC if stage == 'judge' else CAPTURE for stage in execution_stages(task)},
        stage_inputs={stage: (*files, CAPTURE) if stage in execution_stages(task) else files for stage, files in binding.stage_inputs.items()},
        private_files=(*binding.private_files, FileIdentity(PUBLIC_RECEIPT, public_package.receipt_sha256)),
        runtime_files=tuple(declaration_identity if f.path == DECLARATION else f for f in binding.runtime_files)
            + (FileIdentity(ADAPTER, hashlib.sha256((root / ADAPTER).read_bytes()).hexdigest()), capture_identity))
    if public_package.receipt()['schema_version'] == D34_SEPARATE_VERSION:
        # Task-owned bridge code is a new derived runtime; scientific modules and
        # frozen reference bytes are not rewritten.
        base=Path(__file__).parents[2]
        names=('harbor/__init__.py','harbor/schema.py','harbor/d3_submission_policy.py',
               'harbor/d3_capture_job.py','harbor/tasks/d3_capture.py',
               'domains/construction_worker.py','domains/construction_artifact.py')
        runtime={f.path:f for f in binding.runtime_files}
        added=[]
        for name in names:
            path='release/source/src/caesrbench/'+name
            target=root/path;target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes((base/name).read_bytes())
            runtime[path]=FileIdentity(path,hashlib.sha256(target.read_bytes()).hexdigest());added.append(path)
        # Judge-side authentication is task-owned too.
        (root/NUMERIC).write_bytes(Path(__file__).with_name('d3_numeric.py').read_bytes())
        runtime[NUMERIC]=FileIdentity(NUMERIC,hashlib.sha256((root/NUMERIC).read_bytes()).hexdigest())
        binding=replace(binding,runtime_files=tuple(runtime.values()),
            stage_inputs={stage:tuple(dict.fromkeys((*members,*added))) if stage in ('capture_native','judge') else members
                          for stage,members in binding.stage_inputs.items()})
    if public_package.receipt()['schema_version']==D32_SEPARATE_VERSION:
        from caesrbench.harbor.d3_component_sources import derive_component_sources
        prefix='release/components/d31-d32/runtime/src/caesrbench/'
        derived,evidence=derive_component_sources(root/prefix)
        base=Path(__file__).parents[2]
        for name in ('harbor/__init__.py','harbor/schema.py','harbor/d3_submission_policy.py',
                     'harbor/d3_capture_job.py','harbor/d3_component_capture_job.py'):
            derived[name]=(base/name).read_bytes()
        runtime={f.path:f for f in binding.runtime_files};added=[]
        for name,raw in derived.items():
            path=prefix+name;target=root/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
            runtime[path]=FileIdentity(path,hashlib.sha256(raw).hexdigest());added.append(path)
        (root/NUMERIC).write_bytes(Path(__file__).with_name('d3_numeric.py').read_bytes())
        runtime[NUMERIC]=FileIdentity(NUMERIC,hashlib.sha256((root/NUMERIC).read_bytes()).hexdigest())
        evidence_path='adapter/d32-derived-source.json';(root/evidence_path).write_bytes(canonical_bytes(evidence))
        runtime[evidence_path]=FileIdentity(evidence_path,hashlib.sha256((root/evidence_path).read_bytes()).hexdigest());added.append(evidence_path)
        binding=replace(binding,runtime_files=tuple(runtime.values()),
            stage_inputs={stage:tuple(dict.fromkeys((*members,*added))) if stage in execution_stages(task) else members
                for stage,members in binding.stage_inputs.items()})
    binding.validate_identity(prepared.profile)
    binding.verify(root, prepared.profile)
    (root / 'binding.json').write_bytes(canonical_bytes(binding.to_dict()))
    return D3ArtifactAdapter(PreparedD3(root, binding, prepared.profile), guest_paths=guest_paths)


class D3ArtifactAdapter:
    """Real D3 implementation of the public adapter; no fake resources or backend."""
    def __init__(self, prepared: PreparedD3, *, guest_paths: D3GuestPaths | None = None):
        self.prepared = prepared
        self.guest_paths = guest_paths
        self._check(prepared.binding)

    def _check(self, binding):
        if binding.to_dict() != self.prepared.binding.to_dict():
            raise ContractError('D3 adapter binding identity mismatch')
        from caesrbench.harbor.verification import published_result
        def verify():
            self.prepared.verify()
            identities = {f.path: f for f in binding.private_files}
            if PUBLIC_RECEIPT not in identities:
                raise ContractError('Versioned C1 public receipt required')
            public=PreparedC1Public(self.prepared.root, identities[PUBLIC_RECEIPT].sha256)
            verify_public(public, self.prepared.profile)
            if public.receipt()['schema_version'] == D32_SEPARATE_VERSION:
                d32_trusted_source(self.prepared,public)
            if public.receipt()['schema_version'] == D34_SEPARATE_VERSION:
                d34_trusted_source(self.prepared, public)
            if binding.task_id != 'D3.5':
                self._science_inputs()
        return published_result('d3.adapter-static-v1',
            [str(self.prepared.root.absolute()), binding.sha256, self.prepared.profile.sha256], verify)

    def bindings(self):
        return (self.prepared.binding,)

    def prepare_public(self, binding, destination):
        """Copy canonical bytes; publish the session deadline through c1_public separately."""
        self._check(binding)
        destination = Path(destination).absolute()
        if destination.exists() or any(p.is_symlink() for p in (destination, *destination.parents)):
            raise ContractError('Public export destination must be absent and unlinked')
        if destination.is_relative_to(self.prepared.root) or self.prepared.root.is_relative_to(destination):
            raise ContractError('Public export must not overlap the bound installation')
        shutil.copytree(self.prepared.root / 'public', destination)
        files = tuple(FileIdentity(f.path.removeprefix('public/'), f.sha256) for f in binding.public_files)
        for f in files:
            f.verify(destination)
        return files

    def validate_submission(self, binding, artifact):
        self._check(binding)
        # Generated wrapper carries the new package cap, original mapping/metadata checks.
        code = '''import json,runpy,sys
sys.path.insert(0,sys.argv[1])
validator=runpy.run_path(sys.argv[2])['inspect_package']
try:
 r=validator(sys.argv[3])
except (ValueError,OSError,KeyError,TypeError) as e:
 print(json.dumps(dict(valid=False,reason=str(e))))
else:
 print(json.dumps(dict(valid=True,receipt=r)))
'''
        public = self.prepared.root / 'public'
        proc = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code,
            str(public / 'interface'), str(public / 'interface/blender_submission.py'), str(Path(artifact).absolute())],
            text=True, capture_output=True, env={}, cwd=self.prepared.root, timeout=120)
        if proc.returncode:
            raise ContractError('Generated D3 validator dependency/implementation failure: ' + proc.stderr[-2000:])
        result = json.loads(proc.stdout)
        if not result['valid']:
            return ValidationResult(False, (result['reason'],), ())
        return ValidationResult(True, (), tuple(FileIdentity(name, sha)
            for name, sha in sorted(result['receipt']['files'].items())))

    def _acceptance(self, binding, receipt):
        if not isinstance(receipt, Mapping) or any(receipt.get(k) != v for k, v in dict(
                task_id=binding.task_id, profile_sha256=binding.profile_sha256, binding_sha256=binding.sha256).items()):
            raise ContractError('D3 acceptance Mapping identity mismatch')
        if {f['path'] for f in receipt['files']} != {'scene.blend', 'mapping.json', 'summary.md'}:
            raise ContractError('D3 acceptance must contain the exact native file set')

    def _science_inputs(self):
        public = self.prepared.root / 'public'
        spec = json.loads((public / 'scene_contract.json').read_text())
        if self.prepared.binding.task_id == 'D3.5':
            code = ('import json,sys; sys.path.insert(0,sys.argv[1]); '
                'from caesrbench.tasks.d3_construction.horse_contract import queries; '
                'print(json.dumps(queries(json.load(open(sys.argv[2]))),allow_nan=False))')
            proc = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code,
                str(self.prepared.root / 'release/source/src'), str(public / 'scene_contract.json')],
                capture_output=True, text=True, env={}, cwd=self.prepared.root, timeout=30, check=True)
            return spec, None, json.loads(proc.stdout)
        identities = {f.path: f for f in self.prepared.binding.private_files}
        receipt = PreparedC1Public(self.prepared.root, identities[PUBLIC_RECEIPT].sha256).receipt()
        if receipt['schema_version']==D32_SEPARATE_VERSION:
            # Admission already executes the selected component semantic checker.
            schedule=json.loads((public/'evaluation_schedule.json').read_bytes())
        else:
            schedule = validate_d3_schedule(public, spec, component=receipt.get('d31_component_validator'))
        return spec, schedule, schedule['queries']

    def post_submit_stages(self, binding, accepted_receipt):
        self._check(binding)
        self._acceptance(binding, accepted_receipt)
        identities={f.path:f for f in binding.private_files}
        public=PreparedC1Public(self.prepared.root,identities[PUBLIC_RECEIPT].sha256)
        receipt=public.receipt()
        if receipt['schema_version'] == D34_SEPARATE_VERSION:
            from caesrbench.harbor.d3_capture_job import _relevant
            sources={}
            prefix='release/source/src/'
            for f in binding.runtime_files:
                if f.path.startswith(prefix) and f.path.endswith('.py'):
                    module=f.path.removeprefix(prefix).removesuffix('.py').replace('/','.')
                    if module.endswith('.__init__'):module=module.removesuffix('.__init__')
                    if _relevant(module):sources[module]=f.path
            return plan_d34_separate_stages(self.prepared,accepted_receipt,self.guest_paths,
                trusted=d34_trusted_source(self.prepared,public),runtime_sources=sources)
        paths = self.guest_paths
        stages = execution_stages(binding.task_id)
        if not isinstance(paths, D3GuestPaths) or set(paths.configs) != set(stages) or set(paths.outputs) != set(stages):
            raise ContractError('Reviewed D3 executable/config/output guest paths required')
        if set(paths.captures) != set(stages[:-1]):
            raise ContractError('All named D3 capture paths required')
        spec, schedule, queries = self._science_inputs()
        component = binding.task_id in TASKS[:2]
        all_files = {f.path: f for f in (*binding.public_files, *binding.private_files, *binding.runtime_files)}
        runtime_prefix = 'release/components/d31-d32/runtime/src' if component else 'release/source/src'
        runtime = '/inputs/runtime/' + runtime_prefix
        selection = json.loads((self.prepared.root / 'release/task-selection.json').read_text())
        selected = next(r for r in selection['tasks'] if r['task'] == binding.task_id)
        plans = []
        for stage in stages:
            files = tuple(f for group in binding.stage_files(stage).values() for f in group)
            mounts = static_mounts(binding, stage, files)
            guest = {f.path: name for name, f in mounts.items()}
            projected = [DataInput('static_' + str(i), 'static', f.path, address)
                         for i, (address, f) in enumerate(mounts.items())]
            named = {f.path: 'static_' + str(i) for i, f in enumerate(mounts.values())}
            template = dict(accepted_files=ReceiptValue('accepted', ('files',)))
            if stage == 'judge':
                reference = ('release/components/d31-d32/references/' + binding.task_id + '/private'
                    if component else 'release/cases/' + binding.task_id + '/private/reference_capture')
                source_stage = stages[-2]
                projected.append(DataInput('capture', 'stage', 'appearance' if component else '',
                                           paths.captures[source_stage], source_stage))
                template.update(samples=1024, contract=spec, task_metrics={} if schedule is None else dict(evaluation_schedule=schedule),
                    visual_review=None, canonical_rig_required=spec['canonical_rig'] is not None,
                    contract_sha256=hashlib.sha256(json.dumps(spec, sort_keys=True, allow_nan=False).encode()).hexdigest())
                argv = (paths.python, '-I', '-B', guest[NUMERIC], '--runtime', runtime,
                    '--config', paths.configs[stage], '--capture', paths.captures[source_stage],
                    '--reference', '/inputs/private/' + reference, '--output', paths.outputs[stage] + '/' + REPORT)
                if component:
                    projected.extend((DataInput('geometry', 'stage', '', paths.captures['capture_geometry'], 'capture_geometry'),
                        DataInput('pairing', 'stage', 'binding.json', paths.configs[stage] + '.pairing.json', 'capture_appearance')))
                    template.update(pairing_binding=InputPath('pairing'), source_identity=selected['grading_identity'],
                        reference_manifest_sha256=all_files[reference + '/reference_manifest.json'].sha256,
                        experimental=True)
                    if binding.task_id == 'D3.2':
                        template['task_metrics'] = json.loads((self.prepared.root / 'public/task_policy.json').read_text())
                    argv += ('--geometry', paths.captures['capture_geometry'])
                outputs = (REPORT,)
            else:
                projected.append(DataInput('submission', 'accepted', '', paths.accepted_artifact))
                job = dict(contract=spec, queries=queries, cameras=spec['cameras'], render=True)
                if schedule is not None:
                    job['evaluation_schedule'] = schedule
                if stage == 'capture_geometry':
                    job['reference_geometry_only'] = True
                if stage == 'capture_appearance':
                    job = dict(contract=spec, queries=queries, query=queries[0], evaluation_schedule=schedule,
                               reference_appearance_capture=True, purpose='declared')
                    projected.append(DataInput('geometry', 'stage', '', paths.captures['capture_geometry'], 'capture_geometry'))
                    pairing_source = runtime_prefix + '/caesrbench/runtime/d3_reference_pipeline.py'
                    reference = 'release/components/d31-d32/references/' + binding.task_id + '/private/reference_manifest.json'
                    template.update(geometry=InputPath('geometry'), pairing_source=InputPath(named[pairing_source]),
                        pairing_source_sha256=all_files[pairing_source].sha256,
                        reference_manifest_sha256=all_files[reference].sha256, source_identity=selected['grading_identity'])
                template.update(job=job, submission=InputPath('submission'), output=paths.outputs[stage])
                argv = (paths.blender, '--background', '--factory-startup', '--disable-autoexec',
                        '--python-exit-code', '1', '--python', guest[CAPTURE], '--',
                        '--runtime', runtime, '--config', paths.configs[stage])
                outputs = ('appearance', 'binding.json') if stage == 'capture_appearance' else ('capture.json',)
            data = StageDataPlan(tuple(projected), (ConfigFile(paths.configs[stage], template),), paths.outputs[stage])
            plan_data(data)  # Reject guest overlap/traversal before any allocation.
            plans.append(StageInvocation(stage, argv, files, outputs, case_key=binding.task_id, data_plan=data))
        if receipt['schema_version']==D32_SEPARATE_VERSION:
            from .d32_plan import plan
            return plan(self,accepted_receipt,tuple(plans),trusted=d32_trusted_source(self.prepared,public))
        return tuple(plans)

    def stage_config(self, request: BackendRequest):
        """Compatibility reader only: config generation belongs to the shared resolver."""
        self._check(request.binding)
        if request.data is None or request.invocation.data_plan is None:
            raise ContractError('D3 requires shared resolved StageDataPlan; manual backend callbacks are retired')
        request.data.verify()
        expected = self.post_submit_stages(request.binding, request.accepted.verify())
        plan = next(p for p in expected if p.stage_id == request.invocation.stage_id)
        if (plan != request.invocation or dict(request.static_mounts) != dict(static_mounts(request.binding, plan.stage_id, plan.inputs))
                or dict(request.resource_request) != next(s.resource_request() for s in self.prepared.profile.stages if s.stage_id == plan.stage_id)):
            raise ContractError('D3 backend invocation/mounts/resources changed')
        return json.loads(request.data.configs[self.guest_paths.configs[plan.stage_id]])

    def decode_result(self, binding, reports, lifecycle_receipt):
        """Consume authenticated reader mappings, never reopen pruned stage outputs."""
        self._check(binding)
        life = lifecycle_receipt
        expected = dict(schema_version='harbor-artifact-lifecycle-v1', task_id=binding.task_id,
                        profile_sha256=binding.profile_sha256, binding_sha256=binding.sha256)
        if not isinstance(life, Mapping) or any(life.get(k) != v for k, v in expected.items()):
            raise ContractError('D3 lifecycle identity mismatch')
        cases = life['selected_case_ids']
        if (len(cases) != len(set(cases)) or not cases or not set(cases) <= set(binding.case_ids)
                or set(life['cases']) != set(cases) or not set(reports) <= set(cases)):
            raise ContractError('D3 result case scope mismatch')
        if life.get('cleanup_confirmed') is not True or life.get('development_cleanup', {}).get('cleanup_confirmed') is not True:
            raise ContractError('D3 lifecycle cleanup is not confirmed')
        decoded = {}
        for case in cases:
            case_life = life['cases'][case]
            stages = case_life['stages']
            if case_life.get('cleanup_confirmed') is not True or set(stages) != set(execution_stages(binding.task_id)):
                raise ContractError('D3 case lifecycle incomplete')
            previous_hash = None
            handoff_hashes = {}
            previous = None
            evidence = []
            candidate_failed = False
            for stage in execution_stages(binding.task_id):
                receipt = stages[stage]
                identity = dict(task_id=binding.task_id, case_id=case, stage_id=stage,
                    binding_sha256=binding.sha256, profile_sha256=binding.profile_sha256,
                    accepted_receipt_sha256=life['accepted_receipt_sha256'], upstream_receipt_sha256=previous_hash)
                if any(receipt.get(k) != v for k, v in identity.items()) or receipt.get('cleanup_confirmed') is not True:
                    raise ContractError('D3 stage identity or cleanup mismatch')
                if receipt['status'] not in ('completed', 'candidate_failed') or (stage == 'judge' and receipt['status'] != 'completed'):
                    raise ContractError('D3 infrastructure/scorer failure cannot produce a candidate score')
                static = {f.path: f.sha256 for group in binding.stage_files(stage).values() for f in group}
                if receipt['static_inputs'] != static:
                    raise ContractError('D3 stage static inputs changed')
                if previous and stage == 'capture_appearance' and receipt['deadline_monotonic'] != previous['deadline_monotonic']:
                    raise ContractError('D3 capture scope deadline changed')
                dependencies = ({'capture_geometry': handoff_hashes['capture_geometry']}
                    if stage == 'capture_appearance' else dict(handoff_hashes) if stage == 'judge' else {})
                data_sha = receipt.get('resolved_data_sha256')
                if (receipt.get('data_predecessor_receipts') != dependencies
                        or not isinstance(data_sha, str) or len(data_sha) != 64
                        or any(c not in '0123456789abcdef' for c in data_sha)):
                    raise ContractError('D3 authenticated data dependency receipt mismatch')
                previous_hash = hashlib.sha256(canonical_bytes(receipt) + b'\n').hexdigest()
                handoff_hashes[stage] = previous_hash
                evidence.append(dict(stage_id=stage, receipt_sha256=previous_hash))
                previous = receipt
                candidate_failed |= receipt['status'] == 'candidate_failed'
            raw = reports.get(case, {}).get('judge', {}).get(REPORT)
            if raw is None:
                raw, status = {}, 'incomplete'
            elif candidate_failed or raw.get('status') == 'invalid_submission':
                status = 'invalid_submission'
            elif raw.get('evaluation_status') == 'incomplete':
                status = 'incomplete'
            else:
                status = 'evaluated'
            decoded[case] = source_case_report(binding.task_id, raw, stage_status=status,
                cleanup_confirmed=case_life['cleanup_confirmed'], evidence=evidence)
        return decoded


def plan_d34_separate_stages(prepared, accepted, paths, *, trusted, runtime_sources):
    """Controller-only planning API; not registered as runnable public admission.

    Inputs are a verified installation, authenticated AcceptedArtifact and trusted
    module-to-bound-file selection. Candidate JSON cannot select code or policy.
    Existing post_submit_stages/verify_public continue rejecting preparation-only
    packages. A new runnable schema is intentionally outside this function.
    """
    from dataclasses import asdict
    from .d3_artifact import separate_native_outputs
    from caesrbench.harbor.d3_capture_job import MODE, CONTEXT_V2, canonical, sha, REQUIRED_MODULES
    from caesrbench.harbor.d3_submission_policy import validate_submission_policy
    from caesrbench.tasks.d3_construction.evaluation_schedule import digest as science_digest
    prepared.verify()
    binding, profile, root = prepared.binding, prepared.profile, prepared.root
    outputs = separate_native_outputs(binding.task_id)
    # The SPI supplies the already authenticated receipt; the shared resolver
    # re-verifies the actual AcceptedArtifact before materializing these bytes.
    acceptance = dict(accepted) if isinstance(accepted, Mapping) else accepted.verify()
    if any(acceptance.get(k) != v for k,v in dict(task_id='D3.4',profile_sha256=profile.sha256,binding_sha256=binding.sha256).items()):
        raise ContractError('Separate planning requires authenticated matching acceptance')
    if not isinstance(paths,D3GuestPaths) or set(paths.configs)!= {'capture_native','judge'} or set(paths.outputs)!= {'capture_native','judge'} or set(paths.captures)!= {'capture_native'}:
        raise ContractError('Explicit separate native/judge guest paths required')
    all_files={f.path:f for f in (*binding.public_files,*binding.private_files,*binding.runtime_files)}
    names=dict(contract='public/scene_contract.json',schedule='public/evaluation_schedule.json',policy='public/submission_policy.json')
    raw={key:(root/name).read_bytes() for key,name in names.items()}
    validate_submission_policy(raw['policy'],trusted=trusted,profile=profile,
        contract_bytes=raw['contract'],schedule_bytes=raw['schedule'])
    if not set(REQUIRED_MODULES)<=set(runtime_sources):
        raise ContractError('Separate capture runtime source selection is incomplete')
    runtime_prefix='release/source/src'
    for module,path in runtime_sources.items():
        if path not in {f.path for f in binding.runtime_files} or path not in all_files:
            raise ContractError('Runtime selection is not bound installation code')
        stem=runtime_prefix+'/'+module.replace('.','/')
        if path not in (stem+'.py',stem+'/__init__.py'):
            raise ContractError('Runtime module origin differs from selected package layout')
    if all_files[CAPTURE].sha256 != all_files[runtime_sources['caesrbench.harbor.tasks.d3_capture']].sha256:
        raise ContractError('Capture launcher and selected runtime helper differ')
    stage_files={s:tuple(f for group in binding.stage_files(s).values() for f in group) for s in ('capture_native','judge')}
    mounts={s:static_mounts(binding,s,stage_files[s]) for s in stage_files}
    guest={s:{f.path:path for path,f in mounts[s].items()} for s in mounts}
    for name in (*names.values(),*runtime_sources.values()):
        if guest['capture_native'].get(name) != guest['judge'].get(name) or name not in guest['capture_native']:
            raise ContractError('Science/context source projection differs between stages')
    science,schedule=json.loads(raw['contract']),json.loads(raw['schedule'])
    job=dict(submission_mode=MODE,contract=science,evaluation_schedule=schedule,
        queries=schedule['queries'],cameras=science['cameras'],render=True)
    base=paths.configs['capture_native']+'.separate'
    capture_output=paths.outputs['capture_native']+'/capture'
    sidecar=capture_output+'.submission-binding.json'
    generated={'trusted_source':asdict(trusted),'profile':profile.data,'accepted':acceptance}
    config_paths={k:base+'.'+k+'.json' for k in generated}
    inputs={k:dict(path=path,sha256=sha(canonical_bytes(generated[k])+b'\n')) for k,path in config_paths.items()}
    inputs.update({k:dict(path=guest['capture_native'][name],sha256=all_files[name].sha256) for k,name in names.items()})
    context=dict(schema=CONTEXT_V2,task_id='D3.4',binding_sha256=binding.sha256,
        submission=paths.accepted_artifact,output=capture_output,sidecar=sidecar,job_sha256=sha(canonical(job)),
        native_receipt_mode='derive-from-authenticated-accepted-files',inputs=inputs,
        runtime_files={module:dict(path=guest['capture_native'][path],sha256=all_files[path].sha256) for module,path in runtime_sources.items()})
    context_path=base+'.context.json';context_sha=sha(canonical_bytes(context)+b'\n')
    shared_configs=[ConfigFile(path, ({k:ReceiptValue('accepted',(k,)) for k in acceptance} if name=='accepted' else generated[name])) for name,path in config_paths.items()]
    shared_configs.append(ConfigFile(context_path,context))
    plans=[]
    for stage in ('capture_native','judge'):
        projected=[DataInput('static_'+str(i),'static',f.path,path) for i,(path,f) in enumerate(mounts[stage].items())]
        if stage=='capture_native':
            projected.append(DataInput('submission','accepted','',paths.accepted_artifact))
            template=dict(job=job,submission=InputPath('submission'),output=capture_output,
                accepted_files=ReceiptValue('accepted',('files',)))
            argv=(paths.blender,'--background','--factory-startup','--disable-autoexec','--python-exit-code','1',
                '--python',guest[stage][CAPTURE],'--','--runtime','/inputs/runtime/'+runtime_prefix,
                '--config',paths.configs[stage],'--separate-context',context_path,'--separate-context-sha256',context_sha)
            declared=outputs
        else:
            sidecar_input=paths.configs['judge']+'.sidecar.json'
            projected.extend((DataInput('capture','stage','capture',paths.captures['capture_native'],'capture_native'),
                DataInput('capture_sidecar','stage',outputs[1],sidecar_input,'capture_native')))
            template=dict(samples=1024,contract=science,task_metrics=dict(evaluation_schedule=schedule),
                canonical_rig_required=science['canonical_rig'] is not None,visual_review=None,
                contract_sha256=science_digest(science),
                accepted_files=ReceiptValue('accepted',('files',)),separate_capture=dict(
                    context_path=context_path,context_sha256=context_sha,job=job,sidecar_path=InputPath('capture_sidecar'),
                    sidecar_sha256=ReceiptValue('stage',('outputs',outputs[1]),'capture_native')))
            argv=(paths.python,'-I','-B',guest[stage][NUMERIC],'--runtime','/inputs/runtime/'+runtime_prefix,
                '--config',paths.configs[stage],'--capture',paths.captures['capture_native'],
                '--reference','/inputs/private/release/cases/D3.4/private/reference_capture',
                '--output',paths.outputs[stage]+'/'+REPORT)
            declared=(REPORT,)
        data=StageDataPlan(tuple(projected),tuple(shared_configs)+(ConfigFile(paths.configs[stage],template),),paths.outputs[stage])
        plan_data(data)
        plans.append(StageInvocation(stage,argv,stage_files[stage],declared,case_key='D3.4',data_plan=data))
    return tuple(plans)
